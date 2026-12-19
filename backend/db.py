"""SQLite persistence layer (M1).

Ten tables per Doc B §7 + Doc C §6 增量. Tenant business tables carry a
mandatory `tenant_id` (Doc B §7 principle: filtering must work on the table
itself, not only through a join to PipelineRun). `AgentDef`/`AgentVersion`/
`Listing` are platform-level and stay tenant-free except for the optional
`owner_tenant_id` extension point Doc C introduces for user-created Agents.

Journal mode is DELETE, deliberately NOT WAL: the container runs on a macOS
Docker bind-mount (`./data:/app/data`, VirtioFS), where WAL's `-shm` shared
memory mapping goes stale as soon as a host-side process (e.g. a sqlite3 CLI
session) opens the same DB file — after which every statement on the
container's existing connections fails with `sqlite3.OperationalError: disk
I/O error` until restart. This app is single-process / low-concurrency, so
WAL's concurrent-reader benefit buys nothing here; see `get_conn` for the
mode choice rationale and `init_db` for the legacy-WAL-file conversion.

Seeds the 3 builtin Agents (REQ-01/PRD-02/PRT-03) — content ported verbatim
from the design prototype's `bAgent`/`bMem` closures — idempotently on
startup, including their `Agent.md`/`Memory.md` files on disk.
"""
from __future__ import annotations

import os
import shutil
import sqlite3
import threading
from datetime import datetime
from typing import Any, Optional

from . import diagram_prompts

DATA_DIR = os.environ.get("HERMES_DATA_DIR", "./data")
DB_PATH = os.path.join(DATA_DIR, "hermes.db")
AGENTS_DIR = os.path.join(DATA_DIR, "agents")
RUNS_DIR = os.path.join(DATA_DIR, "runs")

_local = threading.local()

SCHEMA = """
CREATE TABLE IF NOT EXISTS tenant (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS user (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS project (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    status TEXT NOT NULL,
    owner_id INTEGER,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS pipeline_run (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL,
    project_id INTEGER,
    idea_text TEXT NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT
);

CREATE TABLE IF NOT EXISTS artifact (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER,
    agent_def_id INTEGER,
    tenant_id INTEGER NOT NULL,
    type TEXT NOT NULL,
    filename TEXT NOT NULL,
    path TEXT NOT NULL,
    version INTEGER NOT NULL,
    size INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_def (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT UNIQUE NOT NULL,
    code TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    role TEXT NOT NULL,
    description TEXT,
    system_prompt TEXT,
    origin TEXT NOT NULL,
    owner_tenant_id INTEGER,
    runtime TEXT NOT NULL,
    status TEXT NOT NULL,
    planner_model TEXT,
    executor_model TEXT,
    created_at TEXT NOT NULL,
    created_label TEXT
);

CREATE TABLE IF NOT EXISTS agent_version (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_def_id INTEGER NOT NULL,
    version TEXT NOT NULL,
    status TEXT NOT NULL,
    model_config TEXT,
    changelog TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS listing (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent_version_id INTEGER NOT NULL,
    pricing_model TEXT,
    price REAL
);

CREATE TABLE IF NOT EXISTS orders (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL,
    listing_id INTEGER NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS agent_audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL,
    actor_id INTEGER,
    action TEXT NOT NULL,
    agent_snapshot TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS usage_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    tokens_est INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

-- 需求域 D · FR-D3/D4 Skill 实体化 + 进化（2026-07 迭代增量）。
--
-- skill_def/skill_version 是平台级共享目录（Doc D FR-D3 "Skill 成为持久实体"
-- 未在字段表里列 tenant_id —— 与 agent_def/agent_version/listing 的既有先例
-- 一致：published 版本对所有租户可见，不是按租户各自私有一份）。
--
-- skill_evolution 则**加了 tenant_id**（Doc D 字段表原文未列，这里是本次
-- 落地的一处显式设计补完 —— 见任务汇报"契约/设计偏差"）：起草中/待裁定/已
-- 放弃的候选版本是发起租户的私有实验草稿，不应让另一个租户看到内容或裁定
-- 前的存在；只有当某租户把候选 publish 之后，skill_version 才翻成全局共享
-- 的 published（这时才对所有租户可见）—— 语义上更接近 agent_audit_log
-- （按租户记录"谁做了什么"）而不是 agent_version（天然全局)。skill_version
-- 本身的可见性由 `list_versions_for_skill_visible` 在查询期按此规则过滤，
-- 不需要给 skill_version 表本身加列。
CREATE TABLE IF NOT EXISTS skill_def (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT UNIQUE NOT NULL,
    name TEXT NOT NULL,
    kind TEXT NOT NULL,
    origin TEXT NOT NULL,
    description TEXT,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS skill_version (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    skill_def_id INTEGER NOT NULL,
    version TEXT NOT NULL,
    status TEXT NOT NULL,
    content_md TEXT,
    changelog TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS skill_evolution (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    tenant_id INTEGER NOT NULL,
    skill_def_id INTEGER NOT NULL,
    base_version_id INTEGER NOT NULL,
    candidate_version_id INTEGER NOT NULL,
    status TEXT NOT NULL,
    report_json TEXT,
    decision TEXT NOT NULL,
    created_at TEXT NOT NULL,
    decided_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_artifact_run ON artifact(run_id);
CREATE INDEX IF NOT EXISTS idx_artifact_agent_def ON artifact(agent_def_id);
CREATE INDEX IF NOT EXISTS idx_agent_version_def ON agent_version(agent_def_id);
CREATE INDEX IF NOT EXISTS idx_audit_tenant ON agent_audit_log(tenant_id);
CREATE INDEX IF NOT EXISTS idx_run_tenant ON pipeline_run(tenant_id);
CREATE INDEX IF NOT EXISTS idx_agent_def_owner ON agent_def(owner_tenant_id);
CREATE INDEX IF NOT EXISTS idx_usage_tenant ON usage_log(tenant_id);
CREATE INDEX IF NOT EXISTS idx_orders_tenant ON orders(tenant_id);
CREATE INDEX IF NOT EXISTS idx_listing_version ON listing(agent_version_id);
CREATE INDEX IF NOT EXISTS idx_project_tenant ON project(tenant_id);
CREATE INDEX IF NOT EXISTS idx_skill_version_def ON skill_version(skill_def_id);
CREATE INDEX IF NOT EXISTS idx_skill_evolution_def ON skill_evolution(skill_def_id);
CREATE INDEX IF NOT EXISTS idx_skill_evolution_tenant ON skill_evolution(tenant_id);
CREATE INDEX IF NOT EXISTS idx_skill_evolution_candidate ON skill_evolution(candidate_version_id);
"""

DEFAULT_TENANT_ID = 1
DEFAULT_TENANT_SLUG = "fenghuang-tech"
DEFAULT_USER_ID = 1

_WAL_CONVERSION_BLOCKED_MSG = (
    f"hermes.db is still in legacy WAL journal mode and the WAL→DELETE conversion "
    f"was blocked — most likely another process (old container instance? host-side "
    f"sqlite3 CLI?) still has {DB_PATH} open. Close it and restart; running in WAL "
    f"on a macOS Docker bind-mount corrupts connections (disk I/O error)."
)


def now() -> datetime:
    """Aware local time — honestly follows the system timezone (the
    container's `TZ` env, see docker-compose.yml). Single source for every
    persisted timestamp / display label / timestamped filename.

    时区 bug 修复（2026-07-12 验收发现）：M1 原实现是
    `datetime.now().strftime(...) + "+08:00"` —— 本地墙钟时间硬拼一个
    `+08:00` 后缀（照搬设计原型的 fmtNow 写法）。容器默认无 TZ 时
    `datetime.now()` 是 UTC 墙钟，于是 UTC 时刻被错标成 +08:00，前端正确
    解析后显示"8 小时前"。改为 `astimezone()`：容器设了 TZ=Asia/Shanghai
    就输出真 +08:00，没设就输出 +00:00 —— 永不假标。"""
    return datetime.now().astimezone()


def now_iso() -> str:
    return now().isoformat(timespec="seconds")


def now_label() -> str:
    return now().strftime("%Y-%m-%d %H:%M")


def get_conn() -> sqlite3.Connection:
    """One connection per thread (FastAPI runs sync DB calls in a threadpool
    via asyncio.to_thread).

    journal_mode=DELETE, not WAL — bind-mount safety over concurrency (see
    module docstring for the VirtioFS failure mode). DELETE over TRUNCATE:
    it is SQLite's *default* rollback-journal mode (so fresh DBs and
    converted DBs behave identically, and it is the most battle-tested mode
    on unusual filesystems), and it unlinks the journal after every commit,
    leaving zero sidecar files between transactions — exactly the hygiene we
    want on a shared bind-mount. TRUNCATE's only edge is skipping one unlink
    per write transaction, irrelevant at this app's write volume.

    busy_timeout=5000 (5s) so brief cross-process lock contention (host-side
    sqlite3 inspection while the container writes) waits instead of failing.
    On a legacy WAL-format DB file the journal_mode pragma also performs the
    one-time WAL→DELETE conversion (checkpoint + removal of -wal/-shm),
    provided no *other* connection has the DB open — guaranteed for the
    first connection of the process because init_db() runs at startup before
    any request handler; init_db() verifies the conversion actually stuck.
    On an already-DELETE DB the pragma is a no-op, so re-running it on every
    later per-thread connection is harmless.
    """
    conn = getattr(_local, "conn", None)
    if conn is not None:
        return conn
    os.makedirs(DATA_DIR, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=5)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout=5000")  # before journal_mode: conversion may need to wait for locks
    try:
        conn.execute("PRAGMA journal_mode=DELETE")
    except sqlite3.OperationalError as exc:
        # A legacy-WAL DB whose WAL→DELETE switch is blocked by another live
        # connection raises 'database is locked' (after busy_timeout). On an
        # already-DELETE DB the pragma is a lockless no-op, so this branch
        # only fires in the dangerous legacy state — fail with guidance.
        conn.close()
        if "locked" in str(exc).lower():
            raise RuntimeError(_WAL_CONVERSION_BLOCKED_MSG) from exc
        raise
    conn.execute("PRAGMA foreign_keys=ON")
    _local.conn = conn
    return conn


def _bmem(name: str, slug: str) -> str:
    """Ported verbatim from the design prototype's `bMem(name, slug)`."""
    lines = [
        "---", f"agent: {slug}", "schema: memory/v1", "layers: 4",
        "owner: fenghuang-tech", "migrated: 2026-05-13", "---", "",
        f"# Memory · {name}", "",
        "## L0 工作记忆（会话内 · 8,192 tokens）", "- 会话结束即清空，不跨 run 保留", "",
        "## L1 情景记忆（近 7 天 · 64 entries）", "- 2026-05-13 迁移登记：自 pipeline.py 静态定义迁入注册表", "",
        "## L2 语义记忆（长期 · 512 entries · 向量化）", "- 领域基线：产品需求 / PRD / 原型 术语词表", "",
        "## L3 长期沉淀（16,384 entries · 人工审核后固化）", "- （空）",
    ]
    return "\n".join(lines)


