#!/usr/bin/env python3
# --- vendored ---
# Vendored from ~/.claude/skills/arch-diagram/scripts/validate.py on 2026-07-12 for Hermes
# Console FR-A5 服务化适配（本次迭代 M2）。渲染/布局/路由/校验逻辑与上游 skill
# 保持一致，不在这里发散改动——需要改动请先改上游 skill，再重新执行本次 vendor
# 操作（整份复制 + 重加这段头注释）。运行方式固定为子进程
# (`python3 backend/vendor/arch_diagram/render_arch.py ...`)，不 import 进主进程，
# 因为这些模块用的是 flat `import layout` 风格，只有脚本自身作为 __main__ 执行、
# 该目录被解释器自动加入 sys.path[0] 时才解析得到。
# --- end vendored header ---
"""--check contract: every claim here is programmatically decided, none eyeballed.

Mirrors the lanshu render_animated_diagram.py --check pattern (structured pass/fail
list -> exit 1 on any failure) generalized from a single hand-authored scene to a
spec-driven layout: text-fits-its-box and edge-avoids-node geometry checks are run
against the same Layout the renderer produced, and PNG/GIF checks re-open the actual
files on disk rather than trusting the writer's return value.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List, Optional

from PIL import Image, ImageChops

from layout import GROUP_PAD, MARGIN, Measurer, line_height, resolve_endpoint
from layout import Layout
from routing import bounds_overlap, label_bounds, label_width, loop_label_bounds, segment_crosses
from svggen import style_tokens

EPS = 0.75
CONTRAST_OK = 4.5
CONTRAST_WARN = 3.0


def _check(name: str, status: str, detail: object = None) -> dict:
    entry = {"name": name, "status": status}
    if detail is not None:
        entry["detail"] = detail
    return entry


def check_spec_ids(spec: dict) -> dict:
    node_ids: List[str] = []
    layer_ids: List[str] = []
    group_keys: List[str] = []
    for layer in spec.get("layers", []):
        layer_ids.append(str(layer.get("id", "")))
        for node in layer.get("nodes", []):
            node_ids.append(str(node.get("id", "")))
    for group in spec.get("groups", []):
        group_keys.append(f"{group.get('layer')}::{group.get('label')}")

    problems = []
    for label, ids in (("node", node_ids), ("layer", layer_ids), ("group", group_keys)):
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            problems.append(f"duplicate {label} id(s): {dupes}")
    combined = node_ids + layer_ids
    cross_dupes = sorted({i for i in combined if combined.count(i) > 1})
    if cross_dupes:
        problems.append(f"node id collides with layer id: {cross_dupes}")
    return _check("id_uniqueness", "fail" if problems else "ok", problems or None)


def check_svg_parses(svg_path: Path) -> dict:
    try:
        ET.parse(svg_path)
        return _check("svg_parses", "ok")
    except (ET.ParseError, OSError) as exc:
        return _check("svg_parses", "fail", str(exc))


def check_text_in_bounds(layout: Layout) -> dict:
    measurer = Measurer()
    problems = []

    for node in layout.nodes.values():
        box_w = node.w - 2 * 16.0
        box_h = node.h - 2 * 12.0
        widest = max([measurer.width(l, node.label_size, True) for l in node.label_lines] or [0.0])
        widest = max(widest, max([measurer.width(l, node.sub_size, False) for l in node.sub_lines] or [0.0]))
        block_h = len(node.label_lines) * line_height(node.label_size)
        if node.sub_lines:
            block_h += 6 + len(node.sub_lines) * line_height(node.sub_size)
        if widest > box_w + EPS or block_h > box_h + EPS:
            problems.append(f"node '{node.node_id}' text {widest:.1f}x{block_h:.1f} exceeds box {box_w:.1f}x{box_h:.1f}")

    for group in layout.groups.values():
        widest = measurer.width(group.label, group.label_size, True)
        box_w = group.w - 2 * GROUP_PAD
        if widest > box_w + EPS:
            problems.append(f"group '{group.group_id}' label width {widest:.1f} exceeds box {box_w:.1f}")

    gx0, _, gx1, _ = layout.gutter_box
    for layer in layout.layers:
        widest = max([measurer.width(l, layer.label_size, True) for l in layer.label_lines] or [0.0])
        if widest > (gx1 - gx0) + EPS:
            problems.append(f"layer '{layer.layer_id}' label width {widest:.1f} exceeds gutter {gx1 - gx0:.1f}")

    tx0, _, tx1, _ = layout.title_box
    title_widest = max([measurer.width(l, layout.title_size, True) for l in layout.title_lines] or [0.0])
    if title_widest > (tx1 - tx0) + EPS:
        problems.append(f"title width {title_widest:.1f} exceeds box {tx1 - tx0:.1f}")
    if layout.subtitle_lines:
        sx0, _, sx1, _ = layout.subtitle_box
        sub_widest = max(measurer.width(l, layout.subtitle_size, False) for l in layout.subtitle_lines)
        if sub_widest > (sx1 - sx0) + EPS:
            problems.append(f"subtitle width {sub_widest:.1f} exceeds box {sx1 - sx0:.1f}")

    return _check("text_in_bounds", "fail" if problems else "ok", problems or None)


def check_nodes_in_canvas(layout: Layout) -> dict:
    problems = []
    for node in layout.nodes.values():
        x0, y0, x1, y1 = node.bounds
        if x0 < MARGIN - EPS or x1 > layout.width - MARGIN + EPS or y1 > layout.height - MARGIN + EPS or y0 < 0:
            problems.append(f"node '{node.node_id}' bounds {node.bounds} outside canvas margins ({layout.width:.0f}x{layout.height:.0f}, margin {MARGIN})")
    return _check("nodes_in_canvas_margin", "fail" if problems else "ok", problems or None)


def check_edge_routing(layout: Layout) -> dict:
    problems = []
    for edge in layout.edges:
        if len(edge.points) < 2:
            problems.append(f"edge '{edge.edge_id}' has no route")
            continue
        _, _, from_exclude = resolve_endpoint(edge.from_id, layout.nodes, layout.groups)
        _, _, to_exclude = resolve_endpoint(edge.to_id, layout.nodes, layout.groups)
        exclude = set(from_exclude) | set(to_exclude)
        obstacles = [(nid, n.bounds) for nid, n in layout.nodes.items() if nid not in exclude]
        for p1, p2 in zip(edge.points, edge.points[1:]):
            for nid, bounds in obstacles:
                if segment_crosses(p1, p2, bounds):
                    problems.append(f"edge '{edge.edge_id}' ({edge.from_id}->{edge.to_id}) crosses node '{nid}'")
    return _check("edge_no_node_crossing", "fail" if problems else "ok", problems or None)


def check_edges_orthogonal(layout: Layout) -> dict:
    """A diagonal segment is invisible to the axis-aligned collision test used above
    (and to routing's own obstacle scoring), so it can slip through looking clean
    while actually cutting across the canvas at an angle. Check independently."""
    problems = []
    for edge in layout.edges:
        for (x1, y1), (x2, y2) in zip(edge.points, edge.points[1:]):
            if abs(x1 - x2) > EPS and abs(y1 - y2) > EPS:
                problems.append(f"edge '{edge.edge_id}' has a non-orthogonal segment ({x1:.1f},{y1:.1f})->({x2:.1f},{y2:.1f})")
    return _check("edges_orthogonal", "fail" if problems else "ok", problems or None)


def check_edge_labels_no_node_overlap(layout: Layout) -> dict:
    """A same-layer edge's inter-node gap can be narrower than its own label - when that
    happens the placement loop in routing.route_edges may exhaust every candidate and
    fall back to one that overlaps a node anyway. Verify independently against the same
    label_bounds formula the renderer draws, so a placement regression fails loudly
    instead of quietly rendering text half-hidden under a neighboring node."""
    problems = []
    node_boxes = [(n.node_id, n.bounds) for n in layout.nodes.values()]
    for edge in layout.edges:
        if not edge.label or not edge.label_pos:
            continue
        box = label_bounds(edge.label_pos[0], edge.label_pos[1], edge.label)
        for nid, bounds in node_boxes:
            if bounds_overlap(box, bounds):
                problems.append(f"edge '{edge.edge_id}' label '{edge.label}' overlaps node '{nid}'")
    return _check("edge_labels_no_node_overlap", "fail" if problems else "ok", problems or None)


def check_edge_labels_in_canvas(layout: Layout) -> dict:
    """T2 realtime audit found an edge label's halo box rendered 83.4px past the canvas
    right edge while --check still reported ok: route_edges only checks a candidate
    label box against *other occupied boxes* (nodes/groups/gutter/title/prior labels),
    never against the canvas boundary itself, so a label placed near an outer edge can
    legally clear every obstacle and still hang off the page. 2px margin matches the
    tolerance style of check_nodes_in_canvas_margin (EPS-scale, not exact-pixel)."""
    problems = []
    pad = 2.0
    for edge in layout.edges:
        if not edge.label or not edge.label_pos:
            continue
        box = label_bounds(edge.label_pos[0], edge.label_pos[1], edge.label)
        l, t, r, b = box
        if l < -pad or t < -pad or r > layout.width + pad or b > layout.height + pad:
            problems.append(
                f"edge '{edge.edge_id}' label '{edge.label}' halo {tuple(round(v, 1) for v in box)} "
                f"exceeds canvas (0,0,{layout.width:.1f},{layout.height:.1f})"
            )
    return _check("edge_labels_in_canvas", "fail" if problems else "ok", problems or None)


def check_edge_label_text_fits_halo(layout: Layout) -> dict:
    """Regression lock for routing.label_width(): re-measures every placed edge label
    at the exact font-size/weight the renderer draws it with (12px/600, svggen.py's
    render_edge) and asserts the halo box routing reserved is wide enough to actually
    hold the glyphs. If label_width ever regresses back to the old ASCII-only
    len(text)*7.2+14 heuristic, bold CJK text fails this check immediately instead of
    silently under-measuring again (the exact root cause behind 4 halo-overflow
    instances in the T2b audit)."""
    measurer = Measurer()
    problems = []
    for edge in layout.edges:
        if not edge.label or not edge.label_pos:
            continue
        measured = measurer.width(edge.label, 12, bold=True)
        halo = label_width(edge.label)
        if measured + 6.0 > halo + EPS:
            problems.append(
                f"edge '{edge.edge_id}' label '{edge.label}' measured width {measured:.1f}+6 "
                f"exceeds reserved halo width {halo:.1f}"
            )
    return _check("edge_label_text_fits_halo", "fail" if problems else "ok", problems or None)


def check_edge_labels_no_mutual_overlap(layout: Layout) -> dict:
    """route_edges places each label by checking it against boxes occupied *so far*, in
    edge order - it never re-checks earlier labels against later ones, so two labels
    can each look individually valid at placement time yet still collide once both are
    on the canvas (the class of defect T2's repo1 side visual read-back caught, which
    this tool did not check for at all before). All-pairs comparison, independent of
    placement order."""
    problems = []
    boxes = []
    for edge in layout.edges:
        if not edge.label or not edge.label_pos:
            continue
        boxes.append((edge.edge_id, edge.label, label_bounds(edge.label_pos[0], edge.label_pos[1], edge.label)))
    for i in range(len(boxes)):
        eid_a, label_a, box_a = boxes[i]
        for eid_b, label_b, box_b in boxes[i + 1 :]:
            if bounds_overlap(box_a, box_b, pad=1.0):
                problems.append(f"edge '{eid_a}' label '{label_a}' overlaps edge '{eid_b}' label '{label_b}'")
    return _check("edge_labels_no_mutual_overlap", "fail" if problems else "ok", problems or None)


def check_loops(spec: dict, layout: Layout) -> dict:
    """T2-1 structural finding: 'Hub+回路' topologies (a loop wrapping members across
    multiple layers, e.g. Session+tasks+run_turn+ToolRouter+ModelClient) had no way to
    be expressed before the `loops` primitive existed. Verifies, per spec-declared
    loop: every member id actually resolves (node or group), the resulting bbox
    (member union +LOOP_PAD, computed in layout._layout_loops) stays inside the canvas,
    and the loop's own caption text fits inside its own box. A spec with no `loops`
    declared reports ok (there is nothing to violate) rather than a distinct status, so
    this check never blocks the two pre-existing real-spec fixtures that predate the
    loops feature."""
    loop_specs = spec.get("loops", [])
    if not loop_specs:
        return _check("loops_valid", "ok")
    measurer = Measurer()
    problems = []
    # compute_layout builds layout.loops in the same order it iterates spec['loops'],
    # one LayoutLoop per spec entry (even an all-invalid one) - positional zip avoids
    # re-deriving layout's internal loop_id slug scheme here.
    for loop_spec, loop in zip(loop_specs, layout.loops.values()):
        label = loop.label or str(loop_spec.get("label", ""))
        members = [str(m) for m in loop_spec.get("members", [])]
        missing = [m for m in members if m not in layout.nodes and m not in layout.groups]
        if missing:
            problems.append(f"loop '{label}' has unknown member id(s): {missing}")
        if not members or missing == [str(m) for m in members]:
            # nothing resolvable -> bounds collapsed to (0,0,0,0) by construction,
            # already reported above via `missing`; skip bbox/label checks below.
            continue
        x0, y0, x1, y1 = loop.bounds
        if x0 < -EPS or y0 < -EPS or x1 > layout.width + EPS or y1 > layout.height + EPS:
            problems.append(
                f"loop '{label}' bbox {tuple(round(v, 1) for v in loop.bounds)} exceeds canvas "
                f"(0,0,{layout.width:.1f},{layout.height:.1f})"
            )
        lx0, ly0, lx1, ly1 = loop_label_bounds(loop)
        measured = measurer.width(loop.label, 12, bold=True)
        available_w = x1 - lx0  # from the caption's own left edge to the loop's right edge
        if measured > available_w + EPS:
            problems.append(f"loop '{label}' caption measured width {measured:.1f} exceeds available box width {available_w:.1f}")
    return _check("loops_valid", "fail" if problems else "ok", problems or None)


def _hex_to_rgb(value: str):
    value = value.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))


def _linear(component: int) -> float:
    c = component / 255
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def _luminance(hex_color: str) -> float:
    r, g, b = _hex_to_rgb(hex_color)
    return 0.2126 * _linear(r) + 0.7152 * _linear(g) + 0.0722 * _linear(b)


def contrast_ratio(hex_a: str, hex_b: str) -> float:
    la, lb = _luminance(hex_a), _luminance(hex_b)
    lighter, darker = max(la, lb), min(la, lb)
    return (lighter + 0.05) / (darker + 0.05)


def check_contrast(layout: Layout) -> dict:
    tokens = style_tokens(layout.style)
    pairs = [
        ("node_text/node_fill", tokens["node_text"], tokens["node_fill"]),
        ("node_sub_text/node_fill", tokens["node_sub_text"], tokens["node_fill"]),
        ("node_text/emphasis_fill", tokens["node_text"], tokens["emphasis_fill"]),
        ("title_text/bg", tokens["title_text"], tokens["bg"]),
        ("subtitle_text/bg", tokens["subtitle_text"], tokens["bg"]),
        ("layer_label/bg", tokens["layer_label"], tokens["bg"]),
        ("group_label/bg", tokens["group_label"], tokens["bg"]),
        ("edge_label_text/edge_label_bg", tokens["edge_label_text"], tokens["edge_label_bg"]),
    ]
    details = []
    worst_status = "ok"
    for name, fg, bg in pairs:
        ratio = contrast_ratio(fg, bg)
        status = "ok" if ratio >= CONTRAST_OK else ("warn" if ratio >= CONTRAST_WARN else "fail")
        details.append({"pair": name, "ratio": round(ratio, 2), "status": status})
        if status == "fail":
            worst_status = "fail"
        elif status == "warn" and worst_status != "fail":
            worst_status = "warn"
    return _check("contrast_wcag", worst_status, details)


def check_png(png_path: Path, layout: Layout, png_scale: float) -> dict:
    if not png_path.exists():
        return _check("png_output", "fail", f"missing {png_path}")
    expected_w = round(layout.width * png_scale)
    expected_h = round(layout.height * png_scale)
    with Image.open(png_path) as img:
        actual_w, actual_h = img.size
    if abs(actual_w - expected_w) > 2 or abs(actual_h - expected_h) > 2:
        return _check("png_output", "fail", f"size {actual_w}x{actual_h} != expected {expected_w}x{expected_h}")
    return _check("png_output", "ok", {"width": actual_w, "height": actual_h})


def _gif_frame_diffs(gif_path: Path) -> dict:
    with Image.open(gif_path) as im:
        n = im.n_frames
        picks = sorted({0, n // 4, n // 2, (3 * n) // 4, n - 1})
        frames = []
        for idx in picks:
            im.seek(idx)
            frames.append(im.convert("RGB"))
        duration_ms = im.info.get("duration")
    diffs = []
    for (a_idx, a_frame), (b_idx, b_frame) in zip(zip(picks, frames), list(zip(picks, frames))[1:]):
        diff = ImageChops.difference(a_frame, b_frame)
        bbox = diff.getbbox()
        changed = 0
        if bbox:
            changed = sum(1 for px in diff.crop(bbox).getdata() if px != (0, 0, 0))
        diffs.append({"from": a_idx, "to": b_idx, "changed_pixels": changed})
    return {"frame_count": n, "duration_ms": duration_ms, "diffs": diffs}


def check_gif(gif_path: Path) -> dict:
    if not gif_path.exists():
        return _check("gif_output", "fail", f"missing {gif_path}")
    info = _gif_frame_diffs(gif_path)
    size_bytes = gif_path.stat().st_size
    problems = []
    if info["frame_count"] not in (28, 40):
        problems.append(f"unexpected frame_count {info['frame_count']} (expected 28 or 40)")
    if info["duration_ms"] != 50:
        problems.append(f"unexpected frame duration_ms {info['duration_ms']} (expected 50 = 20fps)")
    if not any(d["changed_pixels"] > 0 for d in info["diffs"]):
        problems.append("no motion detected across sampled frames")
    if size_bytes > int(3.5 * 1024 * 1024):
        problems.append(f"gif size {size_bytes} bytes exceeds 3.5MB budget")
    detail = {"frame_count": info["frame_count"], "duration_ms": info["duration_ms"], "size_bytes": size_bytes, "diffs": info["diffs"]}
    return _check("gif_output", "fail" if problems else "ok", {**detail, "problems": problems} if problems else detail)


def run_checks(
    spec: dict,
    layout: Layout,
    svg_path: Path,
    png_path: Path,
    png_scale: float,
    animate_mode: str,
    gif_path: Optional[Path],
) -> dict:
    checks = [
        check_spec_ids(spec),
        check_svg_parses(svg_path),
        check_text_in_bounds(layout),
        check_nodes_in_canvas(layout),
        check_edge_routing(layout),
        check_edges_orthogonal(layout),
        check_edge_labels_no_node_overlap(layout),
        check_edge_labels_in_canvas(layout),
        check_edge_label_text_fits_halo(layout),
        check_edge_labels_no_mutual_overlap(layout),
        check_loops(spec, layout),
        check_contrast(layout),
        check_png(png_path, layout, png_scale),
    ]
    if animate_mode == "gif" and gif_path is not None:
        checks.append(check_gif(gif_path))
    ok = all(c["status"] != "fail" for c in checks)
    return {"ok": ok, "checks": checks}
