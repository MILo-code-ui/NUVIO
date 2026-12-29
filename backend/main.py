import hashlib
import hmac
import os
import re
import secrets
import sqlite3
import time
from collections import defaultdict, deque
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlparse

import httpx
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field
from starlette.middleware.sessions import SessionMiddleware

load_dotenv()

APP_DIR = Path(__file__).resolve().parent
DB_PATH = Path(os.getenv("NUVIO_DATABASE", str(APP_DIR / "nuvio.sqlite3")))
DB_PATH.parent.mkdir(parents=True, exist_ok=True)
SESSION_SECRET = os.getenv("SESSION_SECRET", "")
FRONTEND_ORIGIN = os.getenv("FRONTEND_ORIGIN", "http://localhost:5173")
MODEL_URL = os.getenv("NUVIO_MODEL_BASE_URL", "").rstrip("/")
MODEL_KEY = os.getenv("NUVIO_MODEL_API_KEY", "")
MODEL_NAME = os.getenv("NUVIO_MODEL_NAME", "nuvio-0.1")
BRAVE_KEY = os.getenv("BRAVE_SEARCH_API_KEY", "")

app = FastAPI(title="NUVIO API", version="0.2.0")

# Lightweight per-process abuse protection for the private alpha.
# Use a shared limiter (for example Redis) before running multiple workers.
_rate_buckets: dict[str, deque[float]] = defaultdict(deque)


@app.middleware("http")
async def security_and_rate_limit(request: Request, call_next):
    now = time.monotonic()
    client_ip = request.client.host if request.client else "unknown"
    is_auth = request.url.path in {
        "/api/auth/register", "/api/auth/login", "/api/auth/logout"
    }
    window = 600.0 if is_auth else 60.0
    limit = 10 if is_auth else 120
    bucket_key = f"{client_ip}:{request.url.path}"
    if bucket_key not in _rate_buckets and len(_rate_buckets) >= 10000:
        _rate_buckets.pop(next(iter(_rate_buckets)))
    bucket = _rate_buckets[bucket_key]
    while bucket and now - bucket[0] >= window:
        bucket.popleft()
    if len(bucket) >= limit:
        return JSONResponse(
            status_code=429,
            content={"detail": "Too many requests. Please wait and try again."},
            headers={"Retry-After": str(int(window))},
        )
    bucket.append(now)
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    return response
app.add_middleware(
    CORSMiddleware,
    allow_origins=[FRONTEND_ORIGIN],
    allow_credentials=True,
    allow_methods=["GET", "POST", "DELETE"],
    allow_headers=["Content-Type"],
)
if SESSION_SECRET:
    app.add_middleware(
        SessionMiddleware,
        secret_key=SESSION_SECRET,
        session_cookie="nuvio_session",
        same_site="lax",
        https_only=os.getenv("COOKIE_SECURE", "false").lower() == "true",
        max_age=60 * 60 * 24 * 14,
    )


@contextmanager
def db():
    connection = sqlite3.connect(DB_PATH)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


def initialize_database():
    with db() as conn:
        conn.execute("""CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL,
            salt BLOB NOT NULL, password_hash BLOB NOT NULL,
            created_at INTEGER NOT NULL
        )""")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS users_username_nocase ON users(username COLLATE NOCASE)")
        conn.execute("""CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
            title TEXT NOT NULL, messages TEXT NOT NULL,
            updated_at INTEGER NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )""")


initialize_database()


def require_session_secret():
    if not SESSION_SECRET:
        raise HTTPException(503, "Authentication is not configured. Set SESSION_SECRET on the server.")


def current_user(request: Request):
    require_session_secret()
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(401, "Please sign in.")
    with db() as conn:
        row = conn.execute("SELECT id, username FROM users WHERE id=?", (user_id,)).fetchone()
    if not row:
        request.session.clear()
        raise HTTPException(401, "Session expired. Please sign in again.")
    return dict(row)


def password_digest(password: str, salt: bytes) -> bytes:
    return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)


class AuthInput(BaseModel):
    username: str = Field(min_length=3, max_length=24, pattern=r"^[A-Za-z0-9_-]+$")
    password: str = Field(min_length=10, max_length=128)


class ConversationInput(BaseModel):
    title: str = Field(default="New conversation", max_length=80)


class ChatInput(BaseModel):
    conversation_id: str
    message: str = Field(min_length=1, max_length=12000)


class SearchInput(BaseModel):
    query: str = Field(min_length=2, max_length=300)


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "model_ready": bool(MODEL_URL and MODEL_NAME),
        "web_search_ready": bool(BRAVE_KEY),
        "github_public_inspection": True,
        "version": "0.2.0",
    }


