#!/usr/bin/env python3
# --- vendored ---
# Vendored from ~/.claude/skills/arch-diagram/scripts/routing.py on 2026-07-12 for Hermes
# Console FR-A5 服务化适配（本次迭代 M2）。渲染/布局/路由/校验逻辑与上游 skill
# 保持一致，不在这里发散改动——需要改动请先改上游 skill，再重新执行本次 vendor
# 操作（整份复制 + 重加这段头注释）。运行方式固定为子进程
# (`python3 backend/vendor/arch_diagram/render_arch.py ...`)，不 import 进主进程，
# 因为这些模块用的是 flat `import layout` 风格，只有脚本自身作为 __main__ 执行、
# 该目录被解释器自动加入 sys.path[0] 时才解析得到。
# --- end vendored header ---
"""Orthogonal edge routing: candidate polylines scored by length/bends/collisions.

The core idea (enumerate a handful of orthogonal candidate paths, expand obstacle
rects by a routing margin, penalize collisions and bends, keep the cheapest clean
route) is carried over from fireworks-tech-graph's build_orthogonal_route, simplified
for this skill: ports are chosen automatically from relative node position instead of
being specified per edge, and obstacles are resolved from the already-placed
node/group registry rather than passed in as raw rects.
"""
from __future__ import annotations

from typing import List, Optional, Sequence, Tuple

from layout import Bounds, Layout, LayoutLoop, Measurer, Point, line_height, resolve_endpoint

ROUTE_PADDING = 20.0
PORT_CLEARANCE = 20.0
BEND_PENALTY = 24.0
LANE_BONUS = 26.0
LOOP_LABEL_PAD_X = 10.0
LOOP_LABEL_PAD_Y = 4.0


def anchor_on_side(bounds: Bounds, side: str) -> Point:
    left, top, right, bottom = bounds
    cx, cy = (left + right) / 2, (top + bottom) / 2
    if side == "left":
        return (left, cy)
    if side == "right":
        return (right, cy)
    if side == "top":
        return (cx, top)
    return (cx, bottom)


def choose_ports(a: Bounds, b: Bounds, a_layer: Optional[int] = None, b_layer: Optional[int] = None) -> Tuple[str, str]:
    """Cross-layer edges always leave vertically (top/bottom): a wide group can put a
    member's cx far from a same-column node elsewhere, and a raw distance heuristic
    would then pick a sideways port that plows straight into a packed sibling."""
    acx, acy = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
    bcx, bcy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
    dx, dy = bcx - acx, bcy - acy
    if a_layer is not None and b_layer is not None and a_layer != b_layer:
        return ("bottom", "top") if dy >= 0 else ("top", "bottom")
    if abs(dy) >= abs(dx):
        return ("bottom", "top") if dy >= 0 else ("top", "bottom")
    return ("right", "left") if dx >= 0 else ("left", "right")


def _offset(point: Point, side: str, distance: float) -> Point:
    x, y = point
    if side == "left":
        return (x - distance, y)
    if side == "right":
        return (x + distance, y)
    if side == "top":
        return (x, y - distance)
    return (x, y + distance)


def _axis(p1: Point, p2: Point) -> str:
    if abs(p1[1] - p2[1]) < 1e-6:
        return "h"
    if abs(p1[0] - p2[0]) < 1e-6:
        return "v"
    return "diag"


def _expand(bounds: Bounds, pad: float) -> Bounds:
    left, top, right, bottom = bounds
    return (left - pad, top - pad, right + pad, bottom + pad)


def _segment_hits(p1: Point, p2: Point, bounds: Bounds) -> bool:
    """True when the axis-aligned segment p1->p2 crosses the interior of bounds."""
    x1, y1 = p1
    x2, y2 = p2
    left, top, right, bottom = bounds
    eps = 1e-6
    if abs(y1 - y2) < eps:
        y = y1
        if not (top + eps < y < bottom - eps):
            return False
        lo, hi = sorted((x1, x2))
        return min(hi, right) - max(lo, left) > eps
    if abs(x1 - x2) < eps:
        x = x1
        if not (left + eps < x < right - eps):
            return False
        lo, hi = sorted((y1, y2))
        return min(hi, bottom) - max(lo, top) > eps
    return False


