import pytest
from fastapi.testclient import TestClient

from backend import main


@pytest.fixture(autouse=True)
def clean_database():
    with main.db() as conn:
        conn.execute("DELETE FROM conversations")
        conn.execute("DELETE FROM users")
    main._rate_buckets.clear()
    yield
    main._rate_buckets.clear()


@pytest.fixture
def client():
    return TestClient(main.app)


def test_session_cookie_policy_supports_cross_site_https_deployment():
    assert main.session_cookie_settings("https://milo-code-ui.github.io") == (True, "none")
    assert main.session_cookie_settings("http://localhost:5173") == (False, "lax")
    assert main.session_cookie_settings("https://example.com", "true", "strict") == (True, "strict")
    with pytest.raises(ValueError, match="requires COOKIE_SECURE=true"):
        main.session_cookie_settings("http://localhost:5173", "false", "none")


def register(client: TestClient, username: str):
    response = client.post(
        "/api/auth/register",
        json={"username": username, "password": "a-strong-test-password"},
    )
    assert response.status_code == 200, response.text
    return response


def test_health_path_accepts_platform_options_probe(client: TestClient):
    response = client.options("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_health_reports_unconfigured_services(client: TestClient):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["model_ready"] is False
    assert response.json()["web_search_ready"] is False


def test_guest_chat_route_is_registered_and_reports_missing_model(client: TestClient):
    response = client.post(
        "/api/guest/chat",
        json={
            "messages": [{"role": "user", "content": "Hello NUVIO"}],
            "model_id": "nuvio-core",
        },
    )
    # 503 proves the POST route exists; 404/405 would indicate a routing/deployment problem.
    assert response.status_code == 503
    assert "not configured for the free tier" in response.json()["detail"]


def test_guest_chat_rejects_unknown_model_profile(client: TestClient):
    response = client.post(
        "/api/guest/chat",
        json={
            "messages": [{"role": "user", "content": "Hello"}],
            "model_id": "unlisted-model",
        },
    )
    assert response.status_code == 400
    assert "valid NUVIO model profile" in response.json()["detail"]


def test_guest_chat_rejects_excessive_total_context(client: TestClient):
    response = client.post(
        "/api/guest/chat",
        json={
            "messages": [
                {"role": "user", "content": "a" * 12000},
                {"role": "assistant", "content": "b" * 12000},
                {"role": "user", "content": "c" * 12000},
                {"role": "assistant", "content": "d" * 12000},
                {"role": "user", "content": "e" * 1},
            ],
            "model_id": "nuvio-core",
        },
    )
    assert response.status_code == 413
    assert "context is too large" in response.json()["detail"]


def test_registration_rejects_case_insensitive_duplicate(client: TestClient):
    assert register(client, "NuvioTester").status_code == 200
    duplicate = client.post(
        "/api/auth/register",
        json={"username": "nuviotester", "password": "another-strong-password"},
    )
    assert duplicate.status_code == 409


def test_login_and_session_identity(client: TestClient):
    register(client, "AlphaUser")
    client.post("/api/auth/logout")
    response = client.post(
        "/api/auth/login",
        json={"username": "alphauser", "password": "a-strong-test-password"},
    )
    assert response.status_code == 200
    assert response.json()["user"]["username"] == "AlphaUser"
    assert client.get("/api/auth/me").json()["user"]["username"] == "AlphaUser"


def test_conversations_are_private_to_their_owner(client: TestClient):
    register(client, "Alice")
    created = client.post("/api/conversations", json={"title": "Alice's notes"})
    assert created.status_code == 200
    conversation_id = created.json()["conversation"]["id"]

    other = TestClient(main.app)
    register(other, "Bob")
    assert other.get("/api/conversations").json()["conversations"] == []
    assert other.delete(f"/api/conversations/{conversation_id}").status_code == 404


def test_chat_without_model_returns_clear_setup_error_and_keeps_user_message(client: TestClient):
    register(client, "ChatTester")
    created = client.post("/api/conversations", json={"title": "Test"})
    conversation_id = created.json()["conversation"]["id"]

    response = client.post(
        "/api/chat",
        json={"conversation_id": conversation_id, "message": "Hello NUVIO"},
    )
    assert response.status_code == 503
    assert "not configured for the free tier" in response.json()["detail"]

    saved = client.get("/api/conversations").json()["conversations"][0]
    assert saved["messages"][0]["role"] == "user"
    assert saved["messages"][0]["content"] == "Hello NUVIO"


def test_github_file_path_traversal_is_rejected(client: TestClient):
    register(client, "PathTester")
    response = client.get(
        "/api/github/file",
        params={"name": "octocat/Hello-World", "path": "../secrets.txt"},
    )
    assert response.status_code == 400


def test_invalid_registration_input_is_rejected(client: TestClient):
    response = client.post(
        "/api/auth/register",
        json={"username": "x!", "password": "short"},
    )
    assert response.status_code == 422



def test_model_catalog_exposes_main_and_bonus_profiles(client: TestClient):
    register(client, "ModelTester")
    response = client.get("/api/models")
    assert response.status_code == 200
    data = response.json()
    assert data["plan"] == "free"
    ids = {model["id"] for model in data["models"]}
    assert {"nuvio-swift", "nuvio-mini", "nuvio-core", "nuvio-pro", "nuvio-ultra"} <= ids
    assert {"nuvio-vision", "nuvio-coder", "nuvio-creator", "nuvio-research", "nuvio-study", "nuvio-math", "nuvio-translate", "nuvio-reason"} <= ids


def test_model_catalog_is_public_for_guest_chat(client: TestClient):
    response = client.get("/api/models")
    assert response.status_code == 200
    data = response.json()
    assert data["plan"] == "free"
    assert len(data["models"]) >= 10
    assert all(model["available"] is False for model in data["models"])

def test_image_endpoint_rejects_text_only_model(client: TestClient):
    register(client, "ImageTester")
    created = client.post("/api/conversations", json={"title": "Image test"})
    conversation_id = created.json()["conversation"]["id"]
    response = client.post(
        "/api/chat/image",
        json={
            "conversation_id": conversation_id,
            "prompt": "Describe this",
            "model_id": "nuvio-coder",
            "mime_type": "image/png",
            "image_base64": "a" * 40,
        },
    )
    assert response.status_code == 400
    assert "image-capable" in response.json()["detail"]


def test_billing_is_not_misrepresented_as_enabled(client: TestClient):
    response = client.get("/api/billing/plans")
    assert response.status_code == 200
    assert response.json()["checkout_enabled"] is False


def test_one_configured_provider_powers_all_text_modes(monkeypatch):
    monkeypatch.setattr(main, "MODEL_URL", "https://api.openai.com/v1")
    monkeypatch.setattr(main, "MODEL_NAME", "configured-gpt-model")
    monkeypatch.setattr(main, "MODEL_KEY", "server-only-key")
    monkeypatch.setattr(main, "model_mapping", lambda: {})
    text_modes = [profile["id"] for profile in main.MODEL_PROFILES]
    for model_id in text_modes:
        assert main.resolve_model(model_id, "free") == {
            "model": "configured-gpt-model",
            "base_url": "https://api.openai.com/v1",
            "api_key": "server-only-key",
        }
    assert main.resolve_model("nuvio-core", "premium") is None
    assert main.resolve_model("nuvio-vision", "free") == {
        "model": "configured-gpt-model",
        "base_url": "https://api.openai.com/v1",
        "api_key": "server-only-key",
    }
