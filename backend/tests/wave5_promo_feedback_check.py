#!/usr/bin/env python3
"""Wave 5（需求域 E）后端自验脚本 — T1 管线第 4 段「宣传方案」promo /
T2 反馈分析回路（SSE·落盘·artifact·usage·版本递增·400/404/403 守卫）/
T3 两内置 Agent 种子（PRM-05/FBK-06）+ 6 listing + 取号 07 + 二次 init 幂等。

独立可跑（从仓库根目录，或任意目录——脚本自己把仓库根目录插进 sys.path）：
    python3 backend/tests/wave5_promo_feedback_check.py

运行/断言纪律同 `wave3_diagram_skill_monitor_check.py`：TestClient + tempdir +
HERMES_FAKE_LLM=1，每条断言打印 ✓/✗ 一行；全部通过 exit 0，任意一条失败
exit 1。只覆盖需求域 E 新增面；既有 M1-D 回归仍以四份既有脚本为权威
（tenant_isolation 18 / version_snapshot 31 / wave3 61 / skill_stats 35）。
"""
from __future__ import annotations

import json
import os
import sys
import tempfile

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

_TMP_DATA_DIR = tempfile.mkdtemp(prefix="hermes-wave5-")
os.environ["HERMES_FAKE_LLM"] = "1"
os.environ["HERMES_DATA_DIR"] = _TMP_DATA_DIR

from fastapi.testclient import TestClient  # noqa: E402

from backend import auth, db  # noqa: E402
from backend.app import app  # noqa: E402

_PASS = 0
_FAIL = 0

_PROMO_COMPONENTS = ("TitleSlide", "TypeWriter", "MacTerminal", "CodeBlock", "ProgressBar")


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


def run_pipeline_capture(client: TestClient, idea: str, headers: dict) -> tuple[int, int, list[dict]]:
    resp = client.post("/api/pipeline/run", json={"idea": idea}, headers=headers)
    assert resp.status_code == 200, f"pipeline run HTTP {resp.status_code}: {resp.text[:300]}"
    events = _sse_events(resp)
    persisted = next((e for e in events if e.get("type") == "persisted"), None)
    assert persisted is not None, f"pipeline never persisted: {resp.text[-800:]}"
    return persisted["run_id"], persisted["artifact_id"], events


def post_feedback(client: TestClient, run_id: int, text, headers: dict):
    resp = client.post(f"/api/runs/{run_id}/feedback", json={"feedback_text": text}, headers=headers)
    events = _sse_events(resp) if resp.status_code == 200 else []
    return resp, events


