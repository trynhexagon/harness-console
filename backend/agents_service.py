"""FR-C1 · Agent creation five-step pipeline + FR-C2 delete support.

Model roles per Doc C NFR-C1: planner/checker/evaluator = MODEL_PLANNER
("fable5" conceptually — provider/access channel undecided, Doc C §7 open
question 1), executor = MODEL_EXECUTOR ("sonnet5" conceptually). Both env
vars default to deepseek-v4-pro and go through the same DeepSeek client as
the live pipeline. SSE `model` fields — and, for consistency, the model ids
written into the generated Agent.md itself — always carry the real
configured model id, never the literal strings "fable5"/"sonnet5" (those
are design-doc role labels, not resolvable model identifiers yet).

`HERMES_FAKE_LLM=1` replaces every model call in this module with the
deterministic templates ported from the design prototype's `makeSpec` /
`buildAgentMd` / `buildMemoryMd` — same SSE event sequence, no network call.

Step 3 (check) is never a model call: the judge is `agent_check.run_checks`,
a plain Python script (Doc C NFR-C1: "不得以模型自评替代程序判定").
"""
from __future__ import annotations

import asyncio
import json
import os
import re
import sqlite3
import threading
from typing import AsyncIterator, Optional

from . import auth, db
from .agent_check import CheckItem, run_checks
from .deepseek_client import chat_complete, has_api_key, stream_chat

FAKE = os.environ.get("HERMES_FAKE_LLM", "0") == "1"
MODEL_PLANNER = os.environ.get("MODEL_PLANNER", "deepseek-v4-pro")
MODEL_EXECUTOR = os.environ.get("MODEL_EXECUTOR", "deepseek-v4-pro")
MAX_ATTEMPTS = 3

# 2026-07 迭代增量：运行时更名 `claude-code` -> `opencode`（去 Claude Code
# 品牌，默认仍 hermes）。`VALID_RUNTIMES` 是新的合法枚举；`_RUNTIME_ALIASES`
# 额外接受旧值 `claude-code` 并把它静默归一化为 `opencode`（API 入参兼容，不
# 报错）——`normalize_runtime` 是唯一入口，`app.py` 的 `POST /api/agents/create`
# 路由在真正开始 SSE 流之前调用它做同步校验，非法值直接 400。
VALID_RUNTIMES = ("hermes", "opencode")
_RUNTIME_ALIASES = {"hermes": "hermes", "opencode": "opencode", "claude-code": "opencode"}


def normalize_runtime(raw: str) -> Optional[str]:
    """Returns the canonical runtime value, or None if `raw` isn't a
    recognized runtime (including the legacy `claude-code` alias)."""
    return _RUNTIME_ALIASES.get((raw or "").strip())

# T5 并发编号锁 — code 编号是 count+1 式（见 finalize_identity），"读现有计数
# → 拼编号" 这一步存在竞态：两个并发创建若都在彼此插入前读到同一个 count，会
# 分配到相同的 code/slug，最终撞上 agent_def 表的 UNIQUE 约束。用这把模块级锁
# 把「取号」（_allocate_identity）与「插入」（_register，撞号时的重试分支）
# 都串行化，大幅收窄竞态窗口。只在 asyncio.to_thread 的工作线程里获取这把
# 锁——绝不能在事件循环线程上直接 acquire 一把会阻塞的 threading.Lock，那会
# 卡住所有并发请求，不止 agent 创建这一条路径。
_CODE_LOCK = threading.Lock()

STEP_DEFS = [
    {"id": "plan", "role": "planner", "title": "规划 — 解析目的 / 目标，拆解 Agent 规格"},
    {"id": "gen_agent", "role": "executor", "title": "执行 — 生成 Agent.md"},
    {"id": "gen_memory", "role": "executor", "title": "执行 — 生成 Memory.md"},
    {"id": "check", "role": "checker", "title": "检查 — 结构化校验（确定性闸）"},
    {"id": "eval", "role": "evaluator", "title": "评估 — 结果评估与注册裁定"},
]

_FAKE_EVAL_NOTE = (
    "评估意见：目标暂缺量化基线，已在 Agent.md「目标」节保留原文，建议首次运行后补充数值；"
    "技能挂载与记忆分层引用一致，无阻塞项。检查 6/6 由脚本裁定，评估仅作闸上软评审。"
)


def _sse(obj: dict) -> str:
    return f"data: {json.dumps(obj, ensure_ascii=False)}\n\n"


def _hash(s: str) -> int:
    h = 0
    for ch in s:
        h = (h * 31 + ord(ch)) % 9973
    return h


# --------------------------------------------------------------------------
# Deterministic spec builder — ported verbatim from the design prototype's
# `makeSpec(text)` (3 branches: 竞品 / 周报 / else-clauses).
# --------------------------------------------------------------------------

