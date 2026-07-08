"""Hermes Console — live backend.

Serves the static console UI *and* a real product pipeline backed by DeepSeek
v4 pro. `POST /api/pipeline/run` streams 需求分析 → PRD → 原型 over SSE, each
stage a real model call whose output feeds the next.

Run:  uvicorn backend.app:app --reload   (from repo root, with DEEPSEEK_API_KEY set)
Or:   docker compose up
"""
from __future__ import annotations

import json
import os

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from .deepseek_client import BASE_URL, MODEL, stream_chat
from .pipeline import STAGES

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
STATIC_DIR = os.path.join(HERE, "static")

app = FastAPI(title="Hermes Console — Live Pipeline")


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


@app.get("/api/health")
async def health():
    return {"ok": True, "provider": "deepseek", "model": MODEL, "base_url": BASE_URL}


@app.post("/api/pipeline/run")
async def run_pipeline(req: Request):
    body = await req.json()
    idea = (body.get("idea") or "").strip()

    async def gen():
        if not idea:
            yield _sse({"type": "error", "message": "请输入一个产品想法"})
            return
        context = f"产品想法:{idea}"
        try:
            for stage in STAGES:
                yield _sse({"type": "stage_start", "stage": stage["key"], "title": stage["title"]})
                answer = ""
                prompt = stage["prompt"].format(context=context)
                async for kind, text in stream_chat(prompt, system=stage["system"]):
                    if kind == "content":
                        answer += text
                    yield _sse({"type": kind, "stage": stage["key"], "text": text})
                yield _sse({"type": "stage_done", "stage": stage["key"]})
                context += f"\n\n【{stage['title']}】\n{answer}"
            yield _sse({"type": "done"})
        except Exception as exc:  # surface real errors to the UI instead of hanging
            yield _sse({"type": "error", "message": f"{type(exc).__name__}: {exc}"})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/")
async def root():
    return FileResponse(os.path.join(STATIC_DIR, "live.html"))


# The polished mock console (the existing prototype) stays available at /console/.
app.mount("/console", StaticFiles(directory=os.path.join(REPO_ROOT, "prototype"), html=True), name="console")
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
