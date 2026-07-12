"""Hermes Console — live backend.

Serves the static console UI *and* a real product pipeline backed by DeepSeek
v4 pro. `POST /api/pipeline/run` streams 需求分析 → PRD → 原型 over SSE, each
stage a real model call whose output feeds the next.

M1 adds a SQLite persistence layer (`db.py`) — Live Pipeline runs get their
assembled document落盘 + registered as an Artifact (§D) — and the FR-C1/C2
Agent creation/deletion machinery (`agents_service.py`, `agent_check.py`).

Run:  uvicorn backend.app:app --reload   (from repo root, with DEEPSEEK_API_KEY set)
Or:   docker compose up
"""
from __future__ import annotations

import asyncio
import json
import os
from urllib.parse import quote

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

from . import agents_service, db
from .deepseek_client import BASE_URL, MODEL, stream_chat
from .pipeline import FAKE_STAGE_ANSWERS, STAGES, build_document

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
STATIC_DIR = os.path.join(HERE, "static")

app = FastAPI(title="Hermes Console — Live Pipeline")


@app.on_event("startup")
async def _startup() -> None:
    await asyncio.to_thread(db.init_db)


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


def _content_disposition(filename: str) -> str:
    """RFC5987 Content-Disposition — filename*=UTF-8''... so non-ASCII
    (中文) download names survive across browsers; ASCII fallback for the
    plain `filename=` param some older clients still read."""
    ascii_fallback = filename.encode("ascii", "ignore").decode("ascii").strip() or "download"
    return f'attachment; filename="{ascii_fallback}"; filename*=UTF-8\'\'{quote(filename)}'