def _bagent(o: dict) -> str:
    """Ported verbatim from the design prototype's `bAgent(o)`."""
    lines = [
        "---", f"id: agent-{o['slug']}", f"name: {o['name']}", f"code: {o['code']}",
        "runtime: hermes", "origin: builtin",
        f"version: {o['version']}", "status: stable", "migrated: 2026-05-13", "memory: ./Memory.md", "---", "",
        f"# {o['name']}", "",
        "## 目的", o["purpose"], "",
        "## 系统提示（system）", o["system"], "",
        "## 输出要点", *[f"- {p}" for p in o["points"]], "",
        "## 流水线位置", o["pos"], "",
        "## 备注", "迁移自 backend/pipeline.py 静态定义（Doc A §3.3）；升级与删除策略见《Agent 管理机制需求增量》。",
    ]
    return "\n".join(lines)


# Extracted verbatim (programmatically, to avoid hand-transcription of
# full-width punctuation) from
# design/20260712-Agent管理机制设计迭代/agent/project/Hermes Agent 管理原型.dc.html
# `this.BUILTINS`.
#
# `seed_created_at` fixes each entry's historical seed timestamp — the first
# three keep their original M1 constant byte-for-byte (do not "helpfully"
# refresh it); DGM-00 (2026-07 迭代新增, FR-B1 T2.4) gets its own constant
# for the same reason: a seed timestamp records *when the row was first
# inserted*, not "now" — `init_db()` seeds each missing slug idempotently
# (see `_seed_missing_builtins`), so re-running it a year from now must not
# silently move DGM-00's created_at forward every deploy.
BUILTINS: list[dict[str, Any]] = [
    {
        "slug": "req-01", "name": "需求分析 Agent", "code": "REQ-01", "role": "Requirements Analyst",
        "desc": "从模糊业务描述中提炼用户故事、场景与边界条件。", "runtime": "hermes", "version": "1.4.0",
        "created_label": "2026-05-13 迁移登记", "seed_created_at": "2026-05-13T09:00:00+08:00",
        "purpose": "从模糊业务描述中提炼用户故事、场景与边界条件，作为四段流水线第 1 段。",
        "system": "你是一位资深产品经理。用中文、结构化、克制地输出，不要客套话。",
        "points": ["目标用户 / 核心痛点", "关键功能（P0 / P1）", "成功指标 / 主要风险"],
        "pos": "req → prd → proto 之首；产出并入下一段上下文（字符串拼接，Doc A §3.1）。",
    },
    {
        "slug": "prd-02", "name": "PRD 编写 Agent", "code": "PRD-02", "role": "Product Doc Writer",
        "desc": "基于已确认需求生成结构化 PRD，含验收标准。", "runtime": "hermes", "version": "1.3.1",
        "created_label": "2026-05-13 迁移登记", "seed_created_at": "2026-05-13T09:00:00+08:00",
        "purpose": "基于已确认需求生成精简可执行的结构化 PRD，含验收标准。",
        "system": "你是一位资深产品经理，写精简可执行的 PRD。用中文。",
        "points": ["功能列表（带验收标准）", "关键用户流程", "非功能要求 / 里程碑（只写 P0）"],
        "pos": "第 2 段；输入为 req 段全文，输出供 proto 段引用。",
    },
    {
        "slug": "prt-03", "name": "原型设计 Agent", "code": "PRT-03", "role": "Prototype Designer",
        "desc": "依据 PRD 输出可交互低保真原型与组件结构。", "runtime": "hermes", "version": "1.2.2",
        "created_label": "2026-05-13 迁移登记", "seed_created_at": "2026-05-13T09:00:00+08:00",
        "purpose": "依据 PRD 输出可交互低保真原型的文字描述与组件结构。",
        "system": "你是一位产品设计师，用文字描述界面与交互原型。用中文。",
        "points": ["主要页面", "核心组件", "关键交互流（清单式）"],
        "pos": "第 3 段；输出供第 4 段（宣传方案）引用；「可视化 / 代码生成」环节暂未落地（Doc A §3.3）。",
    },
    {
        "slug": "dgm-00", "name": "架构图绘制 Agent", "code": "DGM-00", "role": "Architecture Diagram Generator",
        "desc": "把需求文档转成分层架构图——LLM 产 spec + 13 项确定性校验闸。", "runtime": "hermes", "version": "1.0.0",
        "created_label": "2026-07-12 迭代新增", "seed_created_at": "2026-07-12T09:00:00+08:00",
        "purpose": "把一段需求文档摘要转换为分层架构图：LLM 产出 spec JSON，经 schema 预校验 + "
                   "render_arch.py --check（13 项确定性检查）通过后落盘为 SVG/PNG（FR-A4/A5）。",
        "system": "你是架构图 spec 生成器。根据产品需求文档摘要，产出符合 arch-diagram 引擎 JSON Schema 的分层架构图 spec，"
                   "只输出 JSON 本体，不要解释文字。",
        "points": ["分层结构（layers/nodes/groups/edges）", "13 项确定性校验闸（validate.py 裁定，不是模型自评）",
                   "不通过则把 report.json 具体失败项喂回重试，上限 3 次"],
        "pos": "独立于 req/prd/proto/promo 四段管线之外的绘图能力，挂在 Pipeline run 已产出的需求文档 Artifact 之上"
               "（FR-A4，`POST /api/runs/{id}/arch-diagram`）。",
        "changelog": "首发：arch-diagram 内核服务化",
    },
    {
        "slug": "prm-05", "name": "宣传方案 Agent", "code": "PRM-05", "role": "Promo Planner",
        "desc": "把产品需求/原型转成可落地的宣传方案包——分镜脚本 + 视频参数 + Remotion 组合代码。",
        "runtime": "hermes", "version": "1.0.0",
        "created_label": "2026-07-13 迭代新增", "seed_created_at": "2026-07-13T09:00:00+08:00",
        "purpose": "作为四段流水线第 4 段（收尾）：基于前三段需求/PRD/原型，产出宣传方案包"
                   "（目标受众与钩子 / 分镜脚本表 / 视频参数 / 仅用预置组件的 Remotion 组合代码 / "
                   "发布渠道建议），借鉴 remotion-video 方法论但不做真实渲染。",
        "system": "你是一位资深产品发布与增长营销策划（宣传方案师），借鉴 remotion-video 程序化视频方法论"
                  "输出宣传方案包。用中文、结构化、克制。",
        "points": ["目标受众与传播钩子 · 五列分镜脚本表（场景/时长/画面/口播/字幕）",
                   "视频参数（风格 tech·minimal·energetic / 分辨率 1080p·720p·vertical 预设）",
                   "仅用 TitleSlide/TypeWriter/MacTerminal/CodeBlock/ProgressBar 五组件的 Remotion 组合代码",
                   "能力边界 — 做：分镜与宣传方案；不做：真实视频渲染与素材图片生成（渲染链待拍板）"],
        "pos": "req → prd → proto → promo 之末（第 4 段收尾）；产出并入需求文档「## 宣传方案」节，不单独产 artifact。",
        "changelog": "首发：宣传方案段服务化（FR-E1）",
    },
    {
        "slug": "fbk-06", "name": "反馈分析 Agent", "code": "FBK-06", "role": "Feedback Analyst",
        "desc": "把用户真实反馈文本做主题聚类 + 情感 + 逐条改进意见，改进点回链需求文档章节。",
        "runtime": "hermes", "version": "1.0.0",
        "created_label": "2026-07-13 迭代新增", "seed_created_at": "2026-07-13T09:00:00+08:00",
        "purpose": "作为 run 上的运营回路（非管线段）：接收用户粘贴的真实反馈文本，结构化聚类 + 情感分析，"
                   "产出逐条改进意见并回链该 run 需求文档章节，落 feedback_report 产物。严格数据诚实——"
                   "只基于给定文本，不编造统计。",
        "system": "你是产品反馈分析师。只基于用户提供的反馈文本做聚类与情感判断，禁止编造统计。"
                  "用中文、结构化、克制。",
        "points": ["反馈主题聚类 + 每主题条数与情感（仅基于给定文本）",
                   "逐条改进意见 + 关联需求文档章节（关联不上如实标『新增诉求』）",
                   "能力边界 — 做：结构化反馈分析与改进意见；不做：编造反馈数据 / 自动采集反馈（采集器属后续）"],
        "pos": "运营回路，挂在 Pipeline run 上（`POST /api/runs/{id}/feedback`）；产出 feedback_report 落同 run，"
               "usage kind=feedback。",
        "changelog": "首发：反馈分析回路服务化（FR-E2）",
    },
]


# --------------------------------------------------------------------------
# FR-D3 · Skill 实体化种子（2026-07 迭代增量）
#
# 5 个 origin=system skill：content_md 是「真实使用说明」（端点/参数/检查项，
# 与代码行为一致，不是营销文案）。arch-diagram-service / swimlane-renderer 是
# kind=diagram，content_md 里各含一段 ```prompt-template 围栏——这段文本**就是**
# `diagram_prompts.py` 里生产管线真正发给模型的 system prompt 常量本身（见该
# 模块 docstring「治理副本」说明：种子时二者相同，但发布进化之后允许分道扬镳，
# 这里存的是一份可独立演化的治理副本，不是运行时读取的配置）。T3 进化实验改写
# 的就是这段。
#
# 12 条 origin=demo skill：原样迁移自设计原型 `prototype/skill-library.jsx` 的
# `SKILL_CATALOG`（12 条，req 5 + prd 4 + proto 3）——content_md 显式标注
# 「演示条目」，统计数字是原型阶段的展示性示例，不是真实运行数据（Doc D 决策
# 记录「Skill 种子诚实性」）。
# --------------------------------------------------------------------------

def _fenced(lang: str, text: str) -> str:
    return f"```{lang}\n{text}\n```"


def _skill_md(sections: list[str]) -> str:
    return "\n\n".join(sections)


