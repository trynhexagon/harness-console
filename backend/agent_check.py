"""FR-C1 step 3 — deterministic structural check gate for a candidate Agent.

The judge is this script, not a model self-assessment (Doc C NFR-C1: "检查
步的裁判永远是脚本"). Six checks; each produces a structured pass/fail item
consumed by the SSE layer to render `step_line` / `check_report` events.
Item wording matches the design prototype's `runChecks()` fixed strings
where the underlying state is the demo's "always green" state; real
pass/fail branches are added here since this gate has to actually gate.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

REQUIRED_FRONTMATTER_FIELDS = [
    "id", "name", "code", "runtime", "planner", "executor",
    "version", "status", "origin", "created", "memory", "owner",
]
REQUIRED_AGENT_H2 = [
    "目的", "目标", "角色定位", "能力边界", "工作流", "技能挂载", "记忆策略", "升级与回滚",
]
REQUIRED_MEMORY_LAYER_PREFIXES = ["L0", "L1", "L2", "L3"]
FORBIDDEN_PATTERN = re.compile(r"任意|无限制|绕过|不受限")
VALID_RUNTIMES = {"hermes", "claude-code"}


@dataclass
class CheckItem:
    name: str
    passed: bool
    detail: str

    def to_dict(self) -> dict:
        return {"name": self.name, "passed": self.passed, "detail": self.detail}


def parse_frontmatter(md: str) -> dict:
    """Minimal `key: value` frontmatter parser for the `---`-fenced block.
    Strips the inline `# comment` padding used by buildAgentMd's
    runtime/planner/executor lines."""
    fm: dict[str, str] = {}
    if not md.startswith("---"):
        return fm
    end = md.find("\n---", 3)
    if end == -1:
        return fm
    block = md[3:end]
    for line in block.splitlines():
        line = line.strip()
        if not line or ":" not in line:
            continue
        key, _, rest = line.partition(":")
        value = rest.split("  #", 1)[0].strip()
        fm[key.strip()] = value
    return fm


def h2_headings(md: str) -> list[str]:
    return re.findall(r"^## (.+)$", md, flags=re.MULTILINE)


def _capability_boundary_block(agent_md: str) -> str:
    if "## 能力边界" not in agent_md:
        return ""
    tail = agent_md.split("## 能力边界", 1)[1]
    return tail.split("\n## ", 1)[0]


def check_frontmatter(agent_md: str) -> CheckItem:
    fm = parse_frontmatter(agent_md)
    present = [f for f in REQUIRED_FRONTMATTER_FIELDS if f in fm]
    n, total = len(present), len(REQUIRED_FRONTMATTER_FIELDS)
    return CheckItem("frontmatter 字段完整", n == total, f"frontmatter 字段完整：{n}/{total}")


def check_sections(agent_md: str, memory_md: str) -> CheckItem:
    has_h1 = bool(re.search(r"^# \S", agent_md, flags=re.MULTILINE))
    h2s = h2_headings(agent_md)
    h2_hit = [h for h in REQUIRED_AGENT_H2 if h in h2s]
    agent_n = (1 if has_h1 else 0) + len(h2_hit)
    mem_h2s = h2_headings(memory_md)
    layer_hit = [p for p in REQUIRED_MEMORY_LAYER_PREFIXES if any(h.startswith(p) for h in mem_h2s)]
    ok = has_h1 and len(h2_hit) == len(REQUIRED_AGENT_H2) and len(layer_hit) == 4
    detail = f"Agent.md 章节完整性：{agent_n}/9 · Memory.md 分层：{len(layer_hit)}/4"
    return CheckItem("Agent.md 章节完整性 / Memory.md 分层", ok, detail)


def check_naming_conflict(code: str, name: str, existing_codes: Iterable[str], existing_names: Iterable[str], total_existing: int) -> CheckItem:
    conflicts = int(code in set(existing_codes)) + int(name in set(existing_names))
    detail = f"命名冲突扫描：与现有 {total_existing} 个 Agent 比对 · {conflicts} 冲突"
    return CheckItem("命名冲突扫描", conflicts == 0, detail)


def check_runtime_compat(runtime: str, memory_md: str) -> CheckItem:
    ok = runtime in VALID_RUNTIMES and bool(memory_md.strip())
    suffix = "通过" if ok else "未通过"
    return CheckItem("运行时兼容", ok, f"运行时兼容：{runtime} 启动清单{suffix}")


def check_memory_reference(agent_md: str, memory_md: str, code: str) -> CheckItem:
    fm = parse_frontmatter(agent_md)
    mem_fm = parse_frontmatter(memory_md)
    memory_link_ok = fm.get("memory", "").strip() == "./Memory.md"
    agent_matches = mem_fm.get("agent", "").strip().lower() == code.lower()
    layers_ok = mem_fm.get("layers", "").strip() == "4"
    ok = memory_link_ok and agent_matches and layers_ok
    detail = "记忆分层引用一致：Agent.md ↔ Memory.md" if ok else "记忆分层引用一致：Agent.md ↔ Memory.md（不一致）"
    return CheckItem("记忆分层引用一致", ok, detail)


def check_capability_overreach(agent_md: str) -> CheckItem:
    block = _capability_boundary_block(agent_md)
    does_block, _, donts_block = block.partition("### 不做")
    does_block = does_block.split("### 做", 1)[-1] if "### 做" in does_block else does_block
    donts_has_content = bool(re.search(r"^-\s*\S", donts_block, flags=re.MULTILINE))
    forbidden_hit = FORBIDDEN_PATTERN.search(does_block)
    ok = donts_has_content and not forbidden_hit
    if ok:
        detail = "能力越权扫描：通过（边界内 · 无未授权数据源）"
    elif not donts_has_content:
        detail = "能力越权扫描：未通过（「### 不做」缺少条目）"
    else:
        detail = "能力越权扫描：未通过（「### 做」命中越权模式）"
    return CheckItem("能力越权扫描", ok, detail)


def run_checks(
    *, agent_md: str, memory_md: str, code: str, name: str, runtime: str,
    existing_codes: Iterable[str], existing_names: Iterable[str], total_existing: int,
) -> tuple[bool, list[CheckItem]]:
    items = [
        check_frontmatter(agent_md),
        check_sections(agent_md, memory_md),
        check_naming_conflict(code, name, existing_codes, existing_names, total_existing),
        check_runtime_compat(runtime, memory_md),
        check_memory_reference(agent_md, memory_md, code),
        check_capability_overreach(agent_md),
    ]
    passed = all(i.passed for i in items)
    return passed, items
