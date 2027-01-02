from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi import HTTPException

from backend import council_guard


def test_guest_is_blocked_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("NUVIO_GUEST_COUNCIL", raising=False)
    with pytest.raises(HTTPException) as error:
        council_guard.guard_council(True, tmp_path / "usage.sqlite3")
    assert error.value.status_code == 403


def test_guest_can_be_allowed_explicitly(tmp_path, monkeypatch):
    monkeypatch.setenv("NUVIO_GUEST_COUNCIL", "true")
    assert council_guard.guard_council(True, tmp_path / "usage.sqlite3") == 1


def test_limit_persists_across_connections_and_restarts(tmp_path, monkeypatch):
    database = tmp_path / "usage.sqlite3"
    monkeypatch.setenv("NUVIO_COUNCIL_DAILY_LIMIT", "2")
    assert council_guard.guard_council(False, database) == 1
    assert council_guard.guard_council(False, database) == 2
    with pytest.raises(HTTPException) as error:
        council_guard.guard_council(False, database)
    assert error.value.status_code == 429


def test_limit_is_atomic_under_concurrent_requests(tmp_path, monkeypatch):
    database = tmp_path / "usage.sqlite3"
    monkeypatch.setenv("NUVIO_COUNCIL_DAILY_LIMIT", "3")

    def reserve(_):
        try:
            return council_guard.guard_council(False, database)
        except HTTPException as error:
            assert error.status_code == 429
            return None

    with ThreadPoolExecutor(max_workers=12) as pool:
        results = list(pool.map(reserve, range(12)))

    assert len([value for value in results if value is not None]) == 3


def test_zero_limit_disables_council(tmp_path, monkeypatch):
    monkeypatch.setenv("NUVIO_COUNCIL_DAILY_LIMIT", "0")
    with pytest.raises(HTTPException) as error:
        council_guard.guard_council(False, tmp_path / "usage.sqlite3")
    assert error.value.status_code == 429


def test_guest_endpoint_blocks_council_even_when_providers_are_not_ready(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from backend import main

    monkeypatch.setenv("NUVIO_COUNCIL_ENABLED", "true")
    monkeypatch.delenv("NUVIO_GUEST_COUNCIL", raising=False)
    monkeypatch.setattr(main, "DB_PATH", tmp_path / "nuvio.sqlite3")
    client = TestClient(main.app)
    response = client.post(
        "/api/guest/chat",
        json={"messages": [{"role": "user", "content": "hello"}], "model_id": "nuvio-core"},
    )
    assert response.status_code == 403