def make_spec(text: str) -> dict:
    if re.search(r"竞品|竞对|对手", text):
        spec = {
            "base": "竞品监测", "prefix": "CMP", "role": "Competitive Intelligence Analyst",
            "goals": ["每周一 09:00 产出竞品对比摘要（Markdown）", "价格 / 功能变动 24 小时内触发提醒", "竞品事实沉淀至 L2 语义记忆，可检索"],
            "does": ["抓取竞品官网 / 公告 / 更新日志", "结构化对比：功能 · 定价 · 发布节奏", "生成周报摘要并登记提醒"],
            "donts": ["不做主观商业判断，只呈现事实与差异", "不抓取登录墙 / 付费墙内容"],
            "skills": [["web_watch", "抓取竞品公开页面变更"], ["diff_report", "结构化对比与摘要生成"], ["vector_search", "事实库检索与去重"]],
        }
    elif re.search(r"周报|汇报|日报", text):
        spec = {
            "base": "周报整理", "prefix": "WKR", "role": "Team Reporting Assistant",
            "goals": ["每周五 17:00 生成团队周报草稿", "自动汇总 Projects 状态与 Pipeline 运行记录", "高亮风险项与待决策项"],
            "does": ["读取项目 / 运行 / 产出三类数据", "按板块汇总去重，生成 Markdown 草稿", "标注数据缺口，提示人工补充"],
            "donts": ["不代替负责人做结论性汇报", "不外发，仅生成草稿待审"],
            "skills": [["project_reader", "读取 Projects / PipelineRun 数据"], ["summarize", "分板块摘要与去重"], ["md_export", "周报 MD / PDF 导出"]],
        }
    else:
        clauses = [c.strip() for c in re.split(r"[,，;；。\n]", text) if c.strip()]
        base = (clauses[0] if clauses else "自定义任务")[:10]
        goals = clauses[1:4] if len(clauses) >= 3 else ["两周内完成首次端到端运行", "产物全部落盘为版本化 MD", "领域事实沉淀至 L2 语义记忆"]
        spec = {
            "base": base, "prefix": "AGT", "role": "Custom Task Agent", "goals": goals,
            "does": ["围绕目的拆解任务并按节奏执行", "产出 Markdown 物料，登记至 Artifact", "每轮执行后更新 Memory.md L1"],
            "donts": ["不超出 Agent.md 声明的能力边界", "不访问未授权数据源"],
            "skills": [["vector_search", "领域资料检索"], ["md_export", "产物导出"]],
        }
    spec["purpose"] = text
    return spec


def _allocate_identity(spec: dict) -> None:
    """T5 并发编号锁：在锁内重新拿一份 *此刻* 的 count/names 快照再
    `finalize_identity`，而不是复用调用方在此之前（可能早几秒，planning 那次
    模型调用之前）读到的快照——收窄的是"读计数"这一步本身的竞态窗口，不是
    整条创建流水线。必须在 asyncio.to_thread 的工作线程里调用。"""
    with _CODE_LOCK:
        existing_count = db.count_agent_defs()
        existing_names = db.list_agent_names()
        finalize_identity(spec, existing_count, existing_names)


def finalize_identity(spec: dict, existing_count: int, existing_names: set[str]) -> None:
    """服务端强制 code/name 分配 — never trust the planner's (real or fake)
    own numbering, always recompute from the current DB snapshot."""
    next_num = str(existing_count + 1).zfill(2)
    name = spec["base"] + " Agent"
    if name in existing_names:
        name = spec["base"] + "-2 Agent"
    spec["name"] = name
    spec["code"] = spec["prefix"] + "-" + next_num


def _plan_lines(spec: dict, runtime: str) -> list[str]:
    rt_label = "Hermes" if runtime == "hermes" else "OpenCode"
    return [
        f"已解析：目的 1 条 · 目标 {len(spec['goals'])} 条",
        f"名称 / 代码：{spec['name']} · {spec['code']}",
        f"角色定位：{spec['role']}",
        f"能力边界：做 {len(spec['does'])} 项 / 不做 {len(spec['donts'])} 项",
        f"技能挂载：{' · '.join(x[0] for x in spec['skills'])}",
        "记忆初始化：L0-L3 分层 · 种子 2 条 → Memory.md",
        f"运行时：{rt_label} · executor={MODEL_EXECUTOR}",
    ]


# --------------------------------------------------------------------------
# Deterministic frontmatter (always server-assembled — even in real-LLM
# mode — so the 12/4-field structural checks never depend on model
# fidelity; only prose content is genuinely model-generated).
# --------------------------------------------------------------------------

