#!/usr/bin/env python3
"""FR-B4 T5 · 跨租户越权自动化测试（Doc B FR-B4 AC / NFR-2 硬要求）。

独立可跑：`python3 backend/tests/tenant_isolation_check.py`（从仓库根目录，
或任意目录——脚本自己把仓库根目录插进 `sys.path`）。stdlib +
`fastapi.testclient.TestClient`，不需要额外依赖（TestClient 走 `httpx`，已经
是 `backend/requirements.txt` 里的既有依赖）。

流程：注册租户 B → 默认租户 A（无 token）与 B（token）各自建一份 run /
project / user-created agent / order → 对每类跨租户访问断言拒绝或屏蔽存在性
（一律 404，不 403，不泄露"这条资源存在但不是你的"）。额外验证 Viewer 角色
的 RBAC 403，以及无 token 时默认租户自身数据仍可正常读取（免登录演示体验
不受多租户改动影响）。

每条断言打印 ✓/✗ 一行；全部通过 exit 0，任意一条失败 exit 1。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

# 必须在 import backend.* 之前设置——db.DATA_DIR / agents_service.FAKE 都是
# 模块导入时求值的模块级常量，不是运行时读取的。
_TMP_DATA_DIR = tempfile.mkdtemp(prefix="hermes-tenant-isolation-")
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
    """`POST /api/pipeline/run` is SSE; TestClient consumes the whole stream
    synchronously and `.text` holds every `data: ...` line concatenated —
    there's no non-streaming variant of this endpoint to call instead.
    Returns (run_id, doc_artifact_id) parsed from the `persisted` event."""
    resp = client.post("/api/pipeline/run", json={"idea": idea}, headers=headers)
    assert resp.status_code == 200, f"pipeline run HTTP {resp.status_code}: {resp.text[:300]}"
    for evt in _sse_events(resp):
        if evt.get("type") == "persisted":
            return evt["run_id"], evt["artifact_id"]
    raise AssertionError(f"pipeline run never reached 'persisted': {resp.text[-800:]}")


def create_agent_sync(client: TestClient, goal: str, headers: dict) -> dict:
    resp = client.post("/api/agents/create", json={"goal": goal, "runtime": "hermes"}, headers=headers)
    assert resp.status_code == 200, f"agent create HTTP {resp.status_code}: {resp.text[:300]}"
    for evt in _sse_events(resp):
        if evt.get("type") == "registered":
            return evt["agent"]
    raise AssertionError(f"agent create never reached 'registered': {resp.text[-1500:]}")


def main() -> int:
    print(f"HERMES_DATA_DIR = {_TMP_DATA_DIR}\n")
    db.init_db()  # 幂等；显式跑一次，不依赖 TestClient 是否触发 ASGI startup

    with TestClient(app) as client:
        # ------------------------------------------------------------
        # 租户 A（默认租户，无 token）建自己的一套数据
        # ------------------------------------------------------------
        a_run_id, a_artifact_id = run_pipeline_sync(client, "A 租户的产品想法：库存看板", {})
        a_proj_resp = client.post(f"/api/runs/{a_run_id}/project", json={}, headers={})
        check("A 建 project 成功", a_proj_resp.status_code == 200, a_proj_resp.text)
        a_project_id = a_proj_resp.json()["id"]

        a_agent = create_agent_sync(client, "A 租户的自定义 Agent：周报整理助手", {})
        a_agent_id, a_agent_name = a_agent["id"], a_agent["name"]

        a_listings = client.get("/api/listings", headers={}).json()["listings"]
        a_free_listing = next(l for l in a_listings if l["pricing_model"] == "free")
        a_order_resp = client.post("/api/orders", json={"listing_id": a_free_listing["id"]}, headers={})
        check("A 建 order 成功", a_order_resp.status_code == 200, a_order_resp.text)
        a_order_id = a_order_resp.json()["id"]

        # ------------------------------------------------------------
        # 注册租户 B，B 用真实 token 建自己的一套数据
        # ------------------------------------------------------------
        reg_resp = client.post("/api/auth/register-tenant", json={
            "tenant_name": "B 测试租户", "slug": "tenant-b-t5",
            "admin_name": "b-admin", "password": "b-admin-pw-12345",
        })
        check("注册租户 B 成功", reg_resp.status_code == 200, reg_resp.text)
        reg_body = reg_resp.json()
        b_tenant_id = reg_body["tenant"]["id"]
        b_headers = auth_header(reg_body["token"])

        b_run_id, b_artifact_id = run_pipeline_sync(client, "B 租户的产品想法：巡检打卡", b_headers)
        b_proj_resp = client.post(f"/api/runs/{b_run_id}/project", json={}, headers=b_headers)
        check("B 建 project 成功", b_proj_resp.status_code == 200, b_proj_resp.text)
        b_project_id = b_proj_resp.json()["id"]

        b_agent = create_agent_sync(client, "B 租户的自定义 Agent：合同摘要助手", b_headers)
        b_agent_id, b_agent_name = b_agent["id"], b_agent["name"]

        b_listings = client.get("/api/listings", headers=b_headers).json()["listings"]
        b_free_listing = next(l for l in b_listings if l["pricing_model"] == "free")
        b_order_resp = client.post("/api/orders", json={"listing_id": b_free_listing["id"]}, headers=b_headers)
        check("B 建 order 成功", b_order_resp.status_code == 200, b_order_resp.text)
        b_order_id = b_order_resp.json()["id"]

        # ==============================================================
        # 断言：B token 列表看不到 A 的 runs/projects/orders/agents/audit/usage
        # ==============================================================

        b_runs = client.get("/api/runs", headers=b_headers).json()["runs"]
        b_run_ids = {r["id"] for r in b_runs}
        check("B token 列表看不到 A 的 run（且能看到自己的）",
              a_run_id not in b_run_ids and b_run_id in b_run_ids, f"b_run_ids={b_run_ids}")

        b_projects = client.get("/api/projects", headers=b_headers).json()["projects"]
        b_project_ids = {p["id"] for p in b_projects}
        check("B token 列表看不到 A 的 project（且能看到自己的）",
              a_project_id not in b_project_ids and b_project_id in b_project_ids, f"b_project_ids={b_project_ids}")

        b_orders = client.get("/api/orders", headers=b_headers).json()["orders"]
        b_order_ids = {o["id"] for o in b_orders}
        check("B token 列表看不到 A 的 order（且能看到自己的）",
              a_order_id not in b_order_ids and b_order_id in b_order_ids, f"b_order_ids={b_order_ids}")

        b_agents = client.get("/api/agents", headers=b_headers).json()["agents"]
        b_agent_ids = {a["id"] for a in b_agents}
        check("B token 列表看不到 A 的用户 Agent（且能看到自己的，builtin 仍共享可见）",
              a_agent_id not in b_agent_ids and b_agent_id in b_agent_ids, f"b_agent_ids={b_agent_ids}")

        b_audit = client.get("/api/audit", headers=b_headers).json()["entries"]
        b_audit_blob = json.dumps(b_audit, ensure_ascii=False)
        check("B token audit 只含 B 自己的记录（数量 + 内容双重核验）",
              len(b_audit) == 1 and a_agent_name not in b_audit_blob and b_agent_name in b_audit_blob,
              f"len={len(b_audit)} blob={b_audit_blob[:300]}")

        b_usage = client.get("/api/usage", headers=b_headers).json()
        check("B token usage 只计 B 自己（runs=1, creations=1，未混入 A 的用量）",
              b_usage["totals"]["runs"] == 1 and b_usage["totals"]["creations"] == 1, str(b_usage))

        # ==============================================================
        # 断言：B 读 / 删 A 的用户 Agent → 404；B artifact 越权读 → 404
        # ==============================================================

        r = client.get(f"/api/agents/{a_agent_id}", headers=b_headers)
        check("B 读 A 的用户 Agent → 404（不泄露存在性）", r.status_code == 404, f"got {r.status_code}: {r.text}")

        r = client.request("DELETE", f"/api/agents/{a_agent_id}", json={"confirm_name": a_agent_name}, headers=b_headers)
        check("B 删 A 的用户 Agent → 404（不泄露存在性）", r.status_code == 404, f"got {r.status_code}: {r.text}")

        r = client.get(f"/api/artifacts/{a_artifact_id}", headers=b_headers)
        check("B 越权读 A 的 artifact → 404", r.status_code == 404, f"got {r.status_code}: {r.text}")

        # ==============================================================
        # 断言：Viewer 角色（B 租户新建一个）POST 创建 Agent → 403
        # ==============================================================

        viewer_pw = "viewer-pw-12345"
        db.insert_user(tenant_id=b_tenant_id, name="viewer1", role="Viewer",
                        password_hash=auth.hash_password(viewer_pw))
        login_resp = client.post("/api/auth/login", json={
            "slug": "tenant-b-t5", "name": "viewer1", "password": viewer_pw,
        })
        check("Viewer 用户登录成功（拿到 token 才能测 403，不是测登录本身）",
              login_resp.status_code == 200, login_resp.text)
        viewer_headers = auth_header(login_resp.json()["token"])

        r = client.post("/api/agents/create", json={"goal": "Viewer 不该能建的 Agent", "runtime": "hermes"},
                         headers=viewer_headers)
        check("Viewer 角色 POST 创建 Agent → 403", r.status_code == 403, f"got {r.status_code}: {r.text}")

        # ==============================================================
        # 断言：无 token = 默认租户（A）可读自己数据
        # ==============================================================

        anon_runs = client.get("/api/runs", headers={}).json()["runs"]
        anon_run_ids = {r["id"] for r in anon_runs}
        check("无 token 回退默认租户，可读到自己（A）的数据", a_run_id in anon_run_ids, f"anon_run_ids={anon_run_ids}")

        me_resp = client.get("/api/auth/me", headers={}).json()
        check("无 token 时 /api/auth/me 明确标记 authenticated=false",
              me_resp["authenticated"] is False and me_resp["tenant"]["slug"] == db.DEFAULT_TENANT_SLUG,
              str(me_resp))

    print(f"\n共 {_PASS + _FAIL} 项检查：{_PASS} 通过，{_FAIL} 失败")
    return 0 if _FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
