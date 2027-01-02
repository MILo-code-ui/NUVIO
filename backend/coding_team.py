"""Bounded Claude -> GPT code-generation and independent-review loop.

This module proposes file contents only. It never writes to GitHub, executes
model-generated code, merges branches, or deploys. Those actions require a
separate reviewed workflow.
"""
from __future__ import annotations

import json
import os
import re
import time
from pathlib import PurePosixPath
from typing import Any
from urllib.parse import quote

import httpx

MAX_FILES = 6
MAX_FILE_CHARS = 20_000
MAX_TOTAL_CHARS = 80_000
MAX_REVIEW_ROUNDS = 3
TIMEOUT = httpx.Timeout(90.0, connect=15.0)
_last_run_by_user: dict[str, float] = {}


def coding_team_status() -> dict[str, Any]:
    """Expose readiness without ever returning credentials."""
    enabled = os.getenv("NUVIO_CODING_TEAM_ENABLED", "false").strip().lower() == "true"
    claude_ready = bool(os.getenv("NUVIO_CODING_CLAUDE_API_KEY"))
    gpt_ready = bool(os.getenv("NUVIO_CODING_GPT_API_KEY"))
    claude_model = bool(os.getenv("NUVIO_CODING_CLAUDE_MODEL"))
    gpt_model = bool(os.getenv("NUVIO_CODING_GPT_MODEL"))
    return {
        "enabled": enabled,
        "claude_configured": claude_ready and claude_model,
        "gpt_configured": gpt_ready and gpt_model,
        "ready": enabled and claude_ready and gpt_ready and claude_model and gpt_model,
        "max_review_rounds": MAX_REVIEW_ROUNDS,
        "publishes_changes": False,
        "executes_generated_code": False,
    }


def validate_repository_files(files: dict[str, str]) -> dict[str, str]:
    """Accept a small set of existing, non-secret source files only."""
    if not isinstance(files, dict) or not 1 <= len(files) <= MAX_FILES:
        raise ValueError(f"Provide between 1 and {MAX_FILES} existing source files.")
    clean: dict[str, str] = {}
    total = 0
    allowed_suffixes = {".py", ".js", ".html", ".css", ".md", ".json"}
    for raw_path, content in files.items():
        if not isinstance(raw_path, str) or not isinstance(content, str):
            raise ValueError("Every file must have a text path and text content.")
        path = raw_path.strip()
        parsed = PurePosixPath(path)
        parts = parsed.parts
        lowered = path.lower()
        if (
            not path or len(path) > 180 or parsed.is_absolute()
            or "\\" in path or ".." in parts
            or any(part.startswith(".") for part in parts)
            or any(word in lowered for word in ("secret", "credential", "token", ".env", "lock"))
            or lowered.startswith((".github/", "node_modules/", "dist/", "vendor/"))
            or parsed.suffix.lower() not in allowed_suffixes
        ):
            raise ValueError(f"File path is not allowed: {path or '(empty)'}.")
        if len(content) > MAX_FILE_CHARS:
            raise ValueError(f"{path} exceeds the {MAX_FILE_CHARS}-character limit.")
        secret_patterns = (
            r"sk-ant-[A-Za-z0-9_-]{20,}",
            r"sk-[A-Za-z0-9_-]{24,}",
            r"AIza[0-9A-Za-z_-]{30,}",
            r"gh[pousr]_[A-Za-z0-9]{20,}",
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
            r"(?i)(api[_-]?key|access[_-]?token|client[_-]?secret)\s*[:=]\s*['\"][^'\"]{16,}['\"]",
        )
        if any(re.search(pattern, content) for pattern in secret_patterns):
            raise ValueError(f"{path} appears to contain a credential. Remove it before sharing source with AI providers.")
        total += len(content)
        clean[path] = content
    if total > MAX_TOTAL_CHARS:
        raise ValueError(f"Combined source exceeds the {MAX_TOTAL_CHARS}-character limit.")
    return clean


def reserve_user_run(user_id: str) -> bool:
    """Apply a conservative per-process hourly limit to paid model calls."""
    now = time.monotonic()
    previous = _last_run_by_user.get(user_id)
    if previous is not None and now - previous < 3600:
        return False
    _last_run_by_user[user_id] = now
    if len(_last_run_by_user) > 10_000:
        cutoff = now - 3600
        for key, stamp in list(_last_run_by_user.items()):
            if stamp < cutoff:
                _last_run_by_user.pop(key, None)
    return True


def _extract_json(text: str) -> dict[str, Any]:
    value = text.strip()
    if value.startswith("```"):
        value = re.sub(r"^\`\`\`(?:json)?\s*", "", value, flags=re.I)
        value = re.sub(r"\s*\`\`\`$", "", value)
    start, end = value.find("{"), value.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("Model did not return a JSON object.")
    parsed = json.loads(value[start:end + 1])
    if not isinstance(parsed, dict):
        raise ValueError("Model response must be a JSON object.")
    return parsed


