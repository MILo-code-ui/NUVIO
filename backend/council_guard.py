"""Persistent, atomic daily usage guard for NUVIO's multi-provider council."""
import os
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from fastapi import HTTPException

DEFAULT_DAILY_LIMIT = 50


def daily_limit() -> int:
    try:
        return max(0, int(os.getenv("NUVIO_COUNCIL_DAILY_LIMIT", str(DEFAULT_DAILY_LIMIT))))
    except (TypeError, ValueError):
        return DEFAULT_DAILY_LIMIT


def guard_council(is_guest: bool, database_path: str | Path) -> int:
    """Reserve one council run atomically; return the resulting daily count.

    The SQLite database must live on persistent storage shared by all workers.
    """
    if is_guest and os.getenv("NUVIO_GUEST_COUNCIL", "false").strip().lower() != "true":
        raise HTTPException(403, "Sign in to use the NUVIO council.")

    limit = daily_limit()
    if limit == 0:
        raise HTTPException(429, "The NUVIO council is disabled by its daily usage limit.")

    day = datetime.now(timezone.utc).date().isoformat()
    connection = sqlite3.connect(str(database_path), timeout=20, isolation_level=None)
    try:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute(
            """CREATE TABLE IF NOT EXISTS council_daily_usage (
                utc_day TEXT PRIMARY KEY,
                run_count INTEGER NOT NULL CHECK(run_count >= 0)
            )"""
        )
        connection.execute(
            "INSERT OR IGNORE INTO council_daily_usage(utc_day, run_count) VALUES(?, 0)",
            (day,),
        )
        row = connection.execute(
            "SELECT run_count FROM council_daily_usage WHERE utc_day=?", (day,)
        ).fetchone()
        count = int(row[0])
        if count >= limit:
            connection.execute("ROLLBACK")
            raise HTTPException(
                429, "The daily council limit is reached. Try again after 00:00 UTC."
            )
        count += 1
        connection.execute(
            "UPDATE council_daily_usage SET run_count=? WHERE utc_day=?",
            (count, day),
        )
        connection.execute("COMMIT")
        return count
    except Exception:
        if connection.in_transaction:
            connection.execute("ROLLBACK")
        raise
    finally:
        connection.close()
