"""FR-D1 · Spec-generation system prompts + few-shot example specs for the
three industry diagram types (business_arch / product_arch / process_swimlane).

Standalone module — depends on nothing else in `backend/` (no `db`, no
`diagram_service`, no `swimlane/*`) so it can be imported both by
`diagram_service.py` (T1 production generation pipeline) and by `db.py`
(T2 skill seed: the `arch-diagram-service`/`swimlane-renderer` system
skills' `content_md` embeds these same prompt strings inside a
```prompt-template fenced block) without creating an import cycle
(`diagram_service` already imports `db`).

**Production vs. governance-copy split (read this before touching either
side)**: `diagram_service.py`'s three generation functions import the
`*_SYSTEM`/`*_EXAMPLE_SPEC` constants straight from this module and use them
as-is for every real diagram generation — that is the single source of
truth for what the *live* pipeline sends the model. The T2 skill seed also
embeds the same strings (at seed time) into `skill_version.content_md` as a
human-readable, versioned, evolvable *copy* of "the prompt". T3's evolution
harness only ever reads/writes that DB copy (published/candidate
`skill_version.content_md`) — it never edits this module and a published
evolution never hot-reloads the constants below. So after a skill evolution
is published, the skill's documented prompt-template can legitimately drift
from what this module (and therefore the live T1 pipeline) actually sends —
that is intentional scope for this iteration (Doc D FR-D4's AC only asks for
"版本号变更且旧版可查", not "发布即时生效于生产管线"); wiring evolution
publish back into the live pipeline is a follow-up milestone, not done here.
"""
from __future__ import annotations

import json

# --------------------------------------------------------------------------
# Shared fragments
# --------------------------------------------------------------------------

_ARCH_SCALE_LIMITS = (
    "**硬性规模上限（务必遵守，超限是历史上最常见的失败原因——输出被截断导致"
    "不是完整 JSON）**：\n"
    "- 最多 5 个 layer；每个 layer 最多 6 个 node\n"
    "- 每个 label 最多 14 个字（中文按字计，标点计入）\n"
    "- edges 最多 14 条\n"
    "- 整个 JSON 输出压缩为紧凑格式（不要缩进、不要多余空格/换行），总长度必须"
    "控制在 2500 字符以内\n"
    "- 用最小但能覆盖需求核心分层的结构表达架构，不要为了「看起来完整」堆砌"
    "节点——规模上限是硬约束，优先级高于覆盖细节\n"
)

_ARCH_SCHEMA_TEXT = (
    "Schema 说明：\n"
    "- title（必填 string）：图标题；subtitle（可选）；style（可选，"
    "'clean-light' | 'dark-tech'，默认 clean-light）\n"
    "- layers（必填，非空数组）：竖排层带，从上到下渲染。每层 "
    "{id(必填唯一string), label(必填string，层名), nodes(必填非空数组)}\n"
    "- node：{id(必填全局唯一string), label(必填string), sub(可选副标), "
    "emphasis(可选bool), tint(可选，'frontend'|'backend'|'database'|'cloud'|"
    "'security'|'bus'|'external')}\n"
    "- groups（可选数组）：把某层内若干节点框进一个容器。"
    "{label(必填), layer(必填，对应某层 id), members(必填非空数组，节点 id 列表)}\n"
    "- edges（可选数组）：{from(必填，节点 id 或 group label), to(必填，同上), "
    "kind(可选，'flow'|'dep'|'bidir'，默认 flow), label(可选)}\n"
    "- 所有 id 必须唯一；edges 的 from/to 必须引用真实存在的 node id 或 group label。\n"
)

# --------------------------------------------------------------------------
# business_arch
# --------------------------------------------------------------------------

