"""FR-A4 · 架构图自动绘制 服务化管线 + FR-A5 · 服务化适配机制的第一个落地样例
+ 需求域 D FR-D1 · 图谱行业规范化增量（业务架构 / 产品功能架构 / 业务流程
泳道图三型 + 动态展示，2026-07 迭代）。

管线（Doc B §2 设计原则 2 — LLM 外围 + 确定性内核，闸是脚本不是模型自评）：

    1. 取该 run 的需求文档 Artifact 内容作输入摘要
    2. planner 模型（fake 模式用各图型的固定 few-shot 示例当 spec）产 spec JSON
    3. 结构预校验（业务/产品架构=`arch_spec_schema.validate_spec` + Doc D
       行业分层关键字预检；泳道=`swimlane_spec_schema.validate_spec`）→ 不过，
       把问题喂回重试
    4. 子进程跑渲染内核 --check（业务/产品架构=vendored `render_arch.py`；
       泳道=`backend/swimlane/render_swimlane.py`；两者都绝不 `import` 进
       主进程，见各自模块顶部注释）
    5. `--check` 不过 → 把 report.json 的具体失败项喂回重试；总尝试 ≤3；
       3 次不过 SSE error 留痕，不入正式 Artifact
    6. 通过 → svg+png（+ animate=true 时另一份 `..._动态.svg`）存
       `data/runs/run-<id>/`，登记 Artifact（业务/产品架构 type=diagram_arch；
       泳道 type=diagram_flow）

`backend/scripts/spike_arch_spec.py`（FR-A5 20 例 spike）直接复用本模块的
`get_spec`/`run_render`/`MAX_ATTEMPTS`（`get_spec` 是 `get_arch_spec(kind=
"product_arch", ...)` 的向后兼容别名，签名保持不变），让 spike 跑的就是这条
生产代码路径本身，不是一份可能与生产实现悄悄 drift 的平行实现。

**FR-D1 T1.2 旧路由兼容口径（写在这里，遇到疑问回来看）**：
`POST /api/runs/{id}/arch-diagram`（M2 遗留路由）保留为
`POST /api/runs/{id}/diagram` body `{"type":"product_arch","animate":false}`
的**契约级**别名——同一 URL、同一 SSE 事件词表（新增字段是纯增量，旧消费方
可忽略）、同一 artifact 落盘种类（diagram_arch）。但它**不是**内容级冻结：
`product_arch` 这个 kind 本身在本次迭代升级为 Doc D §3 的行业分层 prompt/
few-shot/预检（`diagram_prompts.PRODUCT_ARCH_SYSTEM`），不再是旧的通用
Client/Gateway/Services/Data 示例——这是本次迭代的意图（产品功能架构本就要
从"能跑"升级到"合规"），不是回归。`diagram_prompts.precheck_layered_industry`
的"宁宽勿窄"CJK-only 触发规则进一步兜底：真正会被行业分层关键字硬约束的，
只有层名已经是中文的 spec（新 prompt 引导下的常态输出），不会追杀历史遗留
的纯英文层名 spec。

**FR-D4 治理副本口径（Skill 进化会用到，写在这里避免散落）**：本模块的
`diagram_prompts.*_SYSTEM` 常量是"生产真正发给模型的 prompt"，T2 skill 种子
把同一份文本另存进 `skill_version.content_md` 的 ```prompt-template 围栏
段——那是一份**可独立演化的治理副本**，T3 进化发布之后允许与本模块的常量
分道扬镳（发布只翻转 skill_version 状态，不会反向回写/热加载进本模块）。
`get_arch_spec`/`get_swimlane_spec` 的 `system_prompt_override` 参数正是为
T3 进化实验开的口子：用候选/基线 content_md 里的 prompt-template 文本临时
顶替 `diagram_prompts` 里的常量，走一遍真实「产 spec→预检→渲染 --check」，
而不需要为实验单独平行实现一套生成逻辑。
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from typing import AsyncIterator, Optional

from . import agents_service, arch_spec_schema, artifact_util, auth, db, diagram_prompts, swimlane_spec_schema
from .deepseek_client import chat_complete, has_api_key
from .llm_json import extract_json

HERE = os.path.dirname(os.path.abspath(__file__))
VENDOR_DIR = os.path.join(HERE, "vendor", "arch_diagram")
RENDER_SCRIPT = os.path.join(VENDOR_DIR, "render_arch.py")
SWIMLANE_RENDER_SCRIPT = os.path.join(HERE, "swimlane", "render_swimlane.py")
# FR-E1b（需求域 E v01.1）：宣传动画渲染器复用本模块 run_render 的子进程守护
# （P2-2 临时目录 try/finally、P2-3 进程组 SIGKILL 收割孙进程）——kind="promo"
# 分派到本脚本，promo_service.py 因此自动继承这些修复，不另造一套守护。
PROMO_RENDER_SCRIPT = os.path.join(HERE, "promo_motion", "render_promo.py")
_RENDER_SCRIPT_BY_KIND = {"swimlane": SWIMLANE_RENDER_SCRIPT, "promo": PROMO_RENDER_SCRIPT}

MAX_ATTEMPTS = 3
_RENDER_TIMEOUT_S = 30  # 实测单次渲染 ~0.6s（Doc B FR-A4）；30s 给足冗余而不至于挂死 SSE 流
_DOC_EXCERPT_CHARS = 6000

# T4 · spike 实测 pass@1=35%，主因①JSON 截断②超时③（spike 脚本自身的）解析
# 异常未走重试——生产 attempt 循环本就把 get_arch_spec/get_swimlane_spec 的
# 异常按可重试失败处理，这里补的是让截断/超时更不容易发生：更大的
# max_tokens 上限、更宽裕但仍有界的单次超时。
_SPEC_MAX_TOKENS = 4096
_SPEC_TIMEOUT_S = 120.0

DIAGRAM_KINDS = ("business_arch", "product_arch", "process_swimlane")

_ARCH_KIND_CONFIG = {
    "business_arch": {
        "system": diagram_prompts.BUSINESS_ARCH_SYSTEM,
        "example_spec": diagram_prompts.BUSINESS_ARCH_EXAMPLE_SPEC,
        "precheck_kw": diagram_prompts.BUSINESS_ARCH_PRECHECK_KW,
    },
    "product_arch": {
        "system": diagram_prompts.PRODUCT_ARCH_SYSTEM,
        "example_spec": diagram_prompts.PRODUCT_ARCH_EXAMPLE_SPEC,
        "precheck_kw": diagram_prompts.PRODUCT_ARCH_PRECHECK_KW,
    },
}

_ARTIFACT_TYPE_BY_KIND = {
    "business_arch": "diagram_arch",
    "product_arch": "diagram_arch",
    "process_swimlane": "diagram_flow",
}

_TITLE_BY_KIND = {
    "business_arch": "业务架构图",
    "product_arch": "产品功能架构图",
    "process_swimlane": "业务流程泳道图",
}


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


# --------------------------------------------------------------------------
# spec generation (real LLM 或 fake 固定样例) — 复用于生产管线、spike 脚本
# 与 skill 进化实验（system_prompt_override）
# --------------------------------------------------------------------------

def _arch_spec_prompt(doc_excerpt: str, idea_label: str, feedback: str) -> str:
    fb = f"上一轮生成未通过校验，请按以下反馈修正后重新输出完整 spec JSON：{feedback}\n\n" if feedback else ""
    return (
        f"{fb}产品需求文档摘要（用于提炼系统的分层架构，不要照抄文字，要提炼为组件/层/数据流）：\n"
        f"{doc_excerpt}\n\n"
        f"架构图标题建议使用：{idea_label}\n"
        "请输出符合 schema 的完整 JSON spec 本体——只输出 JSON，紧凑格式，遵守 system "
        "prompt 里的规模上限与行业分层规范。"
    )


def _swimlane_spec_prompt(doc_excerpt: str, idea_label: str, feedback: str) -> str:
    fb = f"上一轮生成未通过校验，请按以下反馈修正后重新输出完整 spec JSON：{feedback}\n\n" if feedback else ""
    return (
        f"{fb}产品需求文档摘要（用于提炼核心业务流程，不要照抄文字，要提炼为角色/活动/判断/流转）：\n"
        f"{doc_excerpt}\n\n"
        f"流程图标题建议使用：{idea_label}\n"
        "请输出符合 schema 的完整 JSON spec 本体——只输出 JSON，紧凑格式，遵守 system "
        "prompt 里的规模上限。"
    )


class SpecGenerationError(ValueError):
    """Raised when the model's raw output isn't parseable JSON (T4: 解析
    失败/无 JSON/截断). Distinct from a plain ValueError only so callers can
    build a sharper retry hint without string-sniffing the message."""


async def get_arch_spec(kind: str, doc_excerpt: str, idea_label: str, feedback: str = "", *,
                         tenant_slug: Optional[str] = None, usage: Optional[dict] = None,
                         system_prompt_override: Optional[str] = None) -> dict:
    """FAKE 模式（HERMES_FAKE_LLM=1）：直接用该 kind 的 few-shot 示例当 spec
    （title 换成 idea 截断），不打真实模型调用。真实模式：调用 planner 模型
    （`agents_service.MODEL_PLANNER`）。

    `system_prompt_override`（可选，T3 skill 进化实验用）：绕过
    `diagram_prompts` 里的常量，改用调用方传入的 prompt-template 文本——让
    "基线 vs 候选" 对比走的是同一段生产代码，不是平行实现。fake 模式下完全
    忽略这个参数（fake 模式本就不碰真实模型调用，见 T3 evolve 的 fake-mode
    口径：两侧在 fake 模式下产出完全相同的 canned spec，只有渲染 --check
    是真实的）。

    `usage`（可选）：按 T1.8 口径把本次 prompt+system 长度计入 `chars_in`、
    raw 响应长度计入 `chars_out`（tokens_est 由调用方汇总 //3）。
    `tenant_slug`（可选）：per-tenant DeepSeek key 解析（FR-B4）。"""
    cfg = _ARCH_KIND_CONFIG[kind]
    if agents_service.FAKE:
        spec = json.loads(json.dumps(cfg["example_spec"], ensure_ascii=False))
        spec["title"] = idea_label
        if usage is not None:
            usage["chars_in"] += len(doc_excerpt) + len(idea_label)
            usage["chars_out"] += len(json.dumps(cfg["example_spec"], ensure_ascii=False))
        return spec
    system_prompt = system_prompt_override or cfg["system"]
    prompt = _arch_spec_prompt(doc_excerpt, idea_label, feedback)
    raw = await chat_complete(
        prompt, system=system_prompt, model=agents_service.MODEL_PLANNER,
        temperature=0.3, max_tokens=_SPEC_MAX_TOKENS, tenant_slug=tenant_slug, timeout_s=_SPEC_TIMEOUT_S,
    )
    if usage is not None:
        usage["chars_in"] += len(prompt) + len(system_prompt)
        usage["chars_out"] += len(raw)
    try:
        return extract_json(raw)
    except Exception as exc:
        raise SpecGenerationError(
            f"{type(exc).__name__}: {exc}（原始输出 {len(raw)} 字符，可能被截断）"
        ) from exc


async def get_spec(doc_excerpt: str, idea_label: str, feedback: str = "", *,
                    tenant_slug: Optional[str] = None, usage: Optional[dict] = None) -> dict:
    """向后兼容别名，专为 `backend/scripts/spike_arch_spec.py` 保留原始
    签名不变——等价于 `get_arch_spec("product_arch", ...)`。不要改这个函数
    的签名；新代码请直接调用 `get_arch_spec`。"""
    return await get_arch_spec("product_arch", doc_excerpt, idea_label, feedback,
                                tenant_slug=tenant_slug, usage=usage)


async def get_swimlane_spec(doc_excerpt: str, idea_label: str, feedback: str = "", *,
                             tenant_slug: Optional[str] = None, usage: Optional[dict] = None,
                             system_prompt_override: Optional[str] = None) -> dict:
    """泳道图 spec 生成 — 结构与 `get_arch_spec` 对称，独立函数而非塞进同一个
    函数用 kind 分支，因为 schema/prompt/fake 样例三者形状都不同（lanes/
    nodes/edges vs layers/nodes/groups/edges），硬合并只会让两条分支互相
    绕来绕去，可读性更差。"""
    if agents_service.FAKE:
        spec = json.loads(json.dumps(diagram_prompts.SWIMLANE_EXAMPLE_SPEC, ensure_ascii=False))
        spec["title"] = idea_label
        if usage is not None:
            usage["chars_in"] += len(doc_excerpt) + len(idea_label)
            usage["chars_out"] += len(json.dumps(diagram_prompts.SWIMLANE_EXAMPLE_SPEC, ensure_ascii=False))
        return spec
    system_prompt = system_prompt_override or diagram_prompts.SWIMLANE_SYSTEM
    prompt = _swimlane_spec_prompt(doc_excerpt, idea_label, feedback)
    raw = await chat_complete(
        prompt, system=system_prompt, model=agents_service.MODEL_PLANNER,
        temperature=0.3, max_tokens=_SPEC_MAX_TOKENS, tenant_slug=tenant_slug, timeout_s=_SPEC_TIMEOUT_S,
    )
    if usage is not None:
        usage["chars_in"] += len(prompt) + len(system_prompt)
        usage["chars_out"] += len(raw)
    try:
        return extract_json(raw)
    except Exception as exc:
        raise SpecGenerationError(
            f"{type(exc).__name__}: {exc}（原始输出 {len(raw)} 字符，可能被截断）"
        ) from exc


def validate_spec_for_kind(kind: str, spec: dict) -> list[str]:
    """结构预校验入口，按 kind 分派 + （业务/产品架构额外叠加）行业分层关键字
    预检。两段校验互补，不是互斥：`arch_spec_schema`/`swimlane_spec_schema`
    管"这是不是一个能被渲染内核消费的合法 spec"；
    `diagram_prompts.precheck_layered_industry` 管"这个合法 spec 是否满足
    Doc D §3 的行业语义硬约束"。"""
    if kind == "process_swimlane":
        return swimlane_spec_schema.validate_spec(spec)
    problems = arch_spec_schema.validate_spec(spec)
    cfg = _ARCH_KIND_CONFIG[kind]
    problems += diagram_prompts.precheck_layered_industry(spec, **cfg["precheck_kw"])
    return problems


