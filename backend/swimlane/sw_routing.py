"""Orthogonal edge routing for the swimlane grid (lanes = rows, topological
columns = vertical bands). Borrows the candidate-polylines-scored-by-
collisions approach from the vendored arch-diagram kernel's `routing.py`
(`build_route`) but re-derived here for the simpler, regular lane/column
grid rather than arch-diagram's free-floating layer bands — and reuses (via
sys.path import, never copied) the vendored kernel's generic, layout-
agnostic geometry primitives: `segment_crosses`/`bounds_overlap` (rectangle
collision tests) and `label_width`/`label_bounds` (the actual-glyph-measured
edge-label halo box, the exact same formula `sw_svggen.render_edge` draws
with).
"""
from __future__ import annotations

from typing import Dict, List, Sequence, Tuple

# Vendored, generic (not arch-layout-specific) routing primitives — resolved
# via sys.path (render_swimlane.py inserts VENDOR_DIR before importing this
# module). Never copy this logic; see package __init__ docstring.
from routing import bounds_overlap, label_bounds, label_width, segment_crosses  # type: ignore

from sw_layout import Bounds, Point, SwLayout

PORT_CLEARANCE = 16.0
BEND_PENALTY = 20.0


def _offset(point: Point, side: str, distance: float) -> Point:
    x, y = point
    if side == "left":
        return (x - distance, y)
    if side == "right":
        return (x + distance, y)
    if side == "top":
        return (x, y - distance)
    return (x, y + distance)


def _side_anchor(bounds: Bounds, side: str) -> Point:
    left, top, right, bottom = bounds
    cx, cy = (left + right) / 2, (top + bottom) / 2
    if side == "left":
        return (left, cy)
    if side == "right":
        return (right, cy)
    if side == "top":
        return (cx, top)
    return (cx, bottom)


def _length(points: Sequence[Point]) -> float:
    return sum(abs(x1 - x2) + abs(y1 - y2) for (x1, y1), (x2, y2) in zip(points, points[1:]))


def _is_orthogonal(points: Sequence[Point]) -> bool:
    return all(abs(x1 - x2) < 1e-6 or abs(y1 - y2) < 1e-6 for (x1, y1), (x2, y2) in zip(points, points[1:]))


def _simplify(points: Sequence[Point]) -> List[Point]:
    dedup: List[Point] = []
    for x, y in points:
        p = (round(x, 2), round(y, 2))
        if not dedup or dedup[-1] != p:
            dedup.append(p)
    collapsed: List[Point] = []
    for p in dedup:
        if len(collapsed) < 2:
            collapsed.append(p)
            continue
        x0, y0 = collapsed[-2]
        x1, y1 = collapsed[-1]
        x2, y2 = p
        if (x0 == x1 == x2) or (y0 == y1 == y2):
            collapsed[-1] = p
        else:
            collapsed.append(p)
    return collapsed


def _collisions(points: Sequence[Point], obstacles: Sequence[Bounds]) -> int:
    return sum(1 for p1, p2 in zip(points, points[1:]) for ob in obstacles if segment_crosses(p1, p2, ob))


def _build_route(start: Point, end: Point, source_side: str, target_side: str,
                  obstacles: Sequence[Bounds], lane_ys: Sequence[float], col_xs: Sequence[float]) -> List[Point]:
    inner_start = _offset(start, source_side, PORT_CLEARANCE)
    inner_end = _offset(end, target_side, PORT_CLEARANCE)
    sx, sy = inner_start
    ex, ey = inner_end
    mx, my = (sx + ex) / 2, (sy + ey) / 2

    candidates: List[List[Point]] = [
        [start, inner_start, inner_end, end],
        [start, inner_start, (ex, sy), inner_end, end],
        [start, inner_start, (sx, ey), inner_end, end],
        [start, inner_start, (mx, sy), (mx, ey), inner_end, end],
        [start, inner_start, (sx, my), (ex, my), inner_end, end],
    ]
    candidates += [[start, inner_start, (x, sy), (x, ey), inner_end, end] for x in col_xs]
    candidates += [[start, inner_start, (sx, y), (ex, y), inner_end, end] for y in lane_ys]

    default_route = _simplify([start, inner_start, (ex, sy), inner_end, end])
    default_collisions = _collisions(default_route, obstacles)

    best_route, best_score = None, float("inf")
    fallback_route, fallback_collisions, fallback_score = None, float("inf"), float("inf")
    for cand in candidates:
        route = _simplify(cand)
        if not _is_orthogonal(route):
            continue
        collisions = _collisions(route, obstacles)
        score = _length(route) + max(0, len(route) - 2) * BEND_PENALTY
        if collisions == 0:
            if score < best_score:
                best_route, best_score = route, score
        elif collisions < default_collisions:
            if collisions < fallback_collisions or (collisions == fallback_collisions and score < fallback_score):
                fallback_route, fallback_collisions, fallback_score = route, collisions, score

    return best_route or fallback_route or default_route