SKILL_SYSTEM_SEEDS: list[dict[str, Any]] = [
    {
        "slug": "arch-diagram-service", "name": "arch-diagram-service", "kind": "diagram",
        "description": "业务架构图 / 产品功能架构图行业分层生成 + 13 项确定性校验闸 + 动态展示。",
        "version": "1.0.0", "changelog": "首发：Doc D FR-D1 业务/产品架构双图型服务化",
        "content_md": _skill_md([
            "# arch-diagram-service",
            "## 用途\n把一份产品需求文档摘要转换为「业务架构图」「产品功能架构图」两种行业分层规范图——"
            "LLM 产 spec JSON，经结构预校验 + 渲染内核 `--check`（13 项确定性检查）通过后落盘为 SVG/PNG；"
            "`animate=true` 时另产一份流光动态 SVG。",
            "## 端点\n- `POST /api/runs/{run_id}/diagram` body "
            '`{"type":"business_arch"|"product_arch","animate":bool}` → SSE：'
            "status/attempt/check_report/done/error\n"
            "- `POST /api/runs/{run_id}/arch-diagram`（兼容别名，等价 type=product_arch, animate=false）",
            "## 行业分层语义\n- 业务架构图：渠道/用户触点层 → 业务域/流程层 → 业务能力层 → 支撑/资源层"
            "（节点为业务名词，域内能力分组）\n"
            "- 产品功能架构图：门户/终端层 → 应用/功能模块层 → 平台服务层 → 数据层 → 基础设施层"
            "（节点为功能模块名）",
            "## 检查项（渲染闸，来自 vendored render_arch.py --check，13 项）\n"
            "id 唯一性 / SVG 可解析 / 文本不越界 / 节点在画布内 / 连线不穿节点 / 连线正交 / "
            "边标签不压节点 / 边标签不出画布 / 边标签文本适配光晕框 / 边标签互不重叠 / loop 合法性 / "
            "WCAG 对比度 / PNG 输出尺寸",
            "## 重试闭环\n产 spec → 结构预校验（schema + 行业分层关键字，宁宽勿窄）→ 渲染 --check → "
            "不过把失败项喂回重试，上限 3 次。",
            "## Spec 生成模板（业务架构图，进化实验改写这段）\n" + _fenced("prompt-template", diagram_prompts.BUSINESS_ARCH_SYSTEM),
        ]),
    },
    {
        "slug": "swimlane-renderer", "name": "swimlane-renderer", "kind": "diagram",
        "description": "业务流程泳道图独立渲染器——自研纯 Python 布局/正交路由/SVG 生成，10 项确定性校验闸。",
        "version": "1.0.0", "changelog": "首发：Doc D FR-D1 process_swimlane 图型",
        "content_md": _skill_md([
            "# swimlane-renderer",
            "## 用途\n把一份产品需求文档摘要转换为业务流程泳道图——LLM 产 spec JSON（lanes/nodes/edges），"
            "经结构预校验 + 独立渲染内核 `--check`（10 项确定性检查）通过后落盘为 SVG/PNG；`animate=true` "
            "时自实现 CSS stroke-dashoffset 流光动态 SVG（不依赖 vendored animate.py 的动画部分，仅复用其 "
            "PNG 导出与文本测量原语）。",
            "## 端点\n- `POST /api/runs/{run_id}/diagram` body "
            '`{"type":"process_swimlane","animate":bool}` → SSE：status/attempt/check_report/done/error',
            "## Spec 形状\n`{title, lanes:[{id,name}], nodes:[{id,lane,label,"
            "kind:'start'|'end'|'activity'|'decision'}], edges:[{from,to,label?}]}`",
            "## 检查项（渲染闸，10 项，含 Doc D 要求的 6 项核心几何检查）\n"
            "spec 引用合法 / SVG 可解析 / 节点在所属道界内 / 文本不越界 / 道标签不截断 / 连线不穿节点 / "
            "连线正交 / 判断分支有标签 / 时序方向一致（回退边除外）/ PNG 输出尺寸",
            "## 布局\n横向泳道=角色/部门，左侧竖排道名栏；节点按拓扑序（DFS 回退边检测 + 最长路径分层，"
            "处理流程图里的返工/循环边）自左向右列位；圆角矩形=活动，菱形=判断，圆形=开始/结束"
            "（结束态为双圈）；正交连线，跨道走垂直+水平的曼哈顿路由，候选路径按碰撞数与长度打分择优。",
            "## Spec 生成模板（进化实验改写这段）\n" + _fenced("prompt-template", diagram_prompts.SWIMLANE_SYSTEM),
        ]),
    },
    {
        "slug": "mermaid-lite", "name": "mermaid-lite", "kind": "doc",
        "description": "PRD 阶段内嵌的轻量 mermaid 流程图代码块，随 doc Artifact 落盘，前端就地渲染。",
        "version": "1.0.0", "changelog": "沿用 M1 起的 PRD stage 既有行为，本次入库登记",
        "content_md": _skill_md([
            "# mermaid-lite",
            "## 用途\nLive Pipeline「PRD 编写」stage 的 system prompt 要求模型在功能需求列表之后追加一个 "
            "```mermaid flowchart TD 代码块（4-8 个中文节点，描述这份 PRD 的主流程），随 PRD 正文一并"
            "落盘为同一份 doc Artifact，不单独渲染 SVG/PNG——前端渲染该 doc 的 Markdown 时用 mermaid.js "
            "就地渲染代码块。",
            "## 端点\n无独立端点；产出内嵌在 `POST /api/pipeline/run` 的 PRD 阶段 SSE content 流与最终 "
            "`doc` Artifact 正文里。",
            "## 定位\n与本次迭代新增的 business_arch/product_arch/process_swimlane 三型（走独立渲染内核 + "
            "确定性 --check 闸）不同档位：mermaid-lite 无确定性校验闸，是「够用即止」的文档内嵌图，不追求"
            "行业规范或几何校验。",
        ]),
    },
    {
        "slug": "pdf-export", "name": "pdf-export", "kind": "doc",
        "description": "Markdown 类 Artifact 的服务端 PDF 导出（weasyprint）与打印友好 HTML 视图。",
        "version": "1.0.0", "changelog": "沿用 M2 起的既有行为，本次入库登记",
        "content_md": _skill_md([
            "# pdf-export",
            "## 用途\n把 Markdown 类 Artifact（doc/agent_md/memory_md/eval_report）导出为服务端渲染的 "
            "PDF（weasyprint）或打印友好 HTML（`window.print()` 另存为 PDF）。",
            "## 端点\n- `GET /api/artifacts/{id}/pdf` → `application/pdf`（生成失败返回明确 JSON error，"
            "不裸 500）\n- `GET /api/artifacts/{id}/print` → 打印友好 HTML",
            "## 限制\n只支持 `artifact_util.MARKDOWN_ARTIFACT_TYPES` 里的类型；非 Markdown 类型（如 "
            "diagram_arch/diagram_flow 的 SVG/PNG）返回 400 unsupported_type。",
        ]),
    },
    {
        "slug": "doc-persist", "name": "doc-persist", "kind": "doc",
        "description": "Live Pipeline 四段流式输出结束后的版本化 Markdown 落盘 + Artifact 登记。",
        "version": "1.0.0", "changelog": "沿用 M1 起的既有行为，本次入库登记",
        "content_md": _skill_md([
            "# doc-persist",
            "## 用途\nLive Pipeline（需求分析→PRD→原型描述→宣传方案）四段流式输出结束后，把拼装好的完整 "
            "Markdown 落盘为版本化文件并登记为 `doc` 类型 Artifact——是所有下游能力（架构图/泳道图生成、"
            "PDF 导出、项目转化）的输入来源。",
            "## 端点\n无独立端点；`POST /api/pipeline/run` 的 SSE `persisted` 事件携带 `run_id`/"
            "`artifact_id`/`filename`/`version`。",
            "## 版本规则\n`version` = 同一 idea_text 历史 run 次数 + 1（同一想法重跑不覆盖历史版本，"
            "文件名 `需求文档_v{version}.md`）。",
        ]),
    },
]


def _demo_skill_content(item: dict) -> str:
    """诚实的演示条目说明（Doc D 决策记录「Skill 种子诚实性」）：明确标注这是
    设计原型阶段的展示性 mock 数据，不是真实运行统计，避免用户把 demo 条目的
    数字误当作系统真实能力的证据。"""
    return _skill_md([
        f"# {item['name']}（演示条目）",
        "> ⚠️ 本条目为 Skill Library 界面演示数据（origin=demo），并非当前系统的真实可调用能力——"
        "调用次数/成功率/p95 等数值为设计原型阶段编写的展示性示例，不代表任何真实运行统计。",
        f"## 说明\n{item['desc']}",
        "## 演示元数据\n"
        f"- 归属 Agent（演示）：{item['agent']}\n"
        f"- 版本（演示）：{item['version']} · 状态（演示）：{item['status']}\n"
        f"- 演示调用次数：{item['inv']} · 演示成功率：{item['success']}% · 演示 p95：{item['p95']}s\n"
        f"- 标签：{', '.join(item['tags'])}\n"
        f"- 依赖（演示）：{', '.join(item['deps'])}",
        f"## 输入/输出形状（演示 schema）\n- in: `{item['schema_in']}`\n- out: `{item['schema_out']}`",
    ])


# 原样迁移自 prototype/skill-library.jsx 的 SKILL_CATALOG（12 条：req 5 + prd 4 + proto 3）。
_DEMO_SKILL_ITEMS: list[dict[str, Any]] = [
    {"slug": "req-story", "agent": "req", "name": "用户故事拆解", "desc": "将业务诉求拆为标准 User Story 三段式",
     "version": "v2.4", "status": "stable", "inv": 312, "success": 96.2, "p95": 1.8,
     "deps": ["vector_search", "llm_call"], "tags": ["需求"], "schema_in": "business_brief: string", "schema_out": "stories: UserStory[]"},
    {"slug": "req-bnd", "agent": "req", "name": "边界条件枚举", "desc": "基于 happy path 反向枚举异常与边界场景",
     "version": "v1.7", "status": "stable", "inv": 198, "success": 91.5, "p95": 2.1,
     "deps": ["llm_call"], "tags": ["需求", "质量"], "schema_in": "happy_path: Flow", "schema_out": "edges: EdgeCase[]"},
    {"slug": "req-search", "agent": "req", "name": "相似项目检索", "desc": "在 L3 长期记忆中检索相似历史项目",
     "version": "v3.1", "status": "stable", "inv": 421, "success": 98.4, "p95": 0.6,
     "deps": ["memory_l3", "embedding"], "tags": ["检索", "记忆"], "schema_in": "query: string", "schema_out": "matches: Project[]"},
    {"slug": "req-stake", "agent": "req", "name": "利益相关者识别", "desc": "从场景描述中识别 stakeholders 与影响面",
     "version": "v0.9", "status": "beta", "inv": 87, "success": 87.1, "p95": 2.8,
     "deps": ["llm_call"], "tags": ["需求"], "schema_in": "context: string", "schema_out": "stakeholders: Persona[]"},
    {"slug": "req-align", "agent": "req", "name": "业务目标对齐", "desc": "对齐 user story 与北极星指标",
     "version": "v1.3", "status": "stable", "inv": 156, "success": 93.8, "p95": 1.5,
     "deps": ["llm_call", "memory_l2"], "tags": ["需求", "指标"], "schema_in": "stories, north_star", "schema_out": "gaps: Issue[]"},
    {"slug": "prd-ac", "agent": "prd", "name": "验收标准生成", "desc": "为每条 story 生成 Given-When-Then 三段式 AC",
     "version": "v2.0", "status": "stable", "inv": 267, "success": 95.1, "p95": 1.2,
     "deps": ["llm_call"], "tags": ["PRD", "验收"], "schema_in": "story: UserStory", "schema_out": "criteria: AC[]"},
    {"slug": "prd-struct", "agent": "prd", "name": "功能列表结构化", "desc": "将散点功能整理为四级结构化 PRD 章节",
     "version": "v1.8", "status": "stable", "inv": 198, "success": 92.7, "p95": 2.4,
     "deps": ["llm_call"], "tags": ["PRD"], "schema_in": "features: Feature[]", "schema_out": "doc: PRD"},
    {"slug": "prd-dep", "agent": "prd", "name": "依赖关系标注", "desc": "识别功能间依赖与实现先后",
     "version": "v1.4", "status": "stable", "inv": 124, "success": 89.4, "p95": 1.7,
     "deps": ["graph_build"], "tags": ["PRD", "依赖"], "schema_in": "features", "schema_out": "graph: DAG"},
    {"slug": "prd-metric", "agent": "prd", "name": "指标定义", "desc": "为每个核心功能定义可观测指标",
     "version": "v0.7", "status": "beta", "inv": 89, "success": 84.3, "p95": 2.2,
     "deps": ["llm_call"], "tags": ["PRD", "指标"], "schema_in": "feature", "schema_out": "metrics: Metric[]"},
    {"slug": "proto-tree", "agent": "proto", "name": "组件树搭建", "desc": "基于 PRD 自动生成组件层级与命名",
     "version": "v1.6", "status": "stable", "inv": 178, "success": 90.8, "p95": 2.6,
     "deps": ["llm_call", "design_system"], "tags": ["原型"], "schema_in": "prd: PRD", "schema_out": "tree: ComponentTree"},
    {"slug": "proto-flow", "agent": "proto", "name": "交互流程图", "desc": "将主流程转化为可点击节点图",
     "version": "v1.2", "status": "stable", "inv": 142, "success": 88.7, "p95": 1.9,
     "deps": ["graph_build", "llm_call"], "tags": ["原型", "流程"], "schema_in": "use_cases", "schema_out": "flow: FlowGraph"},
    {"slug": "proto-empty", "agent": "proto", "name": "空状态设计", "desc": "为列表/卡片/抽屉自动设计空状态文案与图示",
     "version": "v0.5", "status": "experimental", "inv": 67, "success": 79.2, "p95": 3.1,
     "deps": ["llm_call"], "tags": ["原型", "UX"], "schema_in": "screen", "schema_out": "empty: EmptyState"},
]


