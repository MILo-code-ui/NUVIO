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


def register(client: TestClient, username: str):
    response = client.post(
        "/api/auth/register",
        json={"username": username, "password": "a-strong-test-password"},
    )
    assert response.status_code == 200, response.text
    return response


def test_health_reports_unconfigured_services(client: TestClient):
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"
    assert response.json()["model_ready"] is False
    assert response.json()["web_search_ready"] is False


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
    assert "model is not connected" in response.json()["detail"]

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
