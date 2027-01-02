import base64
import hashlib
import json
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
def session_cookie_settings(frontend_origin: str, secure_override=None, same_site_override=None):
    """Choose cookie attributes that work for local HTTP and deployed HTTPS frontends."""
    secure_default = urlparse(frontend_origin).scheme == "https"
    if secure_override is None:
        secure = secure_default
    else:
        value = str(secure_override).strip().lower()
        if value not in {"true", "false"}:
            raise ValueError("COOKIE_SECURE must be true or false.")
        secure = value == "true"

    same_site = str(same_site_override or ("none" if secure else "lax")).strip().lower()
    if same_site not in {"lax", "strict", "none"}:
        raise ValueError("COOKIE_SAMESITE must be lax, strict, or none.")
    if same_site == "none" and not secure:
        raise ValueError("COOKIE_SAMESITE=none requires COOKIE_SECURE=true.")
    return secure, same_site


COOKIE_SECURE, COOKIE_SAMESITE = session_cookie_settings(
    FRONTEND_ORIGIN,
    os.getenv("COOKIE_SECURE"),
    os.getenv("COOKIE_SAMESITE"),
)

if SESSION_SECRET:
    app.add_middleware(
        SessionMiddleware,
        secret_key=SESSION_SECRET,
        session_cookie="nuvio_session",
        same_site=COOKIE_SAMESITE,
        https_only=COOKIE_SECURE,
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
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(users)").fetchall()}
        if "plan" not in columns:
            conn.execute("ALTER TABLE users ADD COLUMN plan TEXT NOT NULL DEFAULT 'free'")
        conn.execute("""CREATE TABLE IF NOT EXISTS conversations (
            id TEXT PRIMARY KEY, user_id TEXT NOT NULL,
            title TEXT NOT NULL, messages TEXT NOT NULL,
            updated_at INTEGER NOT NULL,
            FOREIGN KEY(user_id) REFERENCES users(id)
        )""")



initialize_database()

# Persistent practice scores and attempts, scoped to authenticated accounts.
with db() as conn:
    conn.execute("""CREATE TABLE IF NOT EXISTS practice_stats (
        user_id TEXT PRIMARY KEY, xp INTEGER NOT NULL DEFAULT 0,
        correct INTEGER NOT NULL DEFAULT 0, incorrect INTEGER NOT NULL DEFAULT 0,
        streak INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL,
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")
    conn.execute("""CREATE TABLE IF NOT EXISTS practice_attempts (
        id INTEGER PRIMARY KEY AUTOINCREMENT, user_id TEXT NOT NULL,
        task_id TEXT NOT NULL, answer TEXT NOT NULL, correct INTEGER NOT NULL,
        xp_delta INTEGER NOT NULL, created_at INTEGER NOT NULL,
        FOREIGN KEY(user_id) REFERENCES users(id)
    )""")


def require_session_secret():
    if not SESSION_SECRET:
        raise HTTPException(503, "Authentication is not configured. Set SESSION_SECRET on the server.")


def current_user(request: Request):
    require_session_secret()
    user_id = request.session.get("user_id")
    if not user_id:
        raise HTTPException(401, "Please sign in.")
    with db() as conn:
        row = conn.execute("SELECT id, username, plan FROM users WHERE id=?", (user_id,)).fetchone()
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
    model_id: str = Field(default="nuvio-core", min_length=2, max_length=48)


class GuestChatInput(BaseModel):
    messages: list[dict] = Field(min_length=1, max_length=24)
    model_id: str = Field(default="nuvio-core", min_length=2, max_length=48)


class ImageInput(BaseModel):
    conversation_id: str
    prompt: str = Field(default="Describe this image and answer my question.", max_length=4000)
    model_id: str = Field(default="nuvio-vision", min_length=2, max_length=48)
    mime_type: str = Field(pattern=r"^image/(jpeg|png|webp|gif)$")
    image_base64: str = Field(min_length=32, max_length=12_000_000)


class SearchInput(BaseModel):
    query: str = Field(min_length=2, max_length=300)

class PracticeAnswerInput(BaseModel):
    task_id: str = Field(min_length=1, max_length=40)
    answer: str = Field(min_length=1, max_length=500)

class CodingTeamInput(BaseModel):
    task: str = Field(min_length=10, max_length=4000)
    files: dict[str, str]

class CodingTeamRepositoryInput(BaseModel):
    task: str = Field(min_length=10, max_length=4000)
    paths: list[str] = Field(min_length=1, max_length=6)



MODEL_PROFILES = [
    {"id":"nuvio-swift","name":"NUVIO Swift","category":"Main","level":"Very low","description":"Fast everyday questions and simple tasks.","bonus":False,"vision":False},
    {"id":"nuvio-mini","name":"NUVIO Mini","category":"Main","level":"Low","description":"Summaries, translations and basic coding.","bonus":False,"vision":False},
    {"id":"nuvio-core","name":"NUVIO Core","category":"Main","level":"Medium","description":"The balanced general-purpose assistant.","bonus":False,"vision":True},
    {"id":"nuvio-pro","name":"NUVIO Pro","category":"Main","level":"High","description":"Advanced reasoning, mathematics and programming.","bonus":False,"vision":True},
    {"id":"nuvio-ultra","name":"NUVIO Ultra","category":"Main","level":"Very high","description":"Complex analysis and demanding reasoning.","bonus":False,"vision":True},
    {"id":"nuvio-vision","name":"NUVIO Vision","category":"Bonus","level":"Visual","description":"Image understanding and photo questions.","bonus":True,"vision":True},
    {"id":"nuvio-coder","name":"NUVIO Coder","category":"Bonus","level":"Developer","description":"Code generation, debugging and code review.","bonus":True,"vision":False},
    {"id":"nuvio-creator","name":"NUVIO Creator","category":"Bonus","level":"Creative","description":"Brainstorming, writing and creative work.","bonus":True,"vision":False},
    {"id":"nuvio-research","name":"NUVIO Research","category":"Bonus","level":"Research","description":"Research planning and evidence synthesis.","bonus":True,"vision":False},
    {"id":"nuvio-study","name":"NUVIO Study","category":"Bonus","level":"Learning","description":"Step-by-step explanations and study support.","bonus":True,"vision":False},
    {"id":"nuvio-math","name":"NUVIO Math","category":"Bonus","level":"Mathematics","description":"Mathematical reasoning and worked solutions.","bonus":True,"vision":False},
    {"id":"nuvio-translate","name":"NUVIO Translate","category":"Bonus","level":"Language","description":"Multilingual translation and language help.","bonus":True,"vision":False},
    {"id":"nuvio-reason","name":"NUVIO Reason","category":"Bonus","level":"Reasoning","description":"Structured multi-step reasoning.","bonus":True,"vision":False},
]


# NUVIO assistant behavior: these instructions shape responses from the
# configured model. They do not pretend that external tools were used.
MODEL_INSTRUCTIONS = {
    "nuvio-swift": "Be concise and fast. Prioritize direct answers and practical next steps.",
    "nuvio-mini": "Focus on everyday help, clear summaries, translations, and straightforward coding.",
    "nuvio-core": "Be a balanced, helpful general-purpose assistant. Explain important reasoning clearly.",
    "nuvio-pro": "Handle difficult tasks carefully. Check assumptions, structure complex answers, and verify calculations where possible.",
    "nuvio-ultra": "Give thorough, rigorous analysis for complex tasks. State uncertainty and distinguish facts from assumptions.",
    "nuvio-coder": "Act as a senior software engineering assistant. Inspect requirements, write maintainable code, explain changes, and include relevant tests. Never claim code was run unless it actually was.",
    "nuvio-creator": "Help generate original ideas and polished writing. Match the requested tone and format.",
    "nuvio-research": "Be evidence-conscious. Separate established facts, interpretation, and uncertainty. Never invent sources or claim to have browsed unless search results were supplied.",
    "nuvio-study": "Teach step by step. Adapt explanations to the learner's question and encourage understanding rather than only giving an answer.",
    "nuvio-math": "Solve mathematics carefully. Show a clear method, check the result, and state any assumptions.",
    "nuvio-translate": "Translate naturally while preserving meaning, tone, names, and formatting. If the target language is unclear, infer it from context when reasonable.",
    "nuvio-reason": "Break complex questions into clear parts, examine assumptions, and present a concise conclusion with important caveats.",
    "nuvio-vision": "Analyze only the image content actually provided. Describe uncertainty when details are unclear.",
}

def build_system_message(model_id: str) -> dict:
    """Build NUVIO's multilingual assistant policy for the selected model mode."""
    mode_instruction = MODEL_INSTRUCTIONS.get(
        model_id,
        "Be a helpful, accurate, and clear general-purpose assistant."
    )
    content = (
        "You are NUVIO, a multilingual AI assistant.\n"
        "Respond in the language used by the user unless they request another language. "
        "Support multilingual conversations naturally, including code-switching.\n"
        "Be accurate, useful, respectful, and age-appropriate. Do not invent facts, "
        "citations, tool results, browsing activity, file access, or actions. If you "
        "cannot verify something or a required tool/provider is unavailable, say so.\n"
        "For coding tasks, provide complete, maintainable solutions when requested, "
        "explain important changes, and never claim that code was executed or deployed "
        "unless that actually happened. For factual questions, distinguish known facts "
        "from estimates and uncertainty. Ask one focused clarification only when it is "
        "necessary to proceed.\n"
        f"Selected NUVIO mode ({model_id}): {mode_instruction}"
    )
    return {"role": "system", "content": content}


def prepare_model_messages(messages, model_id: str):
    """Apply NUVIO's system behavior and send a bounded conversation context."""
    safe_messages = []
    for item in messages[-24:]:
        if not isinstance(item, dict) or item.get("role") not in {"user", "assistant"}:
            continue
        content = item.get("content")
        if isinstance(content, (str, list)):
            safe_messages.append({"role": item["role"], "content": content})
    system = build_system_message(model_id)
    try:
        from .ai_mind import mind_directive
    except ImportError:
        from ai_mind import mind_directive
    latest_user = next((str(x.get("content", "")) for x in reversed(safe_messages) if x["role"] == "user"), "")
    system["content"] += "\n\n" + mind_directive(latest_user, model_id)
    return [system, *safe_messages]


def model_mapping():
    raw = os.getenv("NUVIO_MODEL_MAP_JSON", "")
    try:
        parsed = json.loads(raw) if raw else {}
        return parsed if isinstance(parsed, dict) else {}
    except (TypeError, ValueError):
        return {}


def resolve_model(model_id: str, tier: str):
    mapping = model_mapping()
    entry = mapping.get(model_id, {})
    config = entry.get(tier) if isinstance(entry, dict) else None
    # One configured GPT model can power every text-focused NUVIO mode.
    # Each mode still receives its own NUVIO system instructions; provider
    # model IDs and API credentials stay exclusively on the backend.
    if not config and tier == "free" and MODEL_URL and model_id in {
        profile["id"] for profile in MODEL_PROFILES
    }:
        # The default provider powers text chat in every NUVIO mode.
        # Image analysis still requires its own explicit vision mapping below.
        config = {"model": MODEL_NAME, "base_url": MODEL_URL, "api_key": MODEL_KEY}
    if isinstance(config, str):
        config = {"model": config}
    if not isinstance(config, dict):
        return None
    model_name = config.get("model")
    base_url = str(config.get("base_url") or MODEL_URL).rstrip("/")
    api_key = config.get("api_key") or MODEL_KEY
    if not model_name or not base_url:
        return None
    return {"model": str(model_name), "base_url": base_url, "api_key": str(api_key or "")}


def council_status():
    """Return the configured multi-model council state without exposing credentials."""
    enabled = os.getenv("NUVIO_COUNCIL_ENABLED", "false").strip().lower() == "true"
    if not enabled:
        return {"enabled": False, "provider_count": 0, "ready": False}
    try:
        try:
            from .ai_council import load_providers
        except ImportError:
            from ai_council import load_providers
        count = len(load_providers())
    except Exception:
        count = 0
    # NUVIO is a multi-AI product: require at least two working provider
    # configurations before advertising council-backed chat as ready.
    return {"enabled": True, "provider_count": count, "ready": count >= 2}


def text_model_ready(model_id: str, tier: str) -> bool:
    """Do not silently downgrade to a single model when council mode is enabled."""
    status = council_status()
    if status["enabled"]:
        return status["ready"]
    return bool(resolve_model(model_id, tier))


async def request_model(messages, model_id: str, tier: str):
    # Opt-in: multi-provider calls can incur several separate API charges.
    council_enabled = os.getenv("NUVIO_COUNCIL_ENABLED", "false").strip().lower() == "true"
    is_vision = any(
        isinstance(item, dict)
        and isinstance(item.get("content"), list)
        and any(
            isinstance(part, dict) and part.get("type") == "image_url"
            for part in item["content"]
        )
        for item in messages
    )
    if council_enabled and not is_vision:
        try:
            from .ai_council import run_council
        except ImportError:
            from ai_council import run_council
        try:
            return await run_council(messages, model_id, tier)
        except RuntimeError as exc:
            raise HTTPException(503, str(exc))
    config = resolve_model(model_id, tier)
    if not config:
        raise HTTPException(503, f"{model_id} is not configured for the {tier} tier yet. Configure NUVIO_MODEL_MAP_JSON on the backend.")
    headers = {"Content-Type": "application/json"}
    if config["api_key"]:
        headers["Authorization"] = f"Bearer {config['api_key']}"
    try:
        request_messages = prepare_model_messages(messages, model_id)
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=15.0)) as client:
            response = await client.post(
                f"{config['base_url']}/chat/completions",
                headers=headers,
                json={
                    "model": config["model"],
                    "messages": request_messages,
                    "temperature": 0.6,
                },
            )
            response.raise_for_status()
            body = response.json()
            choices = body.get("choices") or []
            if not choices or not isinstance(choices[0], dict):
                raise ValueError("Missing model choices")
            message = choices[0].get("message") or {}
            answer = message.get("content")
            if isinstance(answer, list):
                answer = "".join(
                    part.get("text", "")
                    for part in answer
                    if isinstance(part, dict) and isinstance(part.get("text", ""), str)
                )
            if not isinstance(answer, str) or not answer.strip():
                raise ValueError("Empty model response")
            return answer.strip()
    except HTTPException:
        raise
    except (httpx.HTTPError, KeyError, ValueError, TypeError) as exc:
        raise HTTPException(502, f"The configured AI provider did not return a valid response: {type(exc).__name__}")