def _seed_missing_skills(conn: sqlite3.Connection) -> None:
    """Per-slug idempotent seeding (same discipline as `_seed_missing_builtins`):
    runs on every startup, only inserts slugs not already present, so it is
    safe to add more seed entries later without re-seeding what already
    exists (and without ever overwriting a since-evolved published
    content_md — this function never UPDATEs an existing skill_def/
    skill_version row)."""
    existing = {r["slug"] for r in conn.execute("SELECT slug FROM skill_def").fetchall()}
    created_at = "2026-07-12T09:00:00+08:00"

    for s in SKILL_SYSTEM_SEEDS:
        if s["slug"] in existing:
            continue
        cur = conn.execute(
            "INSERT INTO skill_def (slug,name,kind,origin,description,status,created_at) VALUES (?,?,?,?,?,?,?)",
            (s["slug"], s["name"], s["kind"], "system", s["description"], "active", created_at),
        )
        skill_def_id = cur.lastrowid
        conn.execute(
            "INSERT INTO skill_version (skill_def_id,version,status,content_md,changelog,created_at) VALUES (?,?,?,?,?,?)",
            (skill_def_id, s["version"], "published", s["content_md"], s["changelog"], created_at),
        )

    for item in _DEMO_SKILL_ITEMS:
        if item["slug"] in existing:
            continue
        cur = conn.execute(
            "INSERT INTO skill_def (slug,name,kind,origin,description,status,created_at) VALUES (?,?,?,?,?,?,?)",
            (item["slug"], item["name"], "demo", "demo", item["desc"], "active", created_at),
        )
        skill_def_id = cur.lastrowid
        conn.execute(
            "INSERT INTO skill_version (skill_def_id,version,status,content_md,changelog,created_at) VALUES (?,?,?,?,?,?)",
            (skill_def_id, "0.1.0", "published", _demo_skill_content(item), "设计原型演示条目迁移入库", created_at),
        )


def write_file(path: str, text: str) -> int:
    """Write UTF-8 text, creating parent dirs; returns byte size (for the
    Artifact.size column)."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
    return len(text.encode("utf-8"))


def _seed_one_builtin(conn: sqlite3.Connection, b: dict) -> int:
    """Inserts one BUILTINS entry (agent_def + agent_version + Agent.md/
    Memory.md files + their 2 artifact rows) and returns the new
    agent_def_id. Caller guarantees the slug doesn't already exist —
    idempotency is `_seed_missing_builtins`'s job, not this function's."""
    created_at = b["seed_created_at"]
    agent_md = _bagent({
        "slug": b["slug"], "name": b["name"], "code": b["code"], "version": b["version"],
        "purpose": b["purpose"], "system": b["system"], "points": b["points"], "pos": b["pos"],
    })
    memory_md = _bmem(b["name"], b["slug"])

    cur = conn.execute(
        """INSERT INTO agent_def
           (slug, code, name, role, description, system_prompt, origin, owner_tenant_id,
            runtime, status, planner_model, executor_model, created_at, created_label)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (b["slug"], b["code"], b["name"], b["role"], b["desc"], b["system"], "builtin", None,
         b["runtime"], "stable", None, None, created_at, b["created_label"]),
    )
    agent_def_id = cur.lastrowid

    # content_agent_md/content_memory_md（2026-07 Market 版本历史增量）：种子
    # 版本行直接带 md 内容快照——鲜库上迁移回填无行可回，快照必须在插入时就
    # 带上（存量库上此函数被 _seed_missing_builtins 跳过，快照由迁移回填）。
    conn.execute(
        """INSERT INTO agent_version (agent_def_id, version, status, model_config, changelog, created_at,
                                       content_agent_md, content_memory_md)
           VALUES (?,?,?,?,?,?,?,?)""",
        (agent_def_id, b["version"], "published", None, b.get("changelog", "迁移登记"), created_at,
         agent_md, memory_md),
    )

    agent_dir = os.path.join(AGENTS_DIR, b["slug"])
    agent_path = os.path.join(agent_dir, "Agent.md")
    memory_path = os.path.join(agent_dir, "Memory.md")
    agent_size = write_file(agent_path, agent_md)
    memory_size = write_file(memory_path, memory_md)

    for atype, fname, path, size in (
        ("agent_md", "Agent.md", agent_path, agent_size),
        ("memory_md", "Memory.md", memory_path, memory_size),
    ):
        conn.execute(
            """INSERT INTO artifact
               (run_id, agent_def_id, tenant_id, type, filename, path, version, size, created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (None, agent_def_id, DEFAULT_TENANT_ID, atype, fname, path, 1, size, created_at),
        )
    return agent_def_id


def _seed_missing_builtins(conn: sqlite3.Connection) -> None:
    """Per-slug idempotent seeding — replaces the old "seed all 4 iff
    agent_def is totally empty" gate (2026-07 迭代增量: T2.4 adds DGM-00 on
    top of an M1 DB that already has REQ-01/PRD-02/PRT-03 seeded, so an
    all-or-nothing gate would never re-fire). Runs on every startup; O(4)
    negligible cost."""
    existing = {r["slug"] for r in conn.execute(
        "SELECT slug FROM agent_def WHERE origin='builtin'"
    ).fetchall()}
    for b in BUILTINS:
        if b["slug"] not in existing:
            _seed_one_builtin(conn, b)


# FR-B2 T3.1 seed pricing per builtin code prefix — DGM-00 free (0), the
# original 3 subscription @ ¥99/月 占位（Doc B FR-B2: "定价数字是占位"）。
_SEED_LISTING_PRICING = {
    "DGM": ("free", 0.0),
}
_SEED_LISTING_DEFAULT = ("subscription", 99.0)


def _seed_missing_listings(conn: sqlite3.Connection) -> None:
    """One listing per published builtin agent_version, idempotent per
    agent_version_id. Runs after `_seed_missing_builtins` so newly-added
    builtins (DGM-00) get a listing in the same startup that seeds them."""
    rows = conn.execute(
        """SELECT av.id AS version_id, ad.code AS code
           FROM agent_version av JOIN agent_def ad ON ad.id = av.agent_def_id
           WHERE ad.origin='builtin' AND av.status='published'"""
    ).fetchall()
    existing_version_ids = {r["agent_version_id"] for r in conn.execute(
        "SELECT DISTINCT agent_version_id FROM listing"
    ).fetchall()}
    for r in rows:
        if r["version_id"] in existing_version_ids:
            continue
        prefix = r["code"].split("-")[0]
        pricing_model, price = _SEED_LISTING_PRICING.get(prefix, _SEED_LISTING_DEFAULT)
        conn.execute(
            "INSERT INTO listing (agent_version_id, pricing_model, price) VALUES (?,?,?)",
            (r["version_id"], pricing_model, price),
        )


def _migrate_user_password_hash(conn: sqlite3.Connection) -> None:
    """FR-B4 T1.2: idempotent `ALTER TABLE` — check column existence first
    (existing `data/hermes.db` already has rows). Existing rows land with
    `password_hash=NULL`, which is the intended state for the default
    tenant's admin (see `auth.py` docstring: NULL hash → un-loginable by
    design, default-tenant access stays token-free)."""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(user)").fetchall()}
    if "password_hash" not in cols:
        conn.execute("ALTER TABLE user ADD COLUMN password_hash TEXT")


def _migrate_runtime_claude_code_to_opencode(conn: sqlite3.Connection) -> None:
    """2026-07 迭代增量：运行时更名 `claude-code` → `opencode`（去 Claude Code
    品牌）。幂等 `UPDATE ... WHERE`（第二次及以后运行影响 0 行，天然安全，不
    需要额外的"是否已迁移"标记列）。只动 DB 行——磁盘上任何历史 Agent.md 文件
    里已经写死的旧 frontmatter 文本不回写（测试数据场景下会随环境重置；生产
    环境这类文件本就是一次性生成的历史快照，不因为枚举改名而重新生成，行为
    与 `_migrate_user_password_hash` 只管新结构、不追溯改写既有内容的精神
    一致）。"""
    conn.execute("UPDATE agent_def SET runtime='opencode' WHERE runtime='claude-code'")


def _migrate_agent_version_content_snapshots(conn: sqlite3.Connection) -> None:
    """2026-07 增量（Market 版本历史要能看关键 md 内容）：`agent_version` 加
    `content_agent_md` / `content_memory_md` 两列快照（NULL=建版本时对应文件
    缺失）。

    存量回填口径：在本增量之前，Agent.md/Memory.md 在创建时写盘后从未随任何
    版本操作被改写过（`publish_agent_version` 只翻 status 列、delete 是整目录
    物理删除、skill 进化走 skill_version 表完全不碰这里），所以「agent 当前
    文件内容」就是所有既存版本行的真实历史内容——迁移时一次性用当前文件回填
    全部存量行（文件缺失=NULL）。回填只随「加列」这一次运行（列已存在则整体
    return），此后合法的 NULL（建版本时文件已缺失）不会被后续启动误补。"""
    cols = {r["name"] for r in conn.execute("PRAGMA table_info(agent_version)").fetchall()}
    if "content_agent_md" in cols:
        return
    conn.execute("ALTER TABLE agent_version ADD COLUMN content_agent_md TEXT")
    conn.execute("ALTER TABLE agent_version ADD COLUMN content_memory_md TEXT")
    rows = conn.execute(
        "SELECT av.id AS vid, ad.slug AS slug FROM agent_version av "
        "JOIN agent_def ad ON ad.id = av.agent_def_id"
    ).fetchall()
    for r in rows:
        agent_md, memory_md = read_agent_files(r["slug"])
        conn.execute("UPDATE agent_version SET content_agent_md=?, content_memory_md=? WHERE id=?",
                     (agent_md, memory_md, r["vid"]))


def init_db() -> None:
    """Idempotent: create tables if missing, seed tenant/user/builtins/
    listings for anything not yet present. Safe to call on every process
    start.

    Also the single place that *guarantees* the WAL→DELETE conversion for
    pre-existing DB files created while the code still used WAL: get_conn()
    has already issued `PRAGMA journal_mode=DELETE`; here we verify it stuck.
    The conversion silently no-ops (pragma returns 'wal') when some other
    connection still has the DB open in WAL mode — running in that state on
    the VirtioFS bind-mount is exactly the disk-I/O-error bug this guards
    against, so fail fast at startup with an actionable message instead of
    dying mid-request later.
    """
    conn = get_conn()
    mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
    if str(mode).lower() != "delete":
        # get_conn() already turns a lock-blocked conversion into a
        # RuntimeError; this belt-and-suspenders check covers the silent
        # variant where the pragma returns the old mode without raising.
        raise RuntimeError(_WAL_CONVERSION_BLOCKED_MSG + f" (journal_mode='{mode}')")
    with conn:
        conn.executescript(SCHEMA)
        _migrate_user_password_hash(conn)
        _migrate_runtime_claude_code_to_opencode(conn)
        # 必须先于 _seed_missing_builtins：种子 INSERT 已引用两快照列，鲜库上
        # 是「SCHEMA 建表（无列）→ 本迁移加列（无行可回填）→ 种子带快照插入」，
        # 存量库上是「加列 + 用当前文件回填全部既存行 → 种子跳过已存在 slug」。
        _migrate_agent_version_content_snapshots(conn)
        _converge_zombie_skill_evolutions(conn)
        row = conn.execute("SELECT COUNT(*) AS n FROM tenant WHERE id=?", (DEFAULT_TENANT_ID,)).fetchone()
        if row["n"] == 0:
            conn.execute(
                "INSERT INTO tenant (id, slug, name, created_at) VALUES (?,?,?,?)",
                (DEFAULT_TENANT_ID, DEFAULT_TENANT_SLUG, "凤凰科技", now_iso()),
            )
        row = conn.execute("SELECT COUNT(*) AS n FROM user WHERE id=?", (DEFAULT_USER_ID,)).fetchone()
        if row["n"] == 0:
            conn.execute(
                "INSERT INTO user (id, tenant_id, name, role, created_at, password_hash) VALUES (?,?,?,?,?,?)",
                (DEFAULT_USER_ID, DEFAULT_TENANT_ID, "owner", "Admin", now_iso(), None),
            )
        _seed_missing_builtins(conn)
        _seed_missing_listings(conn)
        _seed_missing_skills(conn)


# --------------------------------------------------------------------------
# Agent queries
# --------------------------------------------------------------------------

def count_agent_defs() -> int:
    conn = get_conn()
    return conn.execute("SELECT COUNT(*) AS n FROM agent_def").fetchone()["n"]


def list_agent_names() -> set[str]:
    conn = get_conn()
    return {r["name"] for r in conn.execute("SELECT name FROM agent_def").fetchall()}


def list_agent_codes() -> set[str]:
    conn = get_conn()
    return {r["code"] for r in conn.execute("SELECT code FROM agent_def").fetchall()}


def get_agent_def(agent_id: int) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute("SELECT * FROM agent_def WHERE id=?", (agent_id,)).fetchone()


def list_agent_defs() -> list[sqlite3.Row]:
    """用户创建倒序在前、内置在后 (Doc C §3 附录映射 → GET /api/agents 排序契约).
    Unfiltered by tenant — used by the (platform-level) market view and
    internal tooling. Tenant-scoped `GET /api/agents` uses
    `list_agent_defs_for_tenant` instead (FR-B4 T1.5)."""
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM agent_def ORDER BY (origin='builtin') ASC, id DESC"
    ).fetchall()


def list_agent_defs_for_tenant(tenant_id: int) -> list[sqlite3.Row]:
    """FR-B4 T1.5: `GET /api/agents` = builtin 全量 + 本租户的 user Agent。
    Same ordering contract as `list_agent_defs`."""
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM agent_def WHERE origin='builtin' OR owner_tenant_id=? "
        "ORDER BY (origin='builtin') ASC, id DESC",
        (tenant_id,),
    ).fetchall()


def count_agents_by_origin() -> tuple[int, int]:
    """Returns (builtin_count, user_count) — global, unfiltered."""
    conn = get_conn()
    row = conn.execute(
        "SELECT "
        " SUM(CASE WHEN origin='builtin' THEN 1 ELSE 0 END) AS builtin_n,"
        " SUM(CASE WHEN origin='user' THEN 1 ELSE 0 END) AS user_n"
        " FROM agent_def"
    ).fetchone()
    return (row["builtin_n"] or 0, row["user_n"] or 0)


def count_agents_by_origin_for_tenant(tenant_id: int) -> tuple[int, int]:
    """Returns (builtin_count, user_count) where user_count is scoped to
    this tenant's own Agents (matches `list_agent_defs_for_tenant`)."""
    conn = get_conn()
    row = conn.execute(
        "SELECT "
        " SUM(CASE WHEN origin='builtin' THEN 1 ELSE 0 END) AS builtin_n,"
        " SUM(CASE WHEN origin='user' AND owner_tenant_id=? THEN 1 ELSE 0 END) AS user_n"
        " FROM agent_def",
        (tenant_id,),
    ).fetchone()
    return (row["builtin_n"] or 0, row["user_n"] or 0)