def _read_text(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


async def _fake_stage_chunks(text: str, n: int = 16):
    """§E fake 模式: chunk a fixed example answer into pieces with a 0.01s
    gap each, so the SSE event *shape* (repeated `content` events) matches
    real streaming exactly — only the source of the text differs."""
    if not text:
        return
    size = max(1, -(-len(text) // n))
    for i in range(0, len(text), size):
        yield text[i:i + size]
        await asyncio.sleep(0.01)


@app.get("/api/health")
async def health():
    return {
        "ok": True,
        "provider": "deepseek",
        "model": MODEL,
        "base_url": BASE_URL,
        "planner_model": agents_service.MODEL_PLANNER,
        "executor_model": agents_service.MODEL_EXECUTOR,
        "fake_mode": agents_service.FAKE,
    }


@app.post("/api/pipeline/run")
async def run_pipeline(req: Request):
    body = await req.json()
    idea = (body.get("idea") or "").strip()

    async def gen():
        if not idea:
            yield _sse({"type": "error", "message": "请输入一个产品想法"})
            return

        run_id = await asyncio.to_thread(db.insert_pipeline_run, tenant_id=db.DEFAULT_TENANT_ID,
                                          project_id=None, idea_text=idea)
        version = await asyncio.to_thread(db.count_runs_for_idea, idea)  # includes this run → 历史数+1

        context = f"产品想法:{idea}"
        stage_answers: dict[str, str] = {}
        try:
            for stage in STAGES:
                yield _sse({"type": "stage_start", "stage": stage["key"], "title": stage["title"]})
                answer = ""
                if agents_service.FAKE:
                    # §E fake 模式: 固定示例 markdown 代替真实调用,同样的
                    # content 事件序列,只是文本来自 pipeline.FAKE_STAGE_ANSWERS。
                    async for text in _fake_stage_chunks(FAKE_STAGE_ANSWERS.get(stage["key"], "")):
                        answer += text
                        yield _sse({"type": "content", "stage": stage["key"], "text": text})
                else:
                    prompt = stage["prompt"].format(context=context)
                    async for kind, text in stream_chat(prompt, system=stage["system"]):
                        if kind == "content":
                            answer += text
                        yield _sse({"type": kind, "stage": stage["key"], "text": text})
                yield _sse({"type": "stage_done", "stage": stage["key"]})
                stage_answers[stage["key"]] = answer
                context += f"\n\n【{stage['title']}】\n{answer}"
            yield _sse({"type": "done"})

            # NFR-1: persistence happens strictly after the streamed content
            # (nothing upstream waits on it) — kept off the event loop since
            # it's file IO + a couple of sqlite writes.
            def _persist() -> tuple[int, str]:
                created = db.now_iso()
                doc = build_document(run_id=run_id, idea=idea, version=version, created=created,
                                      stage_answers=stage_answers)
                filename = f"需求文档_v{version}.md"
                path = os.path.join(db.RUNS_DIR, f"run-{run_id}", filename)
                size = db.write_file(path, doc)
                artifact_id = db.insert_artifact(run_id=run_id, agent_def_id=None, tenant_id=db.DEFAULT_TENANT_ID,
                                                  type_="doc", filename=filename, path=path, version=version, size=size)
                db.finish_pipeline_run(run_id, "done")
                return artifact_id, filename

            artifact_id, filename = await asyncio.to_thread(_persist)
            yield _sse({"type": "persisted", "run_id": run_id, "artifact_id": artifact_id,
                        "filename": filename, "version": version})
        except Exception as exc:  # surface real errors to the UI instead of hanging
            await asyncio.to_thread(db.finish_pipeline_run, run_id, "error")
            yield _sse({"type": "error", "message": f"{type(exc).__name__}: {exc}"})

    return StreamingResponse(
        gen(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --------------------------------------------------------------------------
# FR-C1 · Agent creation (SSE) + registry reads
# --------------------------------------------------------------------------

@app.post("/api/agents/create")
async def create_agent(req: Request):
    body = await req.json()
    goal = (body.get("goal") or "").strip()
    runtime = (body.get("runtime") or "").strip()
    return StreamingResponse(
        agents_service.create_agent_stream(goal, runtime),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/agents")
async def list_agents():
    def _load():
        rows = db.list_agent_defs()
        builtin_n, user_n = db.count_agents_by_origin()
        return [db.to_agent_card(r) for r in rows], builtin_n, user_n

    agents, builtin_n, user_n = await asyncio.to_thread(_load)
    return {"agents": agents, "builtin_count": builtin_n, "user_count": user_n}


@app.get("/api/agents/{agent_id}")
async def get_agent(agent_id: int):
    def _load():
        row = db.get_agent_def(agent_id)
        if row is None:
            return None
        card = db.to_agent_card(row)
        files = {}
        for art in db.list_artifacts_for_agent(agent_id):
            if art["type"] in ("agent_md", "memory_md"):
                files[art["type"]] = {"artifact_id": art["id"], "size": art["size"]}
        eval_data = None
        eval_json_path = os.path.join(db.agent_dir(row["slug"]), "eval-report.json")
        if os.path.isfile(eval_json_path):
            try:
                eval_data = json.loads(_read_text(eval_json_path))
            except (OSError, json.JSONDecodeError):
                eval_data = None
        return card, files, eval_data

    loaded = await asyncio.to_thread(_load)
    if loaded is None:
        return JSONResponse({"error": "not_found"}, status_code=404)
    card, files, eval_data = loaded
    return {"agent": card, "files": files, "eval": eval_data}


_FILE_KIND_TO_NAME = {"agent_md": "Agent.md", "memory_md": "Memory.md"}


def _find_agent_file(agent_id: int, kind: str):
    """Returns (agent_def_row, file_text) or (None, None) if not found."""
    if kind not in _FILE_KIND_TO_NAME:
        return None, None
    row = db.get_agent_def(agent_id)
    if row is None:
        return None, None
    for art in db.list_artifacts_for_agent(agent_id):
        if art["type"] == kind and os.path.isfile(art["path"]):
            return row, _read_text(art["path"])
    return row, None


@app.get("/api/agents/{agent_id}/file/{kind}")
async def get_agent_file(agent_id: int, kind: str):
    row, text = await asyncio.to_thread(_find_agent_file, agent_id, kind)
    if row is None or text is None:
        return JSONResponse({"error": "not_found"}, status_code=404)
    return PlainTextResponse(text)


@app.get("/api/agents/{agent_id}/file/{kind}/download")
async def download_agent_file(agent_id: int, kind: str):
    row, text = await asyncio.to_thread(_find_agent_file, agent_id, kind)
    if row is None or text is None:
        return JSONResponse({"error": "not_found"}, status_code=404)
    filename = f"{row['code']}-{_FILE_KIND_TO_NAME[kind]}"
    return PlainTextResponse(text, headers={"Content-Disposition": _content_disposition(filename)})


@app.delete("/api/agents/{agent_id}")
async def delete_agent_route(agent_id: int, req: Request):
    body = await req.json()
    confirm_name = body.get("confirm_name") or ""
    status_code, payload = await asyncio.to_thread(agents_service.delete_agent, agent_id, confirm_name)
    return JSONResponse(payload, status_code=status_code)


# --------------------------------------------------------------------------
# Runs / generic artifact reads
# --------------------------------------------------------------------------

@app.get("/api/runs")
async def list_runs():
    def _load():
        out = []
        for r in db.list_runs(limit=50):
            arts = db.list_artifacts_for_run(r["id"])
            out.append({
                "id": r["id"], "idea_text": r["idea_text"], "status": r["status"],
                "started_at": r["started_at"], "finished_at": r["finished_at"],
                "artifacts": [{"id": a["id"], "type": a["type"], "filename": a["filename"],
                               "version": a["version"], "size": a["size"]} for a in arts],
            })
        return out

    return {"runs": await asyncio.to_thread(_load)}


@app.get("/api/artifacts/{artifact_id}")
async def get_artifact_text(artifact_id: int):
    row = await asyncio.to_thread(db.get_artifact, artifact_id)
    if row is None or not os.path.isfile(row["path"]):
        return JSONResponse({"error": "not_found"}, status_code=404)
    text = await asyncio.to_thread(_read_text, row["path"])
    return PlainTextResponse(text)


@app.get("/api/artifacts/{artifact_id}/download")
async def download_artifact(artifact_id: int):
    row = await asyncio.to_thread(db.get_artifact, artifact_id)
    if row is None or not os.path.isfile(row["path"]):
        return JSONResponse({"error": "not_found"}, status_code=404)
    text = await asyncio.to_thread(_read_text, row["path"])
    return PlainTextResponse(text, headers={"Content-Disposition": _content_disposition(row["filename"])})


@app.get("/")
async def root():
    return FileResponse(os.path.join(STATIC_DIR, "live.html"))


# The polished mock console (the existing prototype) stays available at /console/.
app.mount("/console", StaticFiles(directory=os.path.join(REPO_ROOT, "prototype"), html=True), name="console")
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