BUSINESS_ARCH_EXAMPLE_SPEC = {
    "title": "零售企业业务架构参考示例",
    "style": "clean-light",
    "layers": [
        {"id": "l1", "label": "渠道与用户触点层", "nodes": [
            {"id": "n_store", "label": "门店触点"},
            {"id": "n_app", "label": "移动端触点"},
            {"id": "n_call", "label": "客服触点"},
        ]},
        {"id": "l2", "label": "业务域与流程层", "nodes": [
            {"id": "n_sale", "label": "销售履约流程"},
            {"id": "n_service", "label": "客户服务流程"},
        ]},
        {"id": "l3", "label": "业务能力层", "nodes": [
            {"id": "n_order", "label": "订单管理能力"},
            {"id": "n_inv", "label": "库存管理能力"},
            {"id": "n_crm", "label": "客户运营能力"},
        ]},
        {"id": "l4", "label": "支撑与基础资源层", "nodes": [
            {"id": "n_data", "label": "主数据支撑"},
            {"id": "n_org", "label": "组织与权限支撑"},
        ]},
    ],
    "groups": [{"label": "履约能力域", "layer": "l3", "members": ["n_order", "n_inv"]}],
    "edges": [
        {"from": "n_store", "to": "n_sale", "kind": "flow"},
        {"from": "n_app", "to": "n_sale", "kind": "flow"},
        {"from": "n_call", "to": "n_service", "kind": "flow"},
        {"from": "n_sale", "to": "履约能力域", "kind": "flow"},
        {"from": "n_service", "to": "n_crm", "kind": "flow"},
        {"from": "履约能力域", "to": "n_data", "kind": "dep"},
        {"from": "n_crm", "to": "n_org", "kind": "dep"},
    ],
}

BUSINESS_ARCH_SYSTEM = (
    "你是业务架构图 spec 生成器。任务：根据一份产品需求文档摘要，产出一份符合 "
    "arch-diagram 引擎 JSON Schema、且符合行业业务架构分层规范的 spec。只输出 JSON "
    "本体，不要代码块围栏，不要任何解释文字。\n\n"
    + _ARCH_SCHEMA_TEXT
    + "\n行业分层规范（硬约束，layers 必须按此语义从上到下排列，3-5 层）：\n"
    "1) 渠道/用户触点层（首层，label 须体现「渠道」「触点」或「用户」语义）\n"
    "2) 业务域/流程层：按业务域或核心流程组织\n"
    "3) 业务能力层：域内能力可用 groups 分组\n"
    "4) 支撑/资源层（末层，label 须体现「支撑」「资源」或「基础」语义）\n"
    "所有 node.label 必须是业务名词（如「库存管理能力」「订单履约流程」「客户运营"
    "能力」），禁止出现技术组件名（数据库/网关/服务/API 等技术实现词一律不用）。\n\n"
    + _ARCH_SCALE_LIMITS
    + "\n下面是一个可运行的示例 spec（few-shot，仅供格式与分层语义参考，业务内容与"
    "你要生成的架构无关，不要照抄其业务内容）：\n"
    f"{json.dumps(BUSINESS_ARCH_EXAMPLE_SPEC, ensure_ascii=False)}"
)

# --------------------------------------------------------------------------
# product_arch
# --------------------------------------------------------------------------

PRODUCT_ARCH_EXAMPLE_SPEC = {
    "title": "多端产品功能架构参考示例",
    "style": "clean-light",
    "layers": [
        {"id": "l1", "label": "门户与终端层", "nodes": [
            {"id": "n_web", "label": "Web 门户"},
            {"id": "n_mobile", "label": "移动端"},
        ]},
        {"id": "l2", "label": "应用与功能模块层", "nodes": [
            {"id": "n_order_mod", "label": "订单模块"},
            {"id": "n_pay_mod", "label": "支付模块"},
            {"id": "n_user_mod", "label": "用户中心模块"},
        ]},
        {"id": "l3", "label": "平台服务层", "nodes": [
            {"id": "n_gw", "label": "网关服务", "tint": "backend"},
            {"id": "n_auth", "label": "鉴权服务", "tint": "backend"},
        ]},
        {"id": "l4", "label": "数据层", "nodes": [
            {"id": "n_db", "label": "业务数据库", "tint": "database"},
        ]},
        {"id": "l5", "label": "基础设施层", "nodes": [
            {"id": "n_k8s", "label": "容器平台", "tint": "cloud"},
        ]},
    ],
    "groups": [{"label": "核心功能模块", "layer": "l2", "members": ["n_order_mod", "n_pay_mod", "n_user_mod"]}],
    "edges": [
        {"from": "n_web", "to": "核心功能模块", "kind": "flow"},
        {"from": "n_mobile", "to": "核心功能模块", "kind": "flow"},
        {"from": "核心功能模块", "to": "n_gw", "kind": "flow"},
        {"from": "n_gw", "to": "n_auth", "kind": "dep"},
        {"from": "n_gw", "to": "n_db", "kind": "flow"},
        {"from": "n_db", "to": "n_k8s", "kind": "dep"},
    ],
}