def entitled_agent_def_ids_for_tenant(tenant_id: int) -> set[int]:
    """FR-B3 T3.4 entitlement: an agent_def is entitled for a tenant if its
    published version is listed free, or the tenant holds a `provisioned`
    order against that listing. Default tenant is handled by the caller
    (always entitled — see `app.py`), not here, since "entitled" is
    otherwise a pure marketplace concept independent of which tenant is
    asking."""
    conn = get_conn()
    rows = conn.execute(
        """SELECT DISTINCT ad.id AS agent_def_id
           FROM agent_def ad
           JOIN agent_version av ON av.agent_def_id = ad.id AND av.status='published'
           JOIN listing l ON l.agent_version_id = av.id
           LEFT JOIN orders o ON o.listing_id = l.id AND o.tenant_id=? AND o.status='provisioned'
           WHERE l.pricing_model='free' OR o.id IS NOT NULL""",
        (tenant_id,),
    ).fetchall()
    return {r["agent_def_id"] for r in rows}


def entitled_listing_ids_for_tenant(tenant_id: int) -> set[int]:
    """Same entitlement rule as `entitled_agent_def_ids_for_tenant`, at
    listing granularity (used by `GET /api/listings`)."""
    conn = get_conn()
    rows = conn.execute(
        """SELECT l.id AS listing_id
           FROM listing l
           LEFT JOIN orders o ON o.listing_id = l.id AND o.tenant_id=? AND o.status='provisioned'
           WHERE l.pricing_model='free' OR o.id IS NOT NULL""",
        (tenant_id,),
    ).fetchall()
    return {r["listing_id"] for r in rows}


def to_agent_card(row: sqlite3.Row, entitled: bool = True) -> dict:
    version_row = get_latest_version(row["id"])
    desc = row["description"] or ""
    if len(desc) > 62:
        desc = desc[:62] + "…"
    return {
        "id": row["id"],
        "slug": row["slug"],
        "code": row["code"],
        "name": row["name"],
        "role": row["role"],
        "desc": desc,
        "runtime": row["runtime"],
        "origin": row["origin"],
        "builtin": row["origin"] == "builtin",
        "version": version_row["version"] if version_row else None,
        "status": row["status"],
        "created_at": row["created_at"],
        "created_label": row["created_label"],
        "planner_model": row["planner_model"],
        "executor_model": row["executor_model"],
        "owner_tenant_id": row["owner_tenant_id"],
        "entitled": entitled,
    }


def get_latest_version(agent_def_id: int) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM agent_version WHERE agent_def_id=? ORDER BY id DESC LIMIT 1",
        (agent_def_id,),
    ).fetchone()


