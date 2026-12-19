"""Swimlane spec -> geometry.

Mirrors the vendored arch-diagram kernel's `layout.py` shape (a
`compute_layout(spec) -> Layout` entry point, edges left unrouted for a
sibling `sw_routing.route_edges(layout)` to mutate in place) but for a
different visual grammar: **lanes are horizontal bands stacked top-to-
bottom** (one per role/department, left-hand gutter lists lane names —
exactly the same "measure every label so the gutter can never clip" idea
`layout.py` uses for its vertical layer bands, just rotated), and **nodes
are placed by topological column** (left-to-right execution order) instead
of by fixed layer membership.

Column assignment handles cycles the standard way real layered-graph-drawing
tools do: a DFS over the edge set classifies "back edges" (an edge to a node
still on the current recursion stack — i.e. a loop-back/rework arrow, which
real flowcharts legitimately have), those are excluded from the longest-path
column assignment, and the edge is still rendered (`sw_routing` special-
cases nothing about it — the same generic router draws it) but is flagged
`is_back=True` so `sw_validate`'s "时序方向一致" check excludes it from the
"target column >= source column" rule, per Doc D FR-D1 AC (泳道渲染器确定性
检查："时序方向一致"，回退边除外).
"""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Set, Tuple

# Vendored text-measurement kernel — resolved via sys.path (render_swimlane.py
# inserts VENDOR_DIR before importing this module). Never copy this logic.
from layout import Measurer, fit_text_block, line_height  # type: ignore

Point = Tuple[float, float]
Bounds = Tuple[float, float, float, float]  # left, top, right, bottom

MARGIN = 44.0
GUTTER_PAD = 14.0
LANE_LABEL_SIZE = 13
LANE_PAD_Y = 26.0
LANE_MIN_HEIGHT = 110.0
COL_GAP_X = 76.0
TITLE_SIZE_START = 24
TITLE_TOP = 16.0
TITLE_BLOCK_GAP = 24.0

LABEL_SIZE_START = 13
FLOOR_SIZE = 11

NODE_PAD_X = 14.0
NODE_PAD_Y = 10.0
NODE_WIDTH_MIN = 120.0
NODE_WIDTH_MAX = 220.0
NODE_MIN_HEIGHT = 52.0

START_END_RADIUS_MIN = 28.0
CIRCLE_PAD = 10.0

DECISION_HALF_W_MIN = 58.0
DECISION_HALF_H_MIN = 42.0
DECISION_PAD = 12.0
DECISION_SCALE = 1.3  # >=1.0 keeps the inscribed text box strictly inside the diamond (see diamond_half_extents_for_text)

NODE_KINDS = ("start", "end", "activity", "decision")


@dataclass
class SwNode:
    node_id: str
    lane_id: str
    kind: str
    label_lines: List[str]
    label_size: int
    col: int
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0

    @property
    def bounds(self) -> Bounds:
        return (self.x, self.y, self.x + self.w, self.y + self.h)

    @property
    def cx(self) -> float:
        return self.x + self.w / 2

    @property
    def cy(self) -> float:
        return self.y + self.h / 2


@dataclass
class SwLane:
    lane_id: str
    name: str
    label_lines: List[str]
    label_size: int
    y: float = 0.0
    h: float = 0.0
    w: float = 0.0

    @property
    def bounds(self) -> Bounds:
        return (MARGIN, self.y, MARGIN + self.w, self.y + self.h)


@dataclass
class SwEdge:
    edge_id: str
    from_id: str
    to_id: str
    label: str
    is_back: bool
    points: List[Point] = field(default_factory=list)
    label_pos: Optional[Point] = None


@dataclass
class SwLayout:
    title: str
    width: float
    height: float
    title_lines: List[str]
    title_size: int
    title_box: Bounds
    gutter_box: Bounds
    lanes: List[SwLane]
    nodes: Dict[str, SwNode]
    edges: List[SwEdge]
    unresolved_endpoints: List[str]  # edge ids whose from/to didn't resolve to a known node — surfaced by sw_validate


def diamond_half_extents_for_text(text_w: float, text_h: float) -> Tuple[float, float]:
    """Shared by sizing (this module) and `sw_validate.check_text_in_bounds`
    so both always agree on the same "does this text fit in the diamond"
    formula (the same discipline the vendored kernel uses for
    `label_width`/`label_bounds` between its routing/svggen/validate).

    For an axis-aligned rectangle of half-extents (w/2, h/2) to be strictly
    inscribed in a rhombus of half-diagonals (a, b), it is sufficient that
    (w/2)/a + (h/2)/b <= 1. Choosing a = DECISION_SCALE*(w/2) + pad and
    b = DECISION_SCALE*(h/2) + pad with DECISION_SCALE >= 1 keeps that sum
    at 1/DECISION_SCALE < 1 (strict), independent of the text's own size."""
    half_w = max(DECISION_HALF_W_MIN, DECISION_SCALE * (text_w / 2) + DECISION_PAD)
    half_h = max(DECISION_HALF_H_MIN, DECISION_SCALE * (text_h / 2) + DECISION_PAD)
    return half_w, half_h


