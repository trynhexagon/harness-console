#!/usr/bin/env python3
"""Wave 5b（需求域 E v01.1）后端自验脚本 —— T1 宣传动画渲染器（canned spec →
动画 SVG 含 SMIL / begin 链递增 / 海报 PNG 魔数；--check 各失败项可触发）/
T2 生成端点 E2E（done 双 artifact / 重试路径 / usage kind=promo_motion / RBAC /
跨租户）/ T3 AI 校验检查模式（来源标注在文首 / 独立版本计数 / usage kind=ai_review /
user 模式回归不破坏 / invalid_mode 400）。

独立可跑（从仓库根目录或任意目录）：
    python3 backend/tests/wave5b_promo_motion_check.py

运行/断言纪律同 `wave5_promo_feedback_check.py`：TestClient + tempdir +
HERMES_FAKE_LLM=1，每条断言打印 ✓/✗ 一行；全部通过 exit 0，任一失败 exit 1。
既有五脚本回归仍以其自身为权威（tenant 18 / version 31 / wave3 61 / skill 35 /
wave5 45）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

_TMP_DATA_DIR = tempfile.mkdtemp(prefix="hermes-wave5b-")
os.environ["HERMES_FAKE_LLM"] = "1"
os.environ["HERMES_DATA_DIR"] = _TMP_DATA_DIR

from fastapi.testclient import TestClient  # noqa: E402

from backend import auth, db, promo_service  # noqa: E402
from backend.app import app  # noqa: E402
from backend.promo_motion import pm_spec  # noqa: E402

_PASS = 0
_FAIL = 0
_RENDER_SCRIPT = os.path.join(_REPO_ROOT, "backend", "promo_motion", "render_promo.py")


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
        if line.startswith("data: "):
            events.append(json.loads(line[len("data: "):]))
    return events


def render_cli(spec: dict, basename: str = "promo") -> tuple:
    """跑 render_promo.py --check 子进程；返回 (exit_code, outdir, report_dict|None)。"""
    outdir = tempfile.mkdtemp(prefix="w5b-render-")
    spec_path = os.path.join(outdir, "spec.json")
    with open(spec_path, "w", encoding="utf-8") as f:
        json.dump(spec, f, ensure_ascii=False)
    proc = subprocess.run(
        [sys.executable, _RENDER_SCRIPT, "--spec", spec_path, "--outdir", outdir,
         "--basename", basename, "--check", "--png-scale", "2"],
        capture_output=True, text=True,
    )
    report_path = os.path.join(outdir, f"{basename}.report.json")
    report = None
    if os.path.isfile(report_path):
        with open(report_path, encoding="utf-8") as f:
            report = json.load(f)
    return proc.returncode, outdir, report


def _status_map(report: dict) -> dict:
    return {c["name"]: c["status"] for c in report["checks"]}


def run_pipeline(client: TestClient, idea: str, headers: dict) -> tuple:
    resp = client.post("/api/pipeline/run", json={"idea": idea}, headers=headers)
    assert resp.status_code == 200, resp.text[:300]
    persisted = next((e for e in _sse_events(resp) if e.get("type") == "persisted"), None)
    assert persisted is not None, resp.text[-600:]
    return persisted["run_id"], persisted["artifact_id"]


def post_promo(client: TestClient, run_id: int, headers: dict):
    resp = client.post(f"/api/runs/{run_id}/promo-animation", headers=headers)
    events = _sse_events(resp) if resp.status_code == 200 else []
    return resp, events


def post_feedback(client: TestClient, run_id: int, body: dict, headers: dict):
    resp = client.post(f"/api/runs/{run_id}/feedback", json=body, headers=headers)
    events = _sse_events(resp) if resp.status_code == 200 else []
    return resp, events


def main() -> int:
    print(f"HERMES_DATA_DIR = {_TMP_DATA_DIR}\n")
    db.init_db()

    # ==================================================================
    # T1 · 渲染器直跑（canned spec → 动画 SVG + 海报 PNG + --check 全绿）
    # ==================================================================
    code, outdir, report = render_cli(pm_spec.CANNED_SPEC)
    check("render_promo --check canned 退出码 0", code == 0, f"exit={code}")
    check("report ok=true", bool(report) and report.get("ok") is True, str(report)[:200] if report else "无 report")
    check("report 校验项 ≥7", bool(report) and len(report["checks"]) >= 7,
          str(len(report["checks"])) if report else "无")
    smap = _status_map(report) if report else {}
    for name in ("spec_valid", "scene_count", "scene_durations", "total_duration",
                 "text_in_bounds", "svg_parses", "animation_chain", "contrast"):
        check(f"检查项 {name} = ok", smap.get(name) == "ok", str(smap.get(name)))

    svg_path = os.path.join(outdir, "promo.svg")
    svg_text = open(svg_path, encoding="utf-8").read() if os.path.isfile(svg_path) else ""
    check("动画 SVG 含 SMIL <animate> 元素", "<animate" in svg_text, "")
    check("动画 SVG 场景组数 == 场景数（data-scene 标记）",
          svg_text.count("data-scene=") == len(pm_spec.CANNED_SPEC["scenes"]),
          str(svg_text.count("data-scene=")))
    anim_detail = next((c.get("detail") for c in report["checks"] if c["name"] == "animation_chain"), {}) if report else {}
    starts = anim_detail.get("scene_starts", []) if isinstance(anim_detail, dict) else []
    check("场景显现时刻（begin 链）严格递增",
          len(starts) == len(pm_spec.CANNED_SPEC["scenes"]) and all(starts[i] > starts[i - 1] for i in range(1, len(starts))),
          str(starts))

    poster_path = os.path.join(outdir, "promo_poster.png")
    poster_bytes = open(poster_path, "rb").read(8) if os.path.isfile(poster_path) else b""
    check("海报 PNG 存在且魔数正确", poster_bytes == b"\x89PNG\r\n\x1a\n", str(poster_bytes))
    check("poster_output 检查项 ok（含尺寸）",
          smap.get("poster_output") == "ok", str(smap.get("poster_output")))

    # ==================================================================
    # T1 · --check 各失败项可触发（造坏 spec）
    # ==================================================================
    from copy import deepcopy
    base_scene = deepcopy(pm_spec.CANNED_SPEC["scenes"][2])

    s9 = deepcopy(pm_spec.CANNED_SPEC)
    s9["scenes"] = [deepcopy(base_scene) for _ in range(9)]
    c9, _, r9 = render_cli(s9, "s9")
    check("9 场景 → 退出码 1 且 scene_count fail",
          c9 == 1 and r9 and _status_map(r9).get("scene_count") == "fail", str(_status_map(r9)) if r9 else "无")

    s20 = deepcopy(pm_spec.CANNED_SPEC)
    s20["scenes"][1]["duration_s"] = 20
    c20, _, r20 = render_cli(s20, "s20")
    check("单场 20s → scene_durations fail",
          c20 == 1 and r20 and _status_map(r20).get("scene_durations") == "fail",
          str(_status_map(r20)) if r20 else "无")

    slong = deepcopy(pm_spec.CANNED_SPEC)
    slong["scenes"][0]["heading"] = "超长标题内容" * 600
    cl, _, rl = render_cli(slong, "slong")
    check("超长文本 → text_in_bounds fail",
          cl == 1 and rl and _status_map(rl).get("text_in_bounds") == "fail",
          str(_status_map(rl)) if rl else "无")

    with TestClient(app) as client:
        # ==============================================================
        # T2 · 生成端点 E2E（fake，默认租户 A）
        # ==============================================================
        run_id, doc_id = run_pipeline(client, "冒烟：库存周转看板", {})
        resp, events = post_promo(client, run_id, {})
        check("POST promo-animation HTTP 200", resp.status_code == 200, resp.text[:200])
        attempts = [e for e in events if e.get("type") == "attempt"]
        checks_evt = [e for e in events if e.get("type") == "check_report"]
        done = next((e for e in events if e.get("type") == "done"), None)
        check("promo SSE 有 attempt 事件", len(attempts) >= 1, str(attempts))
        check("promo SSE 有 check_report passed=true",
              any(c.get("passed") is True for c in checks_evt), str(checks_evt))
        check("promo done 带 svg_artifact_id", bool(done) and done.get("svg_artifact_id"), str(done))
        check("promo done 带 poster_artifact_id（非空，环境有 rsvg-convert）",
              bool(done) and done.get("poster_artifact_id") is not None, str(done))
        check("promo done 文件名 宣传动画_v1.svg",
              bool(done) and done.get("filename") == "宣传动画_v1.svg", str(done))

        runs = client.get("/api/runs", headers={}).json()["runs"]
        this_run = next((r for r in runs if r["id"] == run_id), None)
        promo_arts = [a for a in this_run["artifacts"] if a["type"] == "promo_animation"] if this_run else []
        check("run artifacts 含 2 行 promo_animation（svg+png）", len(promo_arts) == 2, str(promo_arts))

        pm_usage = db.get_conn().execute(
            "SELECT COUNT(*) AS n FROM usage_log WHERE kind='promo_motion' AND tenant_id=?",
            (db.DEFAULT_TENANT_ID,)).fetchone()["n"]
        check("usage_log 记 1 条 kind=promo_motion（独立记账）", pm_usage == 1, f"got {pm_usage}")

        svg_resp = client.get(f"/api/artifacts/{done['svg_artifact_id']}", headers={}) if done else None
        check("动画 SVG artifact 可取且 content-type=image/svg+xml 含 <animate>",
              bool(svg_resp) and svg_resp.status_code == 200
              and svg_resp.headers["content-type"].startswith("image/svg+xml")
              and "<animate" in svg_resp.text, svg_resp.status_code if svg_resp else "无")
        png_resp = client.get(f"/api/artifacts/{done['poster_artifact_id']}", headers={}) if done and done.get("poster_artifact_id") else None
        check("海报 PNG artifact 可取且魔数正确",
              bool(png_resp) and png_resp.status_code == 200 and png_resp.content[:8] == b"\x89PNG\r\n\x1a\n",
              png_resp.status_code if png_resp else "无")

        # ---- T5 · remotion-ready 交付件（SRT 字幕 + 旁白配音稿）----
        check("promo done 带 srt_artifact_id / voice_artifact_id",
              bool(done) and done.get("srt_artifact_id") and done.get("voice_artifact_id"), str(done))
        srt_art = next((a for a in this_run["artifacts"] if a["type"] == "promo_srt"), None) if this_run else None
        voice_art = next((a for a in this_run["artifacts"] if a["type"] == "promo_voice"), None) if this_run else None
        check("run artifacts 含 promo_srt 且文件名 字幕_v1.srt",
              bool(srt_art) and srt_art["filename"] == "字幕_v1.srt", str(srt_art))
        check("run artifacts 含 promo_voice 且文件名 旁白配音稿_v1.md",
              bool(voice_art) and voice_art["filename"] == "旁白配音稿_v1.md", str(voice_art))

        srt_text = client.get(f"/api/artifacts/{done['srt_artifact_id']}", headers={}).text if done else ""
        # 解析 SRT：条目块以「序号\n时间轴」开头；末条 end 时刻 == 场景时长之和
        import re as _re
        cues = _re.findall(r"(\d\d):(\d\d):(\d\d),(\d{3})\s*-->\s*(\d\d):(\d\d):(\d\d),(\d{3})", srt_text)
        canned_scenes = pm_spec.CANNED_SPEC["scenes"]
        total_lines = sum(len(s.get("lines") or []) for s in canned_scenes)
        total_dur_ms = int(round(sum(float(s["duration_s"]) for s in canned_scenes) * 1000))
        check("SRT 字幕条数 == 各场景 lines 条数之和",
              len(cues) == total_lines, f"cues={len(cues)} lines={total_lines}")
        def _ms(h, m, s, ms):
            return ((int(h) * 60 + int(m)) * 60 + int(s)) * 1000 + int(ms)
        starts_ms = [_ms(*c[:4]) for c in cues]
        ends_ms = [_ms(*c[4:]) for c in cues]
        mono = all(ends_ms[i] <= starts_ms[i + 1] + 1 for i in range(len(cues) - 1)) and all(
            ends_ms[i] >= starts_ms[i] for i in range(len(cues)))
        check("SRT 时间轴单调（每条 start≤end、条间不回退）", mono, str(list(zip(starts_ms, ends_ms))[:3]))
        check("SRT 末条终止时刻 == 场景时长之和",
              bool(ends_ms) and abs(ends_ms[-1] - total_dur_ms) <= 2, f"last_end={ends_ms[-1] if ends_ms else None} total={total_dur_ms}")

        voice_text = client.get(f"/api/artifacts/{done['voice_artifact_id']}", headers={}).text if done else ""
        scene_rows = sum(voice_text.count(f"| S{i} |") for i in range(1, len(canned_scenes) + 1))
        check("旁白配音稿含场景数行（每场景一行 | S{i} |）",
              scene_rows == len(canned_scenes), f"rows={scene_rows} scenes={len(canned_scenes)}")
        check("旁白配音稿含本地渲染指引（Piper + remotion-video + BGM）",
              all(k in voice_text for k in ("piper", "remotion-video", "BGM", "字幕_v1.srt")), voice_text[:120])

        # ---- 重试路径：monkeypatch get_promo_spec 首次产坏 spec（9 场景）----
        orig_spec = promo_service.get_promo_spec
        state = {"n": 0}

        async def _flaky(*a, **k):
            state["n"] += 1
            if state["n"] == 1:
                return {"title": "坏", "style": "tech",
                        "scenes": [{"kind": "features", "heading": "H", "lines": ["a"], "duration_s": 4} for _ in range(9)]}
            return await orig_spec(*a, **k)

        promo_service.get_promo_spec = _flaky
        try:
            resp_r, events_r = post_promo(client, run_id, {})
        finally:
            promo_service.get_promo_spec = orig_spec
        fail_reports = [c for c in events_r if c.get("type") == "check_report" and c.get("passed") is False]
        done_r = next((e for e in events_r if e.get("type") == "done"), None)
        check("重试路径：首次 check_report 失败后仍最终 done",
              len(fail_reports) >= 1 and bool(done_r) and done_r.get("svg_artifact_id"),
              f"fails={len(fail_reports)} done={done_r}")

        # ---- RBAC Viewer 403 + 跨租户 404 ----
        viewer_pw = "viewer-pw-12345"
        db.insert_user(tenant_id=db.DEFAULT_TENANT_ID, name="viewer-w5b", role="Viewer",
                       password_hash=auth.hash_password(viewer_pw))
        vlogin = client.post("/api/auth/login", json={
            "slug": db.DEFAULT_TENANT_SLUG, "name": "viewer-w5b", "password": viewer_pw})
        v_headers = auth_header(vlogin.json()["token"]) if vlogin.status_code == 200 else {}
        rv, _ = post_promo(client, run_id, v_headers)
        check("Viewer 发起宣传动画 → 403", rv.status_code == 403, f"{rv.status_code}: {rv.text[:120]}")

        reg = client.post("/api/auth/register-tenant", json={
            "tenant_name": "B Wave5b", "slug": "tenant-b-w5b", "admin_name": "b-admin",
            "password": "b-admin-pw-12345"})
        b_headers = auth_header(reg.json()["token"]) if reg.status_code == 200 else {}
        rb, eb = post_promo(client, run_id, b_headers)
        # 跨租户：RBAC 通过（B admin 是 Admin），但流内 run 归属校验 → error 事件
        cross_err = rb.status_code == 200 and any(e.get("type") == "error" for e in eb)
        check("B 租户对 A 的 run 发起宣传动画 → 流内 error（存在性掩蔽）",
              cross_err, f"{rb.status_code}: {[e.get('type') for e in eb]}")

        # ==============================================================
        # T3 · AI 校验检查模式 E2E
        # ==============================================================
        # 先来一条 user 反馈（占用 user 计数 v1），验证独立计数
        ru1, eu1 = post_feedback(client, run_id, {"feedback_text": "生成太慢；但文档结构不错。"}, {})
        du1 = next((e for e in eu1 if e.get("type") == "done"), None)
        check("user 反馈 v1（缺 mode 向后兼容）",
              ru1.status_code == 200 and du1 and du1["filename"] == "反馈分析_v1.md", str(du1))

        ra1, ea1 = post_feedback(client, run_id, {"mode": "ai_review"}, {})
        da1 = next((e for e in ea1 if e.get("type") == "done"), None)
        check("ai_review HTTP 200（忽略 feedback_text，空文本也可）", ra1.status_code == 200, ra1.text[:150])
        check("ai_review 独立计数 v1（不受 user v1 影响）",
              bool(da1) and da1["version"] == 1 and da1["filename"] == "AI校验报告_v1.md", str(da1))

        ai_doc = client.get(f"/api/artifacts/{da1['artifact_id']}", headers={}).text if da1 else ""
        check("ai_review 报告含来源标注「AI 校验自检 · 非用户反馈」",
              "来源：AI 校验自检 · 非用户反馈" in ai_doc, ai_doc[:160])
        after_fm = ai_doc.split("---", 2)[2].lstrip() if ai_doc.count("---") >= 2 else ai_doc
        check("来源标注在文首（frontmatter 后第一行即来源块引用）",
              after_fm.startswith("> 来源：AI 校验自检 · 非用户反馈"), after_fm[:80])
        check("ai_review frontmatter 标注 mode: ai_review", "mode: ai_review" in ai_doc, ai_doc[:200])
        for dim in ("## 需求一致性", "## 完整性", "## 可行性", "## 体验风险"):
            check(f"ai_review 含四维之「{dim}」", dim in ai_doc, ai_doc[:200])

        ai_usage = db.get_conn().execute(
            "SELECT COUNT(*) AS n FROM usage_log WHERE kind='ai_review' AND tenant_id=?",
            (db.DEFAULT_TENANT_ID,)).fetchone()["n"]
        check("usage_log 记 1 条 kind=ai_review（独立记账）", ai_usage == 1, f"got {ai_usage}")

        # 第二次 ai_review → v2；且 user 计数不被 ai_review 污染
        ra2, ea2 = post_feedback(client, run_id, {"mode": "ai_review"}, {})
        da2 = next((e for e in ea2 if e.get("type") == "done"), None)
        check("二次 ai_review → v2（独立递增）",
              bool(da2) and da2["version"] == 2 and da2["filename"] == "AI校验报告_v2.md", str(da2))

        ru2, eu2 = post_feedback(client, run_id, {"feedback_text": "再补：导出不好找。", "mode": "user"}, {})
        du2 = next((e for e in eu2 if e.get("type") == "done"), None)
        check("user 反馈 v2（不被 ai_review 报告污染计数）",
              bool(du2) and du2["version"] == 2 and du2["filename"] == "反馈分析_v2.md", str(du2))

        # invalid_mode 400
        r_badmode = client.post(f"/api/runs/{run_id}/feedback", json={"mode": "bogus"}, headers={})
        check("非法 mode → 400 invalid_mode",
              r_badmode.status_code == 400 and r_badmode.json().get("error") == "invalid_mode",
              f"{r_badmode.status_code}: {r_badmode.text[:120]}")

        # user 模式空文本仍 400（回归不破坏）
        r_empty = client.post(f"/api/runs/{run_id}/feedback", json={"feedback_text": ""}, headers={})
        check("user 模式空文本仍 400 invalid_feedback",
              r_empty.status_code == 400 and r_empty.json().get("error") == "invalid_feedback",
              f"{r_empty.status_code}: {r_empty.text[:120]}")

    print(f"\n共 {_PASS + _FAIL} 项检查：{_PASS} 通过，{_FAIL} 失败")
    return 0 if _FAIL == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
