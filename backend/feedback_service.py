"""FR-E2 · 反馈分析回路（需求域 E）。

设计定位（Doc E §1）：反馈分析是 **run 上的运营回路，不是管线段**——管线内部
没有真实用户反馈源，造反馈数据违反数据诚实纪律。所以做成 run 上的独立触发
动作：用户粘贴真实反馈文本 → 结构化分析（主题聚类 / 情感 / 频次，只基于给定
文本）→ 逐条改进意见（回链该 run 需求文档章节，关联不上如实标「新增诉求」）→
artifact `type=feedback_report` 落 `run-<id>/反馈分析_v<N>.md`，usage 记账
kind=feedback。

SSE 事件词表：`status`（结构化分析中 → 生成改进意见 → 落盘）/ `content{delta}`
（流式正文）/ `done{artifact_id,filename,version}` / `error`。RBAC 与跨租户
404 掩蔽、空/畸形请求 400 由 `app.py` 的路由在建流之前挡掉（与
`create_agent` 的 runtime 校验、`evolve_skill` 的 conflict 同一「先同步校验、
再开 SSE 流」范式——流一旦开建，HTTP 状态码就锁死 200 了）；本模块只在生成
器里对 run 归属做一次防御性复核（直接调用场景，如单测绕过路由）。

数据诚实（CLAUDE.md 纪律 + Doc E §1）：真实模式的 system prompt 明令「只基于
用户提供的反馈文本做聚类与情感判断，禁止编造条数/情感分布」；fake 模式的固定
样例（HERMES_FAKE_LLM=1）也从输入文本实拆反馈点算「条数」，不虚标统计。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
from typing import AsyncIterator, Optional

from . import agents_service, auth, db
from .deepseek_client import has_api_key, stream_chat

FAKE = agents_service.FAKE
MODEL_PLANNER = agents_service.MODEL_PLANNER

_DOC_EXCERPT_CHARS = 8000  # 需求文档全文作上下文（回链章节用）；截断以护 token 预算


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


# --------------------------------------------------------------------------
# 真实模式 prompt（fake 模式完全绕过）
# --------------------------------------------------------------------------

_FEEDBACK_SYSTEM = (
    "你是产品反馈分析师。任务：把用户粘贴的一段真实用户反馈文本，做结构化分析并产出改进意见。"
    "用中文、结构化、克制，不要客套话。"
    "严格数据诚实：只能基于用户提供的反馈文本本身做主题聚类与情感判断，"
    "禁止编造反馈条数、情感分布或任何文本中不存在的统计；每个主题的『条数』只数你在给定文本里"
    "实际识别到的反馈点，数不出来就不要写数字。"
    "严格按以下两个 Markdown 二级标题输出，标题文字与顺序不变：\n"
    "## 反馈主题聚类\n"
    "（每个主题一行：主题名 · 该主题下的反馈条数 · 情感倾向〔正面/中性/负面〕· 依据的原文要点）\n"
    "## 改进意见\n"
    "（逐条编号；每条：改进点 · 关联需求文档章节或功能点〔从下方提供的需求文档里定位到具体章节标题；"
    "定位不到的如实标『新增诉求』〕· 优先级建议〔高/中/低〕）。\n"
    "只输出这两节正文本身，不要额外解释或前后缀。"
)


def _feedback_prompt(feedback_text: str, doc_excerpt: str) -> str:
    doc_part = doc_excerpt.strip() or (
        "（未取到该 run 的需求文档正文，改进意见无法回链章节时一律标『新增诉求』）"
    )
    return (
        "【该 run 的需求文档全文（用于把改进意见回链到具体章节/功能点，不要照抄文字）】\n"
        f"{doc_part}\n\n"
        "【用户粘贴的真实反馈文本（只能基于这段做聚类与情感判断，不得编造条数或情感）】\n"
        f"{feedback_text}\n\n"
        "请按 system 指定的两节结构输出反馈分析与逐条改进意见。"
    )


# --------------------------------------------------------------------------
# fake 模式固定样例（从输入实拆反馈点算条数，不虚标）
# --------------------------------------------------------------------------

def _split_points(feedback_text: str) -> list[str]:
    return [c.strip() for c in re.split(r"[。；;\n]+", feedback_text) if c.strip()]


def _fake_feedback_report(feedback_text: str, doc_excerpt: str) -> str:
    points = _split_points(feedback_text)
    n = len(points)
    # 轮转分组，每组条数之和 == n（诚实：条数来自实拆，不是编造）
    theme_names = ["体验与性能", "内容与结构", "其它诉求"]
    sentiments = ["负面", "中性", "正面"]
    groups = [points[i::3] for i in range(3)]
    groups = [g for g in groups if g]

    cluster_lines = ["## 反馈主题聚类"]
    if groups:
        for idx, g in enumerate(groups):
            evidence = "；".join(p[:30] for p in g) or "（无）"
            cluster_lines.append(
                f"- 主题{idx + 1} · {theme_names[idx]}（反馈条数：{len(g)} · 情感倾向：{sentiments[idx]}）"
                f"— 依据原文：{evidence}"
            )
    else:
        cluster_lines.append("- （用户反馈文本中未识别到可聚类的反馈点）")

    # 改进意见：第一条尽量回链到需求文档里真实存在的章节标题，回链不到就标新增诉求
    linked_chapter = next(
        (h for h in ("## 非功能需求", "## 功能需求列表", "## 原型描述", "## 宣传方案")
         if h in (doc_excerpt or "")),
        None,
    )
    link1 = f"关联需求文档章节：{linked_chapter}" if linked_chapter else "新增诉求"
    improve_lines = [
        "## 改进意见",
        f"1. 优化首屏与首 token 响应时延，缩短用户等待（{link1}）· 优先级：高",
        "2. 增强生成文档的分章节导航与可读性（关联需求文档章节：## 功能需求列表）· 优先级：中",
        "3. 提供反馈一键转为改进工单的入口（新增诉求）· 优先级：中",
    ]

    header = (
        f"> 示例分析（HERMES_FAKE_LLM 固定样例）：基于用户输入实际识别到 {n} 条反馈点，"
        "仅就给定文本聚类，未引入任何外部统计。"
    )
    return "\n".join([header, "", *cluster_lines, "", *improve_lines])


async def _fake_chunks(text: str, n: int = 20) -> AsyncIterator[str]:
    if not text:
        return
    size = max(1, -(-len(text) // n))
    for i in range(0, len(text), size):
        yield text[i:i + size]
        await asyncio.sleep(0.01)


# --------------------------------------------------------------------------
# 需求文档正文（回链章节的上下文）
# --------------------------------------------------------------------------

def _latest_doc_text(run_id: int) -> str:
    """该 run 最新 `doc` artifact 的正文（回链章节的上下文源）；无则空串。"""
    docs = [a for a in db.list_artifacts_for_run(run_id) if a["type"] == "doc"]
    if not docs:
        return ""
    latest = max(docs, key=lambda a: a["id"])
    try:
        with open(latest["path"], encoding="utf-8") as f:
            return f.read()
    except OSError:
        return ""


def _assemble_report(run_id: int, run, feedback_text: str, body: str, version: int, created: str) -> str:
    """落盘 markdown：frontmatter + 原始反馈（逐字保真，数据诚实）+ 分析正文。"""
    idea = run["idea_text"] if run is not None else ""
    lines = [
        "---",
        f"run_id: {run_id}",
        f"idea: {idea}",
        "type: feedback_report",
        f"version: {version}",
        f"created: {created}",
        "---",
        "",
        f"# 反馈分析报告 · v{version}",
        "",
        "## 原始反馈（用户提供，逐字保真）",
        feedback_text,
        "",
        body,
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# 主 SSE 生成器 — 由 app.py 的 POST /api/runs/{run_id}/feedback 直接消费
# --------------------------------------------------------------------------

async def generate_feedback_stream(run_id: int, feedback_text: str, ctx: auth.Ctx) -> AsyncIterator[str]:
    feedback_text = (feedback_text or "").strip()
    # 防御性复核（路由已在建流前挡掉空文本/畸形 json/RBAC/跨租户；这里覆盖
    # 直接调用生成器的场景，如单测绕过 HTTP 层）。
    if not feedback_text:
        yield _sse({"type": "error", "message": "反馈文本不能为空"})
        return

    run = await asyncio.to_thread(db.get_pipeline_run, run_id)
    if run is None or run["tenant_id"] != ctx.tenant_id:
        # 跨租户/不存在：与 diagram_service 一致的存在性掩蔽（HTTP 404 由路由
        # 负责；生成器层用 error 事件兜底直接调用场景）。
        yield _sse({"type": "error", "message": f"run {run_id} 不存在"})
        return

    if not FAKE and not has_api_key(ctx.tenant_slug):
        yield _sse({"type": "error", "message": "DEEPSEEK_API_KEY 未配置，无法调用反馈分析模型"})
        return

    yield _sse({"type": "status", "text": "结构化分析中…"})
    doc_text = await asyncio.to_thread(_latest_doc_text, run_id)
    doc_excerpt = doc_text[:_DOC_EXCERPT_CHARS]

    usage = {"chars_in": 0, "chars_out": 0}
    parts: list[str] = []

    yield _sse({"type": "status", "text": "生成改进意见…"})
    try:
        if FAKE:
            report_body = _fake_feedback_report(feedback_text, doc_excerpt)
            async for piece in _fake_chunks(report_body):
                parts.append(piece)
                yield _sse({"type": "content", "delta": piece})
            usage["chars_out"] += len(report_body)
        else:
            prompt = _feedback_prompt(feedback_text, doc_excerpt)
            usage["chars_in"] += len(prompt) + len(_FEEDBACK_SYSTEM)
            async for kind, piece in stream_chat(prompt, system=_FEEDBACK_SYSTEM, model=MODEL_PLANNER,
                                                  temperature=0.3, max_tokens=2200, tenant_slug=ctx.tenant_slug):
                if kind == "content" and piece:
                    parts.append(piece)
                    usage["chars_out"] += len(piece)
                yield _sse({"type": kind, "delta": piece})
    except Exception as exc:  # 把真实错误抛给 UI，不静默挂起
        yield _sse({"type": "error", "message": f"{type(exc).__name__}: {exc}"})
        return

    body = "".join(parts).strip()
    if not body:
        yield _sse({"type": "error", "message": "反馈分析未产出内容"})
        return

    yield _sse({"type": "status", "text": "落盘…"})

    def _persist() -> tuple[int, str, int]:
        version = db.count_feedback_reports_for_run(run_id) + 1
        created = db.now_iso()
        report_md = _assemble_report(run_id, run, feedback_text, body, version, created)
        filename = f"反馈分析_v{version}.md"
        path = os.path.join(db.RUNS_DIR, f"run-{run_id}", filename)
        size = db.write_file(path, report_md)
        artifact_id = db.insert_artifact(run_id=run_id, agent_def_id=None, tenant_id=ctx.tenant_id,
                                          type_="feedback_report", filename=filename, path=path,
                                          version=version, size=size)
        tokens_est = (usage["chars_in"] + usage["chars_out"]) // 3
        db.insert_usage_log(tenant_id=ctx.tenant_id, kind="feedback", tokens_est=tokens_est)
        return artifact_id, filename, version

    artifact_id, filename, version = await asyncio.to_thread(_persist)
    yield _sse({"type": "done", "artifact_id": artifact_id, "filename": filename, "version": version})
