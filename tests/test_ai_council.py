import json

import pytest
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


def test_every_provider_protocol_requires_a_server_side_api_key(monkeypatch):
    monkeypatch.setenv("NUVIO_COUNCIL_PROVIDERS_JSON", json.dumps([
        {"name":"Gemini","protocol":"gemini","model":"gemini-test","base_url":"https://example.com/v1beta","api_key":""},
        {"name":"GPT","protocol":"openai","model":"gpt-test","base_url":"https://example.com/v1","api_key":"secret"},
        {"name":"gpt","protocol":"anthropic","model":"claude-test","base_url":"https://example.com/v1","api_key":"secret"},
    ]))
    assert [p["name"] for p in ai_council.load_providers()] == ["GPT"]


def test_council_refuses_single_provider_fallback(monkeypatch):
    import asyncio
    monkeypatch.setenv("NUVIO_COUNCIL_PROVIDERS_JSON", json.dumps([
        {"name":"GPT","protocol":"openai","model":"gpt-test","base_url":"https://example.com/v1","api_key":"secret"},
        {"name":"Claude","protocol":"anthropic","model":"claude-test","base_url":"https://example.com/v1","api_key":"secret"},
    ]))

    async def fake_ask(provider, system, prompt):
        if prompt.startswith("Answer independently") and provider["name"] == "GPT":
            return "One draft only."
        if prompt.startswith("Answer independently"):
            raise RuntimeError("simulated outage")
        raise AssertionError("The council should stop before peer review.")

    monkeypatch.setattr(ai_council, "_ask", fake_ask)
    with pytest.raises(RuntimeError, match="Fewer than two council providers"):
        asyncio.run(ai_council.run_council(
            [{"role":"user","content":"Test question"}], "nuvio-core", "free"
        ))


def test_council_selects_a_working_synthesis_lead(monkeypatch):
    import asyncio
    monkeypatch.setenv("NUVIO_COUNCIL_PROVIDERS_JSON", json.dumps([
        {"name":"GPT","protocol":"openai","model":"gpt-test","base_url":"https://example.com/v1","api_key":"secret"},
        {"name":"Claude","protocol":"anthropic","model":"claude-test","base_url":"https://example.com/v1","api_key":"secret"},
        {"name":"Gemini","protocol":"gemini","model":"gemini-test","base_url":"https://example.com/v1beta","api_key":"secret"},
    ]))
    synthesis_leads = []

    async def fake_ask(provider, system, prompt):
        if prompt.startswith("Answer independently"):
            if provider["name"] == "GPT":
                raise RuntimeError("simulated outage")
            return f"Independent {provider['name']} draft."
        if prompt.startswith("Review every candidate"):
            return "Review complete."
        if prompt.startswith("User request:"):
            synthesis_leads.append(provider["name"])
            return "Synthesized answer."
        if prompt.startswith("Audit this answer"):
            return "No material issue."
        if prompt.startswith("Draft:"):
            synthesis_leads.append(provider["name"])
            return "Final council answer."
        raise AssertionError("Unexpected council stage.")

    monkeypatch.setattr(ai_council, "_ask", fake_ask)
    answer = asyncio.run(ai_council.run_council(
        [{"role":"user","content":"Test question"}], "nuvio-core", "free"
    ))
    assert answer.startswith("Final council answer.")
    assert "2 of 3 models answered (Claude, Gemini)" in answer
    assert synthesis_leads == ["Claude", "Claude"]