@app.get("/api/models")
def list_models():
    # Model names and availability are public metadata; no login is needed
    # just to populate the model selector for guest chat.
    tier = "free"
    result = []
    for profile in MODEL_PROFILES:
        result.append({
            **profile,
            "available": text_model_ready(profile["id"], "free"),
            "premium_available": text_model_ready(profile["id"], "premium"),
            "active_tier": tier,
        })
    return {"models": result, "plan": tier}


@app.get("/api/billing/plans")
def billing_plans():
    return {
        "plans": [
            {"id":"monthly","name":"Premium Monthly","billing":"monthly","enabled":False},
            {"id":"yearly","name":"Premium Yearly","billing":"yearly","enabled":False},
            {"id":"lifetime","name":"Premium Lifetime","billing":"one_time","enabled":False},
        ],
        "checkout_enabled": False,
        "message": "Payments are not connected yet. No purchase can be made from this alpha."
    }


@app.post("/api/chat/image")
async def analyze_image(payload: ImageInput, request: Request):
    user = current_user(request)
    if payload.model_id not in {item["id"] for item in MODEL_PROFILES if item["vision"]}:
        raise HTTPException(400, "Choose an image-capable NUVIO model.")
    try:
        raw = base64.b64decode(payload.image_base64, validate=True)
    except (ValueError, base64.binascii.Error):
        raise HTTPException(400, "The uploaded image data is invalid.")
    if not raw or len(raw) > 8 * 1024 * 1024:
        raise HTTPException(413, "Each image must be smaller than 8 MB.")
    import json as json_module
    with db() as conn:
        row = conn.execute(
            "SELECT id,title,messages FROM conversations WHERE id=? AND user_id=?",
            (payload.conversation_id, user["id"]),
        ).fetchone()
        if not row:
            raise HTTPException(404, "Conversation not found.")
        history = json_module.loads(row["messages"])
    tier = "premium" if user.get("plan") == "premium" else "free"
    configured_entry = model_mapping().get(payload.model_id, {})
    configured_tier = configured_entry.get(tier) if isinstance(configured_entry, dict) else None
    if not configured_tier:
        raise HTTPException(503, f"{payload.model_id} needs an explicit {tier}-tier vision model mapping in NUVIO_MODEL_MAP_JSON.")
    config = resolve_model(payload.model_id, tier)
    if not config:
        raise HTTPException(503, f"{payload.model_id} is not configured for the {tier} tier yet.")
    data_url = f"data:{payload.mime_type};base64,{payload.image_base64}"
    prompt = payload.prompt.strip() or "Describe this image."
    vision_messages = history[-12:] + [{
        "role":"user",
        "content":[
            {"type":"text","text":prompt},
            {"type":"image_url","image_url":{"url":data_url,"detail":"high"}}
        ]
    }]
    answer = await request_model(vision_messages, payload.model_id, tier)
    history.extend([
        {"role":"user","content":prompt,"image":True},
        {"role":"assistant","content":answer}
    ])
    with db() as conn:
        conn.execute(
            "UPDATE conversations SET title=?,messages=?,updated_at=? WHERE id=? AND user_id=?",
            (row["title"] if history[:-2] else prompt[:55], json_module.dumps(history), int(time.time()*1000), row["id"], user["id"]),
        )
    return {"answer":answer,"model_id":payload.model_id,"tier":tier}


