"""Common AI provider adapter (Google Gemini multimodal, OpenAI, OpenAI-compatible local models, and offline Mock)."""
from __future__ import annotations

import base64
import json
import os
import re
import sys
import time
from typing import Any

import httpx

from . import db

DEFAULT_GEMINI_MODEL = "gemini-3.8-flash"
FALLBACK_GEMINI_MODEL = "gemini-3.1-flash-lite"
GEMINI_FALLBACK_CHAIN = (
    DEFAULT_GEMINI_MODEL,
    "gemini-3.1-flash-lite",
    "gemini-flash-lite-latest",
    "gemini-3.5-flash-lite",
    "gemini-3.7-flash",
    "gemini-3-flash-preview",
)
_MODEL_COOLDOWN_UNTIL: dict[str, float] = {}

CURATED_GEMINI_MODELS = [
    {"id": "gemini-3.8-flash", "label": "Gemini 3.8 Flash (Latest & Multimodal)"},
    {"id": "gemini-3.1-flash-lite", "label": "Gemini 3.1 Flash-Lite (Ultra-Fast & Reliable)"},
    {"id": "gemini-3.5-flash-lite", "label": "Gemini 3.5 Flash-Lite (Fast & Lightweight)"},
    {"id": "gemini-4-neon", "label": "Gemini 4 Neon (Frontier Reasoning)"},
    {"id": "gemini-4-hydrogen", "label": "Gemini 4 Hydrogen (Everyday Multimodal)"},
    {"id": "gemini-3.7-flash", "label": "Gemini 3.7 Flash"},
]


class LLMError(Exception):
    pass


def _extract_gemini_text(data: dict[str, Any]) -> str:
    """Safely extract final text from Gemini responses, skipping thinking/thought parts."""
    candidates = data.get("candidates") or []
    if not candidates:
        block = (data.get("promptFeedback") or {}).get("blockReason")
        raise LLMError(f"Gemini returned no candidates{f' (blocked: {block})' if block else ''}.")
    parts = (candidates[0].get("content") or {}).get("parts") or []
    # Prefer non-thought text parts (Gemini 2.5/3 thinking models emit thought parts first)
    visible = [p["text"] for p in parts if isinstance(p, dict) and p.get("text") and not p.get("thought")]
    if visible:
        return "\n".join(visible)
    fallback = [p["text"] for p in parts if isinstance(p, dict) and p.get("text")]
    if fallback:
        return "\n".join(fallback)
    raise LLMError("Gemini returned an empty response.")


def active_model_label() -> tuple[str, str]:
    s = db.get_raw_settings()
    provider = (s.get("ai_provider") or "mock").lower()
    model = (s.get("ai_model") or "").strip()
    if provider == "gemini":
        return provider, model or DEFAULT_GEMINI_MODEL
    if provider == "openai":
        return provider, model or "gpt-4o-mini"
    if provider == "local":
        return provider, model or "llama3"
    return "mock", "offline-mock"


