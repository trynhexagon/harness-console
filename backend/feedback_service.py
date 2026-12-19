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

FR-E2b · AI 校验检查模式（需求域 E v01.1）：`mode` 参数分两路——
`user`（默认，现行为不变，缺 mode+有 feedback_text 向后兼容）；`ai_review`
（忽略 feedback_text，AI 按 需求一致性/完整性/可行性/体验风险 四维对该 run 文档
做对抗式自检）。**诚实约束**：ai_review 报告文首两行固定标注「来源：AI 校验自检
· 非用户反馈」+ 日期（由本模块服务端注入，不依赖模型自证），文件名
`AI校验报告_v<N>.md`，usage kind=ai_review 独立记账，version 与用户反馈报告
分开计数（`db.count_feedback_reports_for_run` 的 filename_prefix）；artifact
type 仍 feedback_report（前端已归文档类）。无用户时闭环可走通，有用户时两种
来源并存不混淆。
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
# FR-E2b · AI 校验检查模式 prompt（fake 模式完全绕过）
# --------------------------------------------------------------------------

_AI_REVIEW_SYSTEM = (
    "你是产品需求质量审校员（AI 校验，非真实用户）。任务：对给定的该 run 需求文档做四维"
    "对抗式自检，逐条给出问题与改进建议。用中文、结构化、克制，不要客套话。"
    "你是在做对抗式挑刺，不是复述文档优点；每个维度尽量找出真实的问题，确无问题的维度写"
    "「未发现明显问题」。"
    "严格按以下四个 Markdown 二级标题输出，标题文字与顺序不变：\n"
    "## 需求一致性\n## 完整性\n## 可行性\n## 体验风险\n"
    "每个维度下逐条列 issue，每条格式：问题描述 · 严重度〔高/中/低〕· 所在章节引用〔从需求"
    "文档定位到具体二级/三级标题；定位不到标『全局』〕· 改进建议。"
    "只输出这四节正文本身，不要额外解释或前后缀（来源标注由系统另行注入，你不要自行写）。"
)


def _ai_review_prompt(doc_excerpt: str) -> str:
    doc_part = doc_excerpt.strip() or (
        "（未取到该 run 的需求文档正文，无法定位章节时一律标『全局』）"
    )
    return (
        "【该 run 的需求文档全文（对其做四维对抗式自检，问题回链到具体章节标题）】\n"
        f"{doc_part}\n\n"
        "请按 system 指定的四维（需求一致性/完整性/可行性/体验风险）逐条给出问题与改进建议。"
    )


def _source_header() -> str:
    """ai_review 报告文首固定两行来源标注（服务端注入，保证数据诚实不依赖模型）。"""
    return f"> 来源：AI 校验自检 · 非用户反馈\n> 日期：{db.now().strftime('%Y-%m-%d')}"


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


def _fake_ai_review_report(doc_excerpt: str) -> str:
    """fake 模式固定样例（HERMES_FAKE_LLM）：四维对抗自检。章节引用尽量指向需求
    文档里真实存在的标题；定位不到的标『全局』。样例本身带「示例」标注，来源标注
    由 `_source_header` 在文首另行注入（不在此处重复）。"""
    def has(h: str) -> bool:
        return h in (doc_excerpt or "")

    prd_ref = "## PRD" if has("## PRD") else "全局"
    proto_ref = "## 原型描述" if has("## 原型描述") else "全局"
    promo_ref = "## 宣传方案" if has("## 宣传方案") else "全局"
    req_ref = "## 需求分析" if has("## 需求分析") else "全局"

    return "\n".join([
        "> 示例自检（HERMES_FAKE_LLM 固定样例）：以下为 AI 依需求文档做的四维对抗式检查演示，非真实用户反馈。",
        "",
        "## 需求一致性",
        f"1. 目标用户在需求与 PRD 两处表述口径需核对是否一致 · 严重度：中 · 所在章节：{req_ref} · 改进建议：统一「目标用户」定义并在 PRD 顶部锚定。",
        "## 完整性",
        f"1. 功能需求缺少异常/边界路径的验收标准 · 严重度：高 · 所在章节：{prd_ref} · 改进建议：为每条 P0 功能补 happy path 外的失败态验收。",
        f"2. 非功能需求未量化（时延/并发只有定性描述）· 严重度：中 · 所在章节：{prd_ref} · 改进建议：给出可测阈值。",
        "## 可行性",
        f"1. 原型描述的关键交互未标注对数据/权限的依赖 · 严重度：中 · 所在章节：{proto_ref} · 改进建议：补依赖清单与降级方案。",
        "## 体验风险",
        f"1. 宣传方案的钩子承诺与产品实际能力需防夸大 · 严重度：中 · 所在章节：{promo_ref} · 改进建议：宣传文案与验收标准对齐，避免过度承诺。",
    ])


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


