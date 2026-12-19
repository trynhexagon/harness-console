#!/usr/bin/env python3
"""版本内容快照增量自验（同批两件）：
A) agent_version md 快照 — 迁移/回填/建版本快照/文件读取端点可见性/market has_files
B) skill_version content 读取端点 — 全 ctx 可读 + has_content 标志

独立可跑：python3 backend/tests/version_snapshot_check.py
同其余测试脚本纪律：TestClient + tempdir + HERMES_FAKE_LLM=1；✓/✗ 逐条打印，
全过 exit 0。回填路径用 sqlite ALTER TABLE DROP COLUMN（本机 sqlite 3.42 支持）
真实模拟"旧库无列"状态后重跑 init_db，不是造假数据。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

_TMP_DATA_DIR = tempfile.mkdtemp(prefix="hermes-vsnap-")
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
    return [json.loads(l[len("data: "):]) for l in resp.text.splitlines() if l.startswith("data: ")]


def create_agent_sync(client: TestClient, goal: str, headers: dict) -> dict:
    resp = client.post("/api/agents/create", json={"goal": goal, "runtime": "hermes"}, headers=headers)
    assert resp.status_code == 200, resp.text[:300]
    for evt in _sse_events(resp):
        if evt.get("type") == "registered":
            return evt["agent"]
    raise AssertionError(f"agent create never registered: {resp.text[-800:]}")


def main() -> int:
    print(f"HERMES_DATA_DIR = {_TMP_DATA_DIR}\n")
    db.init_db()

    with TestClient(app) as client:
        # ---- A1 · 种子路径：builtin published 版本带快照，market has_files ----
        market = client.get("/api/market").json()
        req01 = next(a for a in market["agents"] if a["code"] == "REQ-01")
        pv = req01["published_version"]
        check("market published_version.has_files=true", pv.get("has_files") is True, str(pv))
        check("market versions[] 每项含 has_files 键",
              all("has_files" in v for a in market["agents"] for v in a["versions"]), "")

        r = client.get(f"/api/agent-versions/{pv['id']}/file/agent_md")
        check("读 builtin published agent_md → 200 且是 Agent.md 快照",
              r.status_code == 200 and "# 需求分析 Agent" in r.text, f"{r.status_code}: {r.text[:120]}")
        r = client.get(f"/api/agent-versions/{pv['id']}/file/memory_md")
        check("读 builtin published memory_md → 200", r.status_code == 200 and "Memory" in r.text, str(r.status_code))
        r = client.get(f"/api/agent-versions/{pv['id']}/file/bogus")
        check("非法 kind → 404", r.status_code == 404, str(r.status_code))
        r = client.get("/api/agent-versions/999999/file/agent_md")
        check("不存在的 version id → 404", r.status_code == 404, str(r.status_code))

        # ---- A2 · 回填路径：真实模拟旧库（DROP 两列）→ init_db 重跑 → 回填可读 ----
        conn = db.get_conn()
        with conn:
            conn.execute("ALTER TABLE agent_version DROP COLUMN content_agent_md")
            conn.execute("ALTER TABLE agent_version DROP COLUMN content_memory_md")
        db.init_db()
        row = db.get_agent_version(pv["id"])
        check("回填后旧 builtin 版本行 content 非空",
              row["content_agent_md"] is not None and row["content_memory_md"] is not None, "")
        r = client.get(f"/api/agent-versions/{pv['id']}/file/agent_md")
        check("回填后旧 builtin 版本可读 → 200", r.status_code == 200 and "# 需求分析 Agent" in r.text,
              str(r.status_code))

        # ---- A3 · 创建管线初版快照 + POST 建版本快照 ----
        a_agent = create_agent_sync(client, "版本快照测试：周报整理助手", {})
        v0 = db.get_latest_version(a_agent["id"])
        check("创建管线初版 0.1.0 带双快照",
              v0["content_agent_md"] is not None and v0["content_memory_md"] is not None, "")
        r = client.get(f"/api/agent-versions/{v0['id']}/file/agent_md")
        check("owner 读自家 user-agent draft → 200", r.status_code == 200, str(r.status_code))

        resp = client.post(f"/api/agents/{a_agent['id']}/versions", json={"version": "0.2.0", "changelog": "快照测试"})
        check("POST 建新版本 200", resp.status_code == 200, resp.text[:200])
        v2 = resp.json()
        check("新版本卡 has_files=true", v2.get("has_files") is True, str(v2))
        r = client.get(f"/api/agent-versions/{v2['id']}/file/agent_md")
        agent_md_now, _ = db.read_agent_files(a_agent["slug"])
        check("新 draft 快照 == 当前文件内容", r.status_code == 200 and r.text == agent_md_now, str(r.status_code))

        # ---- A4 · 可见性：B 读 A 的 draft 404；published/deprecated 全租户可读 ----
        reg = client.post("/api/auth/register-tenant", json={
            "tenant_name": "B 快照租户", "slug": "tenant-b-vsnap", "admin_name": "b-admin", "password": "b-admin-pw-12345",
        })
        check("注册租户 B 成功", reg.status_code == 200, reg.text[:200])
        b_tenant_id = reg.json()["tenant"]["id"]
        b_headers = auth_header(reg.json()["token"])

        r = client.get(f"/api/agent-versions/{v2['id']}/file/agent_md", headers=b_headers)
        check("B 读 A user-agent draft → 404（掩蔽）", r.status_code == 404, str(r.status_code))

        client.post(f"/api/agent-versions/{v2['id']}/publish")
        r = client.get(f"/api/agent-versions/{v2['id']}/file/agent_md", headers=b_headers)
        check("published 后 B 可读 → 200（市场公共资产）", r.status_code == 200, str(r.status_code))

        resp3 = client.post(f"/api/agents/{a_agent['id']}/versions", json={"version": "0.3.0"})
        v3 = resp3.json()
        client.post(f"/api/agent-versions/{v3['id']}/publish")  # v2 翻 deprecated
        r = client.get(f"/api/agent-versions/{v2['id']}/file/agent_md", headers=b_headers)
        check("deprecated 版本 B 仍可读 → 200", r.status_code == 200, str(r.status_code))

        # builtin draft = 平台级，Admin/Engineer 可读；Viewer 404
        bd = client.post(f"/api/agents/{req01['id']}/versions", json={"version": "9.9.9-snap-test"})
        check("builtin 建 draft 200", bd.status_code == 200, bd.text[:200])
        bd_v = bd.json()
        r = client.get(f"/api/agent-versions/{bd_v['id']}/file/agent_md", headers=b_headers)
        check("builtin draft → 他租户 Admin 可读 200（平台级）", r.status_code == 200, str(r.status_code))
        db.insert_user(tenant_id=b_tenant_id, name="viewer1", role="Viewer",
                        password_hash=auth.hash_password("viewer-pw-12345"))
        viewer_login = client.post("/api/auth/login", json={"slug": "tenant-b-vsnap", "name": "viewer1",
                                                              "password": "viewer-pw-12345"})
        viewer_headers = auth_header(viewer_login.json()["token"])
        r = client.get(f"/api/agent-versions/{bd_v['id']}/file/agent_md", headers=viewer_headers)
        check("builtin draft → Viewer 404", r.status_code == 404, str(r.status_code))
        r = client.get(f"/api/agent-versions/{pv['id']}/file/agent_md", headers=viewer_headers)
        check("builtin published → Viewer 200（全角色）", r.status_code == 200, str(r.status_code))

        # ---- A5 · 文件缺失 → NULL 快照 → has_files=false + 读 404 ----
        db.remove_agent_dir(a_agent["slug"])
        resp4 = client.post(f"/api/agents/{a_agent['id']}/versions", json={"version": "0.4.0"})
        v4 = resp4.json()
        check("文件缺失时建版本 has_files=false", v4.get("has_files") is False, str(v4))
        r = client.get(f"/api/agent-versions/{v4['id']}/file/agent_md")
        check("快照缺失（NULL）→ 404", r.status_code == 404, str(r.status_code))

        # ==== B · skill_version content 端点 ====
        skills = client.get("/api/skills", headers={}).json()["skills"]
        arch = next(s for s in skills if s["slug"] == "arch-diagram-service")
        check("skills 列表 published_version.has_content=true",
              arch["published_version"].get("has_content") is True, str(arch["published_version"]))

        pub_vid = arch["published_version"]["id"]
        r = client.get(f"/api/skill-versions/{pub_vid}/content")
        check("读 published skill 版本 content → 200 全文",
              r.status_code == 200 and "# arch-diagram-service" in r.text, f"{r.status_code}: {r.text[:100]}")

        # 触发一次 evolve 产生 draft 候选 → 全 ctx（含他租户）可读
        ev_resp = client.post(f"/api/skills/{arch['id']}/evolve", headers={})
        assert ev_resp.status_code == 200, ev_resp.text[:200]
        detail = client.get(f"/api/skills/{arch['id']}", headers={}).json()
        check("skill 详情 versions[] 每项含 has_content 键", all("has_content" in v for v in detail["versions"]), "")
        draft_v = next((v for v in detail["versions"] if v["status"] == "draft"), None)
        check("evolve 后存在 draft 候选版本", draft_v is not None, str(detail["versions"]))
        if draft_v:
            r = client.get(f"/api/skill-versions/{draft_v['id']}/content")
            check("读 draft skill 候选 content → 200（发起租户）", r.status_code == 200, str(r.status_code))
            r = client.get(f"/api/skill-versions/{draft_v['id']}/content", headers=b_headers)
            check("draft skill 候选他租户也可读 → 200（平台级资产，刻意区别于 agent draft 规则）",
                  r.status_code == 200, str(r.status_code))

        empty_vid = db.insert_skill_version(skill_def_id=arch["id"], version="empty-content-test",
                                             status="draft", content_md="", changelog=None)
        r = client.get(f"/api/skill-versions/{empty_vid}/content")
        check("空 content → 404", r.status_code == 404, str(r.status_code))
        r = client.get("/api/skill-versions/999999/content")
        check("伪 skill version id → 404", r.status_code == 404, str(r.status_code))

    print(f"\n共 {_PASS + _FAIL} 项检查：{_PASS} 通过，{_FAIL} 失败")
    return 0 if _FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