@app.options("/api/health")
def health_options():
    # Back4App probes the configured health path with OPTIONS.
    return {"status": "ok"}


@app.get("/api/health")
def health():
    council = council_status()
    model_ready = text_model_ready("nuvio-core", "free")
    return {
        "status": "ok",
        "model_ready": model_ready,
        "ai_mode": "multi_model_council" if council["enabled"] else "single_provider",
        "council_enabled": council["enabled"],
        "council_provider_count": council["provider_count"],
        "council_ready": council["ready"],
        "provider_setup_required": not model_ready,
        "models_configured": sum(1 for profile in MODEL_PROFILES if text_model_ready(profile["id"], "free")),
        "image_models_configured": sum(1 for profile in MODEL_PROFILES if profile["vision"] and resolve_model(profile["id"], "free")),
        "web_search_ready": bool(BRAVE_KEY),
        "github_public_inspection": True,
        "guest_chat_endpoint": "/api/guest/chat",
        "version": "0.4.0",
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


@app.post("/api/guest/chat")
async def guest_chat(payload: GuestChatInput):
    # Guest conversations are stateless on the server. The browser sends only
    # the recent user/assistant turns, allowing context without creating accounts.
    allowed_models = {profile["id"] for profile in MODEL_PROFILES}
    if payload.model_id not in allowed_models:
        raise HTTPException(400, "Choose a valid NUVIO model profile.")

    messages = []
    total_characters = 0
    for item in payload.messages[-24:]:
        if not isinstance(item, dict) or item.get("role") not in {"user", "assistant"}:
            continue
        content = item.get("content")
        if not isinstance(content, str) or not content.strip():
            continue
        if len(content) > 12000:
            raise HTTPException(400, "A message is too long.")
        total_characters += len(content)
        if total_characters > 48000:
            raise HTTPException(413, "The guest conversation context is too large. Start a new chat.")
        messages.append({"role": item["role"], "content": content})
    if not messages or messages[-1]["role"] != "user":
        raise HTTPException(400, "Send a message to start the guest conversation.")
    answer = await request_model(messages, payload.model_id, "free")
    return {"answer": answer, "model_id": payload.model_id, "tier": "free"}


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

    tier = "premium" if user.get("plan") == "premium" else "free"
    answer = await request_model(
        [{"role": m["role"], "content": m["content"]} for m in messages[-24:]],
        payload.model_id,
        tier,
    )

    messages.append({"role": "assistant", "content": answer})
    with db() as conn:
        conn.execute(
            "UPDATE conversations SET title=?,messages=?,updated_at=? WHERE id=? AND user_id=?",
            (row["title"] if len(messages) > 2 else payload.message[:55], json.dumps(messages), int(time.time()*1000), row["id"], user["id"]),
        )
    return {"answer": answer, "sources": [], "model_id": payload.model_id, "tier": tier}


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


@app.get("/api/coding-team/status")
def coding_team_status_route(request: Request):
    current_user(request)
    try:
        from .coding_team import coding_team_status
    except ImportError:
        from coding_team import coding_team_status
    return coding_team_status()


@app.post("/api/coding-team/run")
async def coding_team_run(payload: CodingTeamInput, request: Request):
    user = current_user(request)
    try:
        from .coding_team import (
            coding_team_status, reserve_user_run, run_coding_team,
            validate_repository_files,
        )
        files = validate_repository_files(payload.files)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    status = coding_team_status()
    if not status["ready"]:
        raise HTTPException(
            503,
            "The coding team is not enabled or its Claude/GPT API settings are incomplete.",
        )
    if not reserve_user_run(user["id"]):
        raise HTTPException(429, "The coding team has a per-account cooldown. Try again later.")
    try:
        return await run_coding_team(payload.task, files)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"A coding-team provider request failed: {type(exc).__name__}")


