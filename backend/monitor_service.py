"""FR-D2 · Console 运行监控台后端聚合 — `GET /api/monitor`.

Replaces the DEMO_SCRIPT-scripted Console view (Doc A §3.2 technical debt,
explicitly deferred in Doc B principle 3, now paid down by this domain)
with a single aggregated read of real tenant-scoped state: the currently-
running run (if any), a recent-runs timeline, a recent-artifacts feed, a
recent-audit feed (Admin/Reviewer only — RBAC enforced by the caller before
this module ever runs, see `app.py`), and this month's usage totals. At
most 5 SQL statements (4 when the audit segment is skipped for a non-
privileged role) — one per data source, no N+1 joins — so a 2-5s polling
client never causes runaway query fan-out.
"""
from __future__ import annotations

import json
from datetime import datetime
from typing import Optional

from . import auth, db

MONITOR_LIST_LIMIT = 8
_AUDIT_ROLES = {"Admin", "Reviewer"}


def _running_run_card(run) -> Optional[dict]:
    if run is None:
        return None
    started = db.now()
    try:
        started = datetime.fromisoformat(run["started_at"])
        if started.tzinfo is None:
            started = started.astimezone()
    except (ValueError, TypeError):
        pass
    elapsed_s = max(0.0, (db.now() - started).total_seconds())
    return {"id": run["id"], "idea_text": run["idea_text"], "started_at": run["started_at"],
            "elapsed_s": round(elapsed_s, 1)}


def _run_card(run) -> dict:
    return {"id": run["id"], "idea_text": run["idea_text"], "status": run["status"],
            "started_at": run["started_at"], "finished_at": run["finished_at"]}


def _artifact_card(a) -> dict:
    return {"id": a["id"], "filename": a["filename"], "type": a["type"], "created_at": a["created_at"],
            "run_id": a["run_id"]}


def _audit_summary(entry) -> str:
    """`agent_audit_log` has no dedicated summary column — derive a short
    human-readable line from `action` + whatever identifying fields the
    JSON `agent_snapshot` blob happens to carry (different actions snapshot
    different shapes: Agent create/delete snapshots carry `name`/`code`;
    skill evolve/publish/discard snapshots carry `skill_slug`). Falls back
    to the bare action name if the snapshot doesn't parse or lacks a
    recognizable label field — never raises."""
    action = entry["action"]
    label = None
    try:
        snap = json.loads(entry["agent_snapshot"]) if entry["agent_snapshot"] else {}
        label = snap.get("name") or snap.get("skill_slug") or snap.get("code")
    except (ValueError, TypeError):
        label = None
    if label:
        return f"{action}: {label}"
    return action


def get_monitor(ctx: auth.Ctx) -> dict:
    running = db.get_running_run_for_tenant(ctx.tenant_id)
    recent_runs = db.list_recent_runs(ctx.tenant_id, limit=MONITOR_LIST_LIMIT)
    recent_artifacts = db.list_recent_artifacts_for_tenant(ctx.tenant_id, limit=MONITOR_LIST_LIMIT)

    recent_audit = None
    if ctx.role in _AUDIT_ROLES:
        audit_rows = db.list_audit_for_tenant(ctx.tenant_id, limit=MONITOR_LIST_LIMIT)
        recent_audit = [{"action": e["action"], "summary": _audit_summary(e), "created_at": e["created_at"]}
                         for e in audit_rows]

    month = db.now().strftime("%Y-%m")
    usage = db.usage_totals_for_tenant_month(ctx.tenant_id, month)

    return {
        "running_run": _running_run_card(running),
        "recent_runs": [_run_card(r) for r in recent_runs],
        "recent_artifacts": [_artifact_card(a) for a in recent_artifacts],
        "recent_audit": recent_audit,
        "usage": usage,
    }