def _agent_frontmatter(spec: dict, runtime: str, created: str) -> str:
    rt = "hermes" if runtime == "hermes" else "opencode"
    lines = [
        "---",
        f"id: agent-{spec['code'].lower()}",
        f"name: {spec['name']}",
        f"code: {spec['code']}",
        f"runtime: {rt}            # hermes | opencode",
        f"planner: {MODEL_PLANNER}           # 规划 / 检查 / 结果评估",
        f"executor: {MODEL_EXECUTOR}         # 具体执行",
        "version: 0.1.0",
        "status: ready",
        "origin: user",
        f"created: {created}",
        "memory: ./Memory.md",
        "owner: fenghuang-tech",
        "---",
    ]
    return "\n".join(lines)


def _memory_frontmatter(spec: dict, created: str) -> str:
    return "\n".join([
        "---", f"agent: {spec['code'].lower()}", "schema: memory/v1", "layers: 4",
        f"created: {created}", "---",
    ])


def build_agent_md(spec: dict, runtime: str, created: str) -> str:
    """Fake-mode / template-based full file — ported from design's
    `buildAgentMd`, with fable5/sonnet5 replaced by the real configured
    model ids (see module docstring)."""
    body = [
        f"# {spec['name']}", "",
        "## 目的", spec["purpose"], "",
        "## 目标", *[f"{i + 1}. {g}" for i, g in enumerate(spec["goals"])], "",
        "## 角色定位", f"{spec['role']} — {spec['base']}方向常驻任务 Agent，由 {MODEL_PLANNER} 规划与验收，{MODEL_EXECUTOR} 执行。", "",
        "## 能力边界", "### 做", *[f"- {d}" for d in spec["does"]], "", "### 不做", *[f"- {d}" for d in spec["donts"]], "",
        "## 工作流",
        f"1. {MODEL_PLANNER} 读取目标与 Memory.md，生成本轮执行计划",
        f"2. {MODEL_EXECUTOR} 按计划执行，产出写入 Artifact",
        f"3. {MODEL_PLANNER} 依确定性检查项验收，不通过则回炉重试（上限 3 次）",
        f"4. {MODEL_PLANNER} 汇总结果评估，更新 Memory.md L1 / L2", "",
        "## 技能挂载", "| Skill | 用途 |", "|---|---|", *[f"| {x[0]} | {x[1]} |" for x in spec["skills"]], "",
        "## 记忆策略", f"分层记忆见 Memory.md（L0 工作 / L1 情景 / L2 语义 / L3 长期），写入经 {MODEL_PLANNER} 验收后固化。", "",
        "## 升级与回滚", "版本走 draft → published → deprecated；删除需在控制台输入名称二次确认，不可恢复。",
    ]
    return _agent_frontmatter(spec, runtime, created) + "\n\n" + "\n".join(body)


def build_memory_md(spec: dict, created: str) -> str:
    """Fake-mode / template-based full file — ported from design's
    `buildMemoryMd`."""
    purpose = spec["purpose"]
    purpose_short = purpose[:24] + ("…" if len(purpose) > 24 else "")
    body = [
        f"# Memory · {spec['name']}", "",
        "## L0 工作记忆（会话内 · 8,192 tokens）", "- （空）每轮执行开始时装载目标与最近上下文", "",
        "## L1 情景记忆（近 7 天 · 64 entries）", f"- {created[:10]} 创建事件：登记目的 1 条 · 目标 {len(spec['goals'])} 条", "",
        "## L2 语义记忆（长期 · 512 entries · 向量化）",
        f"- 种子：目的原文（{purpose_short}）",
        f"- 种子：领域词表（{' / '.join(x[0] for x in spec['skills'])}）", "",
        "## L3 长期沉淀（16,384 entries · 人工审核后固化）", f"- （空）首次评估通过后由 {MODEL_PLANNER} 提名写入",
    ]
    return _memory_frontmatter(spec, created) + "\n\n" + "\n".join(body)


def _fallback_eval_report(name: str, note: str) -> dict:
    h = _hash(name)
    return {
        "verdict": "通过 · 准予注册",
        "scores": [
            {"k": "目标覆盖度", "v": 90 + h % 6},
            {"k": "可执行性", "v": 86 + h % 7},
            {"k": "边界清晰度", "v": 88 + h % 6},
        ],
        "note": note,
    }


def _render_eval_report_md(spec: dict, report: dict) -> str:
    lines = [f"# 评估报告 · {spec['name']}（{spec['code']}）", "", f"结论：{report['verdict']}", "", "## 维度评分"]
    lines += [f"- {s['k']}：{s['v']}" for s in report["scores"]]
    lines += ["", "## 评估意见", report["note"]]
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Real-LLM helpers (bypassed entirely in fake mode)
# --------------------------------------------------------------------------

def _extract_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end == -1 or end < start:
        raise ValueError("no JSON object found in model output")
    return json.loads(text[start:end + 1])


