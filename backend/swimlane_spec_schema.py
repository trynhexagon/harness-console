"""FR-D1 · Minimal hand-written structural pre-validator for
`process_swimlane` spec JSON — same role/discipline as `arch_spec_schema.py`
plays for arch-diagram specs: a cheap, in-process, dependency-free check
that runs *before* the slower subprocess `backend/swimlane/render_swimlane.py
--check` pass, so obviously-broken JSON (missing field, duplicate id, edge
pointing at a ghost node, wrong node-kind enum) never even reaches a
subprocess spawn. Geometry/text-fit/routing concerns are
`backend/swimlane/sw_validate.py`'s job, not this module's — this file lives
at `backend/` top level (like `arch_spec_schema.py`), not inside
`backend/swimlane/`, because it is imported directly into the main process
(the `backend/swimlane/` package's own modules are subprocess-only, per
that package's `__init__.py` docstring).
"""
from __future__ import annotations

from typing import Any

VALID_KINDS = {"start", "end", "activity", "decision"}


def validate_spec(spec: Any) -> list[str]:
    """Returns a list of human-readable problems (Chinese, fed straight back
    to the LLM as retry feedback). Empty list = pre-check passes."""
    problems: list[str] = []
    if not isinstance(spec, dict):
        return ["spec 必须是一个 JSON object"]

    if not spec.get("title") or not isinstance(spec["title"], str):
        problems.append("缺少必填字段 title（非空字符串）")

    lanes = spec.get("lanes")
    if not isinstance(lanes, list) or not lanes:
        problems.append("缺少必填字段 lanes（非空数组）")
        lanes = []
    lane_ids: list[str] = []
    for i, lane in enumerate(lanes):
        if not isinstance(lane, dict):
            problems.append(f"lanes[{i}] 必须是 object")
            continue
        lid = lane.get("id")
        if not lid or not isinstance(lid, str):
            problems.append(f"lanes[{i}] 缺少必填字段 id（非空字符串）")
        else:
            lane_ids.append(lid)
        if not lane.get("name"):
            problems.append(f"lanes[{i}]（id={lid!r}）缺少必填字段 name（泳道名）")
    dupe_lanes = sorted({l for l in lane_ids if lane_ids.count(l) > 1})
    if dupe_lanes:
        problems.append(f"lane id 重复：{dupe_lanes}")
    if lanes and not (2 <= len(lanes) <= 6):
        problems.append(f"lanes 数量应为 2-6 条（当前 {len(lanes)} 条）")

    nodes = spec.get("nodes")
    if not isinstance(nodes, list) or not nodes:
        problems.append("缺少必填字段 nodes（非空数组）")
        nodes = []
    node_ids: list[str] = []
    start_n = end_n = 0
    known_lane_ids = set(lane_ids)
    decision_ids: set[str] = set()
    for i, node in enumerate(nodes):
        if not isinstance(node, dict):
            problems.append(f"nodes[{i}] 必须是 object")
            continue
        nid = node.get("id")
        if not nid or not isinstance(nid, str):
            problems.append(f"nodes[{i}] 缺少必填字段 id（非空字符串）")
        else:
            node_ids.append(nid)
        if not node.get("label"):
            problems.append(f"nodes[{i}]（id={nid!r}）缺少必填字段 label")
        lane_ref = node.get("lane")
        if not lane_ref or lane_ref not in known_lane_ids:
            problems.append(f"nodes[{i}]（id={nid!r}）lane 字段未引用已声明的 lane id：{lane_ref!r}")
        kind = node.get("kind")
        if kind not in VALID_KINDS:
            problems.append(f"nodes[{i}]（id={nid!r}）kind 取值非法：{kind!r}，只能是 {sorted(VALID_KINDS)} 之一")
        elif kind == "start":
            start_n += 1
        elif kind == "end":
            end_n += 1
        elif kind == "decision" and nid:
            decision_ids.add(nid)

    dupe_nodes = sorted({n for n in node_ids if node_ids.count(n) > 1})
    if dupe_nodes:
        problems.append(f"节点 id 重复：{dupe_nodes}")
    if nodes and start_n != 1:
        problems.append(f"必须恰好 1 个 kind='start' 节点（当前 {start_n} 个）")
    if nodes and end_n < 1:
        problems.append("必须至少 1 个 kind='end' 节点（当前 0 个）")

    known_node_ids = set(node_ids)

    edges = spec.get("edges")
    if not isinstance(edges, list) or not edges:
        problems.append("缺少必填字段 edges（非空数组）")
        edges = []
    for i, edge in enumerate(edges):
        if not isinstance(edge, dict):
            problems.append(f"edges[{i}] 必须是 object")
            continue
        f, t = edge.get("from"), edge.get("to")
        if not f or f not in known_node_ids:
            problems.append(f"edges[{i}].from 引用了未知 id：{f!r}")
        if not t or t not in known_node_ids:
            problems.append(f"edges[{i}].to 引用了未知 id：{t!r}")
        if f in decision_ids and not str(edge.get("label") or "").strip():
            problems.append(f"edges[{i}] 的 from 节点 {f!r} 是 decision，出边必须带 label")

    return problems
