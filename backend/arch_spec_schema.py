"""FR-A4/A5 · Minimal hand-written JSON-Schema-style pre-validator for
arch-diagram spec JSON.

Doc B FR-A4: "服务端先做一次 Schema 预校验(提前挡掉明显不合法的 JSON,不必等
到渲染阶段才发现)". This is a cheap, in-process, dependency-free structural
check that runs *before* the (slower, subprocess) `render_arch.py --check`
pass — it exists to shortcut the obvious cases (missing required field,
duplicate id, edge pointing at a ghost node) without paying for a subprocess
spawn. It is intentionally not exhaustive: geometry/contrast/text-fit
concerns are `validate.py`'s job (the vendored kernel's own 13-check
`--check` gate), not this module's — see `backend/vendor/arch_diagram/`.

No `jsonschema` dependency (not in the approved dependency list for this
iteration) — plain Python structural checks instead.
"""
from __future__ import annotations

from typing import Any

VALID_STYLES = {"clean-light", "dark-tech"}
VALID_EDGE_KINDS = {"flow", "dep", "bidir"}
VALID_TINTS = {"frontend", "backend", "database", "cloud", "security", "bus", "external"}


def validate_spec(spec: Any) -> list[str]:
    """Returns a list of human-readable problems (Chinese, meant to be fed
    straight back to the LLM as retry feedback). Empty list = pre-check
    passes (does NOT guarantee `render_arch.py --check` will also pass —
    that is the final authority)."""
    problems: list[str] = []
    if not isinstance(spec, dict):
        return ["spec 必须是一个 JSON object"]

    if not spec.get("title") or not isinstance(spec["title"], str):
        problems.append("缺少必填字段 title（非空字符串）")

    style = spec.get("style")
    if style is not None and style not in VALID_STYLES:
        problems.append(f"style 取值非法：{style!r}，只能是 {sorted(VALID_STYLES)} 之一")

    layers = spec.get("layers")
    if not isinstance(layers, list) or not layers:
        problems.append("缺少必填字段 layers（非空数组）")
        layers = []

    node_ids: list[str] = []
    layer_ids: list[str] = []
    for i, layer in enumerate(layers):
        if not isinstance(layer, dict):
            problems.append(f"layers[{i}] 必须是 object")
            continue
        lid = layer.get("id")
        if not lid or not isinstance(lid, str):
            problems.append(f"layers[{i}] 缺少必填字段 id（非空字符串）")
        else:
            layer_ids.append(lid)
        if not layer.get("label"):
            problems.append(f"layers[{i}] 缺少必填字段 label（层名）")
        nodes = layer.get("nodes")
        if not isinstance(nodes, list) or not nodes:
            problems.append(f"layers[{i}]（id={lid!r}）缺少必填字段 nodes（非空数组）")
            nodes = []
        for j, node in enumerate(nodes):
            if not isinstance(node, dict):
                problems.append(f"layers[{i}].nodes[{j}] 必须是 object")
                continue
            nid = node.get("id")
            if not nid or not isinstance(nid, str):
                problems.append(f"layers[{i}].nodes[{j}] 缺少必填字段 id（非空字符串）")
            else:
                node_ids.append(nid)
            if not node.get("label"):
                problems.append(f"layers[{i}].nodes[{j}]（id={nid!r}）缺少必填字段 label")
            tint = node.get("tint")
            if tint is not None and tint not in VALID_TINTS:
                problems.append(f"layers[{i}].nodes[{j}] tint 取值非法：{tint!r}，只能是 {sorted(VALID_TINTS)} 之一")

    dupes = sorted({n for n in node_ids if node_ids.count(n) > 1})
    if dupes:
        problems.append(f"节点 id 重复：{dupes}")
    dupe_layers = sorted({l for l in layer_ids if layer_ids.count(l) > 1})
    if dupe_layers:
        problems.append(f"layer id 重复：{dupe_layers}")
    cross_dupes = sorted({i for i in (node_ids + layer_ids) if (node_ids + layer_ids).count(i) > 1} - set(dupes) - set(dupe_layers))
    if cross_dupes:
        problems.append(f"节点 id 与 layer id 冲突：{cross_dupes}")

    known_ids = set(node_ids) | set(layer_ids)
    group_labels: list[str] = []
    groups = spec.get("groups")
    if groups is not None:
        if not isinstance(groups, list):
            problems.append("groups 必须是数组")
            groups = []
        for i, group in enumerate(groups):
            if not isinstance(group, dict):
                problems.append(f"groups[{i}] 必须是 object")
                continue
            label = group.get("label")
            if not label:
                problems.append(f"groups[{i}] 缺少必填字段 label")
            else:
                group_labels.append(str(label))
            if not group.get("layer"):
                problems.append(f"groups[{i}]（label={label!r}）缺少必填字段 layer")
            members = group.get("members")
            if not isinstance(members, list) or not members:
                problems.append(f"groups[{i}]（label={label!r}）缺少必填字段 members（非空数组）")
            else:
                for m in members:
                    if m not in known_ids:
                        problems.append(f"groups[{i}].members 引用了未知节点 id：{m!r}")
    known_ids |= set(group_labels)

    edges = spec.get("edges")
    if edges is not None:
        if not isinstance(edges, list):
            problems.append("edges 必须是数组")
            edges = []
        for i, edge in enumerate(edges):
            if not isinstance(edge, dict):
                problems.append(f"edges[{i}] 必须是 object")
                continue
            f, t = edge.get("from"), edge.get("to")
            if not f or f not in known_ids:
                problems.append(f"edges[{i}].from 引用了未知 id：{f!r}")
            if not t or t not in known_ids:
                problems.append(f"edges[{i}].to 引用了未知 id：{t!r}")
            kind = edge.get("kind")
            if kind is not None and kind not in VALID_EDGE_KINDS:
                problems.append(f"edges[{i}].kind 取值非法：{kind!r}，只能是 {sorted(VALID_EDGE_KINDS)} 之一")

    loops = spec.get("loops")
    if loops is not None:
        if not isinstance(loops, list):
            problems.append("loops 必须是数组")
            loops = []
        for i, loop in enumerate(loops):
            if not isinstance(loop, dict):
                problems.append(f"loops[{i}] 必须是 object")
                continue
            members = loop.get("members")
            if not isinstance(members, list) or not members:
                problems.append(f"loops[{i}] 缺少必填字段 members（非空数组）")
            else:
                for m in members:
                    if m not in known_ids:
                        problems.append(f"loops[{i}].members 引用了未知 id：{m!r}")

    return problems
