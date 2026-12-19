#!/usr/bin/env python3
"""Skill 统计图表增量（GET /api/skills/stats + PDF 记账补丁）自验脚本。

独立可跑（从仓库根目录，或任意目录）：
    python3 backend/tests/skill_stats_check.py

同 `wave3_diagram_skill_monitor_check.py` 的运行/断言纪律：TestClient +
tempdir + HERMES_FAKE_LLM=1，每条断言打印 ✓/✗ 一行；全部通过 exit 0，任意
一条失败 exit 1。覆盖：
  - 契约形状：days/start/skills(17)/series 长度=days/daily_total/totals/
    events/mapping_note；路由顺序（/stats 不被 /{skill_id} 的 int 解析吞掉）
  - 映射正确性：diagram_arch→arch-diagram-service、doc→doc-persist 当日 +1
  - PDF 记账：成功路径写 usage_log(kind='pdf') → pdf-export 当日 +1；
    失败路径（渲染抛异常 → 500）不记账（render_pdf_bytes 打桩，不依赖本机
    是否装了 weasyprint 系统库）
  - demo skill：不出现在 series，但 events 里有其 seeded 事件
  - 进化事件链：evolve → evolution_triggered + version_draft；decide publish
    → evolution_published + version_published
  - days 参数钳制：days=7 生效、days=9999 钳到 366
  - 跨租户隔离：B 看不到 A 的 artifact 事件与 evolution 事件
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

_TMP_DATA_DIR = tempfile.mkdtemp(prefix="hermes-skill-stats-")
os.environ["HERMES_FAKE_LLM"] = "1"
os.environ["HERMES_DATA_DIR"] = _TMP_DATA_DIR

from fastapi.testclient import TestClient  # noqa: E402

from backend import db, pdf_export  # noqa: E402
from backend.app import app  # noqa: E402

_PASS = 0
_FAIL = 0


def check(label: str, ok: bool, detail: str = "") -> None:
    global _PASS, _FAIL
    mark = "✓" if ok else "✗"
    line = f"{mark} {label}"
    if detail and not ok:
        line += f" — {detail}"
    print(line)
    if ok:
        _PASS += 1
    else:
        _FAIL += 1


def auth_header(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _sse_events(resp) -> list[dict]:
    events = []
    for line in resp.text.splitlines():
        if not line.startswith("data: "):
            continue
        events.append(json.loads(line[len("data: "):]))
    return events


def run_pipeline_sync(client: TestClient, idea: str, headers: dict) -> tuple[int, int]:
    resp = client.post("/api/pipeline/run", json={"idea": idea}, headers=headers)
    assert resp.status_code == 200, f"pipeline run HTTP {resp.status_code}: {resp.text[:300]}"
    for evt in _sse_events(resp):
        if evt.get("type") == "persisted":
            return evt["run_id"], evt["artifact_id"]
    raise AssertionError(f"pipeline run never reached 'persisted': {resp.text[-800:]}")


def get_stats(client: TestClient, headers: dict, days: int | None = None) -> dict:
    url = "/api/skills/stats" if days is None else f"/api/skills/stats?days={days}"
    resp = client.get(url, headers=headers)
    assert resp.status_code == 200, f"stats HTTP {resp.status_code}: {resp.text[:300]}"
    return resp.json()


def today_idx(stats: dict) -> int:
    return stats["days"] - 1  # 窗口含今天，今天恒为最后一格


def main() -> int:
    print(f"HERMES_DATA_DIR = {_TMP_DATA_DIR}\n")
    db.init_db()

    with TestClient(app) as client:
        # ==============================================================
        # 契约形状（空库基线，默认租户 A）
        # ==============================================================
        stats0 = get_stats(client, {})
        check("stats 路由可达（未被 /api/skills/{skill_id:int} 吞掉 422）", True)
        check("默认 days=84", stats0["days"] == 84, str(stats0["days"]))
        check("skills 数组 17 条（5 system + 12 demo）", len(stats0["skills"]) == 17, f"got {len(stats0['skills'])}")
        check("空库 series 为空 dict（无事件的 skill 不出现）", stats0["series"] == {}, str(stats0["series"])[:120])
        check("daily_total 长度 = days", len(stats0["daily_total"]) == 84, str(len(stats0["daily_total"])))
        check("totals 覆盖全部 17 slug，保留四个基础字段并允许扩展",
              len(stats0["totals"]) == 17 and all(
                  {"events", "artifacts", "versions", "evolutions"}.issubset(v) for v in stats0["totals"].values()),
              str(list(stats0["totals"].items())[:2]))
        check("mapping_note 写明估算口径", "映射估算" in stats0["mapping_note"], stats0["mapping_note"][:80])
        seeded_events = [e for e in stats0["events"] if e["kind"] == "seeded"]
        check("events 含 17 条 seeded（每 skill 一条种子登记）", len(seeded_events) == 17, f"got {len(seeded_events)}")
        check("demo skill（req-story）不在 series 但 events 有其 seeded",
              "req-story" not in stats0["series"] and any(e["skill_slug"] == "req-story" for e in seeded_events), "")
        check("event 四键齐全 {date,skill_slug,kind,label}",
              all(set(e) == {"date", "skill_slug", "kind", "label"} for e in stats0["events"]),
              str(stats0["events"][:1]))

        # days 钳制
        stats7 = get_stats(client, {}, days=7)
        check("days=7 生效（series/daily_total 同步）", stats7["days"] == 7 and len(stats7["daily_total"]) == 7, "")
        stats_big = get_stats(client, {}, days=9999)
        check("days=9999 钳到 366", stats_big["days"] == 366 and len(stats_big["daily_total"]) == 366, str(stats_big["days"]))

        # ==============================================================
        # 映射正确性：真实 pipeline（doc）+ 直插 diagram_arch artifact
        # ==============================================================
        a_run_id, a_doc_artifact_id = run_pipeline_sync(client, "统计自验：库存看板", {})
        db.insert_artifact(run_id=a_run_id, agent_def_id=None, tenant_id=db.DEFAULT_TENANT_ID,
                           type_="diagram_arch", filename="t.svg", path=os.path.join(_TMP_DATA_DIR, "t.svg"),
                           version=1, size=10)

        stats1 = get_stats(client, {})
        ti = today_idx(stats1)
        check("doc artifact → doc-persist 当日 +1",
              stats1["series"].get("doc-persist", [0])[ti] == 1, str(stats1["series"].get("doc-persist"))[-60:])
        check("diagram_arch artifact → arch-diagram-service 当日 +1",
              stats1["series"].get("arch-diagram-service", [0])[ti] == 1,
              str(stats1["series"].get("arch-diagram-service"))[-60:])
        check("series 每条长度都 = days",
              all(len(v) == stats1["days"] for v in stats1["series"].values()), "")
        check("daily_total 当日 = series 各条当日之和",
              stats1["daily_total"][ti] == sum(v[ti] for v in stats1["series"].values()),
              f"{stats1['daily_total'][ti]}")
        check("totals.events 与 series 求和一致（doc-persist）",
              stats1["totals"]["doc-persist"]["events"] == sum(stats1["series"]["doc-persist"]), "")
        check("totals.artifacts 计入 artifact 行（arch-diagram-service=1）",
              stats1["totals"]["arch-diagram-service"]["artifacts"] == 1,
              str(stats1["totals"]["arch-diagram-service"]))

        # ==============================================================
        # PDF 记账：成功 → +1；失败（500）→ 不记账。打桩 render_pdf_bytes，
        # 不依赖本机 weasyprint 系统库。
        # ==============================================================
        real_render = pdf_export.render_pdf_bytes
        try:
            pdf_export.render_pdf_bytes = lambda title, text: b"%PDF-1.4 fake-for-check"
            pdf_resp = client.get(f"/api/artifacts/{a_doc_artifact_id}/pdf", headers={})
            check("PDF 导出（打桩渲染）HTTP 200", pdf_resp.status_code == 200, pdf_resp.text[:200])
            stats2 = get_stats(client, {})
            check("PDF 成功 → pdf-export 当日 +1",
                  stats2["series"].get("pdf-export", [0])[today_idx(stats2)] == 1,
                  str(stats2["series"].get("pdf-export"))[-60:])

            def _boom(title, text):
                raise RuntimeError("render blown up (check)")
            pdf_export.render_pdf_bytes = _boom
            pdf_fail = client.get(f"/api/artifacts/{a_doc_artifact_id}/pdf", headers={})
            check("PDF 渲染失败 → 500 JSON error", pdf_fail.status_code == 500, pdf_fail.text[:200])
            stats3 = get_stats(client, {})
            check("失败路径不记账（pdf-export 仍为 1）",
                  sum(stats3["series"].get("pdf-export", [])) == 1, str(stats3["series"].get("pdf-export"))[-60:])
        finally:
            pdf_export.render_pdf_bytes = real_render

        # ==============================================================
        # 进化事件链：evolve → triggered + version_draft；publish 后 →
        # evolution_published + version_published
        # ==============================================================
        skills = client.get("/api/skills", headers={}).json()["skills"]
        arch_skill = next(s for s in skills if s["slug"] == "arch-diagram-service")
        ev_resp = client.post(f"/api/skills/{arch_skill['id']}/evolve", headers={})
        assert ev_resp.status_code == 200, ev_resp.text[:200]
        done_evt = next((e for e in _sse_events(ev_resp) if e.get("type") == "done"), None)
        evolution_id = done_evt["evolution_id"] if done_evt else None
        check("evolve 跑通拿到 evolution_id", evolution_id is not None, str(done_evt))

        stats4 = get_stats(client, {})
        arch_events = [e for e in stats4["events"] if e["skill_slug"] == "arch-diagram-service"]
        kinds4 = {e["kind"] for e in arch_events}
        check("evolve 后 events 含 evolution_triggered + version_draft（候选未裁定）",
              {"evolution_triggered", "version_draft"}.issubset(kinds4), str(sorted(kinds4)))
        check("totals.evolutions 计入本轮进化",
              stats4["totals"]["arch-diagram-service"]["evolutions"] == 1,
              str(stats4["totals"]["arch-diagram-service"]))

        if evolution_id:
            decide = client.post(f"/api/skill-evolutions/{evolution_id}/decide",
                                 json={"decision": "publish"}, headers={})
            check("decide publish HTTP 200", decide.status_code == 200, decide.text[:200])
            stats5 = get_stats(client, {})
            kinds5 = {e["kind"] for e in stats5["events"] if e["skill_slug"] == "arch-diagram-service"}
            check("发布后 events 含 evolution_published + version_published（draft 事件翻转）",
                  {"evolution_published", "version_published"}.issubset(kinds5), str(sorted(kinds5)))

        # ==============================================================
        # 跨租户隔离：B 的 stats 不含 A 的任何使用事件 / 进化事件
        # ==============================================================
        reg = client.post("/api/auth/register-tenant", json={
            "tenant_name": "B 统计租户", "slug": "tenant-b-stats", "admin_name": "b-admin",
            "password": "b-admin-pw-12345",
        })
        check("注册租户 B 成功", reg.status_code == 200, reg.text[:200])
        b_headers = auth_header(reg.json()["token"]) if reg.status_code == 200 else {}

        stats_b = get_stats(client, b_headers)
        check("B 的 series 无 A 的使用事件（空 dict）", stats_b["series"] == {}, str(stats_b["series"])[:120])
        check("B 的 daily_total 全 0", sum(stats_b["daily_total"]) == 0, "")
        b_kinds = {e["kind"] for e in stats_b["events"]}
        check("B 看不到 A 的 evolution 事件（无 evolution_* kind）",
              not any(k.startswith("evolution_") for k in b_kinds), str(sorted(b_kinds)))
        check("B 仍看到平台级 seeded + A 发布产生的 version_published（全局目录事实）",
              "seeded" in b_kinds and "version_published" in b_kinds, str(sorted(b_kinds)))
        check("B 看不到 A 的 draft 候选事件（version_draft 掩蔽）",
              "version_draft" not in b_kinds, str(sorted(b_kinds)))
        check("B 的 totals.evolutions 全 0",
              all(v["evolutions"] == 0 for v in stats_b["totals"].values()), "")

        # B 自己产生事件后可见（且不影响 A 侧计数已由上面 A 系列断言锚定）
        run_pipeline_sync(client, "B 租户统计自验：巡检打卡", b_headers)
        stats_b2 = get_stats(client, b_headers)
        check("B 自己的 doc 事件可见（doc-persist 当日 +1）",
              stats_b2["series"].get("doc-persist", [0])[today_idx(stats_b2)] == 1,
              str(stats_b2["series"].get("doc-persist"))[-60:])

    print(f"\n共 {_PASS + _FAIL} 项检查：{_PASS} 通过，{_FAIL} 失败")
    return 0 if _FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
