"""FR-E1b · 宣传动画生成端点（需求域 E v01.1）。

管线与 `diagram_service.generate_diagram_stream` **同构**（LLM 外围 + 确定性内核，
闸是脚本不是模型自评）：

    1. 取该 run 需求文档的 `## 宣传方案` 节（缺该节回退全文摘要）作输入语境
    2. planner 模型（fake 模式用 `promo_motion.pm_spec.CANNED_SPEC` 固定样例）
       产宣传动画 spec JSON（紧凑约束：场景 3-6、总输出<2000 字符）
    3. 结构预校验 `pm_spec.validate_spec` → 不过把问题喂回重试
    4. 子进程跑 `render_promo.py --check`（复用 `diagram_service.run_render`
       的 kind="promo" 分派 → 自动继承 P2-2/P2-3 子进程守护）
    5. `--check` 不过 → report.json 失败项喂回重试；总尝试 ≤3；3 次不过 SSE
       error 留痕，不入 Artifact
    6. 通过 → 动画 SVG + 首场静帧海报 PNG 存 `data/runs/run-<id>/`，登记两行
       Artifact（type=promo_animation）；usage kind=promo_motion **独立记账**
       （不并入 diagram 桶）
    7. T5 · 从这份已过 --check 的 spec **确定性推导**（纯 Python，零额外 LLM）两件
       remotion-ready 交付件：`字幕_vN.srt`（type=promo_srt）与 `旁白配音稿_vN.md`
       （type=promo_voice）——对齐本机 `remotion-video` v1.1 skill 成片链

SSE 事件词表与 diagram 完全同构：status / attempt / check_report / done / error；
`done` = `{svg_artifact_id, poster_artifact_id|null, filename, srt_artifact_id,
voice_artifact_id}`（海报缺光栅化工具时 poster_artifact_id 为 null，动画 SVG /
SRT / 配音稿仍照常产出与落盘）。

视频文件渲染（mp4）仍属排除项待拍板（Doc E §5 + §6）——本端点只到 remotion-ready
素材（动画 SVG + 海报 + 字幕 + 配音稿），成片交本机 remotion-video skill。
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import tempfile
from typing import AsyncIterator, Optional

from . import agents_service, artifact_util, auth, db, diagram_service
from .deepseek_client import chat_complete, has_api_key
from .llm_json import extract_json
from .promo_motion import pm_deliverables, pm_spec

MAX_ATTEMPTS = diagram_service.MAX_ATTEMPTS
_DOC_EXCERPT_CHARS = 6000
# 紧凑约束（Doc E §6 T2）：总输出<2000 字符 → max_tokens 给足冗余但有界
_SPEC_MAX_TOKENS = 1600
_SPEC_TIMEOUT_S = 120.0
_TITLE = "宣传动画"

FAKE = agents_service.FAKE

# 与 pipeline promo 段 build_document 的落盘小节标题对齐（backend/pipeline.py
# build_document 第 4 节 = "## 宣传方案"）。
_PROMO_SECTION_HEADING = "## 宣传方案"


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


# --------------------------------------------------------------------------
# spec 生成（real LLM 或 fake 固定样例）
# --------------------------------------------------------------------------

PROMO_SYSTEM = (
    "你是宣传动画分镜 spec 生成器。根据产品的『宣传方案』文本，产出一份用于自研 SVG 动画"
    "渲染器的 JSON spec，只输出 JSON 本体，不要解释文字。\n"
    "schema：{\"title\":str, \"style\":\"tech\"|\"minimal\"|\"energetic\", "
    "\"scenes\":[{\"kind\":\"title\"|\"typewriter\"|\"features\"|\"stats\"|\"cta\", "
    "\"heading\":str, \"lines\":[str], \"duration_s\":number, \"accent_note\":str?}]}\n"
    "硬约束：场景 3-6 个，第 1 场用 kind=title 开场、最后一场用 kind=cta 收尾；"
    "单场 duration_s 在 2-15，总时长≤60；heading≤18 字，每条 line≤22 字、单场 lines≤5 条；"
    "kind=stats 的每条 line 用「标签｜NN%」形式（竖线后接百分比，横条按比例生长）；"
    "style 三选一并贴合产品调性（tech=技术/研发向深色青调，minimal=克制浅底墨字，"
    "energetic=活泼深底橙紫）。整体压到 2000 字符以内，输出紧凑 JSON、不要换行缩进。"
)


def _spec_prompt(promo_ctx: str, idea_label: str, feedback: str) -> str:
    fb = f"上一轮生成未通过校验，请按以下反馈修正后重新输出完整 spec JSON：{feedback}\n\n" if feedback else ""
    return (
        f"{fb}产品『宣传方案』文本（据此提炼分镜，不要照抄，要凝练成场景/标题/要点/时长）：\n"
        f"{promo_ctx}\n\n"
        f"动画标题建议使用：{idea_label}\n"
        "请输出符合 schema 的完整 JSON spec 本体——只输出紧凑 JSON，遵守 system prompt 的规模上限。"
    )


async def get_promo_spec(promo_ctx: str, idea_label: str, feedback: str = "", *,
                         tenant_slug: Optional[str] = None, usage: Optional[dict] = None) -> dict:
    """FAKE 模式：用 `pm_spec.CANNED_SPEC`（title 换成 idea 截断）当 spec，不打真实
    模型调用。真实模式：调用 planner 模型（`agents_service.MODEL_PLANNER`），解析
    失败按 `diagram_service.SpecGenerationError` 抛出，交由 attempt 循环喂回重试。"""
    if FAKE:
        spec = json.loads(json.dumps(pm_spec.CANNED_SPEC, ensure_ascii=False))
        spec["title"] = idea_label
        if usage is not None:
            usage["chars_in"] += len(promo_ctx) + len(idea_label)
            usage["chars_out"] += len(json.dumps(pm_spec.CANNED_SPEC, ensure_ascii=False))
        return spec
    prompt = _spec_prompt(promo_ctx, idea_label, feedback)
    raw = await chat_complete(
        prompt, system=PROMO_SYSTEM, model=agents_service.MODEL_PLANNER,
        temperature=0.4, max_tokens=_SPEC_MAX_TOKENS, tenant_slug=tenant_slug, timeout_s=_SPEC_TIMEOUT_S,
    )
    if usage is not None:
        usage["chars_in"] += len(prompt) + len(PROMO_SYSTEM)
        usage["chars_out"] += len(raw)
    try:
        return extract_json(raw)
    except Exception as exc:
        raise diagram_service.SpecGenerationError(
            f"{type(exc).__name__}: {exc}（原始输出 {len(raw)} 字符，可能被截断）"
        ) from exc


# --------------------------------------------------------------------------
# 需求文档 → 宣传方案节（输入语境）
# --------------------------------------------------------------------------

def extract_promo_section(doc_text: str) -> str:
    """取 `## 宣传方案` 节（到下一个 `## ` 或 EOF）；缺该节/为空则回退全文摘要
    （前 _DOC_EXCERPT_CHARS 字符）——数据诚实：没有宣传方案节时如实用全文，不假装
    有专门段落。"""
    if not doc_text:
        return ""
    idx = doc_text.find(_PROMO_SECTION_HEADING)
    if idx != -1:
        rest = doc_text[idx + len(_PROMO_SECTION_HEADING):]
        m = re.search(r"\n##\s", rest)
        section = rest[:m.start()] if m else rest
        section = section.strip()
        if section:
            return section[:_DOC_EXCERPT_CHARS]
    return doc_text[:_DOC_EXCERPT_CHARS]


def _read_text(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _write_json(path: str, obj: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def _persist_promo(run_id: int, tenant_id: int, version: int, outdir: str, basename: str,
                   spec: dict) -> dict:
    """把通过校验那次的动画 SVG（必有）+ 首场静帧海报 PNG（可能缺）拷进
    `data/runs/run-<id>/` 并登记 Artifact（type=promo_animation，svg+png 各一行）；
    海报缺失时只登记 svg 一行，poster_artifact_id 返回 None。

    T5：从 `spec`（已过 --check）确定性推导并落盘 `字幕_v<N>.srt`
    （type=promo_srt）与 `旁白配音稿_v<N>.md`（type=promo_voice），各登记一行。"""
    run_dir = os.path.join(db.RUNS_DIR, f"run-{run_id}")
    os.makedirs(run_dir, exist_ok=True)

    svg_filename = f"{_TITLE}_v{version}.svg"
    svg_final = os.path.join(run_dir, svg_filename)
    shutil.copyfile(os.path.join(outdir, f"{basename}.svg"), svg_final)
    svg_id = db.insert_artifact(run_id=run_id, agent_def_id=None, tenant_id=tenant_id,
                                type_="promo_animation", filename=svg_filename, path=svg_final,
                                version=version, size=os.path.getsize(svg_final))

    poster_id = None
    poster_src = os.path.join(outdir, f"{basename}_poster.png")
    if os.path.isfile(poster_src):
        png_filename = f"{_TITLE}_v{version}_海报.png"
        png_final = os.path.join(run_dir, png_filename)
        shutil.copyfile(poster_src, png_final)
        poster_id = db.insert_artifact(run_id=run_id, agent_def_id=None, tenant_id=tenant_id,
                                       type_="promo_animation", filename=png_filename, path=png_final,
                                       version=version, size=os.path.getsize(png_final))

    # T5 · remotion-ready 交付件（确定性推导，零 LLM）
    srt_filename = f"字幕_v{version}.srt"
    srt_path = os.path.join(run_dir, srt_filename)
    srt_size = db.write_file(srt_path, pm_deliverables.build_srt(spec))
    srt_id = db.insert_artifact(run_id=run_id, agent_def_id=None, tenant_id=tenant_id,
                                type_="promo_srt", filename=srt_filename, path=srt_path,
                                version=version, size=srt_size)

    voice_filename = f"旁白配音稿_v{version}.md"
    voice_path = os.path.join(run_dir, voice_filename)
    voice_size = db.write_file(voice_path, pm_deliverables.build_voice_script(spec, version))
    voice_id = db.insert_artifact(run_id=run_id, agent_def_id=None, tenant_id=tenant_id,
                                  type_="promo_voice", filename=voice_filename, path=voice_path,
                                  version=version, size=voice_size)

    return {"svg_artifact_id": svg_id, "poster_artifact_id": poster_id, "filename": svg_filename,
            "srt_artifact_id": srt_id, "voice_artifact_id": voice_id}


# --------------------------------------------------------------------------
# 主 SSE 生成器 — 由 app.py 的 POST /api/runs/{run_id}/promo-animation 直接消费
# --------------------------------------------------------------------------

async def generate_promo_animation_stream(run_id: int, ctx: auth.Ctx) -> AsyncIterator[str]:
    run = await asyncio.to_thread(db.get_pipeline_run, run_id)
    if run is None or run["tenant_id"] != ctx.tenant_id:
        yield _sse({"type": "error", "message": f"run {run_id} 不存在"})
        return

    doc_artifact = await asyncio.to_thread(diagram_service._latest_doc_artifact, run_id)
    if doc_artifact is None:
        yield _sse({"type": "error", "message": "该 run 暂无需求文档产出，请先完成 Pipeline 生成文档"})
        return

    if not FAKE and not has_api_key(ctx.tenant_slug):
        yield _sse({"type": "error", "message": "DEEPSEEK_API_KEY 未配置，无法调用 planner 模型"})
        return

    yield _sse({"type": "status", "text": "读取宣传方案…"})
    doc_text = await asyncio.to_thread(_read_text, doc_artifact["path"])
    promo_ctx = extract_promo_section(doc_text)
    idea_label = artifact_util.truncate_label(run["idea_text"])

    feedback = ""
    passed = False
    pass_outdir: Optional[str] = None
    pass_basename: Optional[str] = None
    pass_spec: Optional[dict] = None
    usage = {"chars_in": 0, "chars_out": 0}

    for attempt in range(1, MAX_ATTEMPTS + 1):
        yield _sse({"type": "attempt", "n": attempt})
        yield _sse({"type": "status", "text": f"第 {attempt} 次尝试：生成宣传动画 spec…"})

        try:
            spec = await get_promo_spec(promo_ctx, idea_label, feedback,
                                        tenant_slug=ctx.tenant_slug, usage=usage)
        except Exception as exc:
            failures = [f"spec 生成/解析失败：{type(exc).__name__}: {exc}",
                        "你的输出不是完整 JSON（可能被截断），只输出紧凑 JSON，压缩规模，总长度控制在 2000 字符以内"]
            yield _sse({"type": "check_report", "passed": False, "failures": failures})
            feedback = "；".join(failures)
            continue

        problems = pm_spec.validate_spec(spec)
        if problems:
            yield _sse({"type": "check_report", "passed": False, "failures": problems})
            feedback = "schema 预校验未通过，请修正后重新输出完整 spec JSON：" + "；".join(problems)
            continue

        yield _sse({"type": "status", "text": "预校验通过，调用宣传动画渲染内核…"})
        outdir = tempfile.mkdtemp(prefix=f"promo-run{run_id}-a{attempt}-")
        basename = "promo"
        keep = False
        try:
            spec_path = os.path.join(outdir, "spec.json")
            await asyncio.to_thread(_write_json, spec_path, spec)

            try:
                report = await asyncio.to_thread(diagram_service.run_render, spec_path, outdir, basename,
                                                 kind="promo", animate="none")
            except Exception as exc:
                failures = [f"渲染子进程失败：{type(exc).__name__}: {exc}"]
                yield _sse({"type": "check_report", "passed": False, "failures": failures})
                feedback = "；".join(failures)
                continue

            passed = bool(report.get("ok"))
            failures = diagram_service.report_failures(report)
            yield _sse({"type": "check_report", "passed": passed, "failures": failures})

            if passed:
                pass_outdir, pass_basename, pass_spec = outdir, basename, spec
                keep = True
                break
            feedback = "render --check 未通过，请修正以下问题后重新产出完整 spec JSON：" + "；".join(failures)
        finally:
            if not keep:
                shutil.rmtree(outdir, True)

    tokens_est = (usage["chars_in"] + usage["chars_out"]) // 3
    # usage kind=promo_motion 独立记账（不并入 diagram 桶，Doc E §6 T2）
    await asyncio.to_thread(db.insert_usage_log, tenant_id=ctx.tenant_id, kind="promo_motion", tokens_est=tokens_est)

    if not passed or pass_outdir is None or pass_basename is None or pass_spec is None:
        yield _sse({"type": "error", "message": f"宣传动画生成失败（已重试 {MAX_ATTEMPTS} 次），未存入 Artifact"})
        return

    yield _sse({"type": "status", "text": "校验通过，落盘并登记 Artifact（含字幕/配音稿）…"})
    version = doc_artifact["version"]
    result = await asyncio.to_thread(_persist_promo, run_id, ctx.tenant_id, version,
                                     pass_outdir, pass_basename, pass_spec)
    await asyncio.to_thread(shutil.rmtree, pass_outdir, True)

    yield _sse({"type": "done", "svg_artifact_id": result["svg_artifact_id"],
                "poster_artifact_id": result["poster_artifact_id"], "filename": result["filename"],
                "srt_artifact_id": result["srt_artifact_id"], "voice_artifact_id": result["voice_artifact_id"]})