def insert_agent_def(
    *, slug: str, code: str, name: str, role: str, description: str, system_prompt: str,
    origin: str, owner_tenant_id: Optional[int], runtime: str, status: str,
    planner_model: Optional[str], executor_model: Optional[str],
) -> int:
    conn = get_conn()
    with conn:
        cur = conn.execute(
            """INSERT INTO agent_def
               (slug, code, name, role, description, system_prompt, origin, owner_tenant_id,
                runtime, status, planner_model, executor_model, created_at, created_label)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (slug, code, name, role, description, system_prompt, origin, owner_tenant_id,
             runtime, status, planner_model, executor_model, now_iso(), now_label() + " 创建"),
        )
        return cur.lastrowid


def insert_agent_version(agent_def_id: int, version: str, status: str, model_config: Optional[str],
                          changelog: Optional[str], *,
                          content_agent_md: Optional[str] = None,
                          content_memory_md: Optional[str] = None) -> int:
    """`content_agent_md`/`content_memory_md`（2026-07 Market 版本历史增量）：
    该版本行的 md 内容快照，调用方在建版本时点负责取到（当前文件内容或创建
    管线手上的生成文本）；NULL=快照时文件缺失。"""
    conn = get_conn()
    with conn:
        cur = conn.execute(
            """INSERT INTO agent_version (agent_def_id, version, status, model_config, changelog, created_at,
                                           content_agent_md, content_memory_md)
               VALUES (?,?,?,?,?,?,?,?)""",
            (agent_def_id, version, status, model_config, changelog, now_iso(),
             content_agent_md, content_memory_md),
        )
        return cur.lastrowid


# --------------------------------------------------------------------------
# FR-B1 · Agent version / publish queries (T2)
# --------------------------------------------------------------------------

def list_versions_for_agent(agent_def_id: int) -> list[sqlite3.Row]:
    """倒序（最新在前）。"""
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM agent_version WHERE agent_def_id=? ORDER BY id DESC", (agent_def_id,)
    ).fetchall()


def get_agent_version(version_id: int) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute("SELECT * FROM agent_version WHERE id=?", (version_id,)).fetchone()


def get_version_by_string(agent_def_id: int, version: str) -> Optional[sqlite3.Row]:
    """Uniqueness lookup for T2.1 ("version 语义化字符串唯一 per agent")."""
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM agent_version WHERE agent_def_id=? AND version=?", (agent_def_id, version)
    ).fetchone()


def publish_agent_version(version_id: int) -> None:
    """T2.2: flips `version_id` to published; any other currently-published
    version of the *same* agent_def flips to deprecated (old versions stay
    queryable, never overwritten — Doc B FR-B1 AC). Caller has already
    verified `version_id` exists."""
    conn = get_conn()
    with conn:
        row = conn.execute("SELECT agent_def_id FROM agent_version WHERE id=?", (version_id,)).fetchone()
        agent_def_id = row["agent_def_id"]
        conn.execute(
            "UPDATE agent_version SET status='deprecated' WHERE agent_def_id=? AND status='published' AND id!=?",
            (agent_def_id, version_id),
        )
        conn.execute("UPDATE agent_version SET status='published' WHERE id=?", (version_id,))


def get_published_version(agent_def_id: int) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM agent_version WHERE agent_def_id=? AND status='published' ORDER BY id DESC LIMIT 1",
        (agent_def_id,),
    ).fetchone()


def list_market_feed(limit: int = 20) -> list[sqlite3.Row]:
    """T2.3 "更新迭代动态" feed — every version that was ever published or
    is now deprecated (i.e. excludes never-shipped drafts), newest insert
    first. `created_at` is the version row's own creation time — this MVP
    has no separate `published_at` column (see module note at call site),
    so a version's feed position reflects when it was *created*, not
    necessarily the exact moment it flipped to published."""
    conn = get_conn()
    return conn.execute(
        """SELECT av.version, av.status, av.changelog, av.created_at, ad.code, ad.name
           FROM agent_version av JOIN agent_def ad ON ad.id = av.agent_def_id
           WHERE av.status IN ('published','deprecated')
           ORDER BY av.id DESC LIMIT ?""",
        (limit,),
    ).fetchall()


def insert_artifact(
    *, run_id: Optional[int], agent_def_id: Optional[int], tenant_id: int,
    type_: str, filename: str, path: str, version: int, size: int,
) -> int:
    conn = get_conn()
    with conn:
        cur = conn.execute(
            """INSERT INTO artifact (run_id, agent_def_id, tenant_id, type, filename, path, version, size, created_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (run_id, agent_def_id, tenant_id, type_, filename, path, version, size, now_iso()),
        )
        return cur.lastrowid


def get_artifact(artifact_id: int) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute("SELECT * FROM artifact WHERE id=?", (artifact_id,)).fetchone()


def artifact_visible_to_tenant(row: sqlite3.Row, tenant_id: int) -> bool:
    """FR-B4 T1.5: "artifact 读取/下载按其 tenant_id 校验（builtin 种子
    artifact 全租户可读）". Two ways in: the artifact's own `tenant_id`
    column matches the caller (covers run-linked doc/diagram artifacts and
    any user-Agent's Agent.md/Memory.md/eval-report — those are inserted
    with the creating tenant's id), or the artifact belongs to a *builtin*
    Agent (Agent.md/Memory.md seeded at startup all carry
    `DEFAULT_TENANT_ID` regardless of who's asking — builtin content is
    platform-public, not default-tenant-private)."""
    if row["tenant_id"] == tenant_id:
        return True
    if row["agent_def_id"] is not None:
        agent = get_agent_def(row["agent_def_id"])
        if agent is not None and agent["origin"] == "builtin":
            return True
    return False


def list_artifacts_for_agent(agent_def_id: int) -> list[sqlite3.Row]:
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM artifact WHERE agent_def_id=? ORDER BY id DESC", (agent_def_id,)
    ).fetchall()


def list_audit_for_tenant(tenant_id: int, limit: int = 50) -> list[sqlite3.Row]:
    """T1.6 `GET /api/audit` — 本租户审计日志倒序。"""
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM agent_audit_log WHERE tenant_id=? ORDER BY id DESC LIMIT ?",
        (tenant_id, limit),
    ).fetchall()


def insert_audit_log(*, tenant_id: int, actor_id: Optional[int], action: str, agent_snapshot: str) -> int:
    conn = get_conn()
    with conn:
        cur = conn.execute(
            """INSERT INTO agent_audit_log (tenant_id, actor_id, action, agent_snapshot, created_at)
               VALUES (?,?,?,?,?)""",
            (tenant_id, actor_id, action, agent_snapshot, now_iso()),
        )
        return cur.lastrowid


def delete_agent(agent_def_id: int) -> None:
    """Physical delete of agent_version + artifact rows + agent_def row.
    Caller is responsible for the audit-log snapshot (must be written BEFORE
    calling this, since the row will be gone after) and for removing the
    on-disk `data/agents/<slug>/` directory."""
    conn = get_conn()
    with conn:
        conn.execute("DELETE FROM agent_version WHERE agent_def_id=?", (agent_def_id,))
        conn.execute("DELETE FROM artifact WHERE agent_def_id=?", (agent_def_id,))
        conn.execute("DELETE FROM agent_def WHERE id=?", (agent_def_id,))


def agent_dir(slug: str) -> str:
    return os.path.join(AGENTS_DIR, slug)


def remove_agent_dir(slug: str) -> None:
    path = agent_dir(slug)
    if os.path.isdir(path):
        shutil.rmtree(path, ignore_errors=True)


def read_agent_files(slug: str) -> tuple[Optional[str], Optional[str]]:
    """Current on-disk (Agent.md, Memory.md) text for `slug`, None per
    missing/unreadable file — the snapshot source for `agent_version` 的
    content_agent_md/content_memory_md 两列（2026-07 Market 版本历史增量：
    `POST /api/agents/{id}/versions` 建 draft 时点、及迁移回填时点都从这里
    取"当下文件内容"）。"""
    out: list[Optional[str]] = []
    for fname in ("Agent.md", "Memory.md"):
        path = os.path.join(agent_dir(slug), fname)
        try:
            with open(path, encoding="utf-8") as f:
                out.append(f.read())
        except OSError:
            out.append(None)
    return out[0], out[1]


# --------------------------------------------------------------------------
# Pipeline run / doc artifact queries (§D — Live Pipeline M1 落盘)
# --------------------------------------------------------------------------

def insert_pipeline_run(*, tenant_id: int, project_id: Optional[int], idea_text: str) -> int:
    conn = get_conn()
    with conn:
        cur = conn.execute(
            """INSERT INTO pipeline_run (tenant_id, project_id, idea_text, status, started_at, finished_at)
               VALUES (?,?,?,?,?,?)""",
            (tenant_id, project_id, idea_text, "running", now_iso(), None),
        )
        return cur.lastrowid


def finish_pipeline_run(run_id: int, status: str) -> None:
    conn = get_conn()
    with conn:
        conn.execute(
            "UPDATE pipeline_run SET status=?, finished_at=? WHERE id=?",
            (status, now_iso(), run_id),
        )


def count_runs_for_idea(idea_text: str) -> int:
    conn = get_conn()
    return conn.execute(
        "SELECT COUNT(*) AS n FROM pipeline_run WHERE idea_text=?", (idea_text,)
    ).fetchone()["n"]


def get_pipeline_run(run_id: int) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute("SELECT * FROM pipeline_run WHERE id=?", (run_id,)).fetchone()


def list_runs(tenant_id: int, limit: int = 50) -> list[sqlite3.Row]:
    """FR-B4 T1.5: tenant-filtered — was global pre-multi-tenant."""
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM pipeline_run WHERE tenant_id=? ORDER BY id DESC LIMIT ?", (tenant_id, limit)
    ).fetchall()


def list_artifacts_for_run(run_id: int) -> list[sqlite3.Row]:
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM artifact WHERE run_id=? ORDER BY id ASC", (run_id,)
    ).fetchall()


def count_feedback_reports_for_run(run_id: int, *, filename_prefix: Optional[str] = None) -> int:
    """FR-E2: 该 run 已有的 feedback_report 产物数——反馈分析落盘版本号
    `反馈分析_v<N>.md` 的 N = 本计数 + 1（同一 run 多次反馈分析各存一版，
    不覆盖历史，与 doc 的 version 规则同构）。

    FR-E2b：user（反馈分析）与 ai_review（AI校验报告）**共享
    type=feedback_report 但版本号分开计数**——传 `filename_prefix` 只数该前缀
    的报告（`反馈分析` / `AI校验报告`），两种来源各自从 v1 递增、互不干扰。
    默认 None = 旧行为（数全部 feedback_report），保持既有调用向后兼容。"""
    conn = get_conn()
    if filename_prefix is None:
        return conn.execute(
            "SELECT COUNT(*) AS n FROM artifact WHERE run_id=? AND type='feedback_report'", (run_id,)
        ).fetchone()["n"]
    return conn.execute(
        "SELECT COUNT(*) AS n FROM artifact WHERE run_id=? AND type='feedback_report' AND filename LIKE ?",
        (run_id, filename_prefix + "%"),
    ).fetchone()["n"]


# --------------------------------------------------------------------------
# Project queries (FR-A6 — 需求转化为项目)
# --------------------------------------------------------------------------

def insert_project(*, tenant_id: int, name: str, status: str, owner_id: Optional[int]) -> int:
    conn = get_conn()
    with conn:
        cur = conn.execute(
            "INSERT INTO project (tenant_id, name, status, owner_id, created_at) VALUES (?,?,?,?,?)",
            (tenant_id, name, status, owner_id, now_iso()),
        )
        return cur.lastrowid


def get_project(project_id: int) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute("SELECT * FROM project WHERE id=?", (project_id,)).fetchone()


def list_projects(tenant_id: int) -> list[sqlite3.Row]:
    """倒序（Doc B FR-A6 AC: GET /api/projects 倒序）。Tenant-filtered
    (FR-B4 T1.5, was global pre-multi-tenant)."""
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM project WHERE tenant_id=? ORDER BY id DESC", (tenant_id,)
    ).fetchall()


def set_run_project(run_id: int, project_id: int) -> None:
    conn = get_conn()
    with conn:
        conn.execute("UPDATE pipeline_run SET project_id=? WHERE id=?", (project_id, run_id))


def list_runs_for_project(project_id: int) -> list[sqlite3.Row]:
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM pipeline_run WHERE project_id=? ORDER BY id DESC", (project_id,)
    ).fetchall()


def count_artifacts_for_runs(run_ids: list[int]) -> int:
    if not run_ids:
        return 0
    conn = get_conn()
    placeholders = ",".join("?" for _ in run_ids)
    row = conn.execute(
        f"SELECT COUNT(*) AS n FROM artifact WHERE run_id IN ({placeholders})", run_ids
    ).fetchone()
    return row["n"]


# --------------------------------------------------------------------------
# Dashboard aggregate queries (FR-A6 §GET /api/dashboard)
# --------------------------------------------------------------------------

def count_artifacts(tenant_id: int) -> int:
    conn = get_conn()
    return conn.execute("SELECT COUNT(*) AS n FROM artifact WHERE tenant_id=?", (tenant_id,)).fetchone()["n"]


