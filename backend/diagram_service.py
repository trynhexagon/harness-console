"""FR-A4 · 架构图自动绘制 服务化管线 + FR-A5 · 服务化适配机制的第一个落地样例。

管线（Doc B §2 设计原则 2 — LLM 外围 + 确定性内核，闸是脚本不是模型自评）：

    1. 取该 run 的需求文档 Artifact 内容作输入摘要
    2. planner 模型（fake 模式用 webapp-arch.json 当 spec）产 spec JSON
    3. `arch_spec_schema.validate_spec` 预校验 → 不过，把问题喂回重试
    4. 子进程跑 vendored `render_arch.py --check`（见 `backend/vendor/arch_diagram/`
       模块顶部注释：绝不 `import` 进主进程）
    5. `--check` 不过 → 把 report.json 的具体失败项喂回重试；总尝试 ≤3；
       3 次不过 SSE error 留痕，不入正式 Artifact
    6. 通过 → svg+png 存 `data/runs/run-<id>/`，两条 Artifact（type=diagram_arch）

`backend/scripts/spike_arch_spec.py`（FR-A5 20 例 spike）直接复用本模块的
`get_spec`/`run_render`/`MAX_ATTEMPTS`，让 spike 跑的就是这条生产代码路径本
身，不是一份可能与生产实现悄悄drift 的平行实现。
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess
import sys
import tempfile
from typing import AsyncIterator, Optional

from . import agents_service, arch_spec_schema, artifact_util, auth, db
from .deepseek_client import chat_complete, has_api_key
from .llm_json import extract_json

HERE = os.path.dirname(os.path.abspath(__file__))
VENDOR_DIR = os.path.join(HERE, "vendor", "arch_diagram")
RENDER_SCRIPT = os.path.join(VENDOR_DIR, "render_arch.py")
_WEBAPP_EXAMPLE_PATH = os.path.join(VENDOR_DIR, "webapp-arch.json")

MAX_ATTEMPTS = 3
_RENDER_TIMEOUT_S = 30  # 实测单次渲染 ~0.6s（Doc B FR-A4）；30s 给足冗余而不至于挂死 SSE 流
_DOC_EXCERPT_CHARS = 6000

# T4 · spike 实测 pass@1=35%，主因①JSON 截断②超时③（spike 脚本自身的）解析
# 异常未走重试——生产 `generate_arch_diagram_stream` 的 attempt 循环本就把
# get_spec 的异常按可重试失败处理（见该函数），这里补的是让截断/超时更不容易
# 发生：更大的 max_tokens 上限、更宽裕但仍有界的单次超时、以及在 prompt 里
# 显式限制产出规模（紧凑 JSON + 规模上限）从源头降低命中输出上限的概率。
_SPEC_MAX_TOKENS = 4096
_SPEC_TIMEOUT_S = 120.0

with open(_WEBAPP_EXAMPLE_PATH, encoding="utf-8") as _f:
    _WEBAPP_EXAMPLE_JSON = _f.read()


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


# --------------------------------------------------------------------------
# spec generation (real LLM 或 fake 固定样例) — 复用于生产管线与 spike 脚本
# --------------------------------------------------------------------------

_ARCH_SPEC_SYSTEM = (
    "你是架构图 spec 生成器。任务：根据一份产品需求文档摘要，产出一份符合 "
    "arch-diagram 引擎 JSON Schema 的分层架构图 spec。只输出 JSON 本体，不要代码块围栏，"
    "不要任何解释文字，不要在 JSON 前后添加任何说明性文字。\n\n"
    "Schema 说明：\n"
    "- title（必填 string）：架构图标题；subtitle（可选）；style（可选，"
    "'clean-light' | 'dark-tech'，默认 clean-light）\n"
    "- layers（必填，非空数组）：竖排层带，从上到下渲染。每层 "
    "{id(必填唯一string), label(必填string，层名), nodes(必填非空数组)}\n"
    "- node：{id(必填全局唯一string), label(必填string), sub(可选副标), "
    "emphasis(可选bool), tint(可选，'frontend'|'backend'|'database'|'cloud'|"
    "'security'|'bus'|'external')}\n"
    "- groups（可选数组）：把某层内若干节点框进一个容器。"
    "{label(必填), layer(必填，对应某层 id), members(必填非空数组，节点 id 列表)}\n"
    "- edges（可选数组）：{from(必填，节点 id 或 group label), to(必填，同上), "
    "kind(可选，'flow'|'dep'|'bidir'，默认 flow), label(可选), animated(可选bool，"
    "本服务不使用，可忽略)}\n"
    "- 所有 id 必须唯一；edges 的 from/to 必须引用真实存在的 node id 或 group label。\n\n"
    "**硬性规模上限（务必遵守，超限是历史上最常见的失败原因——输出被截断导致"
    "不是完整 JSON）**：\n"
    "- 最多 4 个 layer；每个 layer 最多 6 个 node\n"
    "- 每个 label 最多 14 个字（中文按字计，标点计入）\n"
    "- edges 最多 14 条\n"
    "- 整个 JSON 输出压缩为紧凑格式（不要缩进、不要多余空格/换行），总长度必须"
    "控制在 2500 字符以内\n"
    "- 用最小但能覆盖需求核心分层的结构表达架构，不要为了「看起来完整」堆砌"
    "节点——规模上限是硬约束，优先级高于覆盖细节\n\n"
    "下面是一个可运行的示例 spec（few-shot，仅供格式参考，内容与你要生成的架构无关，"
    "不要照抄其业务内容；示例本身未必满足上面的紧凑度要求，你的输出必须满足）：\n"
    f"{_WEBAPP_EXAMPLE_JSON}"
)


def _arch_spec_prompt(doc_excerpt: str, idea_label: str, feedback: str) -> str:
    fb = f"上一轮生成未通过校验，请按以下反馈修正后重新输出完整 spec JSON：{feedback}\n\n" if feedback else ""
    return (
        f"{fb}产品需求文档摘要（用于提炼系统的分层架构，不要照抄文字，要提炼为组件/层/数据流）：\n"
        f"{doc_excerpt}\n\n"
        f"架构图标题建议使用：{idea_label}\n"
        "请输出符合 schema 的完整 JSON spec 本体——只输出 JSON，紧凑格式，遵守 system "
        "prompt 里的规模上限。"
    )


class SpecGenerationError(ValueError):
    """Raised when the model's raw output isn't parseable JSON (T4: 解析
    失败/无 JSON/截断). Distinct from a plain ValueError only so callers can
    build a sharper retry hint without string-sniffing the message."""


async def get_spec(doc_excerpt: str, idea_label: str, feedback: str = "", *,
                    tenant_slug: Optional[str] = None, usage: Optional[dict] = None) -> dict:
    """FAKE 模式（HERMES_FAKE_LLM=1）：直接用 webapp-arch.json 当 spec（title
    换成 idea 截断），不打真实模型调用。真实模式：调用 planner 模型
    （`agents_service.MODEL_PLANNER`，与 FR-C1 的 planner 角色共用同一个环境
    变量配置，Doc B FR-A4 未额外要求单独的模型配置）。

    T4 健壮性修复：`max_tokens` 提到 `_SPEC_MAX_TOKENS`（≥4096，原 2200 太
    容易在复杂架构上截断）；单次尝试超时收紧到 `_SPEC_TIMEOUT_S`（120s，比
    live pipeline 默认的 180s 更紧，但比 spike 脚本原先包住整个 3-attempt
    循环的 60s 宽裕得多——那个 60s 才是 spike 报告里"②超时"的真正来源，
    见 `scripts/spike_arch_spec.py` 的修复说明）。解析失败在这里包成
    `SpecGenerationError`，附带原始输出长度，方便调用方判断是否像是被截断。

    `usage`（可选）：若传入，按 T1.8 口径把本次 prompt+system 长度计入
    `chars_in`、raw 响应长度计入 `chars_out`（tokens_est 由调用方汇总 //3）。
    `tenant_slug`（可选）：per-tenant DeepSeek key 解析（FR-B4）。"""
    if agents_service.FAKE:
        spec = json.loads(_WEBAPP_EXAMPLE_JSON)
        spec["title"] = idea_label
        if usage is not None:
            usage["chars_in"] += len(doc_excerpt) + len(idea_label)
            usage["chars_out"] += len(_WEBAPP_EXAMPLE_JSON)
        return spec
    prompt = _arch_spec_prompt(doc_excerpt, idea_label, feedback)
    raw = await chat_complete(
        prompt, system=_ARCH_SPEC_SYSTEM, model=agents_service.MODEL_PLANNER,
        temperature=0.3, max_tokens=_SPEC_MAX_TOKENS, tenant_slug=tenant_slug, timeout_s=_SPEC_TIMEOUT_S,
    )
    if usage is not None:
        usage["chars_in"] += len(prompt) + len(_ARCH_SPEC_SYSTEM)
        usage["chars_out"] += len(raw)
    try:
        return extract_json(raw)
    except Exception as exc:
        raise SpecGenerationError(
            f"{type(exc).__name__}: {exc}（原始输出 {len(raw)} 字符，可能被截断）"
        ) from exc


# --------------------------------------------------------------------------
# render subprocess — never import the vendored modules into this process
# --------------------------------------------------------------------------

def run_render(spec_path: str, outdir: str, basename: str) -> dict:
    """Runs vendored `render_arch.py --check` as a subprocess and returns
    the parsed `<basename>.report.json` (`{"ok": bool, "checks": [...]}`,
    13 items per `validate.py`). Raises RuntimeError on anything that keeps
    the report from ever being written (crash, missing system deps like
    `rsvg-convert`, timeout)."""
    cmd = [sys.executable, RENDER_SCRIPT, "--spec", spec_path, "--outdir", outdir,
           "--basename", basename, "--check"]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=_RENDER_TIMEOUT_S)
    except subprocess.TimeoutExpired as exc:
        raise RuntimeError(f"render_arch.py 超时（>{_RENDER_TIMEOUT_S}s）: {exc}") from exc
    report_path = os.path.join(outdir, f"{basename}.report.json")
    if not os.path.isfile(report_path):
        raise RuntimeError(
            f"render_arch.py 未产出校验报告（exit {proc.returncode}）："
            f"{(proc.stderr or '')[-2000:]}"
        )
    with open(report_path, encoding="utf-8") as f:
        return json.load(f)


def _report_failures(report: dict) -> list[str]:
    return [f"{c['name']}: {c.get('detail')}" for c in report.get("checks", []) if c.get("status") == "fail"]


def _latest_doc_artifact(run_id: int):
    docs = [a for a in db.list_artifacts_for_run(run_id) if a["type"] == "doc"]
    if not docs:
        return None
    return max(docs, key=lambda a: a["id"])


def _read_text(path: str) -> str:
    with open(path, encoding="utf-8") as f:
        return f.read()


def _write_json(path: str, obj: dict) -> None:
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=2)


def _persist_diagram(run_id: int, tenant_id: int, version: int, outdir: str, basename: str) -> tuple[int, int, str, str]:
    """Copies the passing attempt's svg+png into `data/runs/run-<id>/` and
    registers two Artifact rows (type=diagram_arch). Runs off the event
    loop (asyncio.to_thread) — file IO + sqlite writes."""
    run_dir = os.path.join(db.RUNS_DIR, f"run-{run_id}")
    os.makedirs(run_dir, exist_ok=True)
    svg_filename = f"架构图_v{version}.svg"
    png_filename = f"架构图_v{version}.png"
    svg_final = os.path.join(run_dir, svg_filename)
    png_final = os.path.join(run_dir, png_filename)
    shutil.copyfile(os.path.join(outdir, f"{basename}.svg"), svg_final)
    shutil.copyfile(os.path.join(outdir, f"{basename}.png"), png_final)

    svg_id = db.insert_artifact(run_id=run_id, agent_def_id=None, tenant_id=tenant_id,
                                 type_="diagram_arch", filename=svg_filename, path=svg_final,
                                 version=version, size=os.path.getsize(svg_final))
    png_id = db.insert_artifact(run_id=run_id, agent_def_id=None, tenant_id=tenant_id,
                                 type_="diagram_arch", filename=png_filename, path=png_final,
                                 version=version, size=os.path.getsize(png_final))
    return svg_id, png_id, svg_filename, png_filename


# --------------------------------------------------------------------------
# Main SSE generator — consumed directly by the FastAPI route.
# --------------------------------------------------------------------------

async def generate_arch_diagram_stream(run_id: int, ctx: auth.Ctx) -> AsyncIterator[str]:
    run = await asyncio.to_thread(db.get_pipeline_run, run_id)
    # FR-B4 T1.5 tenant isolation: a run belonging to another tenant is
    # reported identically to "doesn't exist" — no existence leak, same
    # masking pattern as agents_service.delete_agent's cross-tenant 404.
    if run is None or run["tenant_id"] != ctx.tenant_id:
        yield _sse({"type": "error", "message": f"run {run_id} 不存在"})
        return

    doc_artifact = await asyncio.to_thread(_latest_doc_artifact, run_id)
    if doc_artifact is None:
        yield _sse({"type": "error", "message": "该 run 暂无需求文档产出，请先完成 Pipeline 生成文档"})
        return

    if not agents_service.FAKE and not has_api_key(ctx.tenant_slug):
        yield _sse({"type": "error", "message": "DEEPSEEK_API_KEY 未配置，无法调用 planner 模型"})
        return

    yield _sse({"type": "status", "text": "读取需求文档摘要…"})
    doc_text = await asyncio.to_thread(_read_text, doc_artifact["path"])
    doc_excerpt = doc_text[:_DOC_EXCERPT_CHARS]
    idea_label = artifact_util.truncate_label(run["idea_text"])

    feedback = ""
    passed = False
    pass_outdir: Optional[str] = None
    pass_basename: Optional[str] = None
    usage = {"chars_in": 0, "chars_out": 0}

    for attempt in range(1, MAX_ATTEMPTS + 1):
        yield _sse({"type": "attempt", "n": attempt})
        yield _sse({"type": "status", "text": f"第 {attempt} 次尝试：生成架构图 spec…"})

        try:
            spec = await get_spec(doc_excerpt, idea_label, feedback, tenant_slug=ctx.tenant_slug, usage=usage)
        except Exception as exc:
            # T4 修复：无论具体异常类型，一律当可重试失败处理（已经是这样），
            # 但反馈文案改为显式点名"截断/不完整 JSON"这个最常见根因并要求
            # 压缩规模——而不是只把原始异常文本转述回去，让模型更容易对症
            # 下药（Doc B FR-A5 §2 原则 2：闸是脚本，但喂回的诊断要有信息量）。
            failures = [f"spec 生成/解析失败：{type(exc).__name__}: {exc}",
                        "你的输出不是完整 JSON（可能被截断），只输出紧凑 JSON，压缩层数/节点数/label 长度，总长度控制在 2500 字符以内"]
            yield _sse({"type": "check_report", "passed": False, "failures": failures})
            feedback = "；".join(failures)
            continue

        problems = arch_spec_schema.validate_spec(spec)
        if problems:
            yield _sse({"type": "check_report", "passed": False, "failures": problems})
            feedback = "schema 预校验未通过，请修正后重新输出完整 spec JSON：" + "；".join(problems)
            continue

        yield _sse({"type": "status", "text": "schema 预校验通过，调用渲染内核…"})

        outdir = tempfile.mkdtemp(prefix=f"arch-run{run_id}-a{attempt}-")
        basename = "arch"
        spec_path = os.path.join(outdir, "spec.json")
        await asyncio.to_thread(_write_json, spec_path, spec)

        try:
            report = await asyncio.to_thread(run_render, spec_path, outdir, basename)
        except Exception as exc:
            failures = [f"渲染子进程失败：{type(exc).__name__}: {exc}"]
            yield _sse({"type": "check_report", "passed": False, "failures": failures})
            feedback = "；".join(failures)
            await asyncio.to_thread(shutil.rmtree, outdir, True)
            continue

        passed = bool(report.get("ok"))
        failures = _report_failures(report)
        yield _sse({"type": "check_report", "passed": passed, "failures": failures})

        if passed:
            pass_outdir, pass_basename = outdir, basename
            break
        feedback = "render --check 未通过，请修正以下问题后重新产出完整 spec JSON：" + "；".join(failures)
        await asyncio.to_thread(shutil.rmtree, outdir, True)

    tokens_est = (usage["chars_in"] + usage["chars_out"]) // 3
    await asyncio.to_thread(db.insert_usage_log, tenant_id=ctx.tenant_id, kind="diagram", tokens_est=tokens_est)

    if not passed or pass_outdir is None or pass_basename is None:
        yield _sse({"type": "error", "message": f"架构图生成失败（已重试 {MAX_ATTEMPTS} 次），未存入 Artifact"})
        return

    yield _sse({"type": "status", "text": "校验通过，落盘并登记 Artifact…"})
    version = doc_artifact["version"]
    svg_id, png_id, svg_filename, _png_filename = await asyncio.to_thread(
        _persist_diagram, run_id, ctx.tenant_id, version, pass_outdir, pass_basename
    )
    await asyncio.to_thread(shutil.rmtree, pass_outdir, True)

    yield _sse({"type": "done", "svg_artifact_id": svg_id, "png_artifact_id": png_id, "filename": svg_filename})