def _collisions(points: Sequence[Point], obstacles: Sequence[Bounds]) -> int:
    return sum(1 for p1, p2 in zip(points, points[1:]) for obs in obstacles if _segment_hits(p1, p2, obs))


def segment_crosses(p1: Point, p2: Point, bounds: Bounds) -> bool:
    """Public alias of the segment/rect interior test, reused by validate.py so the
    --check pass verifies edges with the exact same geometry primitive that routed them."""
    return _segment_hits(p1, p2, bounds)


def _is_orthogonal(points: Sequence[Point]) -> bool:
    return all(_axis(p1, p2) != "diag" for p1, p2 in zip(points, points[1:]))


def _length(points: Sequence[Point]) -> float:
    return sum(abs(x1 - x2) + abs(y1 - y2) for (x1, y1), (x2, y2) in zip(points, points[1:]))


def _simplify(points: Sequence[Point]) -> List[Point]:
    dedup: List[Point] = []
    for x, y in points:
        pt = (round(x, 2), round(y, 2))
        if not dedup or pt != dedup[-1]:
            dedup.append(pt)
    collapsed: List[Point] = []
    for point in dedup:
        if len(collapsed) < 2:
            collapsed.append(point)
            continue
        x0, y0 = collapsed[-2]
        x1, y1 = collapsed[-1]
        x2, y2 = point
        if (x0 == x1 == x2) or (y0 == y1 == y2):
            collapsed[-1] = point
        else:
            collapsed.append(point)
    return collapsed


def _score(points: Sequence[Point], lanes_x: Sequence[float], lanes_y: Sequence[float]) -> float:
    score = _length(points) + max(0, len(points) - 2) * BEND_PENALTY
    for lane in lanes_x:
        if any(abs(x - lane) <= 1.0 for x, _ in points):
            score -= LANE_BONUS
    for lane in lanes_y:
        if any(abs(y - lane) <= 1.0 for _, y in points):
            score -= LANE_BONUS
    return score


