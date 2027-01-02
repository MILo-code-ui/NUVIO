"""Bounded multi-provider AI council for NUVIO."""
import asyncio
import json
import os
from typing import Any
import httpx

MAX_PROVIDERS = 6
TIMEOUT = httpx.Timeout(90.0, connect=15.0)


def load_providers() -> list[dict[str, Any]]:
    try:
        raw = json.loads(os.getenv("NUVIO_COUNCIL_PROVIDERS_JSON", "[]"))
    except (TypeError, ValueError):
        return []
    if not isinstance(raw, list):
        return []
    providers, seen = [], set()
    for item in raw[:MAX_PROVIDERS]:
        if not isinstance(item, dict):
            continue
        name = str(item.get("name", "")).strip()[:40]
        protocol = str(item.get("protocol", "")).lower()
        model = str(item.get("model", "")).strip()
        base_url = str(item.get("base_url", "")).rstrip("/")
        api_key = str(item.get("api_key", "")).strip()
        if (not name or name.casefold() in seen or protocol not in {"openai", "anthropic", "gemini"}
                or not model or not base_url or not api_key):
            continue
        seen.add(name.casefold())
        providers.append({"name": name, "protocol": protocol, "model": model,
                          "base_url": base_url, "api_key": api_key})
    return providers


def _extract_text(data: dict[str, Any], protocol: str) -> str:
    if protocol == "openai":
        return str(data["choices"][0]["message"]["content"]).strip()
    if protocol == "anthropic":
        return "".join(x.get("text", "") for x in data.get("content", [])
                       if isinstance(x, dict) and x.get("type") == "text").strip()
    return "".join(part.get("text", "") for candidate in data.get("candidates", [])
                   for part in candidate.get("content", {}).get("parts", [])
                   if isinstance(part, dict)).strip()


async def _ask(provider: dict[str, Any], system: str, prompt: str) -> str:
    protocol = provider["protocol"]
    headers = {"Content-Type": "application/json"}
    if protocol == "openai":
        if provider["api_key"]:
            headers["Authorization"] = f"Bearer {provider['api_key']}"
        url = f"{provider['base_url']}/chat/completions"
        body = {"model": provider["model"], "messages": [
            {"role": "system", "content": system}, {"role": "user", "content": prompt}],
            "temperature": 0.2}
    elif protocol == "anthropic":
        headers.update({"x-api-key": provider["api_key"], "anthropic-version": "2023-06-01"})
        url = f"{provider['base_url']}/messages"
        body = {"model": provider["model"], "max_tokens": 2500, "system": system,
                "messages": [{"role": "user", "content": prompt}]}
    else:
        url = f"{provider['base_url']}/models/{provider['model']}:generateContent"
        headers["x-goog-api-key"] = provider["api_key"]
        body = {"systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                "generationConfig": {"temperature": 0.2, "maxOutputTokens": 2500}}
    async with httpx.AsyncClient(timeout=TIMEOUT) as client:
        response = await client.post(url, headers=headers, json=body)
        response.raise_for_status()
        answer = _extract_text(response.json(), protocol)
        if not answer:
            raise ValueError("Provider returned an empty answer")
        return answer[:18000]


async def _safe_ask(provider: dict[str, Any], system: str, prompt: str) -> dict[str, str]:
    try:
        return {"provider": provider["name"], "answer": await _ask(provider, system, prompt), "status": "ok"}
    except Exception as exc:
        return {"provider": provider["name"], "answer": f"Unavailable ({type(exc).__name__}).", "status": "error"}


async def run_council(messages: list[dict[str, Any]], mode_id: str, tier: str,
                      policy: str = "") -> str:
    """Independent answers -> peer review -> synthesis -> final audit; exactly two review passes."""
    providers = load_providers()
    if len(providers) < 2:
        raise RuntimeError(
            "NUVIO's multi-AI council requires at least two valid provider configurations. "
            "Configure two or more providers in NUVIO_COUNCIL_PROVIDERS_JSON."
        )
    question = next((str(x.get("content", "")) for x in reversed(messages) if x.get("role") == "user"), "")
    context = json.dumps(messages[-12:], ensure_ascii=False)[:24000]
    try:
        from .ai_mind import mind_directive
    except ImportError:
        from ai_mind import mind_directive
    system = ("You are a specialist in NUVIO's multi-model council. Be accurate, safe, "
              "independent, and transparent about uncertainty. Do not claim tool use. "
              f"NUVIO mode: {mode_id}; tier: {tier}.\n{policy}\n" + mind_directive(question, mode_id))
    drafts = await asyncio.gather(*[
        _safe_ask(p, system, f"Answer independently.\nConversation:\n{context}") for p in providers
    ])
    good_drafts = [x for x in drafts if x["status"] == "ok"]
    if len(good_drafts) < 2:
        raise RuntimeError(
            "Fewer than two council providers returned a valid answer. "
            "NUVIO will not present a single-provider reply as a council result."
        )
    candidates = json.dumps(
        [{"candidate": f"Candidate {i+1}", "answer": x["answer"]} for i, x in enumerate(good_drafts)],
        ensure_ascii=False)[:30000]
    reviews = await asyncio.gather(*[
        _safe_ask(p, system, f"Review every candidate against the user's request. Find errors, omissions, "
                    f"unsupported claims and strongest parts. Rank them and explain disagreements. "
                    f"Do not favor your own output.\nRequest: {question}\nCandidates:\n{candidates}")
        for p in providers
    ])
    good_reviews = [x for x in reviews if x["status"] == "ok"]
    if not good_reviews:
        raise RuntimeError("Council drafts succeeded, but every peer-review request failed.")
    evidence = json.dumps({"drafts": good_drafts, "peer_reviews": good_reviews},
                          ensure_ascii=False)[:42000]
    # Use a provider that actually completed an independent draft. The first
    # configured provider may be unavailable even when the rest of the council works.
    lead_name = good_drafts[0]["provider"]
    lead = next(p for p in providers if p["name"] == lead_name)
    synthesis = await _safe_ask(
        lead, "You are NUVIO's synthesis editor. Resolve disagreements using evidence and requirements, "
        "not popularity. Produce one complete answer; do not claim verification that did not happen.\\n" + policy,
        f"User request: {question}\nCouncil evidence:\n{evidence}\nWrite the best final answer.")
    if synthesis["status"] != "ok":
        raise RuntimeError("The council could not synthesize its reviewed answers.")
    names = ", ".join(x["provider"] for x in good_drafts)
    footer = (f"\\n\\n---\\nCouncil: {len(good_drafts)} of {len(providers)} models answered ({names}). "
              f"Combined by {lead_name}.")
    audits = await asyncio.gather(*[
        _safe_ask(p, system, f"Audit this answer for material errors, omissions and unsupported certainty. "
                    f"Return actionable corrections only, or 'No material issue'.\nRequest: {question}"
                    f"\nAnswer:\n{synthesis['answer']}")
        for p in providers
    ])
    valid_audits = [x for x in audits if x["status"] == "ok"]
    if valid_audits:
        final = await _safe_ask(
            lead, "Apply only valid material corrections. Do not add speculation. Return the final answer only.\\n" + policy,
            f"Draft:\n{synthesis['answer']}\nAudit feedback:\n{json.dumps(valid_audits, ensure_ascii=False)[:18000]}")
        if final["status"] == "ok":
            return final["answer"] + footer
    return synthesis["answer"] + footer
