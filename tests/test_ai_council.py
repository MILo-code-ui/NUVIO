import json
from backend import ai_council


def test_provider_loader_supports_gpt_claude_and_gemini(monkeypatch):
    monkeypatch.setenv("NUVIO_COUNCIL_PROVIDERS_JSON", json.dumps([
        {"name":"GPT","protocol":"openai","model":"gpt-test","base_url":"https://example.com/v1","api_key":"secret"},
        {"name":"Claude","protocol":"anthropic","model":"claude-test","base_url":"https://example.com/v1","api_key":"secret"},
        {"name":"Gemini","protocol":"gemini","model":"gemini-test","base_url":"https://example.com/v1beta","api_key":"secret"},
    ]))
    providers = ai_council.load_providers()
    assert [p["name"] for p in providers] == ["GPT", "Claude", "Gemini"]


def test_provider_loader_rejects_invalid_and_duplicate_entries(monkeypatch):
    monkeypatch.setenv("NUVIO_COUNCIL_PROVIDERS_JSON", json.dumps([
        {"name":"GPT","protocol":"openai","model":"m","base_url":"https://example.com/v1","api_key":"secret"},
        {"name":"GPT","protocol":"openai","model":"m2","base_url":"https://example.com/v1","api_key":"secret"},
        {"name":"Bad","protocol":"unknown","model":"m","base_url":"https://example.com"},
        {"name":"NoKey","protocol":"anthropic","model":"m","base_url":"https://example.com/v1"},
    ]))
    assert [p["name"] for p in ai_council.load_providers()] == ["GPT"]


def test_gemini_response_text_extraction():
    data = {"candidates":[{"content":{"parts":[{"text":"Hello"},{"text":" world"}]}}]}
    assert ai_council._extract_text(data, "gemini") == "Hello world"


def test_anthropic_response_text_extraction():
    data = {"content":[{"type":"text","text":"Hello"}]}
    assert ai_council._extract_text(data, "anthropic") == "Hello"