def build_route(
    start: Point,
    end: Point,
    source_port: str,
    target_port: str,
    obstacles: Sequence[Bounds],
    content_bounds: Bounds,
) -> List[Point]:
    """content_bounds fences detour rails/lanes inside the layer content area so a
    "go around the left side of everything" candidate can never wander into the
    gutter label column or the title block above it."""
    inner_start = _offset(start, source_port, PORT_CLEARANCE)
    inner_end = _offset(end, target_port, PORT_CLEARANCE)
    sx, sy = inner_start
    ex, ey = inner_end
    expanded = [_expand(b, ROUTE_PADDING) for b in obstacles]
    cb_left, cb_top, cb_right, cb_bottom = content_bounds

    if expanded:
        left_rail = max(min(b[0] for b in expanded) - ROUTE_PADDING, cb_left)
        right_rail = min(max(b[2] for b in expanded) + ROUTE_PADDING, cb_right)
        top_rail = max(min(b[1] for b in expanded) - ROUTE_PADDING, cb_top)
        bottom_rail = min(max(b[3] for b in expanded) + ROUTE_PADDING, cb_bottom)
    else:
        left_rail = max(min(sx, ex) - 40, cb_left)
        right_rail = min(max(sx, ex) + 40, cb_right)
        top_rail = max(min(sy, ey) - 40, cb_top)
        bottom_rail = min(max(sy, ey) + 40, cb_bottom)

    raw_lanes_x = {sx, ex, round((sx + ex) / 2, 2), *(b[0] for b in expanded), *(b[2] for b in expanded)}
    raw_lanes_y = {sy, ey, round((sy + ey) / 2, 2), *(b[1] for b in expanded), *(b[3] for b in expanded)}
    lanes_x = sorted(x for x in raw_lanes_x if cb_left <= x <= cb_right)
    lanes_y = sorted(y for y in raw_lanes_y if cb_top <= y <= cb_bottom)

    # Direct L/Z shapes plus 4 "go around everything" rails; the midpoint Z-shape isn't
    # listed separately because it's already the lanes_x/lanes_y sweep below at
    # x=(sx+ex)/2 / y=(sy+ey)/2, which raw_lanes_x/raw_lanes_y always include.
    candidates: List[List[Point]] = [
        [start, inner_start, inner_end, end],
        [start, inner_start, (ex, sy), inner_end, end],
        [start, inner_start, (sx, ey), inner_end, end],
        [start, inner_start, (left_rail, sy), (left_rail, ey), inner_end, end],
        [start, inner_start, (right_rail, sy), (right_rail, ey), inner_end, end],
        [start, inner_start, (sx, top_rail), (ex, top_rail), inner_end, end],
        [start, inner_start, (sx, bottom_rail), (ex, bottom_rail), inner_end, end],
    ]
    candidates += [[start, inner_start, (x, sy), (x, ey), inner_end, end] for x in lanes_x]
    candidates += [[start, inner_start, (sx, y), (ex, y), inner_end, end] for y in lanes_y]

    default_route = _simplify([start, inner_start, (ex, sy), inner_end, end])
    default_collisions = _collisions(default_route, expanded)
    default_length = _length(default_route)

    best_route, best_score = None, float("inf")
    fallback_route, fallback_collisions, fallback_score = None, float("inf"), float("inf")
    for candidate in candidates:
        route = _simplify(candidate)
        if not _is_orthogonal(route):
            # a direct inner_start->inner_end hop (or any other candidate) that isn't
            # axis-aligned must never win: _collisions can only see horizontal/vertical
            # segments, so a diagonal shortcut looks collision-free by construction and
            # would otherwise out-score a real L/Z route for having one fewer bend.
            continue
        collisions = _collisions(route, expanded)
        score = _score(route, lanes_x, lanes_y)
        if collisions == 0:
            if score < best_score:
                best_route, best_score = route, score
        elif collisions < default_collisions and _length(route) <= default_length:
            if collisions < fallback_collisions or (collisions == fallback_collisions and score < fallback_score):
                fallback_route, fallback_collisions, fallback_score = route, collisions, score

    return best_route or fallback_route or default_route