def _size_activity(measurer: Measurer, label: str) -> Tuple[List[str], int, float, float]:
    max_content_w = NODE_WIDTH_MAX - 2 * NODE_PAD_X
    fit = fit_text_block(measurer, label, True, LABEL_SIZE_START, max_content_w)
    width = max(NODE_WIDTH_MIN, min(NODE_WIDTH_MAX, fit.width + 2 * NODE_PAD_X))
    height = max(NODE_MIN_HEIGHT, 2 * NODE_PAD_Y + len(fit.lines) * line_height(fit.size))
    return fit.lines, fit.size, width, height


def _size_circle(measurer: Measurer, label: str) -> Tuple[List[str], int, float]:
    target_w = 2 * START_END_RADIUS_MIN - 2 * CIRCLE_PAD
    fit = fit_text_block(measurer, label, True, LABEL_SIZE_START, max(target_w, 30.0))
    text_h = len(fit.lines) * line_height(fit.size) if fit.lines else 0.0
    radius = max(START_END_RADIUS_MIN, 0.5 * math.hypot(fit.width, text_h) + CIRCLE_PAD)
    return fit.lines, fit.size, radius


def _size_decision(measurer: Measurer, label: str) -> Tuple[List[str], int, float, float]:
    fit = fit_text_block(measurer, label, True, LABEL_SIZE_START, 140.0)
    text_h = len(fit.lines) * line_height(fit.size) if fit.lines else 0.0
    half_w, half_h = diamond_half_extents_for_text(fit.width, text_h)
    return fit.lines, fit.size, half_w * 2, half_h * 2


def _assign_columns(ordered_ids: Sequence[str], edges_spec: Sequence[dict]) -> Tuple[Dict[str, int], Set[Tuple[str, str]]]:
    """Longest-path topological column assignment with DFS back-edge
    detection for cycle-breaking (standard layered-graph-drawing technique —
    see module docstring). `ordered_ids` should list any `kind='start'`
    node(s) first so the classification matches the diagram's intended flow
    direction; ties beyond that follow spec declaration order."""
    node_set = set(ordered_ids)
    adj: Dict[str, List[str]] = {nid: [] for nid in ordered_ids}
    for e in edges_spec:
        f, t = str(e.get("from", "")), str(e.get("to", ""))
        if f in node_set and t in node_set:
            adj[f].append(t)

    WHITE, GRAY, BLACK = 0, 1, 2
    color = {nid: WHITE for nid in ordered_ids}
    back_edges: Set[Tuple[str, str]] = set()

    def dfs(start: str) -> None:
        stack: List[Tuple[str, iter]] = [(start, iter(adj[start]))]
        color[start] = GRAY
        while stack:
            node, it = stack[-1]
            advanced = False
            for nxt in it:
                if color[nxt] == WHITE:
                    color[nxt] = GRAY
                    stack.append((nxt, iter(adj[nxt])))
                    advanced = True
                    break
                if color[nxt] == GRAY:
                    back_edges.add((node, nxt))
            if not advanced:
                color[node] = BLACK
                stack.pop()

    for nid in ordered_ids:
        if color[nid] == WHITE:
            dfs(nid)

    reduced_adj = {nid: [t for t in adj[nid] if (nid, t) not in back_edges] for nid in ordered_ids}
    indeg = {nid: 0 for nid in ordered_ids}
    for nid in ordered_ids:
        for t in reduced_adj[nid]:
            indeg[t] += 1

    q = deque(nid for nid in ordered_ids if indeg[nid] == 0)
    col: Dict[str, int] = {nid: 0 for nid in ordered_ids}
    indeg_work = dict(indeg)
    visited = 0
    while q:
        u = q.popleft()
        visited += 1
        for v in reduced_adj[u]:
            col[v] = max(col[v], col[u] + 1)
            indeg_work[v] -= 1
            if indeg_work[v] == 0:
                q.append(v)
    if visited < len(ordered_ids):
        # Defensive fallback only — back-edge stripping should always leave a
        # DAG; if some pathological spec still has an uncovered node (e.g. an
        # isolated component), give it column 0 rather than crashing.
        for nid in ordered_ids:
            col.setdefault(nid, 0)
    return col, back_edges


