#!/usr/bin/env python3
"""Wave 3（需求域 D）后端自验脚本 — T1 三图型 + 动态 / T2 Skill 实体化 /
T3 Skill 进化（人工发布闸）/ T4 Console 监控聚合 / 运行时更名
claude-code -> opencode，一次性冒烟 + 回归。

独立可跑（从仓库根目录，或任意目录——脚本自己把仓库根目录插进 sys.path）：
    python3 backend/tests/wave3_diagram_skill_monitor_check.py

同 `tenant_isolation_check.py` 的运行/断言纪律：TestClient + tempdir +
HERMES_FAKE_LLM=1，每条断言打印 ✓/✗ 一行；全部通过 exit 0，任意一条失败
exit 1。这份脚本不替代 `tenant_isolation_check.py`（那份仍是 M1-M5 的权威
回归，见任务汇报「自验结果」如何组合跑两份脚本），只覆盖本次迭代新增的
T1-T4 与 opencode 更名。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

_TMP_DATA_DIR = tempfile.mkdtemp(prefix="hermes-wave3-")
os.environ["HERMES_FAKE_LLM"] = "1"
os.environ["HERMES_DATA_DIR"] = _TMP_DATA_DIR

from fastapi.testclient import TestClient  # noqa: E402

from backend import auth, db  # noqa: E402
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


def gen_diagram_sync(client: TestClient, run_id: int, dtype: str, animate: bool, headers: dict):
    resp = client.post(f"/api/runs/{run_id}/diagram", json={"type": dtype, "animate": animate}, headers=headers)
    events = _sse_events(resp) if resp.status_code == 200 else []
    done = next((e for e in events if e.get("type") == "done"), None)
    err = next((e for e in events if e.get("type") == "error"), None)
    return resp, events, done, err


def evolve_sync(client: TestClient, skill_id: int, headers: dict):
    resp = client.post(f"/api/skills/{skill_id}/evolve", headers=headers)
    events = _sse_events(resp) if resp.status_code == 200 else []
    return resp, events


def main() -> int:
    print(f"HERMES_DATA_DIR = {_TMP_DATA_DIR}\n")
    db.init_db()

    with TestClient(app) as client:
        # ==============================================================
        # T1 · 三图型 + 动态展示（默认租户 A，无 token）
        # ==============================================================
        a_run_id, a_doc_artifact_id = run_pipeline_sync(client, "冒烟测试：库存看板", {})

        swimlane_done = None
        for dtype, animate in (("business_arch", False), ("product_arch", False), ("process_swimlane", True)):
            resp, events, done, err = gen_diagram_sync(client, a_run_id, dtype, animate, {})
            check(f"T1 {dtype} HTTP 200", resp.status_code == 200, resp.text[:200])
            check(f"T1 {dtype} 生成成功（done 事件）", done is not None, f"events tail={events[-3:] if events else err}")
            if done is None:
                continue
            check(f"T1 {dtype} done.diagram_type 正确", done.get("diagram_type") == dtype, str(done))
            check(f"T1 {dtype} svg/png artifact 都有 id",
                  bool(done.get("svg_artifact_id")) and bool(done.get("png_artifact_id")), str(done))
            if animate:
                check(f"T1 {dtype} animate=true 产出 animated_artifact_id",
                      done.get("animated_artifact_id") is not None, str(done))
            check_reports = [e for e in events if e.get("type") == "check_report"]
            check(f"T1 {dtype} 最后一次 check_report 全绿", bool(check_reports) and check_reports[-1]["passed"],
                  str(check_reports[-1] if check_reports else None))
            if dtype == "process_swimlane":
                swimlane_done = done

        # 泳道渲染自检：拉取实际生成的 SVG，断言含 >=3 个 <rect（道）+ 菱形 path + 正交折线
        if swimlane_done:
            svg_resp = client.get(f"/api/artifacts/{swimlane_done['svg_artifact_id']}", headers={})
            svg_text = svg_resp.text
            rect_n = svg_text.count("<rect")
            path_n = svg_text.count("<path")
            has_diamond = " Z\"" in svg_text or "Z\" " in svg_text  # decision diamond path closes with Z
            check("泳道 SVG 含 >=3 个 <rect（道）", rect_n >= 3, f"rect_n={rect_n}")
            check("泳道 SVG 含菱形 path（decision，闭合 Z）", has_diamond, f"path_n={path_n}")
            check("泳道 SVG 含正交折线 path（edges，多段 L）", " L " in svg_text, "")

        # ---- 旧 /arch-diagram 别名兼容 ----
        legacy_resp = client.post(f"/api/runs/{a_run_id}/arch-diagram", headers={})
        check("旧 /arch-diagram HTTP 200", legacy_resp.status_code == 200, legacy_resp.text[:200])
        legacy_events = _sse_events(legacy_resp) if legacy_resp.status_code == 200 else []
        legacy_done = next((e for e in legacy_events if e.get("type") == "done"), None)
        check("旧 /arch-diagram 仍能 done 且落 svg/png", bool(legacy_done and legacy_done.get("svg_artifact_id")),
              str(legacy_done))

        # ==============================================================
        # T2 · Skill Library 真实化
        # ==============================================================
        skills = client.get("/api/skills", headers={}).json()["skills"]
        check("skills 列表 17 条（5 system + 12 demo）", len(skills) == 17, f"got {len(skills)}")
        system_n = sum(1 for s in skills if s["origin"] == "system")
        demo_n = sum(1 for s in skills if s["origin"] == "demo")
        check("system=5 / demo=12 origin 分布正确", system_n == 5 and demo_n == 12, f"system={system_n} demo={demo_n}")

        arch_skill = next((s for s in skills if s["slug"] == "arch-diagram-service"), None)
        check("arch-diagram-service 在列表里且有 published_version",
              bool(arch_skill and arch_skill.get("published_version")), str(arch_skill))

        detail = client.get(f"/api/skills/{arch_skill['id']}", headers={}).json() if arch_skill else {}
        check("skill 详情含 content_md", bool(detail.get("content_md")), str(detail)[:200])
        check("skill 详情 content_md 含 prompt-template 围栏",
              "```prompt-template" in (detail.get("content_md") or ""), "")
        check("skill 详情 versions 非空", len(detail.get("versions", [])) >= 1, "")

        # ==============================================================
        # T3 · Skill 进化：发布路径
        # ==============================================================
        ev_resp, ev_events = evolve_sync(client, arch_skill["id"], {})
        check("evolve HTTP 200", ev_resp.status_code == 200, ev_resp.text[:300])
        report_evt = next((e for e in ev_events if e.get("type") == "report"), None)
        done_evt = next((e for e in ev_events if e.get("type") == "done"), None)
        draft_deltas = [e for e in ev_events if e.get("type") == "draft_delta"]
        exp_lines = [e for e in ev_events if e.get("type") == "exp_line"]
        check("evolve 有 draft_delta 流式候选内容", len(draft_deltas) > 0, "")
        check("evolve 有 exp_line 实验进度（diagram 类=8 样本×2 侧=16 行）", len(exp_lines) == 16, f"got {len(exp_lines)}")
        check("evolve 出 report 事件", report_evt is not None, str(ev_events[-3:]))
        check("evolve 出 done 事件带 evolution_id", bool(done_evt and "evolution_id" in done_evt), str(done_evt))
        evolution_id = done_evt["evolution_id"] if done_evt else None

        if evolution_id:
            pre_publish_versions_n = len(detail.get("versions", []))
            decide_resp = client.post(f"/api/skill-evolutions/{evolution_id}/decide",
                                       json={"decision": "publish"}, headers={})
            check("decide publish HTTP 200", decide_resp.status_code == 200, decide_resp.text[:300])

            detail2 = client.get(f"/api/skills/{arch_skill['id']}", headers={}).json()
            check("发布后版本号变更（published content_md 变化）",
                  detail2.get("content_md") != detail.get("content_md"), "")
            check("旧版仍可查（versions 数增加）", len(detail2["versions"]) > pre_publish_versions_n,
                  f"{len(detail2['versions'])} vs {pre_publish_versions_n}")
            published_n = sum(1 for v in detail2["versions"] if v["status"] == "published")
            deprecated_n = sum(1 for v in detail2["versions"] if v["status"] == "deprecated")
            check("恰好 1 个 published 版本（旧版翻转为 deprecated）", published_n == 1 and deprecated_n >= 1,
                  f"published={published_n} deprecated={deprecated_n}")

            # 二次调用：decide 非 pending 状态应 409
            redo_resp = client.post(f"/api/skill-evolutions/{evolution_id}/decide",
                                     json={"decision": "publish"}, headers={})
            check("已裁定的 evolution 再次 decide -> 409", redo_resp.status_code == 409, redo_resp.text[:200])

            # ---- 再来一轮：放弃路径 ----
            ev_resp2, ev_events2 = evolve_sync(client, arch_skill["id"], {})
            done_evt2 = next((e for e in ev_events2 if e.get("type") == "done"), None)
            evolution_id2 = done_evt2["evolution_id"] if done_evt2 else None
            check("第二轮 evolve 成功", evolution_id2 is not None, str(done_evt2))
            if evolution_id2:
                pub_before = client.get(f"/api/skills/{arch_skill['id']}", headers={}).json()["content_md"]
                decide_resp2 = client.post(f"/api/skill-evolutions/{evolution_id2}/decide",
                                            json={"decision": "discard"}, headers={})
                check("decide discard HTTP 200", decide_resp2.status_code == 200, decide_resp2.text[:300])
                pub_after = client.get(f"/api/skills/{arch_skill['id']}", headers={}).json()["content_md"]
                check("放弃后 published 内容不变", pub_before == pub_after, "")

            # ---- 审计三行验证 ----
            audit = client.get("/api/audit", headers={}).json()["entries"]
            actions = [a["action"] for a in audit]
            check("audit 含 skill_evolve/skill_publish/skill_discard 三种 action",
                  {"skill_evolve", "skill_publish", "skill_discard"}.issubset(set(actions)), str(sorted(set(actions))))
            check("audit 恰好 2 条 skill_evolve（两轮 evolve 各一条）",
                  actions.count("skill_evolve") == 2, f"count={actions.count('skill_evolve')}")

        # ==============================================================
        # RBAC · Reviewer 触发 evolve -> 403；Viewer 的 monitor.recent_audit 为 null
        # ==============================================================
        reviewer_pw = "reviewer-pw-12345"
        db.insert_user(tenant_id=db.DEFAULT_TENANT_ID, name="reviewer1", role="Reviewer",
                        password_hash=auth.hash_password(reviewer_pw))
        rev_login = client.post("/api/auth/login", json={
            "slug": db.DEFAULT_TENANT_SLUG, "name": "reviewer1", "password": reviewer_pw,
        })
        check("Reviewer 登录成功", rev_login.status_code == 200, rev_login.text[:200])
        rev_headers = auth_header(rev_login.json()["token"]) if rev_login.status_code == 200 else {}

        rev_evolve_resp = client.post(f"/api/skills/{arch_skill['id']}/evolve", headers=rev_headers)
        check("Reviewer 角色 evolve -> 403", rev_evolve_resp.status_code == 403, rev_evolve_resp.text[:200])

        rev_monitor = client.get("/api/monitor", headers=rev_headers).json()
        check("Reviewer 角色 monitor.recent_audit 非 null（Admin/Reviewer 可见）",
              rev_monitor.get("recent_audit") is not None, str(rev_monitor.get("recent_audit")))

        viewer_pw = "viewer-pw-12345"
        db.insert_user(tenant_id=db.DEFAULT_TENANT_ID, name="viewer1", role="Viewer",
                        password_hash=auth.hash_password(viewer_pw))
        viewer_login = client.post("/api/auth/login", json={
            "slug": db.DEFAULT_TENANT_SLUG, "name": "viewer1", "password": viewer_pw,
        })
        viewer_headers = auth_header(viewer_login.json()["token"]) if viewer_login.status_code == 200 else {}
        viewer_monitor = client.get("/api/monitor", headers=viewer_headers).json()
        check("Viewer 角色 monitor.recent_audit 为 null（非 Admin/Reviewer）",
              viewer_monitor.get("recent_audit") is None, str(viewer_monitor.get("recent_audit")))

        # ==============================================================
        # T4 · monitor 聚合自洽（租户 A 自身）
        # ==============================================================
        mon = client.get("/api/monitor", headers={}).json()
        check("monitor usage.diagrams >= 4（3 新型 + 1 旧别名）", mon["usage"]["diagrams"] >= 4, str(mon["usage"]))
        check("monitor recent_runs 含 a_run_id", any(r["id"] == a_run_id for r in mon["recent_runs"]), "")
        check("monitor recent_artifacts 非空", len(mon["recent_artifacts"]) > 0, "")
        check("monitor running_run 为 null（run 早已 done）", mon["running_run"] is None, str(mon["running_run"]))

        # ==============================================================
        # opencode 运行时更名
        # ==============================================================
        legacy_agent_resp = client.post("/api/agents/create", json={"goal": "遗留 runtime 归一化测试", "runtime": "claude-code"},
                                         headers={})
        check("旧值 claude-code 归一化成功（HTTP 200）", legacy_agent_resp.status_code == 200, legacy_agent_resp.text[:300])
        if legacy_agent_resp.status_code == 200:
            reg_evt = next((e for e in _sse_events(legacy_agent_resp) if e.get("type") == "registered"), None)
            check("归一化后 agent 注册成功且 runtime=opencode",
                  bool(reg_evt) and reg_evt["agent"]["runtime"] == "opencode", str(reg_evt))

        bad_resp = client.post("/api/agents/create", json={"goal": "非法运行时测试", "runtime": "totally-bogus"}, headers={})
        check("非法运行时值仍 400", bad_resp.status_code == 400, f"got {bad_resp.status_code}: {bad_resp.text[:200]}")

        # ==============================================================
        # 跨租户隔离：B 看不到 A 的 evolution / monitor
        # ==============================================================
        reg_resp = client.post("/api/auth/register-tenant", json={
            "tenant_name": "B Wave3 租户", "slug": "tenant-b-wave3", "admin_name": "b-admin", "password": "b-admin-pw-12345",
        })
        check("注册租户 B 成功", reg_resp.status_code == 200, reg_resp.text[:200])
        b_headers = auth_header(reg_resp.json()["token"]) if reg_resp.status_code == 200 else {}

        b_run_id, _ = run_pipeline_sync(client, "B 租户想法：巡检打卡", b_headers)

        b_ev_resp, b_ev_events = evolve_sync(client, arch_skill["id"], b_headers)
        b_done_evt = next((e for e in b_ev_events if e.get("type") == "done"), None)
        b_evolution_id = b_done_evt["evolution_id"] if b_done_evt else None
        check("B 也能对（全局共享的）skill 触发 evolve", b_evolution_id is not None, str(b_done_evt))

        detail_a_after = client.get(f"/api/skills/{arch_skill['id']}", headers={}).json()
        a_evolution_ids = {e["id"] for e in detail_a_after["evolutions"]}
        check("A 的 evolutions 列表不含 B 的 evolution",
              b_evolution_id not in a_evolution_ids if b_evolution_id else True, f"a_ids={a_evolution_ids}")

        detail_b = client.get(f"/api/skills/{arch_skill['id']}", headers=b_headers).json()
        b_evolution_ids = {e["id"] for e in detail_b["evolutions"]}
        check("B 的 evolutions 列表不含 A 的 evolution",
              evolution_id not in b_evolution_ids if evolution_id else True, f"b_ids={b_evolution_ids}")
        check("B 的 evolutions 列表恰好只含 B 自己这一条", b_evolution_ids == ({b_evolution_id} if b_evolution_id else set()),
              f"b_ids={b_evolution_ids}")

        mon_b = client.get("/api/monitor", headers=b_headers).json()
        check("B monitor 看不到 A 的 run", not any(r["id"] == a_run_id for r in mon_b["recent_runs"]), "")
        check("B monitor 看到自己的 run", any(r["id"] == b_run_id for r in mon_b["recent_runs"]), "")
        check("B monitor usage 与 A 隔离（B 的 diagrams 计数不含 A 的）",
              mon_b["usage"]["diagrams"] < mon["usage"]["diagrams"], f"b={mon_b['usage']} a={mon['usage']}")

    print(f"\n共 {_PASS + _FAIL} 项检查：{_PASS} 通过，{_FAIL} 失败")
    return 0 if _FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
