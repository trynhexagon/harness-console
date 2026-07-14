"""Shared helpers for deriving human-facing titles/filenames from an
`Artifact` row — used by FR-A2 (print/PDF export) and FR-A4 (diagram
filenames). Kept as one small module rather than duplicated per-caller
since the title-derivation rule (idea 截断 for a run-linked artifact, Agent
name for an agent-linked one) is a single piece of product logic that
`pdf_export`/`print_export`/`diagram_service` all need to agree on.
"""
from __future__ import annotations

from typing import Optional

from . import db

# Artifact.type values whose file content is Markdown text — the only types
# FR-A2's print/PDF export supports (Doc B FR-A2 "背景": 给 FR-A1 产出的结构化
# 需求文档提供 PDF 导出；agent_md/memory_md/eval_report 是同样的 Markdown 产物
# 家族，复用同一条导出链路没有额外成本)。feedback_report（FR-E2 反馈分析产物）
# 同为 Markdown，一并纳入以复用 PDF/打印导出。
# 完整 artifact.type 谱系（截至需求域 E v01.1）：doc / diagram_arch / diagram_flow /
# agent_md / memory_md / eval_report / feedback_report / promo_animation / promo_srt /
# promo_voice。非 Markdown 的 diagram_*（SVG/PNG）、promo_animation（动画 SVG + 海报
# PNG）、promo_srt（.srt 字幕）不在本集合——PDF/打印导出对其返回 400 unsupported_type。
# promo_voice（旁白配音稿 .md）虽是 Markdown，但作为 remotion 派生素材暂不纳入 PDF/
# 打印导出链（按扩展名 .md 仍可正常 GET/下载为文本）。
MARKDOWN_ARTIFACT_TYPES = frozenset({"doc", "agent_md", "memory_md", "eval_report", "feedback_report"})


def truncate_label(text: Optional[str], n: int = 24) -> str:
    text = (text or "").strip()
    if not text:
        return "未命名"
    return text[:n] + ("…" if len(text) > n else "")


def artifact_title(row) -> str:
    """Human-readable title: idea 截断（run-linked artifact）或 Agent 名
    （agent-linked artifact），两者都拿不到时退化为文件名。"""
    if row["run_id"] is not None:
        run = db.get_pipeline_run(row["run_id"])
        if run is not None and run["idea_text"]:
            return truncate_label(run["idea_text"])
    if row["agent_def_id"] is not None:
        agent = db.get_agent_def(row["agent_def_id"])
        if agent is not None and agent["name"]:
            return agent["name"]
    return row["filename"]


def timestamped_filename(base_title: str, ext: str) -> str:
    """`<title>_<YYYYMMDD-HHmm>.<ext>` — Doc B FR-A2 AC: 文件名含项目名 +
    时间戳。时间统一走 `db.now()`（跟随系统时区/容器 TZ，2026-07-12 时区修
    复后的唯一时间源），不再直接 `datetime.now()`。Non-ASCII (中文) is fine
    here; the actual HTTP header encoding (RFC5987 + ASCII fallback) is
    `app._content_disposition`'s job, not this function's."""
    ts = db.now().strftime("%Y%m%d-%H%M")
    safe = (base_title or "").strip() or "导出文档"
    return f"{safe}_{ts}.{ext}"
