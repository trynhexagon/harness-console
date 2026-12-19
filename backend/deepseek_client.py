"""Minimal streaming client for DeepSeek (OpenAI-compatible chat completions).

deepseek-v4-pro is a reasoning model, so it emits `reasoning_content` (the model
thinking) before `content` (the answer). We surface both, tagged, so the UI can
show live "thinking…" instead of a frozen screen while the model reasons.

FR-B4 per-tenant key (2026-07 迭代增量): `resolve_api_key(slug)` looks up
`DEEPSEEK_API_KEY__<SLUG>` (slug upper-cased, `-`→`_`) before falling back to
the global `DEEPSEEK_API_KEY` — Doc B FR-B4 "配置隔离": "每租户独立的
DeepSeek key/model…当前是单一全局 key 且与本机 cortana 运行时共享同一
DeepSeek 配额…多租户后必须按租户隔离 key 与配额". Callers that have a `Ctx`
(pipeline run / agent creation / arch-diagram) pass `tenant_slug` through so
per-tenant keys actually take effect end-to-end; callers without one (spike
script, tests) keep working unchanged against the global key.
"""
from __future__ import annotations

import json
import os
from typing import AsyncIterator, Optional, Tuple

import httpx

# Generic Chat Completions gateways; legacy DeepSeek variables remain supported.
PROVIDER = os.getenv("LLM_PROVIDER", "deepseek").strip() or "deepseek"
BASE_URL = (os.getenv("LLM_BASE_URL") or os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")).rstrip("/")
MODEL = os.getenv("LLM_MODEL") or os.getenv("DEEPSEEK_MODEL", "deepseek-v4-pro")

DEFAULT_TIMEOUT_S = 180.0  # generous ceiling for the *live pipeline* stage calls (unchanged default)


def _env_suffix_for_slug(slug: str) -> str:
    return slug.strip().upper().replace("-", "_")


def resolve_api_key(tenant_slug: Optional[str] = None) -> str:
    """Per-tenant key first (`DEEPSEEK_API_KEY__<SLUG>`), else the global
    `DEEPSEEK_API_KEY`. Raises if neither is set — same failure contract as
    the pre-existing `_api_key()` it replaces."""
    # Bind keys to the selected configuration family. A legacy tenant key
    # must never be forwarded to a newly configured compatible gateway.
    generic = any(os.getenv(k, "").strip() for k in ("LLM_PROVIDER", "LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"))
    prefix = "LLM_API_KEY" if generic else "DEEPSEEK_API_KEY"
    if tenant_slug:
        scoped = os.getenv(f"{prefix}__{_env_suffix_for_slug(tenant_slug)}", "").strip()
        if scoped:
            return scoped
    key = os.getenv(prefix, "").strip()
    if not key:
        raise RuntimeError(f"{prefix} is not set (see .env.example)")
    return key



def _api_key() -> str:
    return resolve_api_key(None)


def has_api_key(tenant_slug: Optional[str] = None) -> bool:
    """Cheap upfront check so callers (e.g. the Agent creation pipeline) can
    fail fast with one clear SSE error instead of burning a 3-attempt retry
    loop on a guaranteed-to-fail config error. With `tenant_slug`, reports
    whether *that tenant's* effective key (scoped-or-global) is configured —
    used by `GET /api/health`'s `tenant_key_configured`."""
    try:
        resolve_api_key(tenant_slug)
        return True
    except RuntimeError:
        return False



def generation_options(payload: dict) -> dict:
    value = os.getenv("LLM_TEMPERATURE", "").strip()
    if value == "default":
        payload.pop("temperature", None)
    elif value:
        payload["temperature"] = float(value)
    thinking = os.getenv("LLM_THINKING", "").strip()
    if thinking:
        if thinking not in {"enabled", "disabled"}:
            raise ValueError("Invalid LLM_THINKING")
        payload["thinking"] = {"type": thinking}
    return payload


async def complete_with_usage(prompt: str, *, system: str, tenant_slug: str,
                              json_output: bool = False) -> dict:
    payload = generation_options({"model": MODEL, "messages": [
        {"role": "system", "content": system}, {"role": "user", "content": prompt}],
        "stream": False, "temperature": 0.3, "max_tokens": 1600})
    if json_output:
        payload["response_format"] = {"type": "json_object"}
    async with httpx.AsyncClient(timeout=httpx.Timeout(120, connect=15)) as client:
        r = await client.post(BASE_URL + "/chat/completions", json=payload,
            headers={"Authorization": "Bearer " + resolve_api_key(tenant_slug)})
        r.raise_for_status()
        doc = r.json()
    choice = doc["choices"][0]
    text = choice["message"].get("content")
    if not text or choice.get("finish_reason") not in {"stop", None}:
        raise RuntimeError("Incomplete model response")
    return {"content": text, "response_id": doc.get("id"), "model": doc.get("model", MODEL),
            "usage": doc.get("usage", {})}


async def stream_chat(
    prompt: str,
    system: str | None = None,
    *,
    model: str | None = None,
    max_tokens: int = 3000,
    temperature: float = 0.3,
    api_key: str | None = None,
    tenant_slug: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> AsyncIterator[Tuple[str, str]]:
    """Yield (kind, text) chunks where kind is 'reasoning' or 'content'.

    `model` defaults to the module-level MODEL (the live 四段 pipeline's
    model) but callers — e.g. the Agent creation pipeline's planner/executor
    roles (Doc C NFR-C1) — can pass their own configured model id.

    `api_key` takes precedence if given (a ctx-resolved per-tenant key);
    else `tenant_slug` is resolved via `resolve_api_key`; else falls back to
    the global key — same three-tier precedence as `resolve_api_key` alone,
    just letting a caller that already resolved a key skip the lookup.
    `timeout_s` overrides the default per-call total-timeout ceiling (FR-A5
    T4: arch-diagram's spec-generation call uses a tighter 120s single-
    attempt timeout instead of the live-pipeline's more generous default).
    """
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    payload = {
        "model": model or MODEL,
        "messages": messages,
        "stream": True,
        "max_tokens": max_tokens,
        "temperature": temperature,
    }
    payload = generation_options(payload)
    key = api_key or resolve_api_key(tenant_slug)
    headers = {"Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout_s, connect=15.0)) as client:
        async with client.stream(
            "POST", f"{BASE_URL}/chat/completions", json=payload, headers=headers
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if not line or not line.startswith("data:"):
                    continue
                data = line[len("data:"):].strip()
                if data == "[DONE]":
                    break
                try:
                    event = json.loads(data)
                    if isinstance(event, dict) and event.get("error"):
                        raise RuntimeError("Model gateway returned a streaming error")
                    delta = event["choices"][0]["delta"]
                except (json.JSONDecodeError, KeyError, IndexError, TypeError):
                    continue
                if not isinstance(delta, dict):
                    continue
                reasoning = delta.get("reasoning_content") or delta.get("reasoning")
                if reasoning:
                    yield ("reasoning", reasoning)
                content = delta.get("content")
                if content:
                    yield ("content", content)


async def chat_complete(
    prompt: str,
    system: str | None = None,
    *,
    model: str | None = None,
    max_tokens: int = 3000,
    temperature: float = 0.3,
    api_key: str | None = None,
    tenant_slug: str | None = None,
    timeout_s: float = DEFAULT_TIMEOUT_S,
) -> str:
    """Consume `stream_chat` fully and return just the concatenated `content`
    (reasoning tokens dropped). For callers that need a single parseable
    response — e.g. the Agent creation pipeline's plan/eval JSON steps —
    rather than token-by-token UI streaming."""
    parts: list[str] = []
    async for kind, text in stream_chat(prompt, system, model=model, max_tokens=max_tokens, temperature=temperature,
                                         api_key=api_key, tenant_slug=tenant_slug, timeout_s=timeout_s):
        if kind == "content":
            parts.append(text)
    return "".join(parts)