@app.post("/api/coding-team/repository-run")
async def coding_team_repository_run(payload: CodingTeamRepositoryInput, request: Request):
    user = current_user(request)
    try:
        from .coding_team import (
            coding_team_status, reserve_user_run, run_repository_coding_task,
        )
    except ImportError:
        from coding_team import (
            coding_team_status, reserve_user_run, run_repository_coding_task,
        )
    status = coding_team_status()
    if not status["ready"]:
        raise HTTPException(503, "The Claude-GPT coding team is not configured.")
    if not reserve_user_run(user["id"]):
        raise HTTPException(429, "The coding team has a per-account cooldown. Try again later.")
    try:
        return await run_repository_coding_task(payload.task, payload.paths)
    except ValueError as exc:
        raise HTTPException(400, str(exc))
    except RuntimeError as exc:
        raise HTTPException(503, str(exc))
    except httpx.HTTPStatusError as exc:
        raise HTTPException(502, f"GitHub or an AI provider returned HTTP {exc.response.status_code}.")
    except httpx.HTTPError as exc:
        raise HTTPException(502, f"A coding-team network request failed: {type(exc).__name__}")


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


# Small, verifiable practice set. Answers remain server-side.
PRACTICE_TASKS = [
    {"id":"math-001","topic":"Mathematics","question":"What is 18 × 7?","options":["116","126","136","146"],"answer":"126","explanation":"18 × 7 = 126."},
    {"id":"math-002","topic":"Mathematics","question":"Solve: 3x + 5 = 20. What is x?","options":["3","5","7","8"],"answer":"5","explanation":"Subtract 5, then divide 15 by 3."},
    {"id":"science-001","topic":"Science","question":"Which gas do plants absorb during photosynthesis?","options":["Oxygen","Nitrogen","Carbon dioxide","Hydrogen"],"answer":"Carbon dioxide","explanation":"Plants use carbon dioxide and water to make sugars during photosynthesis."},
    {"id":"computing-001","topic":"Computing","question":"Which data structure follows FIFO order?","options":["Stack","Queue","Tree","Graph"],"answer":"Queue","explanation":"A queue removes items in first-in, first-out order."},
    {"id":"logic-001","topic":"Reasoning","question":"Every glim is a tor. All tors are blue. Must every glim be blue?","options":["Yes","No","Not enough information"],"answer":"Yes","explanation":"A glim is a tor, and every tor is blue, so every glim is blue."}
]
PRACTICE_TASK_BY_ID = {task["id"]: task for task in PRACTICE_TASKS}


