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


async def stream_chat(
    prompt: str,
    system: str | None = None,
    *,
    max_tokens: int = 3000,
    temperature: float = 0.3,
) -> AsyncIterator[Tuple[str, str]]:
    """Yield (kind, text) chunks where kind is 'reasoning' or 'content'."""
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})

    payload = {
        "model": MODEL,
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
