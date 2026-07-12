"""`--check` contract for the swimlane renderer — same discipline as the
vendored arch-diagram kernel's `validate.py`: every claim here is
programmatically decided against the same `SwLayout` the renderer drew from,
never eyeballed. Report shape matches the vendored kernel's
`{"ok": bool, "checks": [{"name","status","detail"}]}` exactly, so
`backend/diagram_service.py`'s existing failure-feedback plumbing
(`_report_failures`) works unmodified against either renderer's report.

Doc D FR-D1 AC lists 6 required checks for the swimlane renderer (节点在
所属道界内 / 文本不越界 / 连线不穿节点 / 道标签不截断 / 判断分支有标签 /
时序方向一致); this module implements those 6 plus 2 more (SVG parses, PNG
output dimensions) mirroring the vendored kernel's own "structural sanity +
geometry + output artifact" completeness.
"""
from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List, Optional

from PIL import Image

from layout import Measurer, line_height  # vendored, via sys.path
from routing import bounds_overlap, segment_crosses  # vendored, via sys.path

from sw_layout import SwLayout, diamond_half_extents_for_text

EPS = 0.75


def _check(name: str, status: str, detail: object = None) -> dict:
    entry = {"name": name, "status": status}
    if detail is not None:
        entry["detail"] = detail
    return entry


def check_svg_parses(svg_path: Path) -> dict:
    try:
        ET.parse(svg_path)
        return _check("svg_parses", "ok")
    except (ET.ParseError, OSError) as exc:
        return _check("svg_parses", "fail", str(exc))


def check_nodes_in_lane(layout: SwLayout) -> dict:
    """FR-D1 AC「节点在所属道界内」— every node's y-bounds must sit inside
    its own lane's y-bounds (with EPS tolerance for float rounding)."""
    problems = []
    lane_by_id = {lane.lane_id: lane for lane in layout.lanes}
    for node in layout.nodes.values():
        lane = lane_by_id.get(node.lane_id)
        if lane is None:
            problems.append(f"node '{node.node_id}' references unknown lane id '{node.lane_id}'")
            continue
        _, y0, _, y1 = node.bounds
        _, ly0, _, ly1 = lane.bounds
        if y0 < ly0 - EPS or y1 > ly1 + EPS:
            problems.append(f"node '{node.node_id}' bounds y=({y0:.1f},{y1:.1f}) exceed lane '{lane.lane_id}' "
                             f"bounds y=({ly0:.1f},{ly1:.1f})")
    return _check("nodes_in_lane", "fail" if problems else "ok", problems or None)


def check_text_in_bounds(layout: SwLayout) -> dict:
    """FR-D1 AC「文本不越界」— re-measures every node's fitted label lines
    against the exact shape its own box formula used (rect content box for
    activity, inscribed-square-in-circle for start/end, the shared
    `diamond_half_extents_for_text` formula for decision)."""
    measurer = Measurer()
    problems = []
    for node in layout.nodes.values():
        widest = max([measurer.width(l, node.label_size, True) for l in node.label_lines] or [0.0])
        block_h = len(node.label_lines) * line_height(node.label_size)
        if node.kind in ("start", "end"):
            radius = node.w / 2
            if 0.5 * math.hypot(widest, block_h) > radius + EPS:
                problems.append(f"node '{node.node_id}' ({node.kind}) text half-diagonal "
                                 f"{0.5 * math.hypot(widest, block_h):.1f} exceeds radius {radius:.1f}")
        elif node.kind == "decision":
            half_w, half_h = diamond_half_extents_for_text(widest, block_h)
            if half_w > node.w / 2 + EPS or half_h > node.h / 2 + EPS:
                problems.append(f"node '{node.node_id}' (decision) required half-extents "
                                 f"({half_w:.1f},{half_h:.1f}) exceed box half-extents "
                                 f"({node.w / 2:.1f},{node.h / 2:.1f})")
        else:
            box_w = node.w - 2 * 14.0
            box_h = node.h - 2 * 10.0
            if widest > box_w + EPS or block_h > box_h + EPS:
                problems.append(f"node '{node.node_id}' (activity) text {widest:.1f}x{block_h:.1f} "
                                 f"exceeds box {box_w:.1f}x{box_h:.1f}")

    gx0, _, gx1, _ = layout.gutter_box
    for lane in layout.lanes:
        widest = max([measurer.width(l, lane.label_size, True) for l in lane.label_lines] or [0.0])
        if widest > (gx1 - gx0) + EPS:
            problems.append(f"lane '{lane.lane_id}' label width {widest:.1f} exceeds gutter {gx1 - gx0:.1f}")

    tx0, _, tx1, _ = layout.title_box
    title_widest = max([measurer.width(l, layout.title_size, True) for l in layout.title_lines] or [0.0])
    if title_widest > (tx1 - tx0) + EPS:
        problems.append(f"title width {title_widest:.1f} exceeds box {tx1 - tx0:.1f}")

    return _check("text_in_bounds", "fail" if problems else "ok", problems or None)