def complete(
    system: str,
    prompt: str,
    json_mode: bool = False,
    timeout: int = 180,
    attachments: list[dict[str, Any]] | None = None,
) -> str:
    """
    Execute a completion against the configured provider.
    attachments: optional list of {"mime_type": str, "data": bytes} (natively supported by Gemini for PDFs & images).
    """
    s = db.get_raw_settings()
    provider = (s.get("ai_provider") or "mock").lower()
    model = (s.get("ai_model") or "").strip()
    key = (s.get("api_key") or "").strip()
    if not key and provider == "gemini":
        key = os.environ.get("GEMINI_API_KEY", "").strip()
    elif not key and provider == "openai":
        key = os.environ.get("OPENAI_API_KEY", "").strip()
    endpoint = (s.get("local_endpoint") or "").strip()

    if provider == "mock":
        return _mock(system, prompt, json_mode)

    try:
        if provider == "gemini":
            if not key:
                raise LLMError("Gemini API key is missing. Add your API key in Settings.")
            m = model or DEFAULT_GEMINI_MODEL
            if m.startswith("models/"):
                m = m[len("models/"):]

            parts: list[dict[str, Any]] = []
            for att in attachments or []:
                mime = att.get("mime_type") or ""
                raw_bytes = att.get("data")
                if mime and raw_bytes:
                    parts.append({
                        "inlineData": {
                            "mimeType": mime,
                            "data": base64.b64encode(raw_bytes).decode("ascii"),
                        }
                    })
            parts.append({"text": prompt})

            body: dict[str, Any] = {
                "systemInstruction": {"parts": [{"text": system}]},
                "contents": [{"role": "user", "parts": parts}],
            }
            if json_mode:
                body["generationConfig"] = {"responseMimeType": "application/json"}

            # Smart multi-model failover with strict wall-clock budget (prevents Vercel 60s 504 timeouts
            # and Discord stalls whenever Google Gemini returns 503 high-demand spikes).
            now_ts = time.time()
            models_to_try = [m]
            for fb in GEMINI_FALLBACK_CHAIN:
                if fb not in models_to_try:
                    models_to_try.append(fb)
            # Prefer non-cooled-down models first, keeping cooled-down ones only as last resort
            active_models = [cm for cm in models_to_try if _MODEL_COOLDOWN_UNTIL.get(cm, 0.0) <= now_ts]
            ordered_models = active_models or models_to_try

            overall_budget = min(float(timeout), 46.0) if db.IS_VERCEL else float(timeout)
            per_call_cap = 16.0 if db.IS_VERCEL else min(float(timeout), 45.0)
            deadline = time.monotonic() + overall_budget

            last_err: Exception | None = None
            for cand_model in ordered_models:
                remaining = deadline - time.monotonic()
                if remaining < 2.5:
                    break
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{cand_model}:generateContent"
                max_attempts = 1 if db.IS_VERCEL else 2
                for attempt in range(max_attempts):
                    remaining = deadline - time.monotonic()
                    if remaining < 2.5:
                        break
                    call_timeout = max(3.0, min(per_call_cap, remaining))
                    try:
                        r = httpx.post(url, json=body, headers={"x-goog-api-key": key}, timeout=call_timeout)
                        if r.status_code == 404:
                            _MODEL_COOLDOWN_UNTIL[cand_model] = time.time() + 1800
                            last_err = httpx.HTTPStatusError("HTTP 404", request=r.request, response=r)
                            break
                        if r.status_code in (429, 500, 502, 503, 504):
                            last_err = httpx.HTTPStatusError(
                                f"HTTP {r.status_code}", request=r.request, response=r
                            )
                            resp_txt = r.text or ""
                            # Daily Free-Tier exhaustion -> 30m cooldown & immediate failover
                            if r.status_code == 429 and (
                                "PerDay" in resp_txt
                                or "per day" in resp_txt.lower()
                                or re.search(r"retry in \d+h", resp_txt, re.I)
                            ):
                                _MODEL_COOLDOWN_UNTIL[cand_model] = time.time() + 1800
                                print(f"[LLM] {cand_model} daily quota exhausted -> failover (30m cooldown)", file=sys.stderr, flush=True)
                                break
                            # Per-minute RPM limit -> short 25s cooldown & immediate failover
                            if r.status_code == 429:
                                _MODEL_COOLDOWN_UNTIL[cand_model] = time.time() + 25
                                print(f"[LLM] {cand_model} HTTP 429 -> failover (25s cooldown)", file=sys.stderr, flush=True)
                                break
                            # 502/503/504 high-demand / upstream overload -> 120s cooldown & IMMEDIATE failover
                            if r.status_code in (502, 503, 504):
                                _MODEL_COOLDOWN_UNTIL[cand_model] = time.time() + 120
                                print(f"[LLM] {cand_model} HTTP {r.status_code} (overloaded) -> failover (120s cooldown)", file=sys.stderr, flush=True)
                                break
                            # Transient 500 -> brief retry locally, immediate failover on Vercel
                            if attempt + 1 < max_attempts and (deadline - time.monotonic()) > 4.0:
                                time.sleep(0.6)
                                continue
                            _MODEL_COOLDOWN_UNTIL[cand_model] = time.time() + 60
                            break
                        r.raise_for_status()
                        return _extract_gemini_text(r.json())
                    except (httpx.ConnectError, httpx.ReadTimeout) as e:
                        last_err = e
                        _MODEL_COOLDOWN_UNTIL[cand_model] = time.time() + 120
                        print(f"[LLM] {cand_model} {type(e).__name__} -> failover (120s cooldown)", file=sys.stderr, flush=True)
                        break
            if last_err is not None:
                raise last_err
            raise LLMError("Gemini request timed out before a healthy model responded. Please retry.")

        if provider in ("openai", "local"):
            if provider == "openai":
                if not key:
                    raise LLMError("OpenAI API key is missing. Add it in Settings.")
                base = (endpoint or "https://api.openai.com/v1").rstrip("/")
                m = model or "gpt-4o-mini"
            else:
                base = (endpoint or "http://localhost:11434/v1").rstrip("/")
                m = model or "llama3"
            body = {
                "model": m,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": prompt},
                ],
            }
            if json_mode and provider == "openai":
                body["response_format"] = {"type": "json_object"}
            headers = {"Authorization": f"Bearer {key}"} if key else {}
            r = httpx.post(f"{base}/chat/completions", json=body, headers=headers, timeout=timeout)
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"]

        raise LLMError(f"Unsupported AI provider: {provider}")
    except LLMError:
        raise
    except httpx.HTTPStatusError as e:
        detail = e.response.text[:300]
        try:
            err_json = e.response.json()
            detail = (err_json.get("error") or {}).get("message") or detail
        except Exception:
            pass
        raise LLMError(f"{provider} API error (HTTP {e.response.status_code}): {detail}")
    except httpx.ConnectError as e:
        raise LLMError(f"Could not connect to {provider} endpoint: {e}")
    except Exception as e:
        raise LLMError(f"{provider} request failed: {e}")