async def _ask_claude(system: str, prompt: str) -> str:
    key = os.getenv("NUVIO_CODING_CLAUDE_API_KEY", "")
    model = os.getenv("NUVIO_CODING_CLAUDE_MODEL", "")
    if not key or not model:
        raise RuntimeError("Claude coding API is not configured.")
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        response = await client.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": key,
                "anthropic-version": "2023-06-01",
                "content-type": "application/json",
            },
            json={
                "model": model,
                "max_tokens": 6000,
                "system": system,
                "messages": [{"role": "user", "content": prompt}],
            },
        )
        response.raise_for_status()
        data = response.json()
    answer = "".join(
        block.get("text", "") for block in data.get("content", [])
        if isinstance(block, dict) and block.get("type") == "text"
    ).strip()
    if not answer:
        raise ValueError("Claude returned an empty response.")
    return answer


async def _ask_gpt(system: str, prompt: str) -> str:
    key = os.getenv("NUVIO_CODING_GPT_API_KEY", "")
    model = os.getenv("NUVIO_CODING_GPT_MODEL", "")
    if not key or not model:
        raise RuntimeError("GPT coding API is not configured.")
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        response = await client.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "temperature": 0.1,
                "response_format": {"type": "json_object"},
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
            },
        )
        response.raise_for_status()
        data = response.json()
    answer = data["choices"][0]["message"]["content"]
    if not isinstance(answer, str) or not answer.strip():
        raise ValueError("GPT returned an empty review.")
    return answer


def _validate_candidate(candidate: Any, original_files: dict[str, str]) -> dict[str, str]:
    if not isinstance(candidate, dict) or not candidate:
        raise ValueError("Claude must return a non-empty files object.")
    checked = validate_repository_files(candidate)
    if not set(checked).issubset(original_files):
        raise ValueError("Claude attempted to add or modify a file that was not supplied.")
    return checked


async def run_coding_team(task: str, files: dict[str, str]) -> dict[str, Any]:
    """Claude drafts; GPT reviews; Claude revises up to three bounded rounds."""
    status = coding_team_status()
    if not status["ready"]:
        raise RuntimeError("Coding team is disabled or its Claude/GPT API settings are incomplete.")
    if not isinstance(task, str) or not task.strip() or len(task) > 4000:
        raise ValueError("Task must contain 1 to 4000 characters.")
    original = validate_repository_files(files)
    allowed_paths = sorted(original)
    source = json.dumps(original, ensure_ascii=False)
    task_prompt = (
        f"Task:\n{task.strip()}\n\nExisting repository files (JSON path-to-content):\n{source}\n\n"
        "Return ONLY a JSON object with keys summary and files. files must be an object mapping "
        "ONLY supplied paths to complete replacement file contents. Do not add paths, credentials, "
        "workflow files, or deployment changes. Do not claim tests were run. Keep changes minimal."
    )
    developer_system = (
        "You are Claude, the implementation engineer in NUVIO's coding team. "
        "Make the smallest complete change that satisfies the task. Preserve existing behavior, "
        "follow the repository's style, and consider security and tests. Return valid JSON only."
    )
    draft = _extract_json(await _ask_claude(developer_system, task_prompt))
    candidate = _validate_candidate(draft.get("files"), original)
    summary = str(draft.get("summary", "Code changes proposed by Claude."))[:1200]
    # A concise, user-visible activity log. It records outcomes, not private reasoning.
    dialogue: list[dict[str, Any]] = [{
        "round": 0,
        "speaker": "Claude",
        "action": "initial_implementation",
        "message": summary,
    }]

    reviewer_system = (
        "You are GPT, an independent senior code reviewer. Inspect the task, original files, and "
        "proposed complete file contents. Look for correctness bugs, regressions, security problems, "
        "missing edge cases, and whether the task is actually satisfied. Do not trust Claude's claims. "
        "Do not claim tests were run. Return JSON only: {approved:boolean, score:integer, "
        "issues:[string], feedback:string}. Approve only if no material issue remains."
    )
    review: dict[str, Any] = {"approved": False, "score": 0, "issues": [], "feedback": "Review not completed."}
    for round_number in range(1, MAX_REVIEW_ROUNDS + 1):
        review_prompt = (
            f"Task:\n{task}\n\nOriginal files:\n{source}\n\n"
            f"Claude's proposed files:\n{json.dumps(candidate, ensure_ascii=False)}"
        )
        try:
            review = _extract_json(await _ask_gpt(reviewer_system, review_prompt))
        except (ValueError, KeyError, TypeError, json.JSONDecodeError):
            review = {
                "approved": False, "score": 0,
                "issues": ["GPT returned an invalid review format."],
                "feedback": "Return the required JSON review object with an explicit approved boolean.",
            }
        if not isinstance(review.get("approved"), bool):
            review["approved"] = False
            review["feedback"] = "Review did not contain a valid approved boolean. Return the required schema."
        try:
            review["score"] = max(0, min(100, int(review.get("score", 0) or 0)))
        except (TypeError, ValueError):
            review["score"] = 0
        review["issues"] = [str(x)[:500] for x in review.get("issues", [])[:12]] if isinstance(review.get("issues"), list) else []
        review["approved"] = bool(review["approved"] and review["score"] >= 80 and not review["issues"])
        dialogue.append({
            "round": round_number,
            "speaker": "GPT",
            "action": "independent_review",
            "approved": review["approved"],
            "score": review["score"],
            "issues": review["issues"],
            "message": str(review.get("feedback", ""))[:1200],
        })
        if review["approved"]:
            return {
                "status": "review_approved",
                "summary": summary,
                "files": candidate,
                "review": review,
                "dialogue": dialogue,
                "review_rounds": round_number,
                "tests": "not_run",
                "publication": "not_published",
                "next_step": "Run repository tests and inspect the diff before creating a pull request.",
            }
        if round_number == MAX_REVIEW_ROUNDS:
            break
        revision_prompt = (
            f"Original task:\n{task}\n\nOriginal files:\n{source}\n\n"
            f"Your current proposed files:\n{json.dumps(candidate, ensure_ascii=False)}\n\n"
            f"GPT independent review:\n{json.dumps(review, ensure_ascii=False)}\n\n"
            "Revise the code to address valid findings. Return ONLY JSON with summary and files. "
            f"files must contain complete replacement contents for a subset of these paths: {allowed_paths}. "
            "Do not add files, modify secrets/configuration, or claim tests were run."
        )
        revision = _extract_json(await _ask_claude(developer_system, revision_prompt))
        revised_files = _validate_candidate(revision.get("files"), original)
        candidate = {**candidate, **revised_files}
        summary = str(revision.get("summary", summary))[:1200]
        dialogue.append({
            "round": round_number,
            "speaker": "Claude",
            "action": "revision",
            "message": summary,
        })

    return {
        "status": "needs_review",
        "summary": summary,
        "files": candidate,
        "review": review,
        "dialogue": dialogue,
        "review_rounds": MAX_REVIEW_ROUNDS,
        "tests": "not_run",
        "publication": "not_published",
        "next_step": "Review GPT's remaining findings; nothing has been written to GitHub.",
    }


