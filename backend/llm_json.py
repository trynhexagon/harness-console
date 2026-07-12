"""Shared JSON-extraction helper for LLM outputs that must parse as a JSON
object. Model output sometimes wraps the JSON in ```json fences or adds
stray prose around the object; this strips both. Used by `diagram_service`'s
spec-generation step (FR-A4/A5); `agents_service.py` has its own
pre-existing copy of the same logic for its plan/eval steps (left as-is,
M1 code, not touched by this iteration to avoid unrelated risk)."""
from __future__ import annotations

import json
import re


def extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError("no JSON object found in model output")
    return json.loads(text[start:end + 1])
