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

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import (
    FileResponse, HTMLResponse, JSONResponse, PlainTextResponse, Response, StreamingResponse,
)
from fastapi.staticfiles import StaticFiles

from . import agents_service, artifact_util, auth, db, diagram_service, media_types, monitor_service, projects_service
from . import worker_service
from . import feedback_service, md_render, pdf_export, print_export, promo_service, skills_service
from .deepseek_client import BASE_URL, MODEL, PROVIDER, has_api_key, stream_chat
from .pipeline import FAKE_STAGE_ANSWERS, STAGES, build_document

HERE = os.path.dirname(os.path.abspath(__file__))
REPO_ROOT = os.path.dirname(HERE)
STATIC_DIR = os.path.join(HERE, "static")

app = FastAPI(title="Hermes Console — Live Pipeline")

Ctx = auth.Ctx


@app.on_event("startup")
async def _startup() -> None:
    await asyncio.to_thread(db.init_db)
    await asyncio.to_thread(worker_service.init)
    if os.getenv("HERMES_DEMO_FIVE") == "1":
        from .demo_five import seed_demo
        await asyncio.to_thread(seed_demo)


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


def _read_bytes(path: str) -> bytes:
    with open(path, "rb") as f:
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
async def health(ctx: Ctx = Depends(auth.get_ctx)):
    return {
        "ok": True,
        "provider": PROVIDER,
        "version": "0.7.1",
        "protocol": "chat-completions",
        "auth_required": os.getenv("HERMES_REQUIRE_AUTH", "0") == "1",
        "model": MODEL,
        "base_url": BASE_URL,
        "planner_model": agents_service.MODEL_PLANNER,
        "executor_model": agents_service.MODEL_EXECUTOR,
        "fake_mode": agents_service.FAKE,
        # FR-B4 T1.7: whether *this ctx's* effective key (per-tenant scoped
        # or global fallback) is configured — never echoes the key itself.
        "tenant_key_configured": has_api_key(ctx.tenant_slug),
    }


@app.get("/api/workers/runs")
async def worker_runs(ctx: Ctx = Depends(auth.get_ctx)):
    return {"configured": worker_service.configured() and ctx.tenant_id == db.DEFAULT_TENANT_ID,
            "runs": [worker_service.public(r) for r in worker_service.rows(ctx)]}


@app.post("/api/workers/{code}/run", status_code=202)
async def worker_run(code: str, req: Request, ctx: Ctx = Depends(auth.get_ctx)):
    try:
        body = await req.json()
    except ValueError:
        raise HTTPException(400, "Invalid JSON")
    if not isinstance(body, dict):
        raise HTTPException(400, "JSON object required")
    return worker_service.start(code, body.get("request_id"), ctx)


# --------------------------------------------------------------------------
# FR-B4 · Auth (T1)
# --------------------------------------------------------------------------

@app.post("/api/auth/register-tenant")
async def register_tenant(req: Request):
    if os.getenv("HERMES_REQUIRE_AUTH", "0") == "1":
        ctx = auth.get_ctx(req)
        if ctx.role != "Admin" or ctx.tenant_id != db.DEFAULT_TENANT_ID:
            return JSONResponse({"error": "Only the organisation owner can register tenants"}, status_code=403)
    body = await req.json()
    status_code, payload = await asyncio.to_thread(
        auth.register_tenant,
        tenant_name=body.get("tenant_name") or "", slug=body.get("slug") or "",
        admin_name=body.get("admin_name") or "", password=body.get("password") or "",
    )
    return JSONResponse(payload, status_code=status_code)


@app.post("/api/auth/login")
async def login(req: Request):
    body = await req.json()
    status_code, payload = await asyncio.to_thread(
        auth.login, slug=body.get("slug") or "", name=body.get("name") or "", password=body.get("password") or "",
    )
    return JSONResponse(payload, status_code=status_code)


@app.get("/api/auth/me")
async def auth_me(ctx: Ctx = Depends(auth.get_ctx)):
    return auth.me_payload(ctx)


@app.post("/api/pipeline/run")
async def run_pipeline(req: Request, ctx: Ctx = Depends(auth.get_ctx)):
    forbidden = auth.forbid(ctx, {"Admin", "Engineer", "Reviewer"})  # RBAC: Viewer 不可跑 pipeline
    if forbidden:
        return JSONResponse(forbidden, status_code=403)
    body = await req.json()
    idea = (body.get("idea") or "").strip()

    async def gen():
        if not idea:
            yield _sse({"type": "error", "message": "请输入一个产品想法"})
            return

        run_id = await asyncio.to_thread(db.insert_pipeline_run, tenant_id=ctx.tenant_id,
                                          project_id=None, idea_text=idea)
        version = await asyncio.to_thread(db.count_runs_for_idea, idea)  # includes this run → 历史数+1

        context = f"产品想法:{idea}"
        stage_answers: dict[str, str] = {}
        usage = {"chars_in": 0, "chars_out": 0}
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
                    usage["chars_out"] += len(answer)
                else:
                    prompt = stage["prompt"].format(context=context)
                    usage["chars_in"] += len(prompt) + len(stage["system"])
                    # FR-B4 T1.7: per-tenant key resolution threaded into every
                    # live-pipeline model call (was implicitly global-key-only).
                    async for kind, text in stream_chat(prompt, system=stage["system"], tenant_slug=ctx.tenant_slug,
                                                        max_tokens=stage.get("max_tokens", 3000)):
                        if kind == "content":
                            answer += text
                        yield _sse({"type": kind, "stage": stage["key"], "text": text})
                    usage["chars_out"] += len(answer)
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
                artifact_id = db.insert_artifact(run_id=run_id, agent_def_id=None, tenant_id=ctx.tenant_id,
                                                  type_="doc", filename=filename, path=path, version=version, size=size)
                db.finish_pipeline_run(run_id, "done")
                tokens_est = (usage["chars_in"] + usage["chars_out"]) // 3
                db.insert_usage_log(tenant_id=ctx.tenant_id, kind="pipeline", tokens_est=tokens_est)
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