async def fetch_github_source_files(paths: list[str]) -> dict[str, str]:
    """Fetch a small allow-listed set of files from the configured GitHub repository."""
    token = os.getenv("NUVIO_CODING_GITHUB_TOKEN", "")
    repository = os.getenv("NUVIO_CODING_GITHUB_REPOSITORY", "MILo-code-ui/NUVIO")
    ref = os.getenv("NUVIO_CODING_GITHUB_REF", "main")
    if not token:
        raise RuntimeError("GitHub read-only access is not configured.")
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repository):
        raise RuntimeError("NUVIO_CODING_GITHUB_REPOSITORY must be owner/repository.")
    if not re.fullmatch(r"[A-Za-z0-9_./-]+", ref) or ".." in ref:
        raise RuntimeError("The configured GitHub ref is invalid.")
    if not isinstance(paths, list) or not 1 <= len(paths) <= MAX_FILES:
        raise ValueError(f"Choose between 1 and {MAX_FILES} source paths.")
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    files: dict[str, str] = {}
    async with httpx.AsyncClient(timeout=TIMEOUT, follow_redirects=False) as client:
        for path in paths:
            # Validate the path before interpolating it into the GitHub API URL.
            checked = validate_repository_files({path: "placeholder"})
            safe_path = next(iter(checked))
            url = f"https://api.github.com/repos/{repository}/contents/{quote(safe_path, safe='/')}"
            response = await client.get(url, headers=headers, params={"ref": ref})
            response.raise_for_status()
            data = response.json()
            if data.get("type") != "file" or data.get("encoding") != "base64":
                raise ValueError(f"{safe_path} is not a normal text file.")
            if int(data.get("size", 0)) > MAX_FILE_CHARS:
                raise ValueError(f"{safe_path} exceeds the {MAX_FILE_CHARS}-character source-size limit.")
            import base64
            try:
                encoded_content = re.sub(r"\s+", "", data["content"])
                source = base64.b64decode(encoded_content, validate=True).decode("utf-8")
            except (KeyError, ValueError, UnicodeDecodeError) as exc:
                raise ValueError(f"Could not decode {safe_path} as UTF-8 text.") from exc
            files[safe_path] = source
    return validate_repository_files(files)


async def run_repository_coding_task(task: str, paths: list[str]) -> dict[str, Any]:
    """Fetch selected repository files, then run Claude drafting and GPT review."""
    source_files = await fetch_github_source_files(paths)
    result = await run_coding_team(task, source_files)
    result["repository"] = os.getenv("NUVIO_CODING_GITHUB_REPOSITORY", "MILo-code-ui/NUVIO")
    result["source_ref"] = os.getenv("NUVIO_CODING_GITHUB_REF", "main")
    result["source_paths"] = sorted(source_files)
    result["github_write_access"] = False
    return result