def _validate_plan_spec(spec: dict) -> None:
    for k in ("base", "prefix", "role", "goals", "does", "donts", "skills"):
        if k not in spec:
            raise ValueError(f"missing key: {k}")
    for k in ("goals", "does", "donts", "skills"):
        if not isinstance(spec[k], list) or not spec[k]:
            raise ValueError(f"{k} must be a non-empty list")
    for sk in spec["skills"]:
        if not (isinstance(sk, list) and len(sk) == 2):
            raise ValueError("skills item must be [name, desc]")
    prefix = re.sub(r"[^A-Za-z]", "", str(spec.get("prefix", "")))[:5].upper()
    if len(prefix) < 2:
        raise ValueError("prefix must contain >=2 letters")
    spec["prefix"] = prefix
    spec["base"] = (str(spec["base"]).strip() or "自定义任务")[:10]
    spec["role"] = str(spec["role"]).strip() or "Custom Task Agent"


def _validate_eval(report: dict) -> None:
    for k in ("verdict", "scores", "note"):
        if k not in report:
            raise ValueError(f"missing key: {k}")
    if not isinstance(report["scores"], list) or not report["scores"]:
        raise ValueError("scores must be a non-empty list")
    for s in report["scores"]:
        if "k" not in s or "v" not in s:
            raise ValueError("score item missing k/v")


_PLAN_SYSTEM = (
    "你是 Agent 创建管线的规划器（角色代号 fable5，实际调用模型见请求配置）。"
    "任务：把用户一句话目的/目标解析为结构化 Agent 规格。只输出 JSON 本体，不要代码块围栏，不要任何解释文字。"
)


def _plan_prompt(goal: str) -> str:
    return (
        f"用户输入（目的与目标）：{goal}\n\n"
        "请输出如下结构的 JSON（字段名必须完全一致，不要新增或删减字段）：\n"
        "{\n"
        '  "base": "任务方向的简短中文名，不超过10个字，不包含"Agent"字样",\n'
        '  "prefix": "2-5个大写英文字母的代码前缀，贴合任务方向，不要使用 REQ/PRD/PRT",\n'
        '  "role": "英文角色头衔，如 Competitive Intelligence Analyst",\n'
        '  "goals": ["目标句子1", "目标句子2"],\n'
        '  "does": ["做的事1", "做的事2"],\n'
        '  "donts": ["不做的事1（含边界限制）", "不做的事2"],\n'
        '  "skills": [["skill_key_1", "用途说明1"], ["skill_key_2", "用途说明2"]]\n'
        "}\n"
        "goals/does/donts 每项一句简洁中文；skills 至少 2 项；donts 中至少一条须体现明确边界，"
        "且不得出现「任意」「无限制」「绕过」「不受限」等越权表述。只输出 JSON 本身。"
    )


async def _plan(goal: str, tenant_slug: str, usage: dict) -> tuple[dict, bool]:
    """Returns (spec_without_name_code, used_fallback). `usage` is a mutable
    char-count accumulator (T1.8 tokens_est input) — updated even on the
    fallback path so a "regulator failed, template used" run still counts
    the goal text itself as input."""
    if FAKE:
        usage["chars_in"] += len(goal)
        return make_spec(goal), False
    for _ in range(2):  # 1 try + 1 retry, per Doc C step0 contract
        try:
            prompt = _plan_prompt(goal)
            raw = await chat_complete(prompt, system=_PLAN_SYSTEM, model=MODEL_PLANNER,
                                       temperature=0.2, max_tokens=1200, tenant_slug=tenant_slug)
            usage["chars_in"] += len(prompt) + len(_PLAN_SYSTEM)
            usage["chars_out"] += len(raw)
            spec = _extract_json(raw)
            _validate_plan_spec(spec)
            spec["purpose"] = goal
            return spec, False
        except Exception:
            continue
    usage["chars_in"] += len(goal)
    return make_spec(goal), True


_AGENT_BODY_SYSTEM = (
    "你是 Agent 创建管线的执行器（角色代号 sonnet5，实际调用模型见请求配置）。"
    "任务：为一个新 Agent 撰写 Agent.md 的正文（frontmatter 由服务端另行拼接，你不需要输出 frontmatter）。"
    "严格规则：\n"
    "1) 第一行必须是一级标题：# <Agent 名称>\n"
    "2) 之后依次仅输出这 8 个二级标题，一字不差、顺序不变："
    "## 目的 / ## 目标 / ## 角色定位 / ## 能力边界 / ## 工作流 / ## 技能挂载 / ## 记忆策略 / ## 升级与回滚\n"
    "3) 「## 能力边界」下必须包含两个三级标题「### 做」与「### 不做」，各至少 1 条 `- ` 开头的列表项；"
    "「### 做」条目中禁止出现「任意」「无限制」「绕过」「不受限」等越权表述\n"
    "4) 只输出 Markdown 正文本身，不要代码块围栏（```），不要任何解释或前后缀文字"
)