def _agent_visible(row, ctx: Ctx) -> bool:
    """FR-B4 T1.5: builtin Agents are platform-public; user Agents are only
    visible to their owning tenant. Used to mask cross-tenant Agents as 404
    (not 403) across every `/api/agents/*` read/write route."""
    return row is not None and (row["origin"] == "builtin" or row["owner_tenant_id"] == ctx.tenant_id)


@app.post("/api/agents/create")
async def create_agent(req: Request, ctx: Ctx = Depends(auth.get_ctx)):
    forbidden = auth.forbid(ctx, {"Admin", "Engineer"})
    if forbidden:
        return JSONResponse(forbidden, status_code=403)
    body = await req.json()
    goal = (body.get("goal") or "").strip()
    runtime_raw = (body.get("runtime") or "").strip()
    # 2026-07 迭代增量：运行时更名 claude-code -> opencode（去 Claude Code
    # 品牌）。在真正开始 SSE 流之前做一次同步校验/归一化，把非法值挡在 HTTP
    # 400，而不是让它流进 SSE 之后才在事件流里报 error（那样外层 HTTP 状态码
    # 早就锁死 200 了）——旧值 "claude-code" 静默归一化为 "opencode"，不算
    # 非法输入。
    runtime = agents_service.normalize_runtime(runtime_raw)
    if runtime is None:
        return JSONResponse(
            {"error": "invalid_runtime", "message": f"不支持的运行时：{runtime_raw!r}，"
                                                      f"只能是 {agents_service.VALID_RUNTIMES} 之一"},
            status_code=400,
        )
    return StreamingResponse(
        agents_service.create_agent_stream(goal, runtime, ctx),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.get("/api/agents")
async def list_agents(ctx: Ctx = Depends(auth.get_ctx)):
    def _load():
        rows = db.list_agent_defs_for_tenant(ctx.tenant_id)
        builtin_n, user_n = db.count_agents_by_origin_for_tenant(ctx.tenant_id)
        # FR-B3 T3.4: default tenant is always entitled (免登录演示体验不因
        # 市场/订单机制而回退); other tenants need a free listing or a
        # provisioned order — only compute that set when it's actually needed.
        is_default_tenant = ctx.tenant_id == db.DEFAULT_TENANT_ID
        entitled_ids = set() if is_default_tenant else db.entitled_agent_def_ids_for_tenant(ctx.tenant_id)
        cards = []
        for r in rows:
            entitled = is_default_tenant or r["id"] in entitled_ids
            cards.append(db.to_agent_card(r, entitled=entitled))
        return cards, builtin_n, user_n

    agents, builtin_n, user_n = await asyncio.to_thread(_load)
    return {"agents": agents, "builtin_count": builtin_n, "user_count": user_n}


@app.get("/api/agents/{agent_id}")
async def get_agent(agent_id: int, ctx: Ctx = Depends(auth.get_ctx)):
    def _load():
        row = db.get_agent_def(agent_id)
        if not _agent_visible(row, ctx):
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


def _find_agent_file(agent_id: int, kind: str, ctx: Ctx):
    """Returns (agent_def_row, file_text) or (None, None) if not found or
    not visible to `ctx`'s tenant (FR-B4 T1.5)."""
    if kind not in _FILE_KIND_TO_NAME:
        return None, None
    row = db.get_agent_def(agent_id)
    if not _agent_visible(row, ctx):
        return None, None
    for art in db.list_artifacts_for_agent(agent_id):
        if art["type"] == kind and os.path.isfile(art["path"]):
            return row, _read_text(art["path"])
    return row, None


@app.get("/api/agents/{agent_id}/file/{kind}")
async def get_agent_file(agent_id: int, kind: str, ctx: Ctx = Depends(auth.get_ctx)):
    row, text = await asyncio.to_thread(_find_agent_file, agent_id, kind, ctx)
    if row is None or text is None:
        return JSONResponse({"error": "not_found"}, status_code=404)
    return PlainTextResponse(text)


@app.get("/api/agents/{agent_id}/file/{kind}/download")
async def download_agent_file(agent_id: int, kind: str, ctx: Ctx = Depends(auth.get_ctx)):
    row, text = await asyncio.to_thread(_find_agent_file, agent_id, kind, ctx)
    if row is None or text is None:
        return JSONResponse({"error": "not_found"}, status_code=404)
    filename = f"{row['code']}-{_FILE_KIND_TO_NAME[kind]}"
    return PlainTextResponse(text, headers={"Content-Disposition": _content_disposition(filename)})


@app.delete("/api/agents/{agent_id}")
async def delete_agent_route(agent_id: int, req: Request, ctx: Ctx = Depends(auth.get_ctx)):
    forbidden = auth.forbid(ctx, {"Admin", "Engineer"})
    if forbidden:
        return JSONResponse(forbidden, status_code=403)
    body = await req.json()
    confirm_name = body.get("confirm_name") or ""
    status_code, payload = await asyncio.to_thread(agents_service.delete_agent, agent_id, confirm_name, ctx)
    return JSONResponse(payload, status_code=status_code)


# --------------------------------------------------------------------------
# Runs / generic artifact reads
# --------------------------------------------------------------------------

@app.get("/api/runs")
async def list_runs(ctx: Ctx = Depends(auth.get_ctx)):
    def _load():
        out = []
        for r in db.list_runs(ctx.tenant_id, limit=50):
            arts = db.list_artifacts_for_run(r["id"])
            out.append({
                "id": r["id"], "idea_text": r["idea_text"], "status": r["status"],
                "started_at": r["started_at"], "finished_at": r["finished_at"],
                # FR-A6 T1（历史 RUNS 行「转为项目」入口）: project_id 直出
                # pipeline_run 既有列（null=未转），前端据此渲染三态（未转/
                # 已转/转化成功原地更新），不必再靠 persisted 横幅才能转化。
                "project_id": r["project_id"],
                "artifacts": [{"id": a["id"], "type": a["type"], "filename": a["filename"],
                               "version": a["version"], "size": a["size"]} for a in arts],
            })
        return out

    return {"runs": await asyncio.to_thread(_load)}


@app.get("/api/artifacts/{artifact_id}")
async def get_artifact_text(artifact_id: int, ctx: Ctx = Depends(auth.get_ctx)):
    """T2 二进制安全修缮: 按扩展名给正确 media type 并整体按字节读取（不再
    假设一切都是 UTF-8 文本）——FR-A4 起 artifact 里出现了 .png 二进制文件，
    `_read_text` 会在 decode 阶段直接抛 UnicodeDecodeError。

    FR-B4 T1.5: 越权读取（既不是本租户的 artifact，也不是 builtin Agent 的
    种子文件）一律 404，不泄露存在性。"""
    row = await asyncio.to_thread(db.get_artifact, artifact_id)
    if row is None or not os.path.isfile(row["path"]) or not db.artifact_visible_to_tenant(row, ctx.tenant_id):
        return JSONResponse({"error": "not_found"}, status_code=404)
    media_type = media_types.guess_media_type(row["filename"])
    data = await asyncio.to_thread(_read_bytes, row["path"])
    return Response(content=data, media_type=media_type)


@app.get("/api/artifacts/{artifact_id}/download")
async def download_artifact(artifact_id: int, ctx: Ctx = Depends(auth.get_ctx)):
    row = await asyncio.to_thread(db.get_artifact, artifact_id)
    if row is None or not os.path.isfile(row["path"]) or not db.artifact_visible_to_tenant(row, ctx.tenant_id):
        return JSONResponse({"error": "not_found"}, status_code=404)
    media_type = media_types.guess_media_type(row["filename"])
    data = await asyncio.to_thread(_read_bytes, row["path"])
    return Response(content=data, media_type=media_type,
                     headers={"Content-Disposition": _content_disposition(row["filename"])})


@app.get("/api/artifacts/{artifact_id}/print")
async def artifact_print(artifact_id: int, ctx: Ctx = Depends(auth.get_ctx)):
    """FR-A2 MVP 档 — 打印友好 HTML 页（`window.print()` 另存为 PDF）。"""
    row = await asyncio.to_thread(db.get_artifact, artifact_id)
    if row is None or not os.path.isfile(row["path"]) or not db.artifact_visible_to_tenant(row, ctx.tenant_id):
        return JSONResponse({"error": "not_found"}, status_code=404)
    if row["type"] not in artifact_util.MARKDOWN_ARTIFACT_TYPES:
        return JSONResponse(
            {"error": "unsupported_type", "message": f"artifact type '{row['type']}' 不支持打印视图"},
            status_code=400,
        )

    def _build() -> str:
        text = _read_text(row["path"])
        title = artifact_util.artifact_title(row)
        body_html = md_render.render_markdown_html(text)
        return print_export.render_print_html(title, body_html)

    html = await asyncio.to_thread(_build)
    return HTMLResponse(html)


@app.get("/api/artifacts/{artifact_id}/pdf")
async def artifact_pdf(artifact_id: int, ctx: Ctx = Depends(auth.get_ctx)):
    """FR-A2 正式档 — 服务端 weasyprint 渲 PDF。生成失败（含 weasyprint/系统
    依赖缺失）一律回明确 JSON error，不静默失败、不裸 500（Doc B FR-A2 AC）。"""
    row = await asyncio.to_thread(db.get_artifact, artifact_id)
    if row is None or not os.path.isfile(row["path"]) or not db.artifact_visible_to_tenant(row, ctx.tenant_id):
        return JSONResponse({"error": "not_found"}, status_code=404)
    if row["type"] not in artifact_util.MARKDOWN_ARTIFACT_TYPES:
        return JSONResponse(
            {"error": "unsupported_type", "message": f"artifact type '{row['type']}' 不支持 PDF 导出"},
            status_code=400,
        )

    def _build() -> tuple[bytes, str]:
        text = _read_text(row["path"])
        title = artifact_util.artifact_title(row)
        pdf_bytes = pdf_export.render_pdf_bytes(title, text)
        filename = artifact_util.timestamped_filename(title, "pdf")
        return pdf_bytes, filename

    try:
        pdf_bytes, filename = await asyncio.to_thread(_build)
    except Exception as exc:  # ImportError(缺 weasyprint/系统库) 或渲染期任何异常
        return JSONResponse({"error": type(exc).__name__, "message": str(exc)}, status_code=500)

    # Skill 统计补记账（2026-07 图表增量）：PDF 成功生成后记一条 usage_log
    # (kind='pdf', tokens_est=0 —— 无模型调用，纯事件计数)，供 GET
    # /api/skills/stats 映射为 pdf-export skill 的每日使用序列；失败路径
    # （上面的 500）不记账，只数真实产出。
    await asyncio.to_thread(db.insert_usage_log, tenant_id=ctx.tenant_id, kind="pdf", tokens_est=0)

    return Response(content=pdf_bytes, media_type="application/pdf",
                     headers={"Content-Disposition": _content_disposition(filename)})


# --------------------------------------------------------------------------
# FR-A4/FR-D1 · 图谱生成（SSE）— 业务架构 / 产品功能架构 / 业务流程泳道图
# --------------------------------------------------------------------------

@app.post("/api/runs/{run_id}/diagram")
async def create_diagram(run_id: int, req: Request, ctx: Ctx = Depends(auth.get_ctx)):
    forbidden = auth.forbid(ctx, {"Admin", "Engineer"})  # 见 diagram_service 模块注：Reviewer 未被显式授予"生成图"
    if forbidden:
        return JSONResponse(forbidden, status_code=403)
    try:
        body = await req.json()
    except Exception:
        body = {}
    kind = (body.get("type") or "").strip()
    if kind not in diagram_service.DIAGRAM_KINDS:
        return JSONResponse(
            {"error": "invalid_type", "message": f"type 必须是 {diagram_service.DIAGRAM_KINDS} 之一"},
            status_code=400,
        )
    animate = bool(body.get("animate", False))
    return StreamingResponse(
        diagram_service.generate_diagram_stream(run_id, kind, animate, ctx),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/runs/{run_id}/arch-diagram")
async def create_arch_diagram(run_id: int, ctx: Ctx = Depends(auth.get_ctx)):
    """兼容别名（Doc D NFR-5）：等价 `POST /api/runs/{run_id}/diagram`
    body `{"type":"product_arch","animate":false}` — 见
    `diagram_service.generate_arch_diagram_stream` 模块内的兼容口径说明。"""
    forbidden = auth.forbid(ctx, {"Admin", "Engineer"})
    if forbidden:
        return JSONResponse(forbidden, status_code=403)
    return StreamingResponse(
        diagram_service.generate_arch_diagram_stream(run_id, ctx),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --------------------------------------------------------------------------
# FR-E1b · 宣传动画生成（需求域 E v01.1）— 挂在 run 需求文档之上的绘制能力
# --------------------------------------------------------------------------

@app.post("/api/runs/{run_id}/promo-animation")
async def create_promo_animation(run_id: int, ctx: Ctx = Depends(auth.get_ctx)):
    """依 run 需求文档的「## 宣传方案」节，LLM 产宣传动画 spec → 预检 → 子进程
    渲染 --check → 重试 ≤3 → 动画 SVG + 首场静帧海报 PNG 落 promo_animation
    artifact。RBAC 同 diagram（Admin/Engineer）。SSE 事件词表与 diagram 同构。"""
    forbidden = auth.forbid(ctx, {"Admin", "Engineer"})
    if forbidden:
        return JSONResponse(forbidden, status_code=403)
    return StreamingResponse(
        promo_service.generate_promo_animation_stream(run_id, ctx),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --------------------------------------------------------------------------
# FR-E2 · 反馈分析回路（需求域 E）— run 上的运营触发动作（非管线段）
# --------------------------------------------------------------------------

@app.post("/api/runs/{run_id}/feedback")
async def create_feedback(run_id: int, req: Request, ctx: Ctx = Depends(auth.get_ctx)):
    """`mode=user`（默认，粘贴真实反馈）/ `mode=ai_review`（AI 四维对抗自检，
    忽略 feedback_text）→ SSE 流式产出，落 feedback_report artifact。RBAC 同
    pipeline（Admin/Engineer/Reviewer）。

    「先同步校验、再开 SSE 流」范式（与 create_agent 的 runtime 校验、
    evolve_skill 的 conflict 一致）：畸形 json → 400 invalid_json / 非法 mode →
    400 invalid_mode / user 模式空反馈文本 → 400 invalid_feedback（ai_review 忽略
    文本故不校验）/ 跨租户或不存在的 run 404 掩蔽——都发生在 StreamingResponse
    建立之前，否则 SSE 流一旦开建，外层 HTTP 状态码就锁死 200 了。"""
    forbidden = auth.forbid(ctx, {"Admin", "Engineer", "Reviewer"})  # RBAC: Viewer 不可跑反馈分析
    if forbidden:
        return JSONResponse(forbidden, status_code=403)
    try:
        body = await req.json()
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    mode = (body.get("mode") or "user").strip()  # 缺 mode + 有 feedback_text 向后兼容 user
    if mode not in ("user", "ai_review"):
        return JSONResponse(
            {"error": "invalid_mode", "message": "mode 只能是 user 或 ai_review"}, status_code=400)
    feedback_text = (body.get("feedback_text") or "").strip()
    if mode == "user" and not feedback_text:
        return JSONResponse(
            {"error": "invalid_feedback", "message": "反馈文本不能为空"}, status_code=400)
    run = await asyncio.to_thread(db.get_pipeline_run, run_id)
    if run is None or run["tenant_id"] != ctx.tenant_id:
        return JSONResponse({"error": "not_found"}, status_code=404)  # 跨租户存在性掩蔽
    return StreamingResponse(
        feedback_service.generate_feedback_stream(run_id, feedback_text, ctx, mode=mode),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# --------------------------------------------------------------------------
# FR-D3 · Skill Library 真实化
# --------------------------------------------------------------------------

@app.get("/api/skills")
async def list_skills(ctx: Ctx = Depends(auth.get_ctx)):
    skills = await asyncio.to_thread(skills_service.list_skills_summary, ctx)
    return {"skills": skills}


@app.get("/api/skills/stats")
async def skills_stats(days: int = skills_service.STATS_DEFAULT_DAYS, ctx: Ctx = Depends(auth.get_ctx)):
    """Skill Library 统计图表聚合（2026-07 图表增量）——热力图/排行/sparkline/
    构建历程一次取齐；口径与数据源见 skills_service.get_skills_stats。只读、
    全角色可看（与 GET /api/skills 同档）。

    ⚠️ 路由顺序契约：本路由必须声明在 `GET /api/skills/{skill_id}` **之前**
    ——那条的 path param 是 int 类型，"stats" 会在它那里 422 而不是继续匹配。
    days 越界值在 service 侧钳制到 [1, 366]，不回 4xx（读接口宽进）。"""
    return await asyncio.to_thread(skills_service.get_skills_stats, ctx, days)


@app.get("/api/skills/{skill_id}")
async def get_skill(skill_id: int, ctx: Ctx = Depends(auth.get_ctx)):
    detail = await asyncio.to_thread(skills_service.get_skill_detail, skill_id, ctx)
    if detail is None:
        return JSONResponse({"error": "not_found"}, status_code=404)
    return detail


@app.get("/api/skill-versions/{version_id}/content")
async def get_skill_version_content(version_id: int, ctx: Ctx = Depends(auth.get_ctx)):
    """Skill Library 版本历史（2026-07 增量）：读某个 skill_version 行的
    content_md 全文 → text/plain；404 = 行不存在或 content 为空。

    可见性刻意与 `GET /api/agent-versions/{vid}/file/{kind}` 的 draft 规则
    **不同**——这里全 ctx 可读（含 draft 候选），不按租户掩蔽。理由：skill 是
    平台级共享资产（skill_def/skill_version 无 tenant_id 列），draft 候选的
    内容是对平台公共 skill 文档的改写稿，本身不含任何租户私有业务数据，且其
    实验效果（进化报告）在产品语义上就是人人可看的评审材料；agent_version 的
    draft 则挂在某租户自建的 user Agent 上，内容派生自该租户的 goal/业务描述，
    属租户业务信息，所以那边按 owner tenant 掩蔽。"""
    def _load():
        v = db.get_skill_version(version_id)
        if v is None:
            return None
        return v["content_md"] or None  # 空串与 NULL 同治 —— 无内容即 404

    content = await asyncio.to_thread(_load)
    if content is None:
        return JSONResponse({"error": "not_found"}, status_code=404)
    return PlainTextResponse(content)


# --------------------------------------------------------------------------
# FR-D4 · Skill 自主进化（人工触发 · 实验 · 发布闸）
# --------------------------------------------------------------------------

@app.post("/api/skills/{skill_id}/evolve")
async def evolve_skill(skill_id: int, ctx: Ctx = Depends(auth.get_ctx)):
    forbidden = auth.forbid(ctx, {"Admin", "Engineer"})
    if forbidden:
        return JSONResponse(forbidden, status_code=403)
    # P1-5（评审修复）：并发/重复进化互斥——必须在建 SSE 流之前判（流一旦
    # 开建状态码锁死 200），命中回 409。
    conflict = await asyncio.to_thread(skills_service.evolution_conflict, skill_id, ctx)
    if conflict:
        return JSONResponse(conflict, status_code=409)
    return StreamingResponse(
        skills_service.evolve_skill_stream(skill_id, ctx),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/api/skill-evolutions/{evolution_id}/decide")
async def decide_skill_evolution_route(evolution_id: int, req: Request, ctx: Ctx = Depends(auth.get_ctx)):
    forbidden = auth.forbid(ctx, {"Admin", "Engineer"})
    if forbidden:
        return JSONResponse(forbidden, status_code=403)
    try:
        body = await req.json()
    except Exception:
        return JSONResponse({"error": "invalid_json"}, status_code=400)
    decision = (body.get("decision") or "").strip()
    status_code, payload = await asyncio.to_thread(skills_service.decide_evolution, evolution_id, decision, ctx)
    return JSONResponse(payload, status_code=status_code)


# --------------------------------------------------------------------------
# FR-D2 · Console 运行监控台聚合
# --------------------------------------------------------------------------

@app.get("/api/monitor")
async def monitor(ctx: Ctx = Depends(auth.get_ctx)):
    return await asyncio.to_thread(monitor_service.get_monitor, ctx)


# --------------------------------------------------------------------------
# FR-A6 · 需求转化为项目 + Projects / Dashboard 真实数据
# --------------------------------------------------------------------------

@app.post("/api/runs/{run_id}/project")
async def create_project_from_run(run_id: int, req: Request, ctx: Ctx = Depends(auth.get_ctx)):
    forbidden = auth.forbid(ctx, {"Admin", "Engineer"})
    if forbidden:
        return JSONResponse(forbidden, status_code=403)
    try:
        body = await req.json()
    except Exception:
        body = {}
    name = (body.get("name") or "").strip() or None
    status_code, payload = await asyncio.to_thread(projects_service.convert_run_to_project, run_id, name, ctx)
    return JSONResponse(payload, status_code=status_code)


@app.get("/api/projects")
async def list_projects(ctx: Ctx = Depends(auth.get_ctx)):
    cards = await asyncio.to_thread(projects_service.list_project_cards, ctx.tenant_id)
    return {"projects": cards}


@app.get("/api/projects/{project_id}")
async def get_project(project_id: int, ctx: Ctx = Depends(auth.get_ctx)):
    detail = await asyncio.to_thread(projects_service.get_project_detail, project_id, ctx.tenant_id)
    if detail is None:
        return JSONResponse({"error": "not_found"}, status_code=404)
    return detail


@app.get("/api/dashboard")
async def dashboard(ctx: Ctx = Depends(auth.get_ctx)):
    return await asyncio.to_thread(projects_service.dashboard_summary, ctx.tenant_id)


# --------------------------------------------------------------------------
# FR-B1 · Agent market / version publish (T2)
# --------------------------------------------------------------------------

def _version_card(v) -> dict:
    # `id`/`agent_def_id` included (2026-07 前端集成点确认: 市场页「发布」按钮
    # 需要 versions[] 每项带 id 去调 POST /api/agent-versions/{vid}/publish) —
    # both columns already live on the agent_version row, no extra query.
    # `has_files`（2026-07 Market 版本历史增量）：该版本行是否带 md 内容快照，
    # 前端据此显隐「查看文件」按钮，不必先打 file 端点试探 404。
    return {"id": v["id"], "agent_def_id": v["agent_def_id"], "version": v["version"],
            "status": v["status"], "changelog": v["changelog"], "created_at": v["created_at"],
            "has_files": (v["content_agent_md"] is not None) or (v["content_memory_md"] is not None)}


@app.post("/api/agents/{agent_id}/versions")
async def create_agent_version(agent_id: int, req: Request, ctx: Ctx = Depends(auth.get_ctx)):
    forbidden = auth.forbid(ctx, {"Admin", "Engineer"})
    if forbidden:
        return JSONResponse(forbidden, status_code=403)
    body = await req.json()
    version = (body.get("version") or "").strip()
    changelog = (body.get("changelog") or "").strip()
    if not version:
        return JSONResponse({"error": "missing_version"}, status_code=400)

    def _create():
        row = db.get_agent_def(agent_id)
        if not _agent_visible(row, ctx):
            return 404, {"error": "not_found"}
        if db.get_version_by_string(agent_id, version) is not None:
            return 409, {"error": "version_exists"}
        # 建 draft 时点快照该 agent 当前 md 文件（2026-07 Market 版本历史增量；
        # 文件缺失 = NULL，读取端点对 NULL 回 404）。
        agent_md, memory_md = db.read_agent_files(row["slug"])
        vid = db.insert_agent_version(agent_id, version, "draft", None, changelog or None,
                                       content_agent_md=agent_md, content_memory_md=memory_md)
        return 200, _version_card(db.get_agent_version(vid))

    status_code, payload = await asyncio.to_thread(_create)
    return JSONResponse(payload, status_code=status_code)


@app.post("/api/agent-versions/{version_id}/publish")
async def publish_agent_version_route(version_id: int, ctx: Ctx = Depends(auth.get_ctx)):
    forbidden = auth.forbid(ctx, {"Admin", "Engineer"})
    if forbidden:
        return JSONResponse(forbidden, status_code=403)

    def _publish():
        v = db.get_agent_version(version_id)
        if v is None:
            return 404, {"error": "not_found"}
        agent_row = db.get_agent_def(v["agent_def_id"])
        if not _agent_visible(agent_row, ctx):
            return 404, {"error": "not_found"}
        db.publish_agent_version(version_id)
        return 200, _version_card(db.get_agent_version(version_id))

    status_code, payload = await asyncio.to_thread(_publish)
    return JSONResponse(payload, status_code=status_code)


_VERSION_FILE_COLUMNS = {"agent_md": "content_agent_md", "memory_md": "content_memory_md"}


@app.get("/api/agent-versions/{version_id}/file/{kind}")
async def get_agent_version_file(version_id: int, kind: str, ctx: Ctx = Depends(auth.get_ctx)):
    """Market 版本历史（2026-07 增量）：读某个 agent_version 行的 md 内容快照
    （kind ∈ agent_md|memory_md）→ text/plain。

    可见性：published/deprecated 版本全租户可读（市场公共资产语义——市场目录
    本就把这些版本的元数据暴露给所有租户浏览）；draft 版本仅 owner tenant 可读
    （builtin 的 draft 没有 owner tenant，视为平台级，Admin/Engineer 角色可读）。
    越权/行不存在/无快照一律 404 掩蔽，不泄露存在性（FR-B4 既有惯例）。"""
    col = _VERSION_FILE_COLUMNS.get(kind)
    if col is None:
        return JSONResponse({"error": "not_found"}, status_code=404)

    def _load():
        v = db.get_agent_version(version_id)
        if v is None:
            return None
        content = v[col]
        if content is None:
            return None
        agent = db.get_agent_def(v["agent_def_id"])
        if agent is None:
            return None
        if v["status"] in ("published", "deprecated"):
            return content
        # draft:
        if agent["origin"] == "builtin":
            return content if ctx.role in ("Admin", "Engineer") else None
        return content if agent["owner_tenant_id"] == ctx.tenant_id else None

    content = await asyncio.to_thread(_load)
    if content is None:
        return JSONResponse({"error": "not_found"}, status_code=404)
    return PlainTextResponse(content)


@app.get("/api/market")
async def market():
    """Platform-level catalog — deliberately NOT tenant-filtered (Doc B §7:
    "市场目录是所有租户共享浏览的平台级资产"). Only Agents with at least one
    published version appear (Doc B FR-B1 AC)."""
    def _load():
        agents = []
        for row in db.list_agent_defs():
            versions = db.list_versions_for_agent(row["id"])
            published = next((v for v in versions if v["status"] == "published"), None)
            if published is None:
                continue
            card = db.to_agent_card(row)
            card["published_version"] = _version_card(published)
            card["versions"] = [_version_card(v) for v in versions]
            agents.append(card)
        feed = [
            {"code": f["code"], "name": f["name"], "version": f["version"],
             "changelog": f["changelog"], "created_at": f["created_at"]}
            for f in db.list_market_feed(limit=20)
        ]
        return agents, feed

    agents, feed = await asyncio.to_thread(_load)
    return {"agents": agents, "feed": feed}


# --------------------------------------------------------------------------
# FR-B2/B3 · Listings, orders (T3)
# --------------------------------------------------------------------------

@app.get("/api/listings")
async def list_listings(ctx: Ctx = Depends(auth.get_ctx)):
    def _load():
        is_default_tenant = ctx.tenant_id == db.DEFAULT_TENANT_ID
        entitled_ids = set() if is_default_tenant else db.entitled_listing_ids_for_tenant(ctx.tenant_id)
        out = []
        for l in db.list_listings():
            out.append({
                "id": l["id"], "agent_version_id": l["agent_version_id"], "agent_name": l["agent_name"],
                "code": l["code"], "version": l["version"], "pricing_model": l["pricing_model"],
                "price": l["price"], "entitled": is_default_tenant or l["id"] in entitled_ids,
            })
        return out

    return {"listings": await asyncio.to_thread(_load)}


@app.post("/api/listings")
async def create_listing(req: Request, ctx: Ctx = Depends(auth.get_ctx)):
    forbidden = auth.forbid(ctx, {"Admin", "Engineer"})
    if forbidden:
        return JSONResponse(forbidden, status_code=403)
    body = await req.json()
    agent_version_id = body.get("agent_version_id")
    pricing_model = (body.get("pricing_model") or "").strip()
    price = body.get("price")
    if not isinstance(agent_version_id, int) or pricing_model not in ("free", "subscription", "per_call", "per_token"):
        return JSONResponse({"error": "invalid_input"}, status_code=400)
    try:
        price = float(price)
    except (TypeError, ValueError):
        return JSONResponse({"error": "invalid_input", "message": "price 必须是数字"}, status_code=400)

    def _create():
        v = db.get_agent_version(agent_version_id)
        if v is None:
            return 404, {"error": "not_found"}
        listing_id = db.insert_listing(agent_version_id=agent_version_id, pricing_model=pricing_model, price=price)
        return 200, {"id": listing_id, "agent_version_id": agent_version_id, "pricing_model": pricing_model, "price": price}

    status_code, payload = await asyncio.to_thread(_create)
    return JSONResponse(payload, status_code=status_code)


@app.get("/api/orders")
async def list_orders(ctx: Ctx = Depends(auth.get_ctx)):
    rows = await asyncio.to_thread(db.list_orders_for_tenant, ctx.tenant_id)
    return {"orders": [dict(r) for r in rows]}


@app.post("/api/orders")
async def create_order(req: Request, ctx: Ctx = Depends(auth.get_ctx)):
    forbidden = auth.forbid(ctx, {"Admin", "Engineer"})
    if forbidden:
        return JSONResponse(forbidden, status_code=403)
    body = await req.json()
    listing_id = body.get("listing_id")
    if not isinstance(listing_id, int):
        return JSONResponse({"error": "invalid_input"}, status_code=400)

    def _create():
        listing = db.get_listing(listing_id)
        if listing is None:
            return 404, {"error": "not_found"}
        order_id = db.insert_order(tenant_id=ctx.tenant_id, listing_id=listing_id, status="created")
        return 200, dict(db.get_order(order_id))

    status_code, payload = await asyncio.to_thread(_create)
    return JSONResponse(payload, status_code=status_code)


def _order_or_404(order_id: int, ctx: Ctx):
    """Cross-tenant order lookup masks as not_found (FR-B4 isolation
    pattern, consistent with agents/runs/projects)."""
    order = db.get_order(order_id)
    if order is None or order["tenant_id"] != ctx.tenant_id:
        return None
    return order


@app.post("/api/orders/{order_id}/approve")
async def approve_order(order_id: int, ctx: Ctx = Depends(auth.get_ctx)):
    # T3.2 explicit: approve is Admin-only (not the general Admin/Engineer
    # "create" allow-list used elsewhere — approving spends money, Doc B
    # FR-B3 "管理员核准即视为开通").
    forbidden = auth.forbid(ctx, {"Admin"})
    if forbidden:
        return JSONResponse(forbidden, status_code=403)

    def _approve():
        order = _order_or_404(order_id, ctx)
        if order is None:
            return 404, {"error": "not_found"}
        if order["status"] != "created":
            return 409, {"error": "illegal_transition", "from": order["status"], "to": "provisioned"}
        # MVP collapses created→provisioned directly (Doc B FR-B3: "管理员核准
        # 即视为开通" — no real payment step to pause on 'paid' for). The
        # `status` column still supports all four ORDER_STATES values; no
        # code path in this iteration ever sets 'paid' as a distinct
        # persisted state — see payment_gateway.py for the real-payment
        # extension point that would introduce one.
        db.set_order_status(order_id, "provisioned")
        return 200, dict(db.get_order(order_id))

    status_code, payload = await asyncio.to_thread(_approve)
    return JSONResponse(payload, status_code=status_code)


@app.post("/api/orders/{order_id}/close")
async def close_order(order_id: int, ctx: Ctx = Depends(auth.get_ctx)):
    forbidden = auth.forbid(ctx, {"Admin"})
    if forbidden:
        return JSONResponse(forbidden, status_code=403)

    def _close():
        order = _order_or_404(order_id, ctx)
        if order is None:
            return 404, {"error": "not_found"}
        if order["status"] == "closed":
            return 409, {"error": "illegal_transition", "from": "closed", "to": "closed"}
        db.set_order_status(order_id, "closed")
        return 200, dict(db.get_order(order_id))

    status_code, payload = await asyncio.to_thread(_close)
    return JSONResponse(payload, status_code=status_code)


# --------------------------------------------------------------------------
# FR-B4 T1.8/T1.6 · Usage + audit
# --------------------------------------------------------------------------

@app.get("/api/usage")
async def usage(ctx: Ctx = Depends(auth.get_ctx)):
    month = db.now().strftime("%Y-%m")
    totals = await asyncio.to_thread(db.usage_totals_for_tenant_month, ctx.tenant_id, month)
    return {"month": month, "totals": totals, "note": "估算值：字符数/3"}


@app.get("/api/audit")
async def audit_log(ctx: Ctx = Depends(auth.get_ctx)):
    forbidden = auth.forbid(ctx, {"Admin", "Reviewer"})
    if forbidden:
        return JSONResponse(forbidden, status_code=403)
    rows = await asyncio.to_thread(db.list_audit_for_tenant, ctx.tenant_id, 50)
    return {"entries": [dict(r) for r in rows]}


@app.get("/")
async def root():
    return FileResponse(os.path.join(STATIC_DIR, "live.html"))


# The polished mock console (the existing prototype) stays available at /console/.
app.mount("/console", StaticFiles(directory=os.path.join(REPO_ROOT, "prototype"), html=True), name="console")
app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