def list_gemini_models(override_key: str = "") -> list[dict[str, str]]:
    """Fetch live generateContent-capable models from Google Gemini API."""
    s = db.get_raw_settings()
    key = (override_key or s.get("api_key") or "").strip()
    if not key:
        return CURATED_GEMINI_MODELS
    try:
        r = httpx.get(
            "https://generativelanguage.googleapis.com/v1beta/models?pageSize=100",
            headers={"x-goog-api-key": key},
            timeout=25,
        )
        r.raise_for_status()
        models = r.json().get("models") or []
        out: list[dict[str, str]] = []
        for m in models:
            methods = m.get("supportedGenerationMethods") or []
            name = (m.get("name") or "").replace("models/", "")
            if "generateContent" not in methods or "gemini" not in name.lower():
                continue
            if any(skip in name.lower() for skip in ("embedding", "aqa", "imagen", "veo", "tts")):
                continue
            display = m.get("displayName") or name
            out.append({"id": name, "label": f"{display} ({name})"})

        # Prefer active latest Gemini 3.8 / 4 / 3.5 models first
        def _rank(item: dict[str, str]):
            mid = item["id"].lower()
            if mid == "gemini-3.8-flash":
                return (0, mid)
            if mid == "gemini-3.5-flash-lite":
                return (1, mid)
            ver_m = re.search(r"gemini-(\d+(?:\.\d+)?)", mid)
            ver = float(ver_m.group(1)) if ver_m else 0.0
            is_lite = 1 if "lite" in mid else 0
            is_preview = 1 if ("preview" in mid or "exp" in mid) else 0
            return (2, is_preview, -ver, is_lite, mid)

        out.sort(key=_rank)
        return out or CURATED_GEMINI_MODELS
    except httpx.HTTPStatusError as e:
        detail = e.response.text[:200]
        try:
            detail = (e.response.json().get("error") or {}).get("message") or detail
        except Exception:
            pass
        raise LLMError(f"Could not list Gemini models (HTTP {e.response.status_code}): {detail}")
    except Exception as e:
        raise LLMError(f"Could not fetch Gemini models: {e}")


def test_connection() -> dict[str, Any]:
    provider, model = active_model_label()
    if provider == "mock":
        return {
            "ok": True,
            "provider": "mock",
            "model": model,
            "message": "Offline Mock provider active (generates structured demo drafts without API calls). Switch to Google Gemini and paste your API key for real AI analysis & drafting.",
        }
    out = complete("Reply with OK.", "Say OK.", json_mode=False, timeout=30)
    return {
        "ok": True,
        "provider": provider,
        "model": model,
        "message": f"Connected to {provider} ({model}). Response: {out.strip()[:80]}",
    }


def parse_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.M).strip()
    try:
        return json.loads(cleaned)
    except Exception:
        m = re.search(r"\{.*\}", cleaned, re.S)
        if m:
            return json.loads(m.group(0))
        raise LLMError("AI provider did not return valid JSON.")


def _mock(system: str, prompt: str, json_mode: bool) -> str:
    """Offline mock mode so the entire workflow can be run and verified without API keys."""
    if json_mode:
        raise LLMError("mock_fallback")
    if "Rewrite this text:" in prompt:
        body = prompt.split("Rewrite this text:", 1)[1].strip()
        body = re.sub(r"^\[MOCK[^\]]*\]\s*", "", body)
        return (
            body
            + "\n\n(Humanized pass applied using Mock provider; connect Google Gemini in Settings for real prose rewriting.)"
        )

    m = re.search(r"Question\s+([^:]+):\s*(.+)", prompt, re.S)
    q_label = m.group(1).strip() if m else "1"
    q_snip = m.group(2).strip().splitlines()[0][:140] if m else "the assigned topic"
    return (
        f"[MOCK DRAFT — Configure Google Gemini in Settings for full AI generation]\n\n"
        f"## Overview\n\n"
        f"This draft addresses Question {q_label} ({q_snip}). In academic writing, answering this prompt requires "
        f"defining the core concepts clearly, connecting them to practical examples, and maintaining structured prose.\n\n"
        f"## Key Points\n\n"
        f"- **Core concept:** Establish the primary definition and scope relevant to the assignment brief.\n"
        f"- **Analysis:** Compare mechanisms, trade-offs, and practical implications in context.\n"
        f"- **Application:** Provide a concrete example illustrating how the concept operates in practice.\n\n"
        f"| Dimension | Aspect A | Aspect B |\n"
        f"| --- | --- | --- |\n"
        f"| Purpose | Foundational structure | Operational behavior |\n"
        f"| Strength | Clarity and predictability | Flexibility under load |\n\n"
        f"## Summary\n\n"
        f"Review this section, add verified course readings or primary references where needed, and refine wording before export."
    )