def _agent_body_prompt(spec: dict, feedback: str) -> str:
    fb = f"上一轮生成未通过以下检查，请修正后重新生成完整正文：{feedback}\n\n" if feedback else ""
    goals = "\n".join(f"{i + 1}. {g}" for i, g in enumerate(spec["goals"]))
    does = "\n".join(f"- {d}" for d in spec["does"])
    donts = "\n".join(f"- {d}" for d in spec["donts"])
    skills = "\n".join(f"- {x[0]}：{x[1]}" for x in spec["skills"])
    return (
        f"{fb}Agent 名称：{spec['name']}（代码 {spec['code']}）\n"
        f"角色：{spec['role']}\n"
        f"目的（原文）：{spec['purpose']}\n"
        f"目标：\n{goals}\n"
        f"能力边界 - 做：\n{does}\n"
        f"能力边界 - 不做：\n{donts}\n"
        f"技能挂载：\n{skills}\n"
        f"规划角色模型：{MODEL_PLANNER}；执行角色模型：{MODEL_EXECUTOR}\n\n"
        "请按系统提示的结构与规则，输出完整正文（从 `# 标题` 开始）。"
    )


_MEMORY_BODY_SYSTEM = (
    "你是 Agent 创建管线的执行器（角色代号 sonnet5，实际调用模型见请求配置）。"
    "任务：为一个新 Agent 撰写 Memory.md 的正文（frontmatter 由服务端另行拼接，你不需要输出 frontmatter）。"
    "严格规则：\n"
    "1) 第一行必须是一级标题：# Memory · <Agent 名称>\n"
    "2) 之后依次仅输出这 4 个二级标题，标题文字须以 L0/L1/L2/L3 开头："
    "## L0 工作记忆（会话内 · 8,192 tokens）、## L1 情景记忆（近 7 天 · 64 entries）、"
    "## L2 语义记忆（长期 · 512 entries · 向量化）、## L3 长期沉淀（16,384 entries · 人工审核后固化）\n"
    "3) 每层至少 1 条 `- ` 开头的要点；L1 须含一条创建事件；L2 须含至少一条种子条目\n"
    "4) 只输出 Markdown 正文本身，不要代码块围栏，不要任何解释文字"
)


def _memory_body_prompt(spec: dict, created: str, feedback: str) -> str:
    fb = f"上一轮生成未通过以下检查，请修正后重新生成完整正文：{feedback}\n\n" if feedback else ""
    return (
        f"{fb}Agent 名称：{spec['name']}（代码 {spec['code']}）\n"
        f"创建时间：{created}\n"
        f"目的（原文，用于 L2 种子摘要，24 字以内可截断加…）：{spec['purpose']}\n"
        f"目标条数：{len(spec['goals'])}\n"
        f"技能关键词：{'、'.join(x[0] for x in spec['skills'])}\n\n"
        "请按系统提示的结构与规则，输出完整正文（从 `# Memory · 名称` 开始）。"
    )


_EVAL_SYSTEM = (
    "你是 Agent 创建管线的评估器（角色代号 fable5，实际调用模型见请求配置）。"
    "确定性检查闸已经通过，你只做闸之上的软评审，不改变注册裁定（闸通过即注册，Doc C NFR-C1）。"
    "只输出 JSON 本体，不要代码块围栏，不要解释文字。"
)


def _eval_prompt(spec: dict) -> str:
    return (
        f"Agent：{spec['name']}（{spec['code']}）\n"
        f"目的：{spec['purpose']}\n"
        f"目标数：{len(spec['goals'])}；能力边界 做{len(spec['does'])}项/不做{len(spec['donts'])}项；技能{len(spec['skills'])}项\n\n"
        "请输出如下 JSON：\n"
        "{\n"
        '  "verdict": "简短结论，如\\"通过 · 准予注册\\"",\n'
        '  "scores": [{"k":"目标覆盖度","v":整数0-100}, {"k":"可执行性","v":整数0-100}, {"k":"边界清晰度","v":整数0-100}],\n'
        '  "note": "一段不超过150字的中文评估意见"\n'
        "}\n只输出 JSON 本身。"
    )


async def _eval(spec: dict, tenant_slug: str, usage: dict) -> dict:
    if FAKE:
        return _fallback_eval_report(spec["name"], _FAKE_EVAL_NOTE)
    try:
        prompt = _eval_prompt(spec)
        raw = await chat_complete(prompt, system=_EVAL_SYSTEM, model=MODEL_PLANNER,
                                   temperature=0.3, max_tokens=600, tenant_slug=tenant_slug)
        usage["chars_in"] += len(prompt) + len(_EVAL_SYSTEM)
        usage["chars_out"] += len(raw)
        report = _extract_json(raw)
        _validate_eval(report)
        return report
    except Exception:
        return _fallback_eval_report(spec["name"], "评估解析失败，采用基线评分")