def main() -> int:
    print(f"HERMES_DATA_DIR = {_TMP_DATA_DIR}\n")
    db.init_db()

    with TestClient(app) as client:
        # ==============================================================
        # T3(a) · 种子：6 内置 + 6 listing（在建任何 user agent 之前锚定）
        # ==============================================================
        agents_resp = client.get("/api/agents", headers={}).json()
        check("GET /api/agents builtin_count == 6", agents_resp["builtin_count"] == 6,
              f"got {agents_resp['builtin_count']}")
        codes = {a["code"] for a in agents_resp["agents"]}
        check("内置含 PRM-05 宣传方案 Agent", "PRM-05" in codes, str(sorted(codes)))
        check("内置含 FBK-06 反馈分析 Agent", "FBK-06" in codes, str(sorted(codes)))
        prm = next((a for a in agents_resp["agents"] if a["code"] == "PRM-05"), None)
        fbk = next((a for a in agents_resp["agents"] if a["code"] == "FBK-06"), None)
        check("PRM-05 role=Promo Planner 且 builtin", bool(prm) and prm["role"] == "Promo Planner" and prm["builtin"],
              str(prm))
        check("FBK-06 role=Feedback Analyst 且 builtin",
              bool(fbk) and fbk["role"] == "Feedback Analyst" and fbk["builtin"], str(fbk))

        listings = client.get("/api/listings", headers={}).json()["listings"]
        check("listings 恰好 6 条（6 内置各一）", len(listings) == 6, f"got {len(listings)}")
        lcodes = {l["code"] for l in listings}
        check("listing 含 PRM-05/FBK-06", {"PRM-05", "FBK-06"}.issubset(lcodes), str(sorted(lcodes)))
        prm_listing = next((l for l in listings if l["code"] == "PRM-05"), None)
        check("PRM-05 listing = subscription ¥99 占位",
              bool(prm_listing) and prm_listing["pricing_model"] == "subscription" and prm_listing["price"] == 99.0,
              str(prm_listing))

        # PRM-05/FBK-06 已 published，出现在市场目录
        market = client.get("/api/market").json()
        mcodes = {a["code"] for a in market["agents"]}
        check("市场目录含 PRM-05/FBK-06（v1.0.0 published）", {"PRM-05", "FBK-06"}.issubset(mcodes),
              str(sorted(mcodes)))

        # PRM-05 Agent.md 含「边界」（做/不做）—— Doc E §4①
        prm_md = client.get(f"/api/agents/{prm['id']}/file/agent_md", headers={})
        check("PRM-05 Agent.md 含能力边界（做分镜/不做真实渲染）",
              prm_md.status_code == 200 and "不做" in prm_md.text and "渲染" in prm_md.text,
              f"{prm_md.status_code}: {prm_md.text[:120]}")

        # ==============================================================
        # T1 · 管线第 4 段 promo（fake 模式，默认租户 A 无 token）
        # ==============================================================
        run_id, doc_id, run_events = run_pipeline_capture(client, "冒烟测试：库存周转看板", {})

        promo_start = [e for e in run_events if e.get("type") == "stage_start" and e.get("stage") == "promo"]
        promo_content = [e for e in run_events if e.get("type") == "content" and e.get("stage") == "promo"]
        promo_done = [e for e in run_events if e.get("type") == "stage_done" and e.get("stage") == "promo"]
        check("promo 段 stage_start 事件（title=宣传方案）",
              len(promo_start) == 1 and promo_start[0].get("title") == "宣传方案", str(promo_start))
        check("promo 段有 content 流式事件", len(promo_content) > 0, f"got {len(promo_content)}")
        check("promo 段 stage_done 事件", len(promo_done) == 1, str(promo_done))
        # stage 顺序：promo 是最后一段（stage_done 序列末位是 promo）
        stage_done_order = [e["stage"] for e in run_events if e.get("type") == "stage_done"]
        check("promo 是最后一段（stage_done 顺序 req→prd→proto→promo）",
              stage_done_order == ["req", "prd", "proto", "promo"], str(stage_done_order))

        doc = client.get(f"/api/artifacts/{doc_id}", headers={}).text
        for sec in ("## 需求分析", "## PRD", "## 原型描述", "## 宣传方案"):
            check(f"落盘文档含四节之「{sec}」", sec in doc, doc[:200])
        check("宣传方案节含 ```jsx 围栏代码块", "```jsx" in doc, "")
        missing_comp = [c for c in _PROMO_COMPONENTS if c not in doc]
        check("JSX 只用 5 个预置组件且全部出现", not missing_comp, f"missing={missing_comp}")
        check("分镜脚本五列表头（场景|时长|画面|口播|字幕）",
              all(col in doc for col in ("场景", "时长", "画面", "口播", "字幕")) and "| 场景 |" in doc, "")
        check("视频参数含合法风格/分辨率预设（tech + 1080p）", "tech" in doc and "1080p" in doc, "")

        # ==============================================================
        # T2 · 反馈分析回路 全链
        # ==============================================================
        fb_text = ("生成速度太慢了，等了半天才出结果。文档结构还行但希望能分章节导航。"
                   "总体比人工整理快很多，值得用。")
        resp, events = post_feedback(client, run_id, fb_text, {})
        check("POST feedback HTTP 200", resp.status_code == 200, resp.text[:300])
        statuses = [e for e in events if e.get("type") == "status"]
        contents = [e for e in events if e.get("type") == "content"]
        done = next((e for e in events if e.get("type") == "done"), None)
        check("feedback SSE 有 status 进度事件（含落盘）",
              len(statuses) >= 2 and any("落盘" in s.get("text", "") for s in statuses), str(statuses))
        check("feedback SSE 有 content{delta} 流式正文",
              len(contents) > 0 and all("delta" in c for c in contents), f"got {len(contents)}")
        check("feedback SSE done 带 artifact_id/filename/version",
              bool(done) and all(k in done for k in ("artifact_id", "filename", "version")), str(done))
        check("首次反馈版本 version=1", bool(done) and done["version"] == 1, str(done))
        check("落盘文件名 反馈分析_v1.md", bool(done) and done["filename"] == "反馈分析_v1.md", str(done))

        fb_artifact_id = done["artifact_id"] if done else None
        fb_doc = client.get(f"/api/artifacts/{fb_artifact_id}", headers={}).text if fb_artifact_id else ""
        check("反馈产物含『## 反馈主题聚类』节", "## 反馈主题聚类" in fb_doc, fb_doc[:200])
        check("反馈产物含『## 改进意见』节", "## 改进意见" in fb_doc, fb_doc[:200])
        check("反馈产物含『新增诉求』标注（关联不上的诚实标注）", "新增诉求" in fb_doc, "")
        check("反馈产物逐字保真原始反馈文本", "生成速度太慢了" in fb_doc, "")

        # 产物进 run 的 artifacts 列表（监控/历史可见）
        runs = client.get("/api/runs", headers={}).json()["runs"]
        this_run = next((r for r in runs if r["id"] == run_id), None)
        fb_arts = [a for a in this_run["artifacts"] if a["type"] == "feedback_report"] if this_run else []
        check("run artifacts 列表含 feedback_report 产物", len(fb_arts) == 1, str(this_run))

        # usage 记账 kind=feedback（直查 DB —— usage 接口不单列 feedback 桶）
        fb_usage_n = db.get_conn().execute(
            "SELECT COUNT(*) AS n FROM usage_log WHERE kind='feedback' AND tenant_id=?",
            (db.DEFAULT_TENANT_ID,),
        ).fetchone()["n"]
        check("usage_log 记了 1 条 kind=feedback", fb_usage_n == 1, f"got {fb_usage_n}")

        # 版本 N 递增：同一 run 再来一次 → v2
        resp2, events2 = post_feedback(client, run_id, "再补一条：导出功能不好找。", {})
        done2 = next((e for e in events2 if e.get("type") == "done"), None)
        check("同 run 二次反馈版本 version=2（N 递增不覆盖）",
              bool(done2) and done2["version"] == 2 and done2["filename"] == "反馈分析_v2.md", str(done2))

        # ---- 守卫：空文本 / 纯空白 / 畸形 json / 跨租户 / Viewer ----
        r_empty, _ = post_feedback(client, run_id, "", {})
        check("空反馈文本 → 400 invalid_feedback",
              r_empty.status_code == 400 and r_empty.json().get("error") == "invalid_feedback",
              f"{r_empty.status_code}: {r_empty.text[:150]}")
        r_ws, _ = post_feedback(client, run_id, "    \n  ", {})
        check("纯空白反馈文本 → 400", r_ws.status_code == 400, f"{r_ws.status_code}: {r_ws.text[:150]}")

        r_bad = client.post(f"/api/runs/{run_id}/feedback", content="{not valid json",
                            headers={"Content-Type": "application/json"})
        check("畸形 json → 400 invalid_json",
              r_bad.status_code == 400 and r_bad.json().get("error") == "invalid_json",
              f"{r_bad.status_code}: {r_bad.text[:150]}")

        # 跨租户 404：注册租户 B，B 对 A 的 run 发反馈
        reg = client.post("/api/auth/register-tenant", json={
            "tenant_name": "B Wave5 租户", "slug": "tenant-b-wave5", "admin_name": "b-admin",
            "password": "b-admin-pw-12345",
        })
        check("注册租户 B 成功", reg.status_code == 200, reg.text[:200])
        b_headers = auth_header(reg.json()["token"]) if reg.status_code == 200 else {}
        r_cross, _ = post_feedback(client, run_id, "越权反馈", b_headers)
        check("B 对 A 的 run 发反馈 → 404（存在性掩蔽）", r_cross.status_code == 404,
              f"{r_cross.status_code}: {r_cross.text[:150]}")

        # Viewer 403
        viewer_pw = "viewer-pw-12345"
        db.insert_user(tenant_id=db.DEFAULT_TENANT_ID, name="viewer-w5", role="Viewer",
                        password_hash=auth.hash_password(viewer_pw))
        vlogin = client.post("/api/auth/login", json={
            "slug": db.DEFAULT_TENANT_SLUG, "name": "viewer-w5", "password": viewer_pw,
        })
        v_headers = auth_header(vlogin.json()["token"]) if vlogin.status_code == 200 else {}
        r_viewer, _ = post_feedback(client, run_id, "Viewer 尝试反馈", v_headers)
        check("Viewer 角色发反馈 → 403", r_viewer.status_code == 403, f"{r_viewer.status_code}: {r_viewer.text[:150]}")

        # ==============================================================
        # T3(b) · 取号自洽：6 内置后首个 user Agent 应得 -07
        # ==============================================================
        create_resp = client.post("/api/agents/create",
                                   json={"goal": "取号测试：盘点每周库存周转", "runtime": "hermes"}, headers={})
        check("创建 user Agent HTTP 200", create_resp.status_code == 200, create_resp.text[:300])
        reg_evt = next((e for e in _sse_events(create_resp) if e.get("type") == "registered"), None)
        new_code = reg_evt["agent"]["code"] if reg_evt else ""
        check("6 内置后首个 user Agent 取号为 -07", new_code.endswith("-07"), f"got {new_code!r}")

        # ==============================================================
        # T3(c) · 二次 init_db 幂等（现库有数据）：仍 6 内置 + 6 listing
        # ==============================================================
        db.init_db()
        builtin_n, _ = db.count_agents_by_origin()
        listing_n = db.get_conn().execute("SELECT COUNT(*) AS n FROM listing").fetchone()["n"]
        check("二次 init 后仍恰好 6 内置（幂等，不重复种子）", builtin_n == 6, f"got {builtin_n}")
        check("二次 init 后仍恰好 6 listing（幂等）", listing_n == 6, f"got {listing_n}")

    print(f"\n共 {_PASS + _FAIL} 项检查：{_PASS} 通过，{_FAIL} 失败")
    return 0 if _FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