def _place_label(route: List[Point], label: str, occupied: List[Bounds], canvas_w: float, canvas_h: float) -> Point:
    w = label_width(label)
    segments = sorted(zip(route, route[1:]),
                       key=lambda seg: abs(seg[0][0] - seg[1][0]) + abs(seg[0][1] - seg[1][1]), reverse=True)
    for (x1, y1), (x2, y2) in segments:
        seg_len = abs(x1 - x2) + abs(y1 - y2)
        mx, my = (x1 + x2) / 2, (y1 + y2) / 2
        horizontal = abs(y1 - y2) < 1e-6
        if seg_len < w + 12:
            offsets = [(0.0, -16.0), (0.0, 16.0)] if horizontal else [(-20.0, 0.0), (20.0, 0.0)]
        else:
            offsets = [(0.0, 0.0), (0.0, -14.0), (0.0, 14.0)] if horizontal else [(0.0, 0.0), (-18.0, 0.0), (18.0, 0.0)]
        for dx, dy in offsets:
            candidate = (mx + dx, my + dy)
            box = label_bounds(candidate[0], candidate[1], label)
            if box[0] < 0.0 or box[1] < 0.0 or box[2] > canvas_w or box[3] > canvas_h:
                continue
            if not any(bounds_overlap(box, other) for other in occupied):
                occupied.append(box)
                return candidate
    # Last resort: midpoint of the longest segment, unprotected (mirrors the
    # vendored kernel's own last-resort branch in routing.route_edges).
    (x1, y1), (x2, y2) = segments[0] if segments else (route[0], route[-1])
    fallback = ((x1 + x2) / 2, (y1 + y2) / 2)
    occupied.append(label_bounds(fallback[0], fallback[1], label))
    return fallback


def route_edges(layout: SwLayout) -> None:
    """Mutates every `SwEdge` in `layout.edges` with routed `points` (+
    `label_pos` when the edge has a label). Unresolved endpoints (already
    recorded in `layout.unresolved_endpoints` by `sw_layout.compute_layout`)
    are skipped — nothing to route without both ends."""
    lane_ys = sorted({lane.y for lane in layout.lanes} | {lane.y + lane.h for lane in layout.lanes})
    col_xs = sorted({n.x for n in layout.nodes.values()} | {n.x + n.w for n in layout.nodes.values()})
    lane_by_id = {lane.lane_id: lane for lane in layout.lanes}

    occupied: List[Bounds] = [n.bounds for n in layout.nodes.values()]
    occupied.append(layout.gutter_box)
    occupied.append(layout.title_box)

    for edge in layout.edges:
        from_node = layout.nodes.get(edge.from_id)
        to_node = layout.nodes.get(edge.to_id)
        if from_node is None or to_node is None:
            continue

        from_lane = lane_by_id.get(from_node.lane_id)
        to_lane = lane_by_id.get(to_node.lane_id)
        same_lane = from_lane is not None and to_lane is not None and from_lane.lane_id == to_lane.lane_id

        if same_lane:
            forward = to_node.cx >= from_node.cx
            source_side = "right" if forward else "left"
            target_side = "left" if forward else "right"
        else:
            below = (to_lane.y > from_lane.y) if (from_lane is not None and to_lane is not None) else True
            source_side = "bottom" if below else "top"
            target_side = "top" if below else "bottom"

        start = _side_anchor(from_node.bounds, source_side)
        end = _side_anchor(to_node.bounds, target_side)
        obstacles = [n.bounds for nid, n in layout.nodes.items() if nid not in (edge.from_id, edge.to_id)]
        edge.points = _build_route(start, end, source_side, target_side, obstacles, lane_ys, col_xs)

        if edge.label:
            edge.label_pos = _place_label(edge.points, edge.label, occupied, layout.width, layout.height)