def _assemble_ai_review_report(run_id: int, run, body: str, version: int, created: str) -> str:
    """ai_review 落盘 markdown：frontmatter（mode=ai_review）+ 分析正文。`body`
    已在流式阶段以 `_source_header` 的两行来源标注开头（见 generate_feedback_stream），
    故 frontmatter 之后的文首两行即固定来源标注——数据诚实、与用户反馈报告不混淆。"""
    idea = run["idea_text"] if run is not None else ""
    lines = [
        "---",
        f"run_id: {run_id}",
        f"idea: {idea}",
        "type: feedback_report",
        "mode: ai_review",
        f"version: {version}",
        f"created: {created}",
        "---",
        "",
        body,
    ]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# 主 SSE 生成器 — 由 app.py 的 POST /api/runs/{run_id}/feedback 直接消费
# --------------------------------------------------------------------------

async def generate_feedback_stream(run_id: int, feedback_text: str, ctx: auth.Ctx,
                                   mode: str = "user") -> AsyncIterator[str]:
    """`mode`：`user`（默认，粘贴真实反馈 → 聚类/情感/改进意见）/ `ai_review`
    （忽略 feedback_text，AI 对该 run 文档四维对抗自检）。路由层已挡掉非法 mode /
    畸形 json / user 模式空文本 / RBAC / 跨租户；这里的防御性复核覆盖直接调用
    生成器的场景（如单测绕过 HTTP 层）。"""
    feedback_text = (feedback_text or "").strip()
    is_ai_review = mode == "ai_review"
    if not is_ai_review and not feedback_text:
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

    yield _sse({"type": "status", "text": "AI 校验自检中…" if is_ai_review else "结构化分析中…"})
    doc_text = await asyncio.to_thread(_latest_doc_text, run_id)
    doc_excerpt = doc_text[:_DOC_EXCERPT_CHARS]

    usage = {"chars_in": 0, "chars_out": 0}
    parts: list[str] = []

    # ai_review：文首固定注入两行来源标注（服务端保证诚实，不依赖模型自证）。
    if is_ai_review:
        header = _source_header() + "\n\n"
        parts.append(header)
        yield _sse({"type": "content", "delta": header})

    yield _sse({"type": "status", "text": "生成改进建议…" if is_ai_review else "生成改进意见…"})
    system = _AI_REVIEW_SYSTEM if is_ai_review else _FEEDBACK_SYSTEM
    try:
        if FAKE:
            report_body = (_fake_ai_review_report(doc_excerpt) if is_ai_review
                           else _fake_feedback_report(feedback_text, doc_excerpt))
            async for piece in _fake_chunks(report_body):
                parts.append(piece)
                yield _sse({"type": "content", "delta": piece})
            usage["chars_out"] += len(report_body)
        else:
            prompt = _ai_review_prompt(doc_excerpt) if is_ai_review else _feedback_prompt(feedback_text, doc_excerpt)
            usage["chars_in"] += len(prompt) + len(system)
            async for kind, piece in stream_chat(prompt, system=system, model=MODEL_PLANNER,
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
        created = db.now_iso()
        if is_ai_review:
            # version 与用户反馈报告分开计数（各自 filename 前缀）
            version = db.count_feedback_reports_for_run(run_id, filename_prefix="AI校验报告") + 1
            report_md = _assemble_ai_review_report(run_id, run, body, version, created)
            filename = f"AI校验报告_v{version}.md"
            usage_kind = "ai_review"
        else:
            version = db.count_feedback_reports_for_run(run_id, filename_prefix="反馈分析") + 1
            report_md = _assemble_report(run_id, run, feedback_text, body, version, created)
            filename = f"反馈分析_v{version}.md"
            usage_kind = "feedback"
        path = os.path.join(db.RUNS_DIR, f"run-{run_id}", filename)
        size = db.write_file(path, report_md)
        artifact_id = db.insert_artifact(run_id=run_id, agent_def_id=None, tenant_id=ctx.tenant_id,
                                          type_="feedback_report", filename=filename, path=path,
                                          version=version, size=size)
        tokens_est = (usage["chars_in"] + usage["chars_out"]) // 3
        db.insert_usage_log(tenant_id=ctx.tenant_id, kind=usage_kind, tokens_est=tokens_est)
        return artifact_id, filename, version

    artifact_id, filename, version = await asyncio.to_thread(_persist)
    yield _sse({"type": "done", "artifact_id": artifact_id, "filename": filename, "version": version})