def avg_run_duration_seconds(tenant_id: int) -> Optional[float]:
    """Average seconds between started_at/finished_at over finished runs,
    scoped to `tenant_id` (FR-B4 T1.5, was global pre-multi-tenant). Both
    columns are `now_iso()` strings — aware ISO-8601 with the real
    system-tz offset since the 2026-07-12 timezone fix (see `now()`);
    `datetime.fromisoformat` parses the offset on 3.12 and aware-aware
    subtraction is offset-safe. Rows written by the same process version
    have matching offset styles on both columns, so mixed naive/aware
    subtraction (TypeError) can't occur within one row; a malformed row is
    skipped rather than sinking the whole aggregate."""
    conn = get_conn()
    rows = conn.execute(
        "SELECT started_at, finished_at FROM pipeline_run WHERE finished_at IS NOT NULL AND tenant_id=?",
        (tenant_id,),
    ).fetchall()
    if not rows:
        return None
    total = 0.0
    n = 0
    for r in rows:
        try:
            start = datetime.fromisoformat(r["started_at"])
            end = datetime.fromisoformat(r["finished_at"])
            total += (end - start).total_seconds()
        except (ValueError, TypeError):
            continue
        n += 1
    return (total / n) if n else None


def list_recent_runs(tenant_id: int, limit: int = 5) -> list[sqlite3.Row]:
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM pipeline_run WHERE tenant_id=? ORDER BY id DESC LIMIT ?", (tenant_id, limit)
    ).fetchall()


def count_agent_defs_for_tenant(tenant_id: int) -> int:
    """`GET /api/dashboard`'s `agent_total` — builtin (platform-shared) +
    this tenant's own user Agents, matching `list_agent_defs_for_tenant`'s
    visibility rule rather than the raw global count."""
    conn = get_conn()
    return conn.execute(
        "SELECT COUNT(*) AS n FROM agent_def WHERE origin='builtin' OR owner_tenant_id=?", (tenant_id,)
    ).fetchone()["n"]


# --------------------------------------------------------------------------
# FR-B4 · Tenant / User queries (T1)
# --------------------------------------------------------------------------

def get_tenant(tenant_id: int) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute("SELECT * FROM tenant WHERE id=?", (tenant_id,)).fetchone()


def get_tenant_by_slug(slug: str) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute("SELECT * FROM tenant WHERE slug=?", (slug,)).fetchone()


def insert_tenant(*, slug: str, name: str) -> int:
    conn = get_conn()
    with conn:
        cur = conn.execute(
            "INSERT INTO tenant (slug, name, created_at) VALUES (?,?,?)", (slug, name, now_iso())
        )
        return cur.lastrowid


def get_user(user_id: int) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute("SELECT * FROM user WHERE id=?", (user_id,)).fetchone()


def get_user_by_tenant_and_name(tenant_id: int, name: str) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM user WHERE tenant_id=? AND name=?", (tenant_id, name)
    ).fetchone()


def insert_user(*, tenant_id: int, name: str, role: str, password_hash: Optional[str]) -> int:
    conn = get_conn()
    with conn:
        cur = conn.execute(
            "INSERT INTO user (tenant_id, name, role, created_at, password_hash) VALUES (?,?,?,?,?)",
            (tenant_id, name, role, now_iso(), password_hash),
        )
        return cur.lastrowid


# --------------------------------------------------------------------------
# FR-B2 · Listing queries (T3)
# --------------------------------------------------------------------------

def insert_listing(*, agent_version_id: int, pricing_model: str, price: float) -> int:
    conn = get_conn()
    with conn:
        cur = conn.execute(
            "INSERT INTO listing (agent_version_id, pricing_model, price) VALUES (?,?,?)",
            (agent_version_id, pricing_model, price),
        )
        return cur.lastrowid


def get_listing(listing_id: int) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute("SELECT * FROM listing WHERE id=?", (listing_id,)).fetchone()


def list_listings() -> list[sqlite3.Row]:
    """Platform-level (no tenant_id column on `listing` — Doc B §7), joined
    with its agent_version + agent_def for display fields."""
    conn = get_conn()
    return conn.execute(
        """SELECT l.id AS id, l.agent_version_id AS agent_version_id, l.pricing_model AS pricing_model,
                  l.price AS price, av.version AS version, ad.id AS agent_def_id, ad.code AS code,
                  ad.name AS agent_name
           FROM listing l
           JOIN agent_version av ON av.id = l.agent_version_id
           JOIN agent_def ad ON ad.id = av.agent_def_id
           ORDER BY l.id ASC"""
    ).fetchall()


# --------------------------------------------------------------------------
# FR-B3 · Order queries (T3)
# --------------------------------------------------------------------------

ORDER_STATES = ("created", "paid", "provisioned", "closed")


def insert_order(*, tenant_id: int, listing_id: int, status: str = "created") -> int:
    conn = get_conn()
    with conn:
        cur = conn.execute(
            "INSERT INTO orders (tenant_id, listing_id, status, created_at) VALUES (?,?,?,?)",
            (tenant_id, listing_id, status, now_iso()),
        )
        return cur.lastrowid


def get_order(order_id: int) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute("SELECT * FROM orders WHERE id=?", (order_id,)).fetchone()


def list_orders_for_tenant(tenant_id: int) -> list[sqlite3.Row]:
    """订单读接口的组装查询（终验契约补缺 2026-07-12）：每单联表带出货架
    展示字段 `agent_name / code / version / pricing_model / price`——前端
    订单表的 AGENT/版本/定价三列直接消费这些字段，不再要求前端拿
    `listing_id` 二次查询自行拼装。LEFT JOIN 全链路：listing 行不存在（当前
    没有删除 listing 的接口，纯防御性容错）时五个联表字段整体为 NULL 而不是
    整行消失——订单是租户的既成事实记录，货架条目下架不应让历史订单从列表
    里蒸发。唯一消费方是 `GET /api/orders`；create/approve/close 三个路由
    返回裸 `get_order` 行（状态机操作回执，非列表展示），刻意不动。"""
    conn = get_conn()
    return conn.execute(
        """SELECT o.id, o.tenant_id, o.listing_id, o.status, o.created_at,
                  ad.name AS agent_name, ad.code AS code,
                  av.version AS version,
                  l.pricing_model AS pricing_model, l.price AS price
           FROM orders o
           LEFT JOIN listing l ON l.id = o.listing_id
           LEFT JOIN agent_version av ON av.id = l.agent_version_id
           LEFT JOIN agent_def ad ON ad.id = av.agent_def_id
           WHERE o.tenant_id=? ORDER BY o.id DESC""",
        (tenant_id,),
    ).fetchall()


def set_order_status(order_id: int, status: str) -> None:
    conn = get_conn()
    with conn:
        conn.execute("UPDATE orders SET status=? WHERE id=?", (status, order_id))


# --------------------------------------------------------------------------
# FR-B4 T1.8 · Usage log queries
# --------------------------------------------------------------------------

def insert_usage_log(*, tenant_id: int, kind: str, tokens_est: int) -> int:
    conn = get_conn()
    with conn:
        cur = conn.execute(
            "INSERT INTO usage_log (tenant_id, kind, tokens_est, created_at) VALUES (?,?,?,?)",
            (tenant_id, kind, tokens_est, now_iso()),
        )
        return cur.lastrowid


def usage_totals_for_tenant_month(tenant_id: int, month_prefix: str) -> dict:
    """`month_prefix` = "YYYY-MM"; `created_at` is ISO-8601 so a plain
    `LIKE 'YYYY-MM%'` prefix match is enough (no need to parse dates)."""
    conn = get_conn()
    row = conn.execute(
        """SELECT
             COALESCE(SUM(tokens_est), 0) AS tokens_est,
             SUM(CASE WHEN kind IN ('pipeline','worker_model') THEN 1 ELSE 0 END) AS runs,
             SUM(CASE WHEN kind='agent_create' THEN 1 ELSE 0 END) AS creations,
             SUM(CASE WHEN kind='diagram' THEN 1 ELSE 0 END) AS diagrams
           FROM usage_log WHERE tenant_id=? AND created_at LIKE ?""",
        (tenant_id, f"{month_prefix}%"),
    ).fetchone()
    return {
        "tokens_est": row["tokens_est"] or 0,
        "runs": row["runs"] or 0,
        "creations": row["creations"] or 0,
        "diagrams": row["diagrams"] or 0,
    }


# --------------------------------------------------------------------------
# FR-D3 · Skill queries (skill_def / skill_version)
#
# skill_def/skill_version are platform-level shared catalog (no tenant_id
# column — same precedent as agent_def/agent_version/listing: a published
# version is visible to every tenant, not privately duplicated per tenant).
# `list_versions_for_skill_visible` is the one place tenant scoping still
# applies to a skill_version row — see its own docstring and the SCHEMA
# comment on `skill_evolution` for the full rationale.
# --------------------------------------------------------------------------

def get_skill_def(skill_def_id: int) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute("SELECT * FROM skill_def WHERE id=?", (skill_def_id,)).fetchone()


def get_skill_def_by_slug(slug: str) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute("SELECT * FROM skill_def WHERE slug=?", (slug,)).fetchone()


def list_skill_defs() -> list[sqlite3.Row]:
    conn = get_conn()
    return conn.execute("SELECT * FROM skill_def ORDER BY id ASC").fetchall()


def insert_skill_def(*, slug: str, name: str, kind: str, origin: str, description: str, status: str) -> int:
    conn = get_conn()
    with conn:
        cur = conn.execute(
            "INSERT INTO skill_def (slug,name,kind,origin,description,status,created_at) VALUES (?,?,?,?,?,?,?)",
            (slug, name, kind, origin, description, status, now_iso()),
        )
        return cur.lastrowid


def insert_skill_version(*, skill_def_id: int, version: str, status: str, content_md: str,
                          changelog: Optional[str]) -> int:
    conn = get_conn()
    with conn:
        cur = conn.execute(
            "INSERT INTO skill_version (skill_def_id,version,status,content_md,changelog,created_at) VALUES (?,?,?,?,?,?)",
            (skill_def_id, version, status, content_md, changelog, now_iso()),
        )
        return cur.lastrowid


def get_skill_version(version_id: int) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute("SELECT * FROM skill_version WHERE id=?", (version_id,)).fetchone()


def get_published_skill_version(skill_def_id: int) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM skill_version WHERE skill_def_id=? AND status='published' ORDER BY id DESC LIMIT 1",
        (skill_def_id,),
    ).fetchone()


def list_versions_for_skill(skill_def_id: int) -> list[sqlite3.Row]:
    """Unfiltered — internal use only (e.g. computing `versions_count`).
    HTTP-facing reads must go through `list_versions_for_skill_visible`."""
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM skill_version WHERE skill_def_id=? ORDER BY id DESC", (skill_def_id,)
    ).fetchall()