def check_lane_label_not_truncated(layout: SwLayout) -> dict:
    """FR-D1 AC「道标签不截断」— dedicated check (a stricter subset of
    `check_text_in_bounds`'s gutter clause, kept as its own named check per
    the AC's explicit 6-item list so a lane-label regression is
    unambiguously attributable in the report, not folded into a generic
    'text_in_bounds' bucket)."""
    measurer = Measurer()
    gx0, _, gx1, _ = layout.gutter_box
    problems = []
    for lane in layout.lanes:
        if not lane.label_lines and lane.name:
            problems.append(f"lane '{lane.lane_id}' label produced zero lines for non-empty name '{lane.name}'")
            continue
        widest = max([measurer.width(l, lane.label_size, True) for l in lane.label_lines] or [0.0])
        if widest > (gx1 - gx0) + EPS:
            problems.append(f"lane '{lane.lane_id}' label '{lane.name}' width {widest:.1f} truncated by "
                             f"gutter width {gx1 - gx0:.1f}")
    return _check("lane_label_not_truncated", "fail" if problems else "ok", problems or None)


def check_edge_no_node_crossing(layout: SwLayout) -> dict:
    """FR-D1 AC「连线不穿节点」."""
    problems = []
    for edge in layout.edges:
        if len(edge.points) < 2:
            if edge.edge_id not in {f"e{i}" for i in range(len(layout.edges))} or edge.from_id not in layout.nodes \
                    or edge.to_id not in layout.nodes:
                continue  # unresolved endpoint already reported by check_spec_refs
            problems.append(f"edge '{edge.edge_id}' has no route")
            continue
        exclude = {edge.from_id, edge.to_id}
        obstacles = [(nid, n.bounds) for nid, n in layout.nodes.items() if nid not in exclude]
        for p1, p2 in zip(edge.points, edge.points[1:]):
            for nid, bounds in obstacles:
                if segment_crosses(p1, p2, bounds):
                    problems.append(f"edge '{edge.edge_id}' ({edge.from_id}->{edge.to_id}) crosses node '{nid}'")
    return _check("edge_no_node_crossing", "fail" if problems else "ok", problems or None)


def check_edges_orthogonal(layout: SwLayout) -> dict:
    problems = []
    for edge in layout.edges:
        for (x1, y1), (x2, y2) in zip(edge.points, edge.points[1:]):
            if abs(x1 - x2) > EPS and abs(y1 - y2) > EPS:
                problems.append(f"edge '{edge.edge_id}' has a non-orthogonal segment "
                                 f"({x1:.1f},{y1:.1f})->({x2:.1f},{y2:.1f})")
    return _check("edges_orthogonal", "fail" if problems else "ok", problems or None)