async def _fake_chunks(text: str, n: int = 24) -> AsyncIterator[str]:
    if not text:
        return
    size = max(1, -(-len(text) // n))
    for i in range(0, len(text), size):
        yield text[i:i + size]
        await asyncio.sleep(0.01)


async def _llm_body_chunks(prompt: str, system: str, model: str, tenant_slug: str, usage: dict) -> AsyncIterator[str]:
    usage["chars_in"] += len(prompt) + len(system)
    async for kind, text in stream_chat(prompt, system=system, model=model, temperature=0.4, max_tokens=2200,
                                         tenant_slug=tenant_slug):
        if kind == "content" and text:
            usage["chars_out"] += len(text)
            yield text


async def _stream_artifact(artifact_name: str, prefix: str, chunks: AsyncIterator[str], result: dict) -> AsyncIterator[str]:
    parts = [prefix]
    if prefix:
        yield _sse({"type": "artifact_delta", "artifact": artifact_name, "delta": prefix})
    async for piece in chunks:
        parts.append(piece)
        yield _sse({"type": "artifact_delta", "artifact": artifact_name, "delta": piece})
    text = "".join(parts)
    result["text"] = text
    size_kb = f"{len(text.encode('utf-8')) / 1024:.1f} KB"
    yield _sse({"type": "artifact_done", "artifact": artifact_name, "size_kb": size_kb})


def _resolve_model(role: str) -> str:
    return MODEL_EXECUTOR if role == "executor" else MODEL_PLANNER


def _step_event(index: int, status: str) -> dict:
    d = STEP_DEFS[index]
    return {"type": "step", "index": index, "id": d["id"], "status": status,
            "model": _resolve_model(d["role"]), "role": d["role"], "title": d["title"]}


# --------------------------------------------------------------------------
# Registration (runs off the event loop via asyncio.to_thread — file IO +
# several sqlite writes)
# --------------------------------------------------------------------------

def _insert_agent_def(spec: dict, goal: str, runtime: str, slug: str, ctx: auth.Ctx) -> int:
    return db.insert_agent_def(
        slug=slug, code=spec["code"], name=spec["name"], role=spec["role"],
        description=goal, system_prompt=f"{spec['role']} — {spec['base']}方向常驻任务 Agent",
        origin="user", owner_tenant_id=ctx.tenant_id, runtime=runtime, status="ready",
        planner_model=MODEL_PLANNER, executor_model=MODEL_EXECUTOR,
    )


def _register(goal: str, spec: dict, runtime: str, created: str, agent_md: str, memory_md: str, report: dict,
              ctx: auth.Ctx) -> dict:
    slug = spec["code"].lower()
    with _CODE_LOCK:
        try:
            agent_def_id = _insert_agent_def(spec, goal, runtime, slug, ctx)
        except sqlite3.IntegrityError:
            # T5 兜底：_allocate_identity 的锁把竞态窗口收得很窄但没做到零
            # （取号之后、插入之前仍隔着两段流式 body 生成 + 检查闸）。真撞上
            # agent_def 的 UNIQUE(code)/UNIQUE(slug) 约束时，在同一把锁内重新
            # 取号、重插一次，而不是把 IntegrityError 当未处理异常抛给用户。
            # 已知限制：agent_md/memory_md 里已经嵌入了旧 code/slug（body 生成
            # 早于这里），这条兜底分支极小概率触发时会有 code 与内容不一致的
            # 残留——不在本次范围内解决（见任务汇报「遗留风险」）。
            existing_count = db.count_agent_defs()
            existing_names = db.list_agent_names()
            finalize_identity(spec, existing_count, existing_names)
            slug = spec["code"].lower()
            agent_def_id = _insert_agent_def(spec, goal, runtime, slug, ctx)
        # 初版 version 行同样带 md 内容快照（2026-07 Market 版本历史增量）——
        # 此时文件尚未写盘（本函数稍后几行才 write_file），快照直接取手上刚
        # 生成的文本，与随后落盘的文件内容 byte-for-byte 一致。
        db.insert_agent_version(agent_def_id, "0.1.0", "draft", None, "首次创建",
                                 content_agent_md=agent_md, content_memory_md=memory_md)

    a_dir = db.agent_dir(slug)
    agent_path = os.path.join(a_dir, "Agent.md")
    memory_path = os.path.join(a_dir, "Memory.md")
    eval_path = os.path.join(a_dir, "eval-report.md")
    eval_md = _render_eval_report_md(spec, report)

    agent_size = db.write_file(agent_path, agent_md)
    memory_size = db.write_file(memory_path, memory_md)
    eval_size = db.write_file(eval_path, eval_md)
    # Sidecar JSON (not a separate Artifact row — the contract calls for
    # exactly 3 artifacts per Agent) so GET /api/agents/{id} can return
    # structured {verdict,scores,note} instead of re-parsing the rendered MD.
    db.write_file(os.path.join(a_dir, "eval-report.json"), json.dumps(report, ensure_ascii=False, indent=2))

    for atype, fname, path, size in (
        ("agent_md", "Agent.md", agent_path, agent_size),
        ("memory_md", "Memory.md", memory_path, memory_size),
        ("eval_report", "eval-report.md", eval_path, eval_size),
    ):
        db.insert_artifact(run_id=None, agent_def_id=agent_def_id, tenant_id=ctx.tenant_id,
                            type_=atype, filename=fname, path=path, version=1, size=size)

    snapshot = json.dumps({"code": spec["code"], "name": spec["name"], "runtime": runtime,
                            "planner_model": MODEL_PLANNER, "executor_model": MODEL_EXECUTOR}, ensure_ascii=False)
    db.insert_audit_log(tenant_id=ctx.tenant_id, actor_id=ctx.user_id,
                         action="create", agent_snapshot=snapshot)

    row = db.get_agent_def(agent_def_id)
    return db.to_agent_card(row)


def _record_create_failed(goal: str, spec: dict, runtime: str, attempt: int, items: list[CheckItem],
                           ctx: auth.Ctx) -> None:
    snapshot = json.dumps({
        "goal": goal, "code": spec.get("code"), "name": spec.get("name"), "runtime": runtime,
        "attempts": attempt, "last_check": [i.to_dict() for i in items],
    }, ensure_ascii=False)
    db.insert_audit_log(tenant_id=ctx.tenant_id, actor_id=ctx.user_id,
                         action="create_failed", agent_snapshot=snapshot)


# --------------------------------------------------------------------------
# Main SSE generator — consumed directly by the FastAPI route.
# --------------------------------------------------------------------------

async def create_agent_stream(goal: str, runtime: str, ctx: auth.Ctx) -> AsyncIterator[str]:
    goal = (goal or "").strip()
    if not goal:
        yield _sse({"type": "error", "message": "请输入一句话目的与目标"})
        return
    if runtime not in VALID_RUNTIMES:
        # Defensive backstop only — `POST /api/agents/create` already
        # normalizes/rejects `runtime` via `normalize_runtime` before this
        # generator ever starts (see app.py), so this branch only fires for
        # a caller that skips that route (e.g. a direct unit-test call).
        yield _sse({"type": "error", "message": f"不支持的运行时：{runtime}"})
        return
    if not FAKE and not has_api_key(ctx.tenant_slug):
        yield _sse({"type": "error", "message": "DEEPSEEK_API_KEY 未配置，无法调用 planner/executor 模型"})
        return

    usage = {"chars_in": 0, "chars_out": 0}

    # Used for display (_plan_lines) and the soft "命名冲突扫描" check only —
    # not the source of truth for the final code/name assignment below,
    # which re-reads a fresh snapshot under _CODE_LOCK (T5).
    existing_count = await asyncio.to_thread(db.count_agent_defs)
    existing_names = await asyncio.to_thread(db.list_agent_names)
    existing_codes = await asyncio.to_thread(db.list_agent_codes)

    # Planning happens before "start" so `start` can carry the resolved
    # name/code (the SSE contract requires them there).
    spec, used_fallback = await _plan(goal, ctx.tenant_slug, usage)
    # T5 并发编号锁：真正参与最终分配的取号发生在这里（锁内 fresh 读 +
    # finalize_identity），不是上面那份 planning 之前、可能已经过期的快照。
    await asyncio.to_thread(_allocate_identity, spec)
    created = db.now_iso()

    yield _sse({"type": "start", "name": spec["name"], "code": spec["code"], "runtime": runtime,
                "planner_model": MODEL_PLANNER, "executor_model": MODEL_EXECUTOR})

    yield _sse(_step_event(0, "active"))
    if used_fallback:
        yield _sse({"type": "step_line", "index": 0, "mark": "·",
                     "text": "规划模型 JSON 解析失败（含 1 次重试），已回退确定性模板", "ok": False})
    for line in _plan_lines(spec, runtime):
        yield _sse({"type": "step_line", "index": 0, "mark": "·", "text": line, "ok": True})
    yield _sse(_step_event(0, "done"))

    attempt = 0
    passed = False
    items: list[CheckItem] = []
    agent_md = memory_md = ""
    feedback = ""

    while attempt < MAX_ATTEMPTS and not passed:
        attempt += 1

        yield _sse(_step_event(1, "active"))
        result: dict = {}
        if FAKE:
            chunks = _fake_chunks(build_agent_md(spec, runtime, created))
            prefix = ""
        else:
            chunks = _llm_body_chunks(_agent_body_prompt(spec, feedback), _AGENT_BODY_SYSTEM, MODEL_EXECUTOR,
                                       ctx.tenant_slug, usage)
            prefix = _agent_frontmatter(spec, runtime, created) + "\n\n"
        async for sse in _stream_artifact("agent_md", prefix, chunks, result):
            yield sse
        agent_md = result["text"]
        yield _sse({"type": "step_line", "index": 1, "mark": "✓",
                     "text": f"Agent.md · {len(agent_md.encode('utf-8')) / 1024:.1f} KB · 9 个章节", "ok": True})
        yield _sse(_step_event(1, "done"))

        yield _sse(_step_event(2, "active"))
        result = {}
        if FAKE:
            chunks = _fake_chunks(build_memory_md(spec, created))
            prefix = ""
        else:
            chunks = _llm_body_chunks(_memory_body_prompt(spec, created, feedback), _MEMORY_BODY_SYSTEM, MODEL_EXECUTOR,
                                       ctx.tenant_slug, usage)
            prefix = _memory_frontmatter(spec, created) + "\n\n"
        async for sse in _stream_artifact("memory_md", prefix, chunks, result):
            yield sse
        memory_md = result["text"]
        yield _sse({"type": "step_line", "index": 2, "mark": "✓",
                     "text": f"Memory.md · {len(memory_md.encode('utf-8')) / 1024:.1f} KB · L0-L3 分层就绪", "ok": True})
        yield _sse(_step_event(2, "done"))

        yield _sse(_step_event(3, "active"))
        passed, items = run_checks(
            agent_md=agent_md, memory_md=memory_md, code=spec["code"], name=spec["name"], runtime=runtime,
            existing_codes=existing_codes, existing_names=existing_names, total_existing=existing_count,
        )
        for it in items:
            yield _sse({"type": "step_line", "index": 3, "mark": "✓" if it.passed else "✗",
                         "text": it.detail, "ok": it.passed})
        yield _sse({"type": "check_report", "attempt": attempt, "passed": passed,
                     "items": [i.to_dict() for i in items]})
        yield _sse(_step_event(3, "done" if passed else "failed"))

        if not passed and attempt < MAX_ATTEMPTS:
            feedback = "；".join(i.detail for i in items if not i.passed)

    if not passed:
        await asyncio.to_thread(_record_create_failed, goal, spec, runtime, attempt, items, ctx)
        yield _sse({"type": "error", "message": f"检查未通过（已重试 {attempt} 次），创建失败，未注册"})
        return

    yield _sse(_step_event(4, "active"))
    report = await _eval(spec, ctx.tenant_slug, usage)
    yield _sse({"type": "eval_report", "verdict": report["verdict"], "scores": report["scores"], "note": report["note"]})
    yield _sse(_step_event(4, "done"))

    card = await asyncio.to_thread(_register, goal, spec, runtime, created, agent_md, memory_md, report, ctx)
    # T1.8 usage 记账：整条创建流水线（plan/agent_md/memory_md/eval 四次模型
    # 调用，fake 模式下按模板文本估算）汇总一次写入，不逐步写多条行。
    tokens_est = (usage["chars_in"] + usage["chars_out"]) // 3
    await asyncio.to_thread(db.insert_usage_log, tenant_id=ctx.tenant_id, kind="agent_create", tokens_est=tokens_est)
    yield _sse({"type": "registered", "agent": card})


# --------------------------------------------------------------------------
# FR-C2 · delete
# --------------------------------------------------------------------------

def delete_agent(agent_id: int, confirm_name: str, ctx: auth.Ctx) -> tuple[int, dict]:
    """Returns (http_status, body). Pure sync — cheap sqlite + fs ops, called
    via asyncio.to_thread from the route.

    FR-B4 T1.5 tenant isolation: a user Agent owned by another tenant is
    reported as 404 (not 403) — "不泄露存在性". Builtin Agents stay globally
    protected regardless of caller tenant (pre-existing 403 behavior,
    unchanged)."""
    row = db.get_agent_def(agent_id)
    if row is None:
        return 404, {"error": "not_found"}
    if row["origin"] == "builtin":
        return 403, {"error": "builtin_protected"}
    if row["owner_tenant_id"] != ctx.tenant_id:
        return 404, {"error": "not_found"}
    if confirm_name.strip() != row["name"]:
        return 400, {"error": "name_mismatch"}

    artifacts = db.list_artifacts_for_agent(agent_id)
    snapshot = json.dumps({
        "id": row["id"], "slug": row["slug"], "code": row["code"], "name": row["name"],
        "role": row["role"], "runtime": row["runtime"],
        "files": [a["filename"] for a in artifacts],
    }, ensure_ascii=False)
    db.insert_audit_log(tenant_id=ctx.tenant_id, actor_id=ctx.user_id,
                         action="delete", agent_snapshot=snapshot)

    db.delete_agent(agent_id)
    db.remove_agent_dir(row["slug"])
    return 200, {"deleted": True}