def list_versions_for_skill_visible(skill_def_id: int, tenant_id: int) -> list[sqlite3.Row]:
    """T3 隔离规则：非 draft 版本（published/deprecated）永远可见；draft 版本
    只有在"没有被另一个租户的 evolution 引用为候选"时才可见——避免租户 B 看到
    租户 A 尚未裁定（pending）或已放弃（discarded）的进化候选草稿内容。
    `skill_version` 本身没有 tenant_id 列（platform-shared 目录），这里通过
    join `skill_evolution`（有 tenant_id）实现按需过滤，见 SCHEMA 里
    `skill_evolution` 表上方的设计注释。"""
    conn = get_conn()
    return conn.execute(
        """SELECT sv.* FROM skill_version sv
           WHERE sv.skill_def_id=?
             AND (sv.status != 'draft' OR NOT EXISTS (
                   SELECT 1 FROM skill_evolution se
                   WHERE se.candidate_version_id = sv.id AND se.tenant_id != ?
             ))
           ORDER BY sv.id DESC""",
        (skill_def_id, tenant_id),
    ).fetchall()


def count_versions_for_skill(skill_def_id: int) -> int:
    conn = get_conn()
    return conn.execute("SELECT COUNT(*) AS n FROM skill_version WHERE skill_def_id=?", (skill_def_id,)).fetchone()["n"]


def _publish_skill_version_txn(conn: sqlite3.Connection, version_id: int) -> None:
    """Version-flip statements only — caller owns the transaction. Shared by
    `publish_skill_version`（独立发布）与 `decide_skill_evolution`（评审修复
    P2-8：与 decision 落库同事务）。"""
    row = conn.execute("SELECT skill_def_id FROM skill_version WHERE id=?", (version_id,)).fetchone()
    skill_def_id = row["skill_def_id"]
    conn.execute(
        "UPDATE skill_version SET status='deprecated' WHERE skill_def_id=? AND status='published' AND id!=?",
        (skill_def_id, version_id),
    )
    conn.execute("UPDATE skill_version SET status='published' WHERE id=?", (version_id,))


def publish_skill_version(version_id: int) -> None:
    """Flips `version_id` to published; any other currently-published
    version of the *same* skill_def flips to deprecated — same state-machine
    shape as `publish_agent_version`."""
    conn = get_conn()
    with conn:
        _publish_skill_version_txn(conn, version_id)


# --------------------------------------------------------------------------
# FR-D4 · Skill evolution queries (skill_evolution)
# --------------------------------------------------------------------------

def insert_skill_evolution(*, tenant_id: int, skill_def_id: int, base_version_id: int,
                            candidate_version_id: int, status: str) -> int:
    conn = get_conn()
    with conn:
        cur = conn.execute(
            """INSERT INTO skill_evolution
               (tenant_id,skill_def_id,base_version_id,candidate_version_id,status,report_json,decision,created_at,decided_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (tenant_id, skill_def_id, base_version_id, candidate_version_id, status, None, "pending", now_iso(), None),
        )
        return cur.lastrowid


def get_skill_evolution(evolution_id: int) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute("SELECT * FROM skill_evolution WHERE id=?", (evolution_id,)).fetchone()


def update_skill_evolution_status(evolution_id: int, *, status: str, report_json: Optional[str]) -> None:
    conn = get_conn()
    with conn:
        conn.execute("UPDATE skill_evolution SET status=?, report_json=? WHERE id=?",
                     (status, report_json, evolution_id))


def decide_skill_evolution(evolution_id: int, decision: str, *,
                            publish_candidate_version_id: Optional[int] = None) -> bool:
    """P1-2 + P2-8（评审修复）：原子裁定 + 版本翻转同事务。

    - 原子性：`WHERE decision='pending'` 让并发的两个 decide 只有一个改到行
      （rowcount=1 → True），输家拿 False 由调用方回 409——先读后判的
      TOCTOU 窗口在这里关死。
    - 事务性：publish 路径的版本翻转（旧 published→deprecated、候选→published）
      与 decision 落库在同一个 `with conn` 事务里，任一步失败整体回滚，
      不存在"decision 已写、版本没翻转"或反之的中间态。
    """
    conn = get_conn()
    with conn:
        cur = conn.execute(
            "UPDATE skill_evolution SET decision=?, decided_at=? WHERE id=? AND decision='pending'",
            (decision, now_iso(), evolution_id),
        )
        if cur.rowcount == 0:
            return False
        if publish_candidate_version_id is not None:
            _publish_skill_version_txn(conn, publish_candidate_version_id)
        return True


def _converge_zombie_skill_evolutions(conn: sqlite3.Connection) -> None:
    """P1-3（评审修复）：SSE 客户端断连/进程重启会让进化行永远停在
    status='running'（done 只在流末尾写）。进化流不跨进程存活，所以启动时
    看到的任何 running 行都必然是尸体——统一收敛为 failed，防止历史列表里
    出现"起草中"僵尸行（decide 侧另有 status=='done' 闸双保险）。幂等。"""
    conn.execute("UPDATE skill_evolution SET status='failed' WHERE status='running'")


def has_evolution_in_progress(skill_def_id: int, tenant_id: int) -> bool:
    """P1-5（评审修复）配套查询：该 skill 在本租户是否已有「进行中」的进化——
    running（实验没跑完）或 done 且 decision='pending'（等人工裁定）。failed
    行（僵尸收敛产物）与已裁定行不算，见 skills_service.evolution_conflict。"""
    conn = get_conn()
    row = conn.execute(
        """SELECT COUNT(*) AS n FROM skill_evolution
           WHERE skill_def_id=? AND tenant_id=?
             AND (status='running' OR (status='done' AND decision='pending'))""",
        (skill_def_id, tenant_id),
    ).fetchone()
    return row["n"] > 0


def list_skill_evolutions_for_skill(skill_def_id: int, tenant_id: int) -> list[sqlite3.Row]:
    """Tenant-scoped (see `list_versions_for_skill_visible` docstring for
    why): a tenant only ever sees its own evolution attempts for a skill."""
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM skill_evolution WHERE skill_def_id=? AND tenant_id=? ORDER BY id DESC",
        (skill_def_id, tenant_id),
    ).fetchall()


def count_skill_evolutions_for_tenant(skill_def_id: int, tenant_id: int) -> int:
    conn = get_conn()
    return conn.execute(
        "SELECT COUNT(*) AS n FROM skill_evolution WHERE skill_def_id=? AND tenant_id=?",
        (skill_def_id, tenant_id),
    ).fetchone()["n"]


# --------------------------------------------------------------------------
# Skill 统计聚合查询（GET /api/skills/stats — 2026-07 图表增量）
#
# 读模型口径见 skills_service.get_skills_stats 的 docstring；这里只提供 4 条
# 窄查询（+复用 list_skill_defs 共 5 条 SQL），聚合/归日全部在 Python 侧做。
# `since_iso` 过滤靠 ISO-8601 字符串前缀序（created_at 均以 YYYY-MM-DD 开头，
# 字典序=时间序）；调用方把窗口起点放宽一天，Python 侧按本地时区精确归日后
# 再丢弃窗口外的行，避免 ±时区偏移在 SQL 字符串比较处漏行。
# --------------------------------------------------------------------------

def list_artifact_events_for_stats(tenant_id: int, types: tuple[str, ...], since_iso: str) -> list[sqlite3.Row]:
    """本租户、指定 artifact type 集合、窗口内的 (type, created_at) 行 ——
    skill 使用序列的主数据源（type→skill slug 映射在 service 层）。"""
    conn = get_conn()
    placeholders = ",".join("?" for _ in types)
    return conn.execute(
        f"SELECT type, created_at FROM artifact WHERE tenant_id=? AND type IN ({placeholders}) AND created_at >= ?",
        (tenant_id, *types, since_iso),
    ).fetchall()


def list_pdf_usage_events_for_stats(tenant_id: int, since_iso: str) -> list[sqlite3.Row]:
    """usage_log kind='pdf' 的事件行（→ pdf-export skill）——PDF 导出不产
    artifact 行，只有 usage_log 记账（见 app.artifact_pdf 的补丁注释）。"""
    conn = get_conn()
    return conn.execute(
        "SELECT created_at FROM usage_log WHERE tenant_id=? AND kind='pdf' AND created_at >= ?",
        (tenant_id, since_iso),
    ).fetchall()


def list_skill_version_events_visible(tenant_id: int) -> list[sqlite3.Row]:
    """全部 skill 的版本行（构建历程事件源，全量不设时间窗），带 slug；
    draft 可见性规则与 `list_versions_for_skill_visible` 完全一致（不让租户
    看到别家的进化候选草稿）。`published_at` = 把该行发布出去的那次 evolution
    的 decided_at（不限租户——发布是全局可见的目录事实，只取其时间戳，不带
    任何该租户的实验内容），NULL = 该行不是经 evolution 发布的（种子行/仍是
    draft/独立发布无 decided 记录），service 层回落用 created_at。"""
    conn = get_conn()
    return conn.execute(
        """SELECT sv.id, sv.skill_def_id, sv.version, sv.status, sv.created_at,
                  sd.slug AS slug,
                  (SELECT se.decided_at FROM skill_evolution se
                    WHERE se.candidate_version_id = sv.id AND se.decision='published'
                    ORDER BY se.id DESC LIMIT 1) AS published_at
           FROM skill_version sv JOIN skill_def sd ON sd.id = sv.skill_def_id
           WHERE sv.status != 'draft' OR NOT EXISTS (
                 SELECT 1 FROM skill_evolution se2
                 WHERE se2.candidate_version_id = sv.id AND se2.tenant_id != ?
           )
           ORDER BY sv.skill_def_id ASC, sv.id ASC""",
        (tenant_id,),
    ).fetchall()


def list_skill_evolution_events_for_tenant(tenant_id: int) -> list[sqlite3.Row]:
    """本租户的全部 evolution 行（构建历程事件源，跨 skill 一次取齐），带
    slug。租户过滤口径与 `list_skill_evolutions_for_skill` 相同。"""
    conn = get_conn()
    return conn.execute(
        """SELECT se.id, se.skill_def_id, se.status, se.decision, se.created_at, se.decided_at,
                  sd.slug AS slug
           FROM skill_evolution se JOIN skill_def sd ON sd.id = se.skill_def_id
           WHERE se.tenant_id=? ORDER BY se.id ASC""",
        (tenant_id,),
    ).fetchall()


# --------------------------------------------------------------------------
# FR-D2 · Console monitor aggregate queries (GET /api/monitor)
# --------------------------------------------------------------------------

def get_running_run_for_tenant(tenant_id: int) -> Optional[sqlite3.Row]:
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM pipeline_run WHERE tenant_id=? AND status='running' ORDER BY id DESC LIMIT 1",
        (tenant_id,),
    ).fetchone()


def list_recent_artifacts_for_tenant(tenant_id: int, limit: int = 8) -> list[sqlite3.Row]:
    conn = get_conn()
    return conn.execute(
        "SELECT * FROM artifact WHERE tenant_id=? ORDER BY id DESC LIMIT ?", (tenant_id, limit)
    ).fetchall()