# --------------------------------------------------------------------------
# render subprocess — never import the vendored/swimlane render scripts
# into this process
# --------------------------------------------------------------------------

def run_render(spec_path: str, outdir: str, basename: str, *, kind: str = "arch", animate: str = "none") -> dict:
    """Runs the vendored `render_arch.py --check` (kind="arch", default —
    keeps `backend/scripts/spike_arch_spec.py`'s exact 3-positional-arg call
    working unchanged), `backend/swimlane/render_swimlane.py --check`
    (kind="swimlane"), or `backend/promo_motion/render_promo.py --check`
    (kind="promo", FR-E1b) as a subprocess and returns the parsed
    `<basename>.report.json`. Raises RuntimeError on anything that keeps the
    report from ever being written (crash, missing system deps like
    `rsvg-convert`, timeout). `--animate svg` is only appended for the
    arch/swimlane kernels; the promo renderer is always animated (no flag)."""
    script = _RENDER_SCRIPT_BY_KIND.get(kind, RENDER_SCRIPT)
    cmd = [sys.executable, script, "--spec", spec_path, "--outdir", outdir, "--basename", basename, "--check"]
    if animate == "svg":
        cmd += ["--animate", "svg"]
    # P2-3（评审修复）：render 内部会再起 rsvg-convert 等孙进程；朴素
    # subprocess.run 超时只杀直接子进程，孙进程成孤儿。start_new_session
    # 把整棵进程树放进独立进程组，超时对组 SIGKILL 兜底收割。
    popen = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             text=True, start_new_session=True)
    try:
        out, err = popen.communicate(timeout=_RENDER_TIMEOUT_S)
    except subprocess.TimeoutExpired as exc:
        try:
            os.killpg(os.getpgid(popen.pid), signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        popen.communicate()
        raise RuntimeError(f"{os.path.basename(script)} 超时（>{_RENDER_TIMEOUT_S}s）: {exc}") from exc
    proc = subprocess.CompletedProcess(cmd, popen.returncode, out, err)
    report_path = os.path.join(outdir, f"{basename}.report.json")
    if not os.path.isfile(report_path):
        raise RuntimeError(
            f"{os.path.basename(script)} 未产出校验报告（exit {proc.returncode}）："
            f"{(proc.stderr or '')[-2000:]}"
        )
    with open(report_path, encoding="utf-8") as f:
        return json.load(f)


def report_failures(report: dict) -> list[str]:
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


def _persist_diagram(run_id: int, tenant_id: int, version: int, outdir: str, basename: str,
                      kind: str, animate: bool) -> dict:
    """Copies the passing attempt's svg+png (+ `..._动态.svg` when
    animate=True and the renderer produced an `-anim.svg`) into
    `data/runs/run-<id>/` and registers Artifact rows. Runs off the event
    loop (asyncio.to_thread) — file IO + sqlite writes.

    Returns `{"svg_artifact_id","png_artifact_id","filename","animated_artifact_id"}`
    (`animated_artifact_id` is None when animate=False or the renderer
    didn't emit an anim file)."""
    run_dir = os.path.join(db.RUNS_DIR, f"run-{run_id}")
    os.makedirs(run_dir, exist_ok=True)
    title = _TITLE_BY_KIND[kind]
    artifact_type = _ARTIFACT_TYPE_BY_KIND[kind]

    svg_filename = f"{title}_v{version}.svg"
    png_filename = f"{title}_v{version}.png"
    svg_final = os.path.join(run_dir, svg_filename)
    png_final = os.path.join(run_dir, png_filename)
    shutil.copyfile(os.path.join(outdir, f"{basename}.svg"), svg_final)
    shutil.copyfile(os.path.join(outdir, f"{basename}.png"), png_final)

    svg_id = db.insert_artifact(run_id=run_id, agent_def_id=None, tenant_id=tenant_id,
                                 type_=artifact_type, filename=svg_filename, path=svg_final,
                                 version=version, size=os.path.getsize(svg_final))
    png_id = db.insert_artifact(run_id=run_id, agent_def_id=None, tenant_id=tenant_id,
                                 type_=artifact_type, filename=png_filename, path=png_final,
                                 version=version, size=os.path.getsize(png_final))

    animated_id = None
    if animate:
        anim_src = os.path.join(outdir, f"{basename}-anim.svg")
        if os.path.isfile(anim_src):
            anim_filename = f"{title}_v{version}_动态.svg"
            anim_final = os.path.join(run_dir, anim_filename)
            shutil.copyfile(anim_src, anim_final)
            animated_id = db.insert_artifact(run_id=run_id, agent_def_id=None, tenant_id=tenant_id,
                                              type_=artifact_type, filename=anim_filename, path=anim_final,
                                              version=version, size=os.path.getsize(anim_final))

    return {"svg_artifact_id": svg_id, "png_artifact_id": png_id, "filename": svg_filename,
            "animated_artifact_id": animated_id}


# --------------------------------------------------------------------------
# Main SSE generator — consumed directly by the FastAPI route(s).
# --------------------------------------------------------------------------

async def generate_diagram_stream(run_id: int, kind: str, animate: bool, ctx: auth.Ctx) -> AsyncIterator[str]:
    """FR-D1 T1.1 unified endpoint body. `kind` in `DIAGRAM_KINDS`
    ("business_arch"/"product_arch" render via the vendored arch-diagram
    kernel; "process_swimlane" via `backend/swimlane/`). SSE event set is a
    superset of the pre-existing arch-diagram-only stream: status/attempt/
    check_report/done/error unchanged in meaning; `done` additionally
    carries `type` (echoes `kind`) and `animated_artifact_id` (nullable)."""
    if kind not in DIAGRAM_KINDS:
        yield _sse({"type": "error", "message": f"不支持的图型：{kind}，只能是 {DIAGRAM_KINDS} 之一"})
        return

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

    title = _TITLE_BY_KIND[kind]
    yield _sse({"type": "status", "text": "读取需求文档摘要…"})
    doc_text = await asyncio.to_thread(_read_text, doc_artifact["path"])
    doc_excerpt = doc_text[:_DOC_EXCERPT_CHARS]
    idea_label = artifact_util.truncate_label(run["idea_text"])

    feedback = ""
    passed = False
    pass_outdir: Optional[str] = None
    pass_basename: Optional[str] = None
    usage = {"chars_in": 0, "chars_out": 0}
    render_kind = "swimlane" if kind == "process_swimlane" else "arch"
    animate_flag = "svg" if animate else "none"

    for attempt in range(1, MAX_ATTEMPTS + 1):
        yield _sse({"type": "attempt", "n": attempt})
        yield _sse({"type": "status", "text": f"第 {attempt} 次尝试：生成{title} spec…"})

        try:
            if kind == "process_swimlane":
                spec = await get_swimlane_spec(doc_excerpt, idea_label, feedback,
                                                tenant_slug=ctx.tenant_slug, usage=usage)
            else:
                spec = await get_arch_spec(kind, doc_excerpt, idea_label, feedback,
                                            tenant_slug=ctx.tenant_slug, usage=usage)
        except Exception as exc:
            # T4 修复：无论具体异常类型，一律当可重试失败处理，反馈文案显式
            # 点名"截断/不完整 JSON"这个最常见根因并要求压缩规模。
            failures = [f"spec 生成/解析失败：{type(exc).__name__}: {exc}",
                        "你的输出不是完整 JSON（可能被截断），只输出紧凑 JSON，压缩规模，总长度控制在 2500 字符以内"]
            yield _sse({"type": "check_report", "passed": False, "failures": failures})
            feedback = "；".join(failures)
            continue

        problems = validate_spec_for_kind(kind, spec)
        if problems:
            yield _sse({"type": "check_report", "passed": False, "failures": problems})
            feedback = "schema/行业规范预校验未通过，请修正后重新输出完整 spec JSON：" + "；".join(problems)
            continue

        yield _sse({"type": "status", "text": "预校验通过，调用渲染内核…"})

        outdir = tempfile.mkdtemp(prefix=f"diagram-run{run_id}-a{attempt}-")
        basename = "diagram"
        keep = False
        # P2-2（评审修复）：mkdtemp 与清理之间隔着多个 yield，SSE 断连触发
        # GeneratorExit 会跳过原先散落各分支的 rmtree → try/finally 兜底；
        # finally 用同步 rmtree（GeneratorExit 传播期间不能再 await；临时目录
        # 只有几个小文件，同步删除无阻塞之虞）。
        try:
            spec_path = os.path.join(outdir, "spec.json")
            await asyncio.to_thread(_write_json, spec_path, spec)

            try:
                report = await asyncio.to_thread(run_render, spec_path, outdir, basename,
                                                  kind=render_kind, animate=animate_flag)
            except Exception as exc:
                failures = [f"渲染子进程失败：{type(exc).__name__}: {exc}"]
                yield _sse({"type": "check_report", "passed": False, "failures": failures})
                feedback = "；".join(failures)
                continue

            passed = bool(report.get("ok"))
            failures = report_failures(report)
            yield _sse({"type": "check_report", "passed": passed, "failures": failures})

            if passed:
                pass_outdir, pass_basename = outdir, basename
                keep = True
                break
            feedback = "render --check 未通过，请修正以下问题后重新产出完整 spec JSON：" + "；".join(failures)
        finally:
            if not keep:
                shutil.rmtree(outdir, True)

    tokens_est = (usage["chars_in"] + usage["chars_out"]) // 3
    await asyncio.to_thread(db.insert_usage_log, tenant_id=ctx.tenant_id, kind="diagram", tokens_est=tokens_est)

    if not passed or pass_outdir is None or pass_basename is None:
        yield _sse({"type": "error", "message": f"{title}生成失败（已重试 {MAX_ATTEMPTS} 次），未存入 Artifact"})
        return

    yield _sse({"type": "status", "text": "校验通过，落盘并登记 Artifact…"})
    version = doc_artifact["version"]
    result = await asyncio.to_thread(_persist_diagram, run_id, ctx.tenant_id, version,
                                      pass_outdir, pass_basename, kind, animate)
    await asyncio.to_thread(shutil.rmtree, pass_outdir, True)

    # NB: the SSE envelope's own `type` field is the event-type discriminator
    # ("done", matched by every consumer incl. this module's own tests) —
    # the diagram kind is carried in a *different* key, `diagram_type`, so it
    # can never collide with (and silently clobber, as a first draft of this
    # line briefly did) that discriminator.
    yield _sse({"type": "done", "svg_artifact_id": result["svg_artifact_id"],
                "png_artifact_id": result["png_artifact_id"], "filename": result["filename"],
                "diagram_type": kind, "animated_artifact_id": result["animated_artifact_id"]})


async def generate_arch_diagram_stream(run_id: int, ctx: auth.Ctx) -> AsyncIterator[str]:
    """Legacy alias for `POST /api/runs/{id}/arch-diagram` (Doc D NFR-5
    compat) — see this module's docstring "旧路由兼容口径" section for the
    exact compatibility contract (URL/SSE-vocabulary/artifact-kind frozen;
    generated diagram *content* upgrades to the new product_arch industry
    prompt, which is the intended effect of this iteration, not a
    regression)."""
    async for sse in generate_diagram_stream(run_id, "product_arch", False, ctx):
        yield sse