@app.post("/api/auth/register")
def register(payload: AuthInput, request: Request):
    require_session_secret()
    username = payload.username.strip()
    salt = secrets.token_bytes(16)
    digest = password_digest(payload.password, salt)
    user_id = secrets.token_urlsafe(18)
    try:
        with db() as conn:
            conn.execute(
                "INSERT INTO users(id,username,salt,password_hash,created_at) VALUES(?,?,?,?,?)",
                (user_id, username, salt, digest, int(time.time())),
            )
    except sqlite3.IntegrityError:
        raise HTTPException(409, "That username is already taken.")
    request.session.clear()
    request.session["user_id"] = user_id
    return {"user": {"username": username}}


@app.post("/api/auth/login")
def login(payload: AuthInput, request: Request):
    require_session_secret()
    with db() as conn:
        row = conn.execute("SELECT * FROM users WHERE username=? COLLATE NOCASE", (payload.username.strip(),)).fetchone()
    if not row:
        raise HTTPException(401, "Incorrect username or password.")
    candidate = password_digest(payload.password, row["salt"])
    if not hmac.compare_digest(candidate, row["password_hash"]):
        raise HTTPException(401, "Incorrect username or password.")
    request.session.clear()
    request.session["user_id"] = row["id"]
    return {"user": {"username": row["username"]}}


@app.get("/api/auth/me")
def me(request: Request):
    require_session_secret()
    user_id = request.session.get("user_id")
    if not user_id:
        return {"user": None}
    with db() as conn:
        row = conn.execute("SELECT username FROM users WHERE id=?", (user_id,)).fetchone()
    return {"user": {"username": row["username"]} if row else None}


@app.post("/api/auth/logout")
def logout(request: Request):
    require_session_secret()
    request.session.clear()
    return {"ok": True}


@app.get("/api/conversations")
def list_conversations(request: Request):
    user = current_user(request)
    import json
    with db() as conn:
        rows = conn.execute(
            "SELECT id,title,messages,updated_at FROM conversations WHERE user_id=? ORDER BY updated_at DESC LIMIT 100",
            (user["id"],),
        ).fetchall()
    return {"conversations": [
        {"id": r["id"], "title": r["title"], "messages": json.loads(r["messages"]), "updatedAt": r["updated_at"]}
        for r in rows
    ]}


@app.post("/api/conversations")
def create_conversation(payload: ConversationInput, request: Request):
    user = current_user(request)
    import json
    conversation_id = secrets.token_urlsafe(16)
    now = int(time.time() * 1000)
    with db() as conn:
        conn.execute(
            "INSERT INTO conversations(id,user_id,title,messages,updated_at) VALUES(?,?,?,?,?)",
            (conversation_id, user["id"], payload.title.strip() or "New conversation", json.dumps([]), now),
        )
    return {"conversation": {"id": conversation_id, "title": payload.title, "messages": [], "updatedAt": now}}


@app.post("/api/chat")
async def chat(payload: ChatInput, request: Request):
    user = current_user(request)
    import json
    with db() as conn:
        row = conn.execute(
            "SELECT id,title,messages FROM conversations WHERE id=? AND user_id=?",
            (payload.conversation_id, user["id"]),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Conversation not found.")
        messages = json.loads(row["messages"])
        messages.append({"role": "user", "content": payload.message})

    with db() as conn:
            conn.execute(
                "UPDATE conversations SET title=?,messages=?,updated_at=? WHERE id=? AND user_id=?",
                (row["title"] if messages[:-1] else payload.message[:55], json.dumps(messages), int(time.time()*1000), row["id"], user["id"]),
            )

    if not MODEL_URL:
        raise HTTPException(
            503,
            "NUVIO's model is not connected yet. Configure NUVIO_MODEL_BASE_URL and NUVIO_MODEL_NAME on the backend. No AI answer was generated."
        )

    headers = {"Content-Type": "application/json"}
    if MODEL_KEY:
        headers["Authorization"] = f"Bearer {MODEL_KEY}"
    try:
        async with httpx.AsyncClient(timeout=90) as client:
            result = await client.post(
                f"{MODEL_URL}/chat/completions",
                headers=headers,
                json={
                    "model": MODEL_NAME,
                    "messages": [{"role": m["role"], "content": m["content"]} for m in messages[-24:]],
                    "temperature": 0.6,
                },
            )
            result.raise_for_status()
            body = result.json()
            answer = body["choices"][0]["message"]["content"]
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError("Empty model response")
    except (httpx.HTTPError, KeyError, ValueError) as exc:
        raise HTTPException(502, f"The configured NUVIO model service did not return a valid response: {type(exc).__name__}")

    messages.append({"role": "assistant", "content": answer})
    with db() as conn:
        conn.execute(
            "UPDATE conversations SET title=?,messages=?,updated_at=? WHERE id=? AND user_id=?",
            (row["title"] if len(messages) > 2 else payload.message[:55], json.dumps(messages), int(time.time()*1000), row["id"], user["id"]),
        )
    return {"answer": answer, "sources": []}


@app.post("/api/web/search")
async def web_search(payload: SearchInput, request: Request):
    current_user(request)
    if not BRAVE_KEY:
        raise HTTPException(503, "Web search is not configured. Add BRAVE_SEARCH_API_KEY to the backend environment.")
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(
                "https://api.search.brave.com/res/v1/web/search",
                params={"q": payload.query, "count": 8},
                headers={"Accept": "application/json", "X-Subscription-Token": BRAVE_KEY},
            )
            response.raise_for_status()
            data = response.json()
        results = []
        for item in data.get("web", {}).get("results", []):
            url = item.get("url", "")
            if urlparse(url).scheme in ("http", "https"):
                results.append({
                    "title": item.get("title", "Untitled"),
                    "url": url,
                    "description": item.get("description", ""),
                })
        return {"results": results}
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"Search provider error: {type(exc).__name__}")