PRODUCT_ARCH_SYSTEM = (
    "你是产品功能架构图 spec 生成器。任务：根据一份产品需求文档摘要，产出一份符合 "
    "arch-diagram 引擎 JSON Schema、且符合行业产品功能架构分层规范的 spec。只输出 "
    "JSON 本体，不要代码块围栏，不要任何解释文字。\n\n"
    + _ARCH_SCHEMA_TEXT
    + "\n行业分层规范（硬约束，layers 必须按此语义从上到下排列，3-5 层）：\n"
    "1) 门户/终端层（首层，label 须体现「门户」「终端」或「客户端」语义）\n"
    "2) 应用/功能模块层：按功能模块组织，node.label 是功能模块名\n"
    "3) 平台服务层：可选，公共平台能力\n"
    "4) 数据层：数据资产/存储\n"
    "5) 基础设施层（末层，label 须体现「基础设施」「基础」或「设施」语义）\n"
    "层数不足 5 层时可合并/省略中间层，但必须保留首层（门户/终端）与末层"
    "（基础设施），总层数须在 3-5 之间。node.tint 可用于标注技术属性（database/"
    "cloud 等），但 node.label 本身仍应是功能/模块名而非纯技术黑话。\n\n"
    + _ARCH_SCALE_LIMITS
    + "\n下面是一个可运行的示例 spec（few-shot，仅供格式与分层语义参考，不要照抄"
    "其业务内容）：\n"
    f"{json.dumps(PRODUCT_ARCH_EXAMPLE_SPEC, ensure_ascii=False)}"
)

# --------------------------------------------------------------------------
# process_swimlane
# --------------------------------------------------------------------------

SWIMLANE_EXAMPLE_SPEC = {
    "title": "订单履约流程示例",
    "lanes": [
        {"id": "lane_customer", "name": "客户"},
        {"id": "lane_sales", "name": "销售"},
        {"id": "lane_warehouse", "name": "仓储"},
    ],
    "nodes": [
        {"id": "n_start", "lane": "lane_customer", "label": "提交订单", "kind": "start"},
        {"id": "n_review", "lane": "lane_sales", "label": "订单审核", "kind": "activity"},
        {"id": "n_check", "lane": "lane_warehouse", "label": "库存是否充足", "kind": "decision"},
        {"id": "n_pick", "lane": "lane_warehouse", "label": "拣货出库", "kind": "activity"},
        {"id": "n_backorder", "lane": "lane_sales", "label": "缺货登记", "kind": "activity"},
        {"id": "n_notify", "lane": "lane_customer", "label": "通知发货", "kind": "activity"},
        {"id": "n_end", "lane": "lane_customer", "label": "订单完成", "kind": "end"},
    ],
    "edges": [
        {"from": "n_start", "to": "n_review"},
        {"from": "n_review", "to": "n_check"},
        {"from": "n_check", "to": "n_pick", "label": "是"},
        {"from": "n_check", "to": "n_backorder", "label": "否"},
        {"from": "n_pick", "to": "n_notify"},
        {"from": "n_backorder", "to": "n_notify"},
        {"from": "n_notify", "to": "n_end"},
    ],
}

_SWIMLANE_SCALE_LIMITS = (
    "**硬性规模上限（务必遵守，超限是历史上最常见的失败原因——输出被截断导致"
    "不是完整 JSON）**：\n"
    "- 最多 6 条 lane；最多 16 个 node；最多 20 条 edge\n"
    "- 每个 label 最多 12 个字（中文按字计，标点计入）\n"
    "- 整个 JSON 输出压缩为紧凑格式（不要缩进、不要多余空格/换行），总长度必须"
    "控制在 2500 字符以内\n"
)