def _label_candidates(points: Sequence[Point], label_width: float, row_clearance: float) -> List[Point]:
    """Candidate positions along an edge's longest segments. A segment narrower than
    the label itself (adjacent same-layer nodes with a tight gap) cannot host it with
    just the usual +-16/+-22 nudge - that still lands inside a neighboring node - so a
    narrow segment instead only offers row_clearance offsets, enough to clear a node's
    height and push the label above/below the row instead of shoehorning it sideways."""
    segments = sorted(zip(points, points[1:]), key=lambda seg: abs(seg[0][0] - seg[1][0]) + abs(seg[0][1] - seg[1][1]), reverse=True)
    out: List[Point] = []
    for (x1, y1), (x2, y2) in segments:
        seg_len = abs(x1 - x2) + abs(y1 - y2)
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        if seg_len < label_width + 16:
            # Too tight for an inline nudge regardless of absolute length - a short
            # same-layer connector IS the whole route, so this can't just be skipped
            # the way a throwaway micro-jog below would be; offset perpendicular by
            # row_clearance so the label clears the node row instead of sitting on it.
            if abs(y1 - y2) < 1e-6:
                out.extend([(mx, my - row_clearance), (mx, my + row_clearance)])
            elif abs(x1 - x2) < 1e-6:
                out.extend([(mx - row_clearance, my), (mx + row_clearance, my)])
            else:
                out.append((mx, my))
            continue
        if seg_len < 34:
            continue
        if abs(y1 - y2) < 1e-6:
            out.extend([(mx, my - 16), (mx, my + 16), (mx, my)])
        elif abs(x1 - x2) < 1e-6:
            out.extend([(mx - 22, my), (mx + 22, my), (mx, my)])
        else:
            out.append((mx, my))
    return out or [points[len(points) // 2]]


# Lazily-initialized module singleton: instantiating Measurer() is cheap (it only
# stat()s candidate font paths), but real glyph loading happens on first .font() call,
# so we still defer construction to first use rather than pay it at import time for
# every caller that imports routing.py but never routes an edge with a label.
_measurer: Optional[Measurer] = None


def _get_measurer() -> Measurer:
    global _measurer
    if _measurer is None:
        _measurer = Measurer()
    return _measurer


def label_width(text: str) -> float:
    """Edge labels render at font-size 12 / font-weight 600 (svggen.py's render_edge).
    bold=True is a deliberately conservative upper bound for that 600 weight (Pillow has
    no semibold face to measure against). The old ASCII-only heuristic (len*7.2+14) is
    kept as a floor: it never regresses plain ASCII labels, and it protects against the
    case where Measurer degrades to Pillow's load_default() bitmap font (no CJK/Latin
    TTF found on the host) and would otherwise under-measure CJK text back to the same
    bug this change exists to fix."""
    measured = _get_measurer().width(text, 12, bold=True) + 14.0
    heuristic = len(text) * 7.2 + 14
    return max(36.0, measured, heuristic)


def label_bounds(x: float, y: float, text: str) -> Bounds:
    w = label_width(text)
    return (x - w / 2, y - 10, x + w / 2, y + 10)


def bounds_overlap(a: Bounds, b: Bounds, pad: float = 3.0) -> bool:
    return not (a[2] + pad <= b[0] or b[2] + pad <= a[0] or a[3] + pad <= b[1] or b[3] + pad <= a[1])


def loop_label_bounds(loop: LayoutLoop) -> Bounds:
    """Same measured-glyph-box pattern as label_bounds/label_width above, for a loop's
    own top-left corner caption (svggen.render_loop draws this exact text at this exact
    position - same font-size/weight convention as edge labels, 12px/600, bold=True
    upper bound). Shared by routing (reserve it in `occupied` so an edge label never
    prints on top of a loop's own caption), svggen (positions the caption text) and
    validate (checks the caption actually fits inside the loop's own box)."""
    x0, y0, _, _ = loop.bounds
    text_w = _get_measurer().width(loop.label, 12, bold=True)
    text_h = line_height(12)
    left = x0 + LOOP_LABEL_PAD_X
    top = y0 + LOOP_LABEL_PAD_Y
    return (left, top, left + text_w, top + text_h)


def _endpoint_layer(ref: str, layout: Layout) -> Optional[int]:
    if ref in layout.nodes:
        return layout.nodes[ref].layer_idx
    if ref in layout.groups:
        return layout.groups[ref].layer_idx
    for group in layout.groups.values():
        if group.label == ref:
            return group.layer_idx
    return None


def _owning_group_id(ref: str, layout: Layout) -> Optional[str]:
    node = layout.nodes.get(ref)
    return node.group_id if node else None


def route_edges(layout: Layout) -> None:
    """Mutates every LayoutEdge in layout.edges with routed points + a label position."""
    occupied: List[Bounds] = [n.bounds for n in layout.nodes.values()] + [g.bounds for g in layout.groups.values()]
    occupied.append(layout.gutter_box)
    occupied.append(layout.title_box)
    if layout.subtitle_lines:
        occupied.append(layout.subtitle_box)
    # A loop's own caption is reserved so edge labels avoid it; the loop's full
    # dashed boundary box is deliberately *not* added here - it wraps its own
    # members by construction, so treating it as a routing/label obstacle would
    # make every edge touching a member "collide" with its own loop.
    for loop in layout.loops.values():
        if loop.label and loop.bounds != (0.0, 0.0, 0.0, 0.0):
            occupied.append(loop_label_bounds(loop))

    gx0, _, gx1, _ = layout.gutter_box
    content_top = layout.layers[0].y - 12.0 if layout.layers else 0.0
    content_bottom = layout.height - 20.0
    content_bounds: Bounds = (gx1 + 6.0, content_top, layout.width - 20.0, content_bottom)

    for edge in layout.edges:
        from_kind, from_bounds, from_exclude = resolve_endpoint(edge.from_id, layout.nodes, layout.groups)
        to_kind, to_bounds, to_exclude = resolve_endpoint(edge.to_id, layout.nodes, layout.groups)
        exclude_ids = set(from_exclude) | set(to_exclude)

        # A member node sits fully inside its own group's rect, so any route leaving
        # it necessarily starts "inside" that container - exclude a node's own parent
        # group from its obstacle list, or every candidate registers a collision
        # against its own box and routing falls back to whatever collides least badly.
        exclude_group_ids = {gid for gid in (_owning_group_id(edge.from_id, layout), _owning_group_id(edge.to_id, layout)) if gid}

        obstacles: List[Bounds] = [n.bounds for nid, n in layout.nodes.items() if nid not in exclude_ids]
        obstacles += [
            g.bounds
            for gid, g in layout.groups.items()
            if gid not in exclude_group_ids and g.bounds != from_bounds and g.bounds != to_bounds
        ]

        from_layer = _endpoint_layer(edge.from_id, layout)
        to_layer = _endpoint_layer(edge.to_id, layout)
        source_port, target_port = choose_ports(from_bounds, to_bounds, from_layer, to_layer)
        start = anchor_on_side(from_bounds, source_port)
        end = anchor_on_side(to_bounds, target_port)
        edge.points = build_route(start, end, source_port, target_port, obstacles, content_bounds)

        if edge.label:
            label_w = label_width(edge.label)
            row_clearance = max(from_bounds[3] - from_bounds[1], to_bounds[3] - to_bounds[1]) / 2 + 14.0
            # A reverse-direction edge pair between the same two nodes (e.g. a request
            # edge and its "dep" reply) produces the *same* corridor and therefore the
            # *same* candidate points for both edges - the second edge's label needs
            # more room than row_clearance gives it to clear the first edge's
            # already-placed box, not just clear nodes/groups. Escalate the offset
            # before giving up, instead of only trying it once.
            for clearance_mult in (1.0, 1.8, 2.6, 3.4, 4.2):
                found = False
                for candidate in _label_candidates(edge.points, label_w, row_clearance * clearance_mult):
                    box = label_bounds(candidate[0], candidate[1], edge.label)
                    # A candidate can clear every occupied rect yet still hang its halo
                    # off the page - occupied never included the canvas edge itself
                    # (T2's exact 83.4px-off-the-right-edge finding). Reject it here,
                    # the same way an occupied-rect collision is rejected, instead of
                    # only catching it after the fact in check_edge_labels_in_canvas.
                    if box[0] < 0.0 or box[1] < 0.0 or box[2] > layout.width or box[3] > layout.height:
                        continue
                    if not any(bounds_overlap(box, other) for other in occupied):
                        edge.label_pos = candidate
                        occupied.append(box)
                        found = True
                        break
                if found:
                    break
            if edge.label_pos is None:
                # True last resort: every escalation still collided with something (or
                # ran off-canvas). Still register the box (rather than leaving it
                # silently unprotected) so at least later edges route their own labels
                # around this one; --check remains the final backstop if even this
                # last-resort placement is still off-canvas or overlapping.
                edge.label_pos = _label_candidates(edge.points, label_w, row_clearance)[0]
                occupied.append(label_bounds(edge.label_pos[0], edge.label_pos[1], edge.label))