@app.get("/api/github/repository")
async def github_repository(name: str, request: Request):
    current_user(request)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name):
        raise HTTPException(400, "Enter a repository as owner/name.")
    url = f"https://api.github.com/repos/{name}"
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(url, headers={"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"})
            if response.status_code == 404:
                raise HTTPException(404, "Repository not found or not publicly accessible.")
            response.raise_for_status()
            data = response.json()
        return {
            "full_name": data.get("full_name"),
            "description": data.get("description"),
            "private": data.get("private"),
            "stars": data.get("stargazers_count", 0),
            "forks": data.get("forks_count", 0),
            "language": data.get("language"),
            "html_url": data.get("html_url"),
            "default_branch": data.get("default_branch"),
        }
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"GitHub API error: {type(exc).__name__}")


@app.get("/api/github/tree")
async def github_tree(name: str, request: Request):
    current_user(request)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name):
        raise HTTPException(400, "Enter a repository as owner/name.")
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    try:
        async with httpx.AsyncClient(timeout=25) as client:
            meta_response = await client.get(f"https://api.github.com/repos/{name}", headers=headers)
            if meta_response.status_code == 404:
                raise HTTPException(404, "Repository not found or not public.")
            meta_response.raise_for_status()
            branch = meta_response.json().get("default_branch", "main")
            tree_response = await client.get(
                f"https://api.github.com/repos/{name}/git/trees/{branch}",
                params={"recursive": "1"}, headers=headers
            )
            tree_response.raise_for_status()
            tree_data = tree_response.json()
        ignored = ("/node_modules/", "/vendor/", "/dist/", "/.git/")
        files = [
            {"path": item["path"], "size": item.get("size", 0)}
            for item in tree_data.get("tree", [])
            if item.get("type") == "blob"
            and item.get("size", 0) <= 100000
            and not any(part in f"/{item['path']}/" for part in ignored)
        ][:100]
        return {"repository": name, "branch": branch, "truncated": tree_data.get("truncated", False), "files": files}
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"GitHub API error: {type(exc).__name__}")


@app.get("/api/github/file")
async def github_file(name: str, path: str, request: Request):
    current_user(request)
    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", name):
        raise HTTPException(400, "Enter a repository as owner/name.")
    if (
        not path
        or path.startswith("/")
        or "\\" in path
        or ".." in Path(path).parts
        or len(path) > 240
        or not re.fullmatch(r"[A-Za-z0-9_.@+-]+(?:/[A-Za-z0-9_.@+-]+)*", path)
    ):
        raise HTTPException(400, "Invalid repository file path.")
    headers = {"Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28"}
    try:
        async with httpx.AsyncClient(timeout=20) as client:
            response = await client.get(f"https://api.github.com/repos/{name}/contents/{path}", headers=headers)
            if response.status_code == 404:
                raise HTTPException(404, "File not found or not public.")
            response.raise_for_status()
            item = response.json()
        if item.get("type") != "file" or item.get("encoding") != "base64":
            raise HTTPException(400, "This item is not a supported text file.")
        import base64
        raw = base64.b64decode(item.get("content", ""))
        if len(raw) > 16000:
            raise HTTPException(413, "File is too large to preview. Choose a smaller file.")
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            raise HTTPException(415, "This file is not UTF-8 text.")
        return {"name": name, "path": path, "content": text, "html_url": item.get("html_url")}
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"GitHub API error: {type(exc).__name__}")


@app.delete("/api/conversations/{conversation_id}")
def delete_conversation(conversation_id: str, request: Request):
    user = current_user(request)
    with db() as conn:
        result = conn.execute("DELETE FROM conversations WHERE id=? AND user_id=?", (conversation_id, user["id"]))
    if result.rowcount == 0:
        raise HTTPException(404, "Conversation not found.")
    return {"ok": True}


@app.get("/")
def root():
    return {"name": "NUVIO API", "docs": "/docs", "health": "/api/health"}
