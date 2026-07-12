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
        "purpose": "从模糊业务描述中提炼用户故事、场景与边界条件，作为三段流水线第 1 段。",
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
        "pos": "第 3 段（收尾）；「可视化 / 代码生成」环节暂未落地（Doc A §3.3）。",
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
        "pos": "独立于 req/prd/proto 三段管线之外的绘图能力，挂在 Pipeline run 已产出的需求文档 Artifact 之上"
               "（FR-A4，`POST /api/runs/{id}/arch-diagram`）。",
        "changelog": "首发：arch-diagram 内核服务化",
    },
]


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

    conn.execute(
        """INSERT INTO agent_version (agent_def_id, version, status, model_config, changelog, created_at)
           VALUES (?,?,?,?,?,?)""",
        (agent_def_id, b["version"], "published", None, b.get("changelog", "迁移登记"), created_at),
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


def insert_agent_version(agent_def_id: int, version: str, status: str, model_config: Optional[str], changelog: Optional[str]) -> int:
    conn = get_conn()
    with conn:
        cur = conn.execute(
            """INSERT INTO agent_version (agent_def_id, version, status, model_config, changelog, created_at)
               VALUES (?,?,?,?,?,?)""",
            (agent_def_id, version, status, model_config, changelog, now_iso()),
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
             SUM(CASE WHEN kind='pipeline' THEN 1 ELSE 0 END) AS runs,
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