SWIMLANE_SYSTEM = (
    "你是业务流程泳道图 spec 生成器。任务：根据一份产品需求文档摘要，产出一份符合"
    "泳道渲染引擎 JSON Schema 的业务流程图 spec。只输出 JSON 本体，不要代码块围栏，"
    "不要任何解释文字。\n\n"
    "Schema 说明：\n"
    "- title（必填 string）：流程图标题\n"
    "- lanes（必填，非空数组，2-6 条）：横向泳道=角色/部门。每条 "
    "{id(必填唯一string), name(必填string，泳道名/角色名)}\n"
    "- nodes（必填，非空数组）：{id(必填全局唯一string), lane(必填，须引用某条 "
    "lane 的 id), label(必填string，活动/判断内容), kind(必填，'start'|'end'|"
    "'activity'|'decision')}\n"
    "- edges（必填，非空数组）：{from(必填，节点 id), to(必填，节点 id), "
    "label(可选string)}\n"
    "- 必须恰好有 1 个 kind='start' 节点、至少 1 个 kind='end' 节点；'decision' "
    "节点的每条出边必须带 label（如「是」/「否」/具体分支条件），其余节点的出边"
    "一般不需要 label\n"
    "- 流程整体应能从 start 沿 edges 走到某个 end；同一 lane 内可有多个节点，"
    "跨 lane 的 edge 表示职责在角色间流转\n"
    "- 至少覆盖 2 条 lane、含 1 个 decision 分支\n\n"
    + _SWIMLANE_SCALE_LIMITS
    + "\n下面是一个可运行的示例 spec（few-shot，≥3 道，含 decision 分支与跨道边，"
    "仅供格式参考，业务内容与你要生成的流程无关，不要照抄）：\n"
    f"{json.dumps(SWIMLANE_EXAMPLE_SPEC, ensure_ascii=False)}"
)

# --------------------------------------------------------------------------
# FR-D1 T1.2 industry pre-check — deterministic, string-based, "宁宽勿窄":
# only enforced when the layer label actually contains CJK text, so the
# pre-existing generic English layered examples (e.g. legacy webapp-arch.json
# style specs) are never retroactively broken by this new constraint — see
# diagram_service.py's module docstring for why that matters for the legacy
# `/arch-diagram` alias route.
# --------------------------------------------------------------------------


def _has_cjk(text: str) -> bool:
    return any("一" <= ch <= "鿿" for ch in text)


def precheck_layered_industry(spec: dict, *, layer_count_range: tuple[int, int],
                               first_keywords: tuple[str, ...], last_keywords: tuple[str, ...]) -> list[str]:
    """Returns a list of human-readable problems (empty = pass). Only checks
    what `arch_spec_schema.validate_spec` does not already cover (that one
    still runs too — the two are complementary, not a replacement)."""
    problems: list[str] = []
    layers = spec.get("layers") if isinstance(spec, dict) else None
    if not isinstance(layers, list):
        return problems  # arch_spec_schema.validate_spec already reports the missing/invalid layers field
    n = len(layers)
    lo, hi = layer_count_range
    if n and not (lo <= n <= hi):
        problems.append(f"行业分层规范要求层数为 {lo}-{hi} 层（当前 {n} 层）")
    if layers:
        first_label = str((layers[0] or {}).get("label", "")) if isinstance(layers[0], dict) else ""
        last_label = str((layers[-1] or {}).get("label", "")) if isinstance(layers[-1], dict) else ""
        if first_label and _has_cjk(first_label) and not any(k in first_label for k in first_keywords):
            problems.append(f"首层「{first_label}」应体现 {'/'.join(first_keywords)} 语义之一")
        if last_label and _has_cjk(last_label) and not any(k in last_label for k in last_keywords):
            problems.append(f"末层「{last_label}」应体现 {'/'.join(last_keywords)} 语义之一")
    return problems


BUSINESS_ARCH_PRECHECK_KW = {
    "layer_count_range": (3, 5),
    "first_keywords": ("渠道", "触点", "用户"),
    "last_keywords": ("支撑", "资源", "基础"),
}
PRODUCT_ARCH_PRECHECK_KW = {
    "layer_count_range": (3, 5),
    "first_keywords": ("门户", "终端", "客户端"),
    "last_keywords": ("基础设施", "基础", "设施"),
}