def check_decision_edges_labeled(spec: dict, layout: SwLayout) -> dict:
    """FR-D1 AC「判断分支有标签」— every outgoing edge from a `kind='decision'`
    node must carry a non-empty label."""
    problems = []
    decision_ids = {n.node_id for n in layout.nodes.values() if n.kind == "decision"}
    for edge in layout.edges:
        if edge.from_id in decision_ids and not edge.label.strip():
            problems.append(f"decision node '{edge.from_id}' outgoing edge '{edge.edge_id}' "
                             f"(->{edge.to_id}) has no label")
    return _check("decision_edges_labeled", "fail" if problems else "ok", problems or None)


def check_direction_consistent(layout: SwLayout) -> dict:
    """FR-D1 AC「时序方向一致（目标列位≥源列位，回退边除外）」."""
    problems = []
    for edge in layout.edges:
        if edge.is_back:
            continue
        from_node = layout.nodes.get(edge.from_id)
        to_node = layout.nodes.get(edge.to_id)
        if from_node is None or to_node is None:
            continue
        if to_node.col < from_node.col:
            problems.append(f"edge '{edge.edge_id}' ({edge.from_id}[col={from_node.col}]->"
                             f"{edge.to_id}[col={to_node.col}]) moves backward but is not flagged as a back edge")
    return _check("direction_consistent", "fail" if problems else "ok", problems or None)


def check_spec_refs(spec: dict, layout: SwLayout) -> dict:
    """Structural sanity beyond the AC's 6 named geometry checks: every
    node's declared lane id resolves, every edge's from/to resolves, node
    ids are unique, exactly one start / at least one end node exist."""
    problems = []
    lane_ids = {str(l.get("id", "")) for l in spec.get("lanes", []) or []}
    node_ids = [str(n.get("id", "")) for n in spec.get("nodes", []) or []]
    dupes = sorted({n for n in node_ids if node_ids.count(n) > 1})
    if dupes:
        problems.append(f"duplicate node id(s): {dupes}")
    for n in spec.get("nodes", []) or []:
        lane_ref = str(n.get("lane", ""))
        if lane_ref not in lane_ids:
            problems.append(f"node '{n.get('id')}' references unknown lane '{lane_ref}'")
    problems.extend(f"edge '{eid}' references unknown node id(s)" for eid in
                     ([f"e{i}" for i, e in enumerate(spec.get("edges", []) or [])
                       if str(e.get("from", "")) not in node_ids or str(e.get("to", "")) not in node_ids]))
    start_n = sum(1 for n in spec.get("nodes", []) or [] if str(n.get("kind")) == "start")
    end_n = sum(1 for n in spec.get("nodes", []) or [] if str(n.get("kind")) == "end")
    if start_n != 1:
        problems.append(f"expected exactly 1 start node, found {start_n}")
    if end_n < 1:
        problems.append("expected at least 1 end node, found 0")
    return _check("spec_refs_valid", "fail" if problems else "ok", problems or None)


def check_png(png_path: Path, layout: SwLayout, png_scale: float) -> dict:
    if not png_path.exists():
        return _check("png_output", "fail", f"missing {png_path}")
    expected_w = round(layout.width * png_scale)
    expected_h = round(layout.height * png_scale)
    with Image.open(png_path) as img:
        actual_w, actual_h = img.size
    if abs(actual_w - expected_w) > 2 or abs(actual_h - expected_h) > 2:
        return _check("png_output", "fail", f"size {actual_w}x{actual_h} != expected {expected_w}x{expected_h}")
    return _check("png_output", "ok", {"width": actual_w, "height": actual_h})


def run_checks(spec: dict, layout: SwLayout, svg_path: Path, png_path: Path, png_scale: float) -> dict:
    checks = [
        check_spec_refs(spec, layout),
        check_svg_parses(svg_path),
        check_nodes_in_lane(layout),
        check_text_in_bounds(layout),
        check_lane_label_not_truncated(layout),
        check_edge_no_node_crossing(layout),
        check_edges_orthogonal(layout),
        check_decision_edges_labeled(spec, layout),
        check_direction_consistent(layout),
        check_png(png_path, layout, png_scale),
    ]
    ok = all(c["status"] != "fail" for c in checks)
    return {"ok": ok, "checks": checks}
