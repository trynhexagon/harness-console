"""FR-D3 · Skill Library 真实化 + FR-D4 · Skill 自主进化（人工触发 · 实验 ·
发布闸）— 2026-07 迭代增量.

Governance model (Doc D §2 "Skill 进化治理" — 环④方案 C): AI 起草候选 → 沙盒
程序化实验 → **人工发布闸**；系统绝不自动发布. `POST /api/skills/{id}/evolve`
runs steps 1-3 (draft → experiment → report) entirely on its own and always
lands in `skill_evolution.decision='pending'`; only a subsequent, separate
`POST /api/skill-evolutions/{id}/decide` call (a human clicking 发布/放弃 in
the UI) can flip a candidate to published or discarded — no code path here
ever calls `db.publish_skill_version` from inside `evolve_skill_stream`.

**"裁判是程序" for diagram-kind skills**: the sandbox experiment does not
call an LLM to judge quality. It runs the *exact same production functions*
(`diagram_service.get_arch_spec`/`get_swimlane_spec` → `validate_spec_for_kind`
→ `run_render` --check) once per fixed sample per prompt variant
(baseline vs. candidate) and counts how many samples pass the deterministic
`--check` gate — a real end-to-end exercise of the candidate prompt, not a
model self-assessment. For doc-kind skills there is no renderer to judge
against, so the "程序" part is a structural completeness check (H1/H2
section parity with the baseline) and the LLM-based comparison is
explicitly demoted to a *softer, clearly-labeled-advisory* signal (per Doc D
FR-D4: "文档类 skill = 结构完整性检查 + LLM 软评审（报告中显式标注'软评审
仅供参考'）") — it never gates the deterministic outcome, only adds color to
the human's publish/discard decision.

**usage stats 口径（诚实说明，非本次范围内的完整埋点）**: this schema has no
per-skill invocation counter — `usage_log.kind` only distinguishes
pipeline/agent_create/diagram at tenant-month granularity, not which of the
3 diagram sub-types or which doc-kind skill was actually exercised. The
"使用统计" fed to the drafting step is therefore a best-effort, explicitly
approximate proxy (tenant-month diagram/pipeline totals + this skill's own
version/evolution counts) — see `_skill_usage_stats`. Building true
per-skill invocation telemetry is a natural follow-up, out of this
iteration's scope.
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sqlite3
import tempfile
from datetime import datetime, timedelta
from typing import AsyncIterator, Optional

from . import agents_service, auth, db, diagram_service
from .deepseek_client import chat_complete, has_api_key
from .llm_json import extract_json

EVOLVABLE_KINDS = ("diagram", "doc")

DSH_SKILL_AGENT_MAP = {
    "de01-tower-rent-quote": {"code": "DE-01", "name": "租赁费测算与共享报价专员", "stage": "阶段一·活动01", "runtime": "DeepSeek Harness"},
    "de02-cmcc-5batch-gatekeeper": {"code": "DE-02", "name": "移动五批起租合规门禁巡检员", "stage": "阶段二·活动08", "runtime": "DeepSeek Harness"},
    "de03-stock-change-rebind-audit": {"code": "DE-03", "name": "存量四类变更改绑与日审稽核员", "stage": "阶段三·活动09", "runtime": "DeepSeek Harness"},
    "de04-clean-35split-21reconcile": {"code": "DE-04", "name": "月初套表清洗·35表拆包与21表调平员", "stage": "阶段四·活动15", "runtime": "DeepSeek Harness"},
    "de05-accrual-fullrev-report": {"code": "DE-05", "name": "月末4表计提与全口径经营分析员", "stage": "阶段五·活动19", "runtime": "DeepSeek Harness"},
}

# --------------------------------------------------------------------------
# T2 · read models
# --------------------------------------------------------------------------


def _version_card(v) -> dict:
    # `has_content`（2026-07 Skill Library 版本历史增量）：content_md 是否非空，
    # 前端据此显隐「查看内容」按钮（GET /api/skill-versions/{id}/content）。
    return {"id": v["id"], "version": v["version"], "status": v["status"],
            "changelog": v["changelog"], "created_at": v["created_at"],
            "has_content": bool(v["content_md"])}


def _skill_def_card(sd) -> dict:
    return {"id": sd["id"], "slug": sd["slug"], "name": sd["name"], "kind": sd["kind"],
            "origin": sd["origin"], "description": sd["description"], "status": sd["status"],
            "created_at": sd["created_at"]}


def _evolution_summary(e) -> dict:
    summary = "起草中" if e["status"] == "running" else ""
    if e["report_json"]:
        try:
            report = json.loads(e["report_json"])
            summary = f"建议:{report.get('suggestion','?')} · {report.get('note','')[:60]}"
        except (ValueError, TypeError):
            summary = "报告解析失败"
    return {"id": e["id"], "status": e["status"], "decision": e["decision"],
            "created_at": e["created_at"], "decided_at": e["decided_at"], "summary": summary}


def list_skills_summary(ctx: auth.Ctx) -> list[dict]:
    out = []
    for sd in db.list_skill_defs():
        pub = db.get_published_skill_version(sd["id"])
        card = _skill_def_card(sd)
        card["published_version"] = _version_card(pub) if pub else None
        card["versions_count"] = db.count_versions_for_skill(sd["id"])
        card["evolutions_count"] = db.count_skill_evolutions_for_tenant(sd["id"], ctx.tenant_id)
        bound = DSH_SKILL_AGENT_MAP.get(sd["slug"]) if _dsh_tenant(ctx.tenant_id) else None
        card["bound_agent"] = dict(bound) if bound else None
        out.append(card)
    out.sort(key=lambda c: (0, c["bound_agent"]["code"]) if c.get("bound_agent") else (1, ""))
    return out


def get_skill_detail(skill_id: int, ctx: auth.Ctx) -> Optional[dict]:
    sd = db.get_skill_def(skill_id)
    if sd is None:
        return None
    pub = db.get_published_skill_version(sd["id"])
    versions = db.list_versions_for_skill_visible(sd["id"], ctx.tenant_id)
    evolutions = db.list_skill_evolutions_for_skill(sd["id"], ctx.tenant_id)
    return {
        "skill": _skill_def_card(sd),
        "content_md": pub["content_md"] if pub else None,
        "versions": [_version_card(v) for v in versions],
        "evolutions": [_evolution_summary(e) for e in evolutions],
    }


# --------------------------------------------------------------------------
# 统计读模型（GET /api/skills/stats — 2026-07 图表增量）
#
# 数据诚实口径（红线）：schema 没有 per-skill 调用埋点（见模块 docstring
# 「usage stats 口径」），所以"使用量"是**映射估算**——artifact 落盘行按 type
# 映射到产它的 skill、usage_log kind='pdf' 映射到 pdf-export；映射覆盖不到的
# skill（mermaid-lite 前端渲染不可观测、demo 演示条目无真实能力）在 series
# 里**根本不出现**，前端画空态而不是编数字。口径原文随响应下发
# （mapping_note），前端逐图脚注展示。
# --------------------------------------------------------------------------

STATS_DEFAULT_DAYS = 84
STATS_MAX_DAYS = 366

# artifact.type → 产出它的 skill slug（估算映射，见 STATS_MAPPING_NOTE）。
STATS_ARTIFACT_TYPE_TO_SLUG = {
    "diagram_arch": "arch-diagram-service",
    "diagram_flow": "swimlane-renderer",
    "doc": "doc-persist",
}
STATS_PDF_SLUG = "pdf-export"  # usage_log kind='pdf' → pdf-export

STATS_MAPPING_NOTE = (
    "账单五岗使用本地同步的按日汇总快照，分别统计演示预置、实测派工与其他来源。"
    "今日按本地日期，本周自周一起算，均限所选窗口。其余技能按产物与使用记录映射估算，"
    "同一次生成的多个产物按产物行数分别计数。"
)


def _dsh_tenant(tenant_id):
    return type(tenant_id) is int and tenant_id == 1


def _read_dsh_counts(tenant_id, date_index, week_start, today, series):
    """Merge the allowlisted day/skill aggregates. Never return raw events or trust foreign tenants."""
    if not _dsh_tenant(tenant_id):
        return None
    limit = 2 * 1024 * 1024
    try:
        with open(os.path.join(db.DATA_DIR, "dsh-five-counts.json"), "rb") as stream:
            raw = stream.read(limit + 1)
        if len(raw) > limit:
            return None
        doc = json.loads(raw)
    except (OSError, ValueError, RecursionError):
        return None
    if (not isinstance(doc, dict) or type(doc.get("version")) is not int or doc["version"] != 1
            or not _dsh_tenant(doc.get("tenant")) or not isinstance(doc.get("days"), dict)):
        return None

    kinds = ("seed", "live", "other")
    buckets = {k: {s: dict.fromkeys(kinds, 0) for s in DSH_SKILL_AGENT_MAP}
               for k in ("today", "week", "window")}
    for day, values in doc["days"].items():
        # Membership in the generated ISO date window also rejects future or impossible dates.
        if day not in date_index or not isinstance(values, dict):
            continue
        for slug, counts in values.items():
            if slug not in DSH_SKILL_AGENT_MAP or not isinstance(counts, dict):
                continue
            if not all(type(counts.get(k)) is int and 0 <= counts[k] <= 1_000_000_000 for k in kinds):
                continue
            total = sum(counts[k] for k in kinds)
            if not total:
                continue
            series.setdefault(slug, [0] * len(date_index))[date_index[day]] += total
            for period in ("window", "week", "today"):
                if (period == "week" and day < week_start) or (period == "today" and day != today):
                    continue
                for k in kinds:
                    buckets[period][slug][k] += counts[k]
    split = {period: {k: sum(row[k] for row in per_skill.values()) for k in kinds}
             for period, per_skill in buckets.items()}
    return {**split, "by_skill": buckets["today"], "week_by_skill": buckets["week"],
            "window_by_skill": buckets["window"]}


def _stats_local_date(iso_str) -> Optional[str]:
    """created_at/decided_at → 本地时区 'YYYY-MM-DD'。aware（现役 now_iso /
    种子常量都带 offset）→ astimezone 归本地；naive（历史遗留行）→ 按当时的
    本地墙钟原样取日期；解析失败 → None（该行不进任何桶，不猜）。"""
    if not iso_str:
        return None
    try:
        dt = datetime.fromisoformat(str(iso_str))
    except (ValueError, TypeError):
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone()
    return dt.date().isoformat()


def get_skills_stats(ctx: auth.Ctx, days: int = STATS_DEFAULT_DAYS) -> dict:
    """聚合读模型，一次响应喂饱库级热力图/排行、卡片 sparkline、详情页单
    skill 热力图与构建历程时间线。5 条 SQL（defs / artifacts / pdf usage /
    versions / evolutions），归日与聚合全在 Python 侧。

    - series/daily_total/totals.events|artifacts：**窗口内**（days 天，含今天）
      的每日事件数；仅有数据的 skill 出现在 series。
    - events（构建历程）：skill_version + skill_evolution **全量**（不设窗），
      kind ∈ seeded|version_draft|version_published|evolution_triggered|
      evolution_published|evolution_discarded。种子行 = 每个 skill 的最早
      版本行（含 demo 条目的入库登记）；version_published 的日期优先取把它
      发布出去的 evolution 的 decided_at（真实发布时刻），无则回落 created_at。
    - 租户过滤：artifacts/pdf/evolutions 按 ctx.tenant_id；versions 沿用
      `list_versions_for_skill_visible` 的 draft 掩蔽规则。
    """
    try:
        days = int(days)
    except (TypeError, ValueError):
        days = STATS_DEFAULT_DAYS
    days = max(1, min(days, STATS_MAX_DAYS))
    today = db.now().date()
    today_iso = today.isoformat()
    week_monday_iso = (today - timedelta(days=today.weekday())).isoformat()
    start = today - timedelta(days=days - 1)
    start_iso = start.isoformat()
    # SQL 窗口放宽一天兜时区差，Python 精确归日后窗口外行自然落不进 index。
    since_iso = (start - timedelta(days=1)).isoformat()
    window_dates = [(start + timedelta(days=i)).isoformat() for i in range(days)]
    date_index = {d: i for i, d in enumerate(window_dates)}
    week_indices = [i for i, d in enumerate(window_dates) if d >= week_monday_iso]

    skill_defs = db.list_skill_defs()
    artifact_rows = db.list_artifact_events_for_stats(
        ctx.tenant_id, tuple(STATS_ARTIFACT_TYPE_TO_SLUG.keys()), since_iso)
    pdf_rows = db.list_pdf_usage_events_for_stats(ctx.tenant_id, since_iso)
    version_rows = db.list_skill_version_events_visible(ctx.tenant_id)
    evolution_rows = db.list_skill_evolution_events_for_tenant(ctx.tenant_id)

    series: dict[str, list[int]] = {}
    artifact_counts: dict[str, int] = {}

    def _bump(slug: str, date_str: Optional[str], *, is_artifact: bool) -> None:
        idx = date_index.get(date_str) if date_str else None
        if idx is None:
            return
        if slug not in series:
            series[slug] = [0] * days
        series[slug][idx] += 1
        if is_artifact:
            artifact_counts[slug] = artifact_counts.get(slug, 0) + 1

    for r in artifact_rows:
        _bump(STATS_ARTIFACT_TYPE_TO_SLUG[r["type"]], _stats_local_date(r["created_at"]), is_artifact=True)
    for r in pdf_rows:
        _bump(STATS_PDF_SLUG, _stats_local_date(r["created_at"]), is_artifact=False)
    dsh_sources = _read_dsh_counts(ctx.tenant_id, date_index, week_monday_iso, today_iso, series)

    daily_total = [0] * days
    for values in series.values():
        for i, v in enumerate(values):
            daily_total[i] += v

    # ---- 构建历程事件（全量） ----
    first_version_id: dict[int, int] = {}
    for v in version_rows:  # 已按 (skill_def_id, id) 升序
        first_version_id.setdefault(v["skill_def_id"], v["id"])

    events: list[dict] = []

    def _event(date_str: Optional[str], slug: str, kind: str, label: str) -> None:
        if date_str is None:
            return
        events.append({"date": date_str, "skill_slug": slug, "kind": kind, "label": label})

    versions_count: dict[str, int] = {}
    for v in version_rows:
        versions_count[v["slug"]] = versions_count.get(v["slug"], 0) + 1
        if v["id"] == first_version_id[v["skill_def_id"]]:
            _event(_stats_local_date(v["created_at"]), v["slug"], "seeded", f"v{v['version']} 种子登记")
        elif v["status"] == "draft":
            _event(_stats_local_date(v["created_at"]), v["slug"], "version_draft", f"v{v['version']} 候选起草")
        else:  # published / deprecated —— 都经历过发布
            _event(_stats_local_date(v["published_at"]) or _stats_local_date(v["created_at"]),
                   v["slug"], "version_published", f"v{v['version']} 发布")

    evolutions_count: dict[str, int] = {}
    for e in evolution_rows:
        evolutions_count[e["slug"]] = evolutions_count.get(e["slug"], 0) + 1
        _event(_stats_local_date(e["created_at"]), e["slug"], "evolution_triggered", f"进化 #{e['id']} 触发")
        if e["decision"] == "published":
            _event(_stats_local_date(e["decided_at"]) or _stats_local_date(e["created_at"]),
                   e["slug"], "evolution_published", f"进化 #{e['id']} 候选发布")
        elif e["decision"] == "discarded":
            _event(_stats_local_date(e["decided_at"]) or _stats_local_date(e["created_at"]),
                   e["slug"], "evolution_discarded", f"进化 #{e['id']} 候选放弃")

    events.sort(key=lambda ev: ev["date"])

    def _resolve_bound_agent(slug: str) -> Optional[dict]:
        if _dsh_tenant(ctx.tenant_id) and slug in DSH_SKILL_AGENT_MAP:
            return dict(DSH_SKILL_AGENT_MAP[slug])
        return None

    name_by_slug: dict[str, str] = {}
    totals = {}
    for sd in skill_defs:
        slug = sd["slug"]
        name_by_slug[slug] = sd["name"]
        vals = series.get(slug)
        totals[slug] = {
            "events": sum(vals) if vals else 0,
            "artifacts": artifact_counts.get(slug, 0),
            "versions": versions_count.get(slug, 0),
            "evolutions": evolutions_count.get(slug, 0),
            "today_calls": vals[-1] if (vals and window_dates[-1] == today_iso) else 0,
            "week_calls": sum(vals[i] for i in week_indices) if vals else 0,
            "bound_agent": _resolve_bound_agent(slug),
        }
    for slug, vals in series.items():
        if slug not in totals:
            totals[slug] = {
                "events": sum(vals),
                "artifacts": artifact_counts.get(slug, 0),
                "versions": versions_count.get(slug, 0),
                "evolutions": evolutions_count.get(slug, 0),
                "today_calls": vals[-1] if (vals and window_dates[-1] == today_iso) else 0,
                "week_calls": sum(vals[i] for i in week_indices) if vals else 0,
                "bound_agent": _resolve_bound_agent(slug),
            }

    dsh_slugs = [slug for slug in DSH_SKILL_AGENT_MAP if slug in name_by_slug] if _dsh_tenant(ctx.tenant_id) else []
    dsh_week_total = sum(totals.get(s, {}).get("week_calls", 0) for s in dsh_slugs)
    dsh_today_total = sum(totals.get(s, {}).get("today_calls", 0) for s in dsh_slugs)

    hotspot_skill: Optional[str] = None
    hotspot_today = 0
    if dsh_slugs:
        best_slug = max(
            dsh_slugs,
            key=lambda s: (
                totals.get(s, {}).get("today_calls", 0),
                totals.get(s, {}).get("week_calls", 0),
                totals.get(s, {}).get("events", 0),
            ),
        )
        best_stat = totals.get(best_slug, {})
        if (best_stat.get("today_calls", 0) > 0
                or best_stat.get("week_calls", 0) > 0
                or best_stat.get("events", 0) > 0):
            code = DSH_SKILL_AGENT_MAP[best_slug]["code"]
            raw_name = (name_by_slug.get(best_slug) or DSH_SKILL_AGENT_MAP[best_slug]["name"]).removeprefix(code + " ")
            hotspot_skill = raw_name if raw_name.startswith(f"[{code}]") else f"[{code}] {raw_name}"
            hotspot_today = best_stat.get("today_calls", 0)

    dsh_summary = {
        "week_total": dsh_week_total,
        "today_total": dsh_today_total,
        "hotspot_skill": hotspot_skill,
        "hotspot_today": hotspot_today,
    }

    return {
        "days": days,
        "start": start_iso,
        "skills": [{"slug": sd["slug"], "name": sd["name"], "kind": sd["kind"], "origin": sd["origin"]}
                    for sd in skill_defs],
        "series": series,
        "daily_total": daily_total,
        "totals": totals,
        "dsh_summary": dsh_summary,
        "dsh_sources": dsh_sources,
        "dsh_counts_status": ("unavailable" if dsh_sources is None else "snapshot") if dsh_slugs else "not_applicable",
        "events": events,
        "mapping_note": ("五岗快照暂不可用，计数待同步。" if dsh_slugs and dsh_sources is None else STATS_MAPPING_NOTE),
    }


# --------------------------------------------------------------------------
# T3 · evolution — shared helpers
# --------------------------------------------------------------------------

def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


PROMPT_TEMPLATE_FENCE_RE = re.compile(r"```prompt-template\n(.*?)\n```", re.DOTALL)


def extract_prompt_template(content_md: str) -> Optional[str]:
    m = PROMPT_TEMPLATE_FENCE_RE.search(content_md or "")
    return m.group(1) if m else None


def _skill_usage_stats(sd, tenant_id: int) -> dict:
    stats = {
        "versions_count": db.count_versions_for_skill(sd["id"]),
        "evolutions_count": db.count_skill_evolutions_for_tenant(sd["id"], tenant_id),
    }
    month = db.now().strftime("%Y-%m")
    totals = db.usage_totals_for_tenant_month(tenant_id, month)
    if sd["kind"] == "diagram":
        stats["diagram_usage_this_month_tenant_wide"] = totals["diagrams"]
        stats["note"] = "diagram 计数为本租户当月全部 3 种图型合计（usage_log 未按子类型细分）"
    elif sd["kind"] == "doc":
        stats["pipeline_runs_this_month_tenant_wide"] = totals["runs"]
        stats["note"] = "runs 计数为本租户当月 Live Pipeline 运行次数（doc 类 skill 的近似活跃度信号）"
    return stats


# --------------------------------------------------------------------------
# T3.1 · draft candidate content_md
# --------------------------------------------------------------------------

_DRAFT_SYSTEM = (
    "你是 Skill 文档迭代起草器。任务：基于一个 Skill 的当前已发布使用说明文档与其调用统计，"
    "起草一份改进后的候选版本，保持原有 Markdown 结构（章节标题、围栏代码块标记不变），"
    "只在内容层面做改进（更准确 / 更清晰 / 依据统计数据调整重点）。若文档含 ```prompt-template "
    "围栏代码块，你的改进应重点体现在这段——这是该 Skill 实际使用的生成模板，是本次迭代最值得"
    "优化的部分，修改后仍必须是一段完整、可直接当作 LLM system prompt 使用的文本。只输出完整 "
    "Markdown 正文，不要额外解释文字，不要用代码块围栏包裹整个输出。"
)


def _draft_prompt(skill_name: str, published_md: str, stats: dict) -> str:
    return (
        f"Skill：{skill_name}\n"
        f"使用统计：{json.dumps(stats, ensure_ascii=False)}\n\n"
        f"当前已发布版本正文：\n{published_md}\n\n"
        "请输出改进后的完整候选版本正文（从第一行 `# 标题` 开始）。"
    )


def _fake_draft_content(published_md: str) -> str:
    marker = "\n\n<!-- 进化候选 v(fake)：确定性草稿标记，仅用于冒烟自检，不代表真实模型改写 -->"
    return published_md.rstrip() + marker


class DraftError(RuntimeError):
    """非 FAKE 模式下起草失败（LLM 调用异常 / 返回空）——评审修复 P1-1：不再
    静默降级成 fake 草稿（那会把"确定性标记版"当真实候选送进实验与人工裁定，
    实验平局还可能被误判可发布），而是让 evolve 流以 SSE error 显式终止。"""


async def _draft_candidate(skill_name: str, published_md: str, stats: dict, tenant_slug: str) -> str:
    if agents_service.FAKE:
        return _fake_draft_content(published_md)
    try:
        prompt = _draft_prompt(skill_name, published_md, stats)
        raw = await chat_complete(prompt, system=_DRAFT_SYSTEM, model=agents_service.MODEL_PLANNER,
                                   temperature=0.4, max_tokens=3000, tenant_slug=tenant_slug)
    except Exception as exc:
        raise DraftError(f"起草 LLM 调用失败：{type(exc).__name__}: {exc}") from exc
    content = raw.strip()
    if not content:
        raise DraftError("起草 LLM 返回空内容，本次进化终止（不降级为 fake 草稿）")
    return content


# --------------------------------------------------------------------------
# T3.2 · sandbox experiment — diagram-kind (裁判是程序：真实产 spec→预检→渲染)
# --------------------------------------------------------------------------

DIAGRAM_SKILL_ADAPTERS = {
    "arch-diagram-service": {"diagram_kind": "business_arch", "render_kind": "arch"},
    "swimlane-renderer": {"diagram_kind": "process_swimlane", "render_kind": "swimlane"},
}

# 8 例固定样本，简→繁梯度；内容对架构型（业务/产品）与流程型（泳道）都是
# 合理的输入（既能读出层次，也能读出角色间的活动流转），因为两类 diagram
# skill 共用同一份样本集（Doc D FR-D4："diagram 类 skill = 用固定 8 例样本集"，
# 未按子类型再拆一份）。
DIAGRAM_EVAL_SAMPLES = [
    {"id": "d1", "label": "单店预约系统", "text": "一个理发店预约系统：顾客选时段下单预约，商家查看当日预约列表、接受/取消预约。"},
    {"id": "d2", "label": "个人博客", "text": "一个个人博客：作者撰写发布文章，读者浏览评论，需要对象存储放配图。"},
    {"id": "d3", "label": "工单管理系统", "text": "客服工单系统：客户提交工单，客服受理分派，处理完成后客户确认关闭，涉及升级与超时提醒。"},
    {"id": "d4", "label": "单店铺电商", "text": "单店铺电商：商品浏览、购物车、下单结算、库存扣减，支付走第三方网关回调，后台商品/订单管理。"},
    {"id": "d5", "label": "请假审批流程", "text": "企业请假审批：员工提交请假申请，直属主管审批，超过3天需 HR 复核，通过后同步考勤系统，驳回则打回员工修改。"},
    {"id": "d6", "label": "多商户市场平台", "text": "多商户电商市场：商户入驻上架，买家跨店下单，平台统一收单再按商户结算分账，涉及商户中心/买家端/运营后台三个前端面。"},
    {"id": "d7", "label": "报销审批流程", "text": "报销流程：员工提交报销单，主管审批，金额超阈值转财务复核，财务打款后归档；任一环节驳回则退回申请人补充材料重新提交。"},
    {"id": "d8", "label": "供应链协同平台", "text": "跨企业供应链协同：供应商发货、仓库收货质检、生产计划排产、销售订单履约四方协同，涉及多级审批与异常升级路径。"},
]

# Doc D FR-D4 原文写的是 pass@1/pass@3；本次落地任务书（CC 直接下达的执行简报）
# 明确改为 pass@1/pass@2，理由是 8 样本×2 侧的真实模式成本已经不低，进化实验
# 用比生产管线（MAX_ATTEMPTS=3）更紧的 2 次重试预算封顶——按任务书口径实现，
# 与 Doc D 原文的差异见任务汇报「契约/设计偏差」。
EXPERIMENT_MAX_ATTEMPTS = 2


async def _gen_and_check(diagram_kind: str, render_kind: str, sample: dict, prompt_override: str) -> tuple[bool, bool, int]:
    """Runs the real production spec-gen -> validate -> render --check loop
    for one sample against one prompt variant, up to `EXPERIMENT_MAX_ATTEMPTS`
    tries. Returns (pass_at_1, pass_at_2, attempts_used)."""
    feedback = ""
    pass1 = False
    passed = False
    attempts = 0
    for attempt in range(1, EXPERIMENT_MAX_ATTEMPTS + 1):
        attempts = attempt
        try:
            if diagram_kind == "process_swimlane":
                spec = await diagram_service.get_swimlane_spec(
                    sample["text"], sample["label"], feedback, system_prompt_override=prompt_override)
            else:
                spec = await diagram_service.get_arch_spec(
                    diagram_kind, sample["text"], sample["label"], feedback, system_prompt_override=prompt_override)
        except Exception as exc:
            feedback = f"spec 生成/解析失败：{exc}"
            continue

        problems = diagram_service.validate_spec_for_kind(diagram_kind, spec)
        if problems:
            feedback = "；".join(problems)
            continue

        outdir = tempfile.mkdtemp(prefix="skill-evo-")
        try:
            spec_path = os.path.join(outdir, "spec.json")

            def _write():
                with open(spec_path, "w", encoding="utf-8") as f:
                    json.dump(spec, f, ensure_ascii=False)

            await asyncio.to_thread(_write)
            report = await asyncio.to_thread(diagram_service.run_render, spec_path, outdir, "diagram", kind=render_kind)
            ok = bool(report.get("ok"))
            if ok:
                if attempt == 1:
                    pass1 = True
                passed = True
                break
            feedback = "；".join(diagram_service.report_failures(report))
        except Exception as exc:
            feedback = f"渲染子进程失败：{exc}"
        finally:
            await asyncio.to_thread(shutil.rmtree, outdir, True)
    return pass1, passed, attempts


async def _run_diagram_experiment(diagram_kind: str, render_kind: str, base_prompt: str,
                                   candidate_prompt: str) -> AsyncIterator[tuple[str, dict]]:
    """Async generator yielding ('exp_line', {...}) progress events per
    sample-per-side, then a final ('summary', {...}) with baseline/candidate
    pass@1/pass@2 stats + per-sample detail."""
    baseline_pass1 = baseline_pass2 = candidate_pass1 = candidate_pass2 = 0
    samples_detail = []
    # exp_line 事件契约（评审修复 P0-1）：前端（prototype/skill-library.jsx
    # applyEvolveEvent）只消费 mark/text/ok 三键——text 是渲染的行文本、ok 决定
    # 红绿着色。此前只发 sample/label/side/pass/... → 行文本空白 + 全红。这里
    # 补发 text（`[基线|候选] {label}`，side 转中文）与 ok（=pass 布尔），原有
    # 字段全部保留（超集兼容，不破坏已有消费方/测试）。
    for sample in DIAGRAM_EVAL_SAMPLES:
        b_pass1, b_pass2, b_attempts = await _gen_and_check(diagram_kind, render_kind, sample, base_prompt)
        yield ("exp_line", {"sample": sample["id"], "label": sample["label"], "side": "baseline",
                             "pass": b_pass2, "attempts": b_attempts, "mark": "✓" if b_pass2 else "✗",
                             "text": f"[基线] {sample['label']}", "ok": bool(b_pass2)})
        c_pass1, c_pass2, c_attempts = await _gen_and_check(diagram_kind, render_kind, sample, candidate_prompt)
        yield ("exp_line", {"sample": sample["id"], "label": sample["label"], "side": "candidate",
                             "pass": c_pass2, "attempts": c_attempts, "mark": "✓" if c_pass2 else "✗",
                             "text": f"[候选] {sample['label']}", "ok": bool(c_pass2)})
        baseline_pass1 += int(b_pass1)
        baseline_pass2 += int(b_pass2)
        candidate_pass1 += int(c_pass1)
        candidate_pass2 += int(c_pass2)
        samples_detail.append({
            "id": sample["id"], "label": sample["label"],
            "baseline": {"pass_at_1": b_pass1, "pass_at_2": b_pass2, "attempts": b_attempts},
            "candidate": {"pass_at_1": c_pass1, "pass_at_2": c_pass2, "attempts": c_attempts},
        })

    n = len(DIAGRAM_EVAL_SAMPLES)
    baseline_stats = {"pass_at_1": baseline_pass1, "pass_at_1_rate": round(baseline_pass1 / n, 3),
                       "pass_at_2": baseline_pass2, "pass_at_2_rate": round(baseline_pass2 / n, 3)}
    candidate_stats = {"pass_at_1": candidate_pass1, "pass_at_1_rate": round(candidate_pass1 / n, 3),
                        "pass_at_2": candidate_pass2, "pass_at_2_rate": round(candidate_pass2 / n, 3)}
    # 评审修复 P1-1：pass@1/pass@2 双双平局 → discard（原实现平局判 publish，
    # 会把"没有任何可测得改进"的候选默认推向发布建议）。仅当 pass@2 严格更优，
    # 或 pass@2 持平且 pass@1 严格更优，才建议 publish。
    suggestion = "publish" if (
        candidate_stats["pass_at_2_rate"] > baseline_stats["pass_at_2_rate"]
        or (candidate_stats["pass_at_2_rate"] == baseline_stats["pass_at_2_rate"]
            and candidate_stats["pass_at_1_rate"] > baseline_stats["pass_at_1_rate"])
    ) else "discard"
    note = (f"真实模式进化对 diagram 类 = {n} 样本×2 侧×LLM 产 spec ≈ {n * 2} 次基础调用"
            f"（含重试最多 {n * 2 * EXPERIMENT_MAX_ATTEMPTS} 次，EXPERIMENT_MAX_ATTEMPTS="
            f"{EXPERIMENT_MAX_ATTEMPTS}，比生产管线 MAX_ATTEMPTS=3 更紧以控成本）。"
            "fake 模式下基线与候选使用完全相同的 canned spec（跳过 LLM），pass 率天然相等，"
            "按平局规则建议 discard——只验证渲染 --check 链路本身。")
    yield ("summary", {"baseline": baseline_stats, "candidate": candidate_stats, "samples": samples_detail,
                        "suggestion": suggestion, "note": note})


# --------------------------------------------------------------------------
# T3.2 · sandbox experiment — doc-kind (结构检查 + 软评审"仅供参考")
# --------------------------------------------------------------------------

_DOC_REVIEW_SYSTEM = (
    "你是 Skill 文档质量评审器。任务：比较一份 Skill 使用说明文档的基线版本与候选版本，"
    "只输出 JSON：{\"score\": 整数1-10, \"note\": \"不超过80字的中文评语\"}。只输出 JSON 本身，"
    "不要代码块围栏。"
)


def _doc_structural_check(base_md: str, candidate_md: str) -> dict:
    def _h2s(md: str) -> list[str]:
        return re.findall(r"^## (.+)$", md or "", flags=re.MULTILINE)

    base_h2 = _h2s(base_md)
    cand_h2 = _h2s(candidate_md)
    has_h1 = bool(re.search(r"^# \S", candidate_md or "", flags=re.MULTILINE))
    missing = [h for h in base_h2 if h not in cand_h2]
    ok = has_h1 and not missing and bool((candidate_md or "").strip())
    return {"ok": ok, "has_h1": has_h1, "base_sections": base_h2, "candidate_sections": cand_h2,
            "missing_sections": missing}


async def _doc_soft_review(base_md: str, candidate_md: str, tenant_slug: str) -> dict:
    if agents_service.FAKE:
        return {"score": 7, "note": "fake 模式固定评分（软评审仅供参考，不代表真实质量判断）。"}
    try:
        prompt = (f"基线版本：\n{base_md[:2000]}\n\n候选版本：\n{candidate_md[:2000]}\n\n"
                  "请评审候选版本相对基线的改进程度。")
        raw = await chat_complete(prompt, system=_DOC_REVIEW_SYSTEM, model=agents_service.MODEL_PLANNER,
                                   temperature=0.3, max_tokens=300, tenant_slug=tenant_slug)
        report = extract_json(raw)
        score = int(report.get("score", 5))
        note = str(report.get("note", ""))
        return {"score": max(1, min(10, score)), "note": f"{note}（软评审仅供参考）"}
    except Exception:
        return {"score": 5, "note": "评审解析失败，采用中性基线评分（软评审仅供参考）。"}


async def _run_doc_experiment(base_md: str, candidate_md: str, tenant_slug: str) -> dict:
    structural = _doc_structural_check(base_md, candidate_md)
    review = await _doc_soft_review(base_md, candidate_md, tenant_slug)
    suggestion = "publish" if (structural["ok"] and review["score"] >= 6) else "discard"
    note = ("结构检查为确定性判据（章节完整性）；LLM 软评审分数仅供参考，不单独构成发布依据。"
            f"软评审：{review['note']}")
    return {"structural": structural, "soft_review": review, "suggestion": suggestion, "note": note}


# --------------------------------------------------------------------------
# T3 · main SSE generator — consumed directly by the FastAPI route.
# --------------------------------------------------------------------------

def evolution_conflict(skill_id: int, ctx: auth.Ctx) -> Optional[dict]:
    """评审修复 P1-5（并发闸）：同 skill 本租户已有 running（实验进行中）或
    done+pending（待人工裁定）的 evolution 时，不允许再起一轮——否则两路并发
    起草会按同一个 versions_count 抢同一个 `-cand{n}` 版本号，且 UI 上出现两
    个互相踩踏的待裁定候选。路由在建 SSE 流之前调用本函数，命中则直接回
    HTTP 409（SSE 流一旦开建，状态码就锁死 200 了）。失败收敛行
    （status='failed'，见 db._converge_zombie_skill_evolutions）不算 in
    progress，否则一次进程崩溃会把该 skill 的进化永久卡死。"""
    sd = db.get_skill_def(skill_id)
    if sd is None:
        return None  # 不存在 → 交给流内既有的 404 语义 error 事件，不在这里泄露判断
    if db.has_evolution_in_progress(sd["id"], ctx.tenant_id):
        return {"error": "evolution_in_progress",
                "message": "该 skill 已有进行中或待裁定的进化，请先裁定（发布/放弃）或等待其完成"}
    return None


async def evolve_skill_stream(skill_id: int, ctx: auth.Ctx) -> AsyncIterator[str]:
    sd = db.get_skill_def(skill_id)
    if sd is None:
        yield _sse({"type": "error", "message": f"skill {skill_id} 不存在"})
        return
    if sd["kind"] not in EVOLVABLE_KINDS:
        yield _sse({"type": "error", "message": f"kind='{sd['kind']}' 的 skill 不支持进化"
                                                  "（demo 条目是演示占位，没有真实能力可迭代）"})
        return
    base_version = await asyncio.to_thread(db.get_published_skill_version, sd["id"])
    if base_version is None:
        yield _sse({"type": "error", "message": "该 skill 尚无已发布版本，无法起草候选"})
        return
    # 评审修复 P1-1：非 FAKE 且无 key → 显式 error 终止，而不是起草阶段静默
    # 降级 fake 草稿（口径对齐 diagram_service.generate_diagram_stream 的同名闸）。
    if not agents_service.FAKE and not has_api_key(ctx.tenant_slug):
        yield _sse({"type": "error", "message": "DEEPSEEK_API_KEY 未配置，无法调用起草模型（非 FAKE 模式不做降级）"})
        return

    yield _sse({"type": "status", "step": 1, "text": "分析现版…"})
    stats = await asyncio.to_thread(_skill_usage_stats, sd, ctx.tenant_id)

    yield _sse({"type": "status", "step": 2, "text": "起草候选…"})
    try:
        candidate_md = await _draft_candidate(sd["name"], base_version["content_md"], stats, ctx.tenant_slug)
    except DraftError as exc:
        # 此时还未插入任何 skill_version/skill_evolution 行——干净终止，不留孤儿。
        yield _sse({"type": "error", "message": str(exc)})
        return
    for i in range(0, len(candidate_md), 400):
        yield _sse({"type": "draft_delta", "delta": candidate_md[i:i + 400]})

    def _insert_candidate() -> int:
        existing_n = db.count_versions_for_skill(sd["id"])
        next_version = f"{base_version['version']}-cand{existing_n}"
        try:
            return db.insert_skill_version(skill_def_id=sd["id"], version=next_version, status="draft",
                                            content_md=candidate_md, changelog="AI 起草候选（待人工裁定）")
        except sqlite3.IntegrityError:
            # 评审修复 P1-5：撞 (skill_def_id,version) 唯一索引 = 并发窗口内另
            # 一路 evolve 抢先占了同一个 -cand{n} 号（入口 409 闸之后仍有起草期
            # 的竞态窗口）→ 兜底重拼 -cand{n+1} 重试一次；再撞则如实抛错。
            return db.insert_skill_version(skill_def_id=sd["id"], version=f"{base_version['version']}-cand{existing_n + 1}",
                                            status="draft", content_md=candidate_md,
                                            changelog="AI 起草候选（待人工裁定）")

    candidate_version_id = await asyncio.to_thread(_insert_candidate)
    evolution_id = await asyncio.to_thread(
        db.insert_skill_evolution, tenant_id=ctx.tenant_id, skill_def_id=sd["id"],
        base_version_id=base_version["id"], candidate_version_id=candidate_version_id, status="running",
    )

    yield _sse({"type": "status", "step": 3, "text": "沙盒实验…"})

    if sd["kind"] == "diagram":
        adapter = DIAGRAM_SKILL_ADAPTERS.get(sd["slug"])
        candidate_prompt = extract_prompt_template(candidate_md)
        if adapter is None:
            report = {"suggestion": "discard", "note": f"未知的 diagram skill slug '{sd['slug']}'，无适配实验样本，建议放弃候选。"}
        elif candidate_prompt is None:
            # 评审修复 P1-1：候选丢失 ```prompt-template 围栏 = 丢了该 skill 实际
            # 使用的生成模板。原实现静默回退基线 prompt 做"自我对照"实验（必然
            # 平局），现在直接判 discard 并说明原因，不进沙盒。
            report = {"suggestion": "discard",
                      "note": "候选缺 ```prompt-template 围栏（该 skill 实际使用的生成模板），结构性缺陷，不进沙盒实验，建议放弃候选。"}
        else:
            base_prompt = extract_prompt_template(base_version["content_md"]) or ""
            report = None
            async for kind, payload in _run_diagram_experiment(
                    adapter["diagram_kind"], adapter["render_kind"], base_prompt, candidate_prompt):
                if kind == "exp_line":
                    yield _sse({"type": "exp_line", **payload})
                else:
                    report = payload
            if report is None:
                report = {"suggestion": "discard", "note": "实验未产出结果，建议放弃候选。"}
    else:
        report = await _run_doc_experiment(base_version["content_md"], candidate_md, ctx.tenant_slug)
        # text/ok 两键同 diagram 侧 exp_line 的 P0-1 契约（doc 类没有基线/候选
        # 双侧对跑，text 就是检查项名称本身）。
        yield _sse({"type": "exp_line", "sample": "structural_check", "label": "结构完整性检查",
                    "pass": report["structural"]["ok"], "mark": "✓" if report["structural"]["ok"] else "✗",
                    "text": "结构完整性检查", "ok": bool(report["structural"]["ok"])})
        yield _sse({"type": "exp_line", "sample": "soft_review", "label": "LLM 软评审（仅供参考）",
                    "pass": report["soft_review"]["score"] >= 6, "mark": f"{report['soft_review']['score']}/10",
                    "text": "LLM 软评审（仅供参考）", "ok": report["soft_review"]["score"] >= 6})

    yield _sse({"type": "status", "step": 4, "text": "出具报告…"})
    report_json = json.dumps(report, ensure_ascii=False)

    def _finalize() -> str:
        db.update_skill_evolution_status(evolution_id, status="done", report_json=report_json)
        report_md = _render_report_md(sd, base_version, report)
        path = os.path.join(db.DATA_DIR, "skills", sd["slug"], f"evolution-{evolution_id}-report.md")
        db.write_file(path, report_md)
        return path

    report_path = await asyncio.to_thread(_finalize)

    snapshot = json.dumps({"skill_slug": sd["slug"], "evolution_id": evolution_id,
                            "suggestion": report.get("suggestion")}, ensure_ascii=False)
    await asyncio.to_thread(db.insert_audit_log, tenant_id=ctx.tenant_id, actor_id=ctx.user_id,
                             action="skill_evolve", agent_snapshot=snapshot)

    yield _sse({"type": "report", **report, "report_path": report_path})
    yield _sse({"type": "done", "evolution_id": evolution_id})


def _render_report_md(sd, base_version, report: dict) -> str:
    lines = [f"# Skill 进化报告 · {sd['name']}（{sd['slug']}）", "",
             f"基线版本：{base_version['version']}", f"建议：{report.get('suggestion')}", "",
             "## 报告详情", "```json", json.dumps(report, ensure_ascii=False, indent=2), "```"]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# T3.4 · human decision gate
# --------------------------------------------------------------------------

def decide_evolution(evolution_id: int, decision: str, ctx: auth.Ctx) -> tuple[int, dict]:
    """Pure sync — cheap sqlite ops, called via asyncio.to_thread from the
    route. Returns (http_status, body).

    评审修复三则：
    - P1-3：只有 status='done' 的 evolution 可裁定——running（实验还没跑完，
      报告未出）与 failed（进程重启收敛的僵尸行，见
      db._converge_zombie_skill_evolutions）一律 409 not_ready，不允许对着
      半成品/尸体点"发布"。
    - P1-2（TOCTOU）：下面的先读后判只是快速失败的礼貌检查，真正的裁定权在
      `db.decide_skill_evolution` 的原子 `UPDATE ... WHERE decision='pending'`
      —— 两个并发 decide 只有一个能改到行（rowcount=1），输家拿 409
      already_decided，不再出现"双发布/先发布后放弃都成功"的竞态。
    - P2-8：publish 路径的版本翻转（deprecate 旧 published + publish 候选）与
      decision 落库合并进同一个 sqlite 事务（见 db.decide_skill_evolution），
      不存在"decision 已写、版本翻转没做"的中间态。
    """
    if decision not in ("publish", "discard"):
        return 400, {"error": "invalid_decision"}
    ev = db.get_skill_evolution(evolution_id)
    if ev is None or ev["tenant_id"] != ctx.tenant_id:
        return 404, {"error": "not_found"}
    if ev["status"] != "done":
        return 409, {"error": "not_ready", "status": ev["status"]}
    if ev["decision"] != "pending":
        return 409, {"error": "already_decided", "decision": ev["decision"]}

    sd = db.get_skill_def(ev["skill_def_id"])
    if decision == "publish":
        claimed = db.decide_skill_evolution(evolution_id, "published",
                                             publish_candidate_version_id=ev["candidate_version_id"])
        action = "skill_publish"
    else:
        # discard = 候选 draft 留在 status='draft'（永不发布），"留痕" 靠
        # skill_evolution.decision='discarded' 本身 + 下面这条审计日志——
        # skill_version 的三态枚举（draft/published/deprecated）里没有专门的
        # "discarded" 状态，不新造第四态，见 db.py SCHEMA 注释。
        claimed = db.decide_skill_evolution(evolution_id, "discarded")
        action = "skill_discard"

    if not claimed:
        # 原子 UPDATE 没抢到行：另一个并发 decide 在本函数开头的读取之后、这里
        # 之前已经裁定过了。回读拿到实际生效的 decision 一并返回。
        fresh = db.get_skill_evolution(evolution_id)
        return 409, {"error": "already_decided", "decision": fresh["decision"] if fresh else None}

    snapshot = json.dumps({"skill_slug": sd["slug"] if sd else None, "evolution_id": evolution_id,
                            "candidate_version_id": ev["candidate_version_id"]}, ensure_ascii=False)
    db.insert_audit_log(tenant_id=ctx.tenant_id, actor_id=ctx.user_id, action=action,
                         agent_snapshot=snapshot)

    return 200, {"evolution_id": evolution_id, "decision": decision}