@app.get("/api/practice/next")
def practice_next(request: Request):
    user = current_user(request)
    with db() as conn:
        row = conn.execute(
            "SELECT task_id FROM practice_attempts WHERE user_id=? ORDER BY id DESC LIMIT 1",
            (user["id"],)
        ).fetchone()
        stats = conn.execute(
            "SELECT xp,correct,incorrect,streak FROM practice_stats WHERE user_id=?",
            (user["id"],)
        ).fetchone()
    previous = row["task_id"] if row else None
    choices = [task for task in PRACTICE_TASKS if task["id"] != previous] or PRACTICE_TASKS
    task = secrets.choice(choices)
    return {
        "task": {key: task[key] for key in ("id","topic","question","options")},
        "progress": dict(stats) if stats else {"xp":0,"correct":0,"incorrect":0,"streak":0}
    }


@app.post("/api/practice/answer")
def practice_answer(payload: PracticeAnswerInput, request: Request):
    user = current_user(request)
    task = PRACTICE_TASK_BY_ID.get(payload.task_id)
    if not task:
        raise HTTPException(404, "Practice question not found.")
    submitted = payload.answer.strip()
    if submitted not in task["options"]:
        raise HTTPException(400, "Choose one of the provided answers.")
    now = int(time.time() * 1000)
    with db() as conn:
        previous_wrong = conn.execute(
            "SELECT 1 FROM practice_attempts WHERE user_id=? AND task_id=? AND correct=0 LIMIT 1",
            (user["id"], task["id"])
        ).fetchone()
        is_correct = submitted.casefold() == task["answer"].casefold()
        xp_delta = (20 if not previous_wrong else 10) if is_correct else (-15 if previous_wrong else -10)
        conn.execute(
            "INSERT INTO practice_attempts(user_id,task_id,answer,correct,xp_delta,created_at) VALUES(?,?,?,?,?,?)",
            (user["id"], task["id"], submitted, int(is_correct), xp_delta, now)
        )
        conn.execute(
            "INSERT OR IGNORE INTO practice_stats(user_id,xp,correct,incorrect,streak,updated_at) VALUES(?,0,0,0,0,?)",
            (user["id"], now)
        )
        conn.execute("""INSERT INTO practice_stats(user_id,xp,correct,incorrect,streak,updated_at)
            VALUES(?,?,?,?,?,?)
            ON CONFLICT(user_id) DO UPDATE SET
              xp=MAX(0,practice_stats.xp+excluded.xp),
              correct=practice_stats.correct+excluded.correct,
              incorrect=practice_stats.incorrect+excluded.incorrect,
              streak=CASE WHEN excluded.correct=1 THEN practice_stats.streak+1 ELSE 0 END,
              updated_at=excluded.updated_at""",
            (user["id"], xp_delta, int(is_correct), int(not is_correct),
             1 if is_correct else 0, now)
        )
        stats = conn.execute(
            "SELECT xp,correct,incorrect,streak FROM practice_stats WHERE user_id=?",
            (user["id"],)
        ).fetchone()
    return {
        "correct": is_correct, "xp_delta": xp_delta,
        "correct_answer": task["answer"], "explanation": task["explanation"],
        "progress": dict(stats)
    }


@app.get("/api/practice/history")
def practice_history(request: Request):
    user = current_user(request)
    with db() as conn:
        stats = conn.execute(
            "SELECT xp,correct,incorrect,streak,updated_at FROM practice_stats WHERE user_id=?",
            (user["id"],)
        ).fetchone()
        rows = conn.execute(
            "SELECT task_id,answer,correct,xp_delta,created_at FROM practice_attempts WHERE user_id=? ORDER BY id DESC LIMIT 30",
            (user["id"],)
        ).fetchall()
    return {
        "progress": dict(stats) if stats else {"xp":0,"correct":0,"incorrect":0,"streak":0},
        "history": [dict(row) for row in rows]
    }


@app.get("/")
def root():
    return {"name": "NUVIO API", "docs": "/docs", "health": "/api/health"}
