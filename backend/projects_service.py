"""FR-A6 · Pipeline run -> Project conversion + read models for the
Projects view and dashboard (Doc B §7 `Project`/`PipelineRun` tables,
already created by `db.SCHEMA` in M1).

`status`/`stage` are derived dynamically from each project's runs rather
than driven by a stored state machine. Doc B's mock UI has four project
states (进行中/排队暂停/需关注/已完成) but this milestone only wires up the
two that are mechanically derivable from `PipelineRun.status` today (a run
is either not-yet-done, or cleanly `done` — see Doc B FR-A6: "Project 状态
四态沿用 mock...本期仅'进行中/已完成'会真实出现，其余留状态机"). No code
path in this module ever produces "排队暂停"/"需关注" — those values are
reserved, not reachable, by design this milestone.

`stage` (需求分析/PRD/原型/完成) has the same limitation one level deeper:
`pipeline_run` only ever persists a coarse status (running/done/error),
never *which* of the three SSE stages (req/prd/proto) is currently in
flight — the `doc` Artifact is written once, after all three stages finish
(see `app.py:run_pipeline`'s `_persist`). So a not-yet-done run is always
reported at the earliest stage label ("需求分析"); this is a documented
simplification given the actual data shape, not a bug.
"""
from __future__ import annotations

from datetime import datetime, timedelta
from typing import Optional

from . import artifact_util, db

DEFAULT_PRIORITY = "P1"
DEFAULT_OWNER = "owner"


def convert_run_to_project(run_id: int, name: Optional[str], ctx) -> tuple[int, dict]:
    """Idempotent: a run already attached to a project returns that project
    (200) instead of creating a duplicate.

    FR-B4 T1.5 tenant isolation: a run belonging to another tenant is
    reported as `not_found`, same masking pattern used elsewhere (agent
    delete, arch-diagram) — cross-tenant existence is never confirmed."""
    run = db.get_pipeline_run(run_id)
    if run is None or run["tenant_id"] != ctx.tenant_id:
        return 404, {"error": "not_found"}
    if run["project_id"]:
        existing = db.get_project(run["project_id"])
        if existing is not None:
            return 200, _project_detail(existing)
    project_name = (name or "").strip() or artifact_util.truncate_label(run["idea_text"])
    project_id = db.insert_project(tenant_id=ctx.tenant_id, name=project_name,
                                    status="进行中", owner_id=ctx.user_id)
    db.set_run_project(run_id, project_id)
    project = db.get_project(project_id)
    return 200, _project_detail(project)


def _stage_for_run(run) -> str:
    if run is None:
        return "需求分析"
    if run["status"] == "done":
        return "完成"
    return "需求分析"  # running/error 均落在最早阶段 —— 无持久化的段内进度可用，见模块 docstring


def _progress_and_status(runs: list) -> tuple[int, str]:
    total = len(runs)
    if total == 0:
        return 0, "进行中"
    done_n = sum(1 for r in runs if r["status"] == "done")
    progress = round(done_n / total * 100)
    status = "已完成" if done_n == total else "进行中"
    return progress, status


def _project_card(project) -> dict:
    runs = db.list_runs_for_project(project["id"])  # id DESC -> runs[0] 是最新一次
    run_ids = [r["id"] for r in runs]
    artifact_count = db.count_artifacts_for_runs(run_ids)
    progress, status = _progress_and_status(runs)
    latest_run = runs[0] if runs else None
    updated_at = project["created_at"]
    if latest_run is not None:
        updated_at = latest_run["finished_at"] or latest_run["started_at"]
    return {
        "id": project["id"],
        "name": project["name"],
        "status": status,
        "owner": DEFAULT_OWNER,
        "priority": DEFAULT_PRIORITY,
        "progress": progress,
        "stage": _stage_for_run(latest_run),
        "skill_calls": artifact_count,
        "updated_at": updated_at,
        "artifact_count": artifact_count,
        "run_count": len(runs),
    }


def list_project_cards(tenant_id: int) -> list[dict]:
    return [_project_card(p) for p in db.list_projects(tenant_id)]


def _project_detail(project) -> dict:
    card = _project_card(project)
    # N+1 query pattern (list_runs_for_project, then list_artifacts_for_run
    # per run) — matches the pre-existing GET /api/runs precedent in app.py
    # (same shape: one run query, N artifact queries). "query 一次带出"
    # (Doc B AC) is satisfied at the API-response level (one HTTP call
    # returns everything nested); it does not require a single SQL
    # statement, and this dataset is small at M3 scale.
    runs = db.list_runs_for_project(project["id"])
    run_list = []
    for r in runs:
        arts = db.list_artifacts_for_run(r["id"])
        run_list.append({
            "id": r["id"], "idea_text": r["idea_text"], "status": r["status"],
            "started_at": r["started_at"], "finished_at": r["finished_at"],
            "artifacts": [{"id": a["id"], "type": a["type"], "filename": a["filename"],
                           "version": a["version"], "size": a["size"]} for a in arts],
        })
    card["runs"] = run_list
    return card


def get_project_detail(project_id: int, tenant_id: int) -> Optional[dict]:
    """FR-B4 T1.5: cross-tenant project lookup returns None (→ route's
    existing 404), same masking pattern as the rest of this iteration's
    isolation checks."""
    project = db.get_project(project_id)
    if project is None or project["tenant_id"] != tenant_id:
        return None
    return _project_detail(project)


def dashboard_summary(tenant_id: int) -> dict:
    projects = db.list_projects(tenant_id)
    active = 0
    done_week = 0
    # Aware-vs-aware comparison（2026-07-12 时区修复）：db.now() 带真实系统
    # 时区偏移，落库时间戳同样带真实偏移（db.now_iso()），直接比较即偏移安
    # 全——不再 .replace(tzinfo=None) 裸剥偏移（那在旧的假 +08:00 数据上是
    # 权宜之计，在诚实偏移的数据上反而会引入最多数小时的比较误差）。
    week_ago = db.now() - timedelta(days=7)
    for p in projects:
        runs = db.list_runs_for_project(p["id"])
        _progress, status = _progress_and_status(runs)
        if status == "已完成":
            latest_run = runs[0] if runs else None
            ts_raw = (latest_run["finished_at"] or latest_run["started_at"]) if latest_run else None
            ts = None
            if ts_raw:
                try:
                    ts = datetime.fromisoformat(ts_raw)
                    if ts.tzinfo is None:
                        # 防御：万一遇到无偏移的旧格式串，按系统本地时区解读
                        # （astimezone() 对 naive datetime 的既定语义），保证
                        # 后面 aware-aware 比较不抛 TypeError。
                        ts = ts.astimezone()
                except ValueError:
                    ts = None
            if ts is not None and ts >= week_ago:
                done_week += 1
        else:
            active += 1

    avg_seconds = db.avg_run_duration_seconds(tenant_id) or 0
    recent = [
        {"id": r["id"], "idea_text": r["idea_text"], "status": r["status"], "started_at": r["started_at"]}
        for r in db.list_recent_runs(tenant_id, limit=5)
    ]
    return {
        # "attention" 固定 0 —— 对应 status "需关注" 这一档本期没有任何写入路径
        # 会产生它（见模块 docstring），不是漏算，是尚未实现该状态机分支。
        "projects": {"active": active, "attention": 0, "done_week": done_week},
        "avg_run_seconds": round(avg_seconds, 1),
        "artifact_total": db.count_artifacts(tenant_id),
        "agent_total": db.count_agent_defs_for_tenant(tenant_id),
        "recent_runs": recent,
    }