def compute_layout(spec: dict) -> SwLayout:
    measurer = Measurer()

    lanes_spec = spec.get("lanes", []) or []
    lane_ids = [str(l.get("id", "")) for l in lanes_spec]

    nodes_spec = spec.get("nodes", []) or []
    node_ids = [str(n.get("id", "")) for n in nodes_spec]
    node_by_id = {str(n.get("id", "")): n for n in nodes_spec}

    edges_spec = spec.get("edges", []) or []

    start_ids = [nid for nid in node_ids if str(node_by_id[nid].get("kind", "")) == "start"]
    ordered_ids = start_ids + [nid for nid in node_ids if nid not in start_ids]
    col_by_node, back_edges = _assign_columns(ordered_ids, edges_spec)

    sw_nodes: Dict[str, SwNode] = {}
    for nid in node_ids:
        nspec = node_by_id[nid]
        kind = str(nspec.get("kind", "activity"))
        label = str(nspec.get("label", ""))
        lane_id = str(nspec.get("lane", ""))
        if kind in ("start", "end"):
            lines, size, radius = _size_circle(measurer, label)
            w = h = radius * 2
        elif kind == "decision":
            lines, size, w, h = _size_decision(measurer, label)
        else:
            lines, size, w, h = _size_activity(measurer, label)
        sw_nodes[nid] = SwNode(node_id=nid, lane_id=lane_id, kind=kind, label_lines=lines,
                                label_size=size, col=col_by_node.get(nid, 0), w=w, h=h)

    max_col = max((n.col for n in sw_nodes.values()), default=0)
    col_width = [0.0] * (max_col + 1)
    for n in sw_nodes.values():
        col_width[n.col] = max(col_width[n.col], n.w)

    gutter_w = 0.0
    lane_label_cache: Dict[str, Tuple[List[str], int]] = {}
    for lspec in lanes_spec:
        lid = str(lspec.get("id", ""))
        name = str(lspec.get("name", ""))
        fit = fit_text_block(measurer, name, True, LANE_LABEL_SIZE, 999.0)
        lane_label_cache[lid] = (fit.lines, fit.size)
        gutter_w = max(gutter_w, fit.width)
    gutter_w += 2 * GUTTER_PAD

    content_x0 = MARGIN + gutter_w + GUTTER_PAD
    col_x0 = [0.0] * (max_col + 1)
    cursor_x = content_x0
    for c in range(max_col + 1):
        col_x0[c] = cursor_x
        cursor_x += col_width[c] + COL_GAP_X
    content_w = max(0.0, cursor_x - COL_GAP_X - content_x0)
    canvas_w = content_x0 + content_w + MARGIN

    lanes: List[SwLane] = []
    lane_row_by_id: Dict[str, SwLane] = {}
    cursor_y = 0.0
    for lspec in lanes_spec:
        lid = str(lspec.get("id", ""))
        members = [n for n in sw_nodes.values() if n.lane_id == lid]
        row_h = max(LANE_MIN_HEIGHT, max((n.h for n in members), default=NODE_MIN_HEIGHT) + 2 * LANE_PAD_Y)
        lines, size = lane_label_cache.get(lid, ([], LANE_LABEL_SIZE))
        lane = SwLane(lane_id=lid, name=str(lspec.get("name", "")), label_lines=lines, label_size=size,
                      y=cursor_y, h=row_h, w=canvas_w - MARGIN - content_x0)
        lanes.append(lane)
        lane_row_by_id[lid] = lane
        cursor_y += row_h
    lanes_h = cursor_y

    for n in sw_nodes.values():
        lane = lane_row_by_id.get(n.lane_id)
        band_cx = col_x0[n.col] + col_width[n.col] / 2 if col_width else content_x0
        n.x = band_cx - n.w / 2
        n.y = (lane.y + lane.h / 2 - n.h / 2) if lane is not None else 0.0

    content_w_for_title = canvas_w - 2 * MARGIN
    title_fit = fit_text_block(measurer, str(spec.get("title", "")), True, TITLE_SIZE_START, content_w_for_title)
    title_h = len(title_fit.lines) * line_height(title_fit.size) if title_fit.lines else 0.0
    title_block_h = TITLE_TOP + title_h + TITLE_BLOCK_GAP

    canvas_h = title_block_h + lanes_h + MARGIN

    for lane in lanes:
        lane.y += title_block_h
    for n in sw_nodes.values():
        n.y += title_block_h

    title_box: Bounds = (MARGIN, TITLE_TOP, canvas_w - MARGIN, TITLE_TOP + title_h)
    gutter_box: Bounds = (MARGIN, title_block_h, MARGIN + gutter_w, title_block_h + lanes_h)

    sw_edges: List[SwEdge] = []
    unresolved: List[str] = []
    for idx, e in enumerate(edges_spec):
        f, t = str(e.get("from", "")), str(e.get("to", ""))
        edge_id = f"e{idx}"
        if f not in sw_nodes or t not in sw_nodes:
            unresolved.append(edge_id)
        sw_edges.append(SwEdge(edge_id=edge_id, from_id=f, to_id=t, label=str(e.get("label", "") or ""),
                                is_back=(f, t) in back_edges))

    return SwLayout(
        title=str(spec.get("title", "")), width=canvas_w, height=canvas_h,
        title_lines=title_fit.lines, title_size=title_fit.size, title_box=title_box,
        gutter_box=gutter_box, lanes=lanes, nodes=sw_nodes, edges=sw_edges,
        unresolved_endpoints=unresolved,
    )
