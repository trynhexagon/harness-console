"""Minimal streaming client for DeepSeek (OpenAI-compatible chat completions).

deepseek-v4-pro is a reasoning model, so it emits `reasoning_content` (the model
thinking) before `content` (the answer). We surface both, tagged, so the UI can
show live "thinking…" instead of a frozen screen while the model reasons.
"""
from __future__ import annotations

import json
import os
from typing import AsyncIterator, Tuple

import httpx

BASE_URL = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")
MODEL = os.getenv("DEEPSEEK_MODEL", "deepseek-v4-pro")


def _api_key() -> str:
    key = os.getenv("DEEPSEEK_API_KEY", "").strip()
    if not key:
        raise RuntimeError("DEEPSEEK_API_KEY is not set (see .env.example)")
    return key


def has_api_key() -> bool:
    """Cheap upfront check so callers (e.g. the Agent creation pipeline) can
    fail fast with one clear SSE error instead of burning a 3-attempt retry
    loop on a guaranteed-to-fail config error."""
    return bool(os.getenv("DEEPSEEK_API_KEY", "").strip())


async def stream_chat(
    prompt: str,
    system: str | None = None,
    *,
    model: str | None = None,
    max_tokens: int = 3000,
    temperature: float = 0.3,
) -> AsyncIterator[Tuple[str, str]]:
    """Yield (kind, text) chunks where kind is 'reasoning' or 'content'.

    `model` defaults to the module-level MODEL (the live 三段 pipeline's
    model) but callers — e.g. the Agent creation pipeline's planner/executor
    roles (Doc C NFR-C1) — can pass their own configured model id.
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
    headers = {"Authorization": f"Bearer {_api_key()}", "Content-Type": "application/json"}

    async with httpx.AsyncClient(timeout=httpx.Timeout(180.0, connect=15.0)) as client:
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
                    delta = json.loads(data)["choices"][0]["delta"]
                except (json.JSONDecodeError, KeyError, IndexError):
                    continue
                reasoning = delta.get("reasoning_content")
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
) -> str:
    """Consume `stream_chat` fully and return just the concatenated `content`
    (reasoning tokens dropped). For callers that need a single parseable
    response — e.g. the Agent creation pipeline's plan/eval JSON steps —
    rather than token-by-token UI streaming."""
    parts: list[str] = []
    async for kind, text in stream_chat(prompt, system, model=model, max_tokens=max_tokens, temperature=temperature):
        if kind == "content":
            parts.append(text)
    return "".join(parts)
