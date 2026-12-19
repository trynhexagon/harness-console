#!/usr/bin/env python3
# --- vendored ---
# Vendored from ~/.claude/skills/arch-diagram/scripts/layout.py on 2026-07-12 for Hermes
# Console FR-A5 服务化适配（本次迭代 M2）。渲染/布局/路由/校验逻辑与上游 skill
# 保持一致，不在这里发散改动——需要改动请先改上游 skill，再重新执行本次 vendor
# 操作（整份复制 + 重加这段头注释）。运行方式固定为子进程
# (`python3 backend/vendor/arch_diagram/render_arch.py ...`)，不 import 进主进程，
# 因为这些模块用的是 flat `import layout` 风格，只有脚本自身作为 __main__ 执行、
# 该目录被解释器自动加入 sys.path[0] 时才解析得到。
# --- end vendored header ---
"""Spec -> geometry: text measurement, node/group/layer sizing and placement.

This is the module that gives arch-diagram its reason to exist: fireworks-tech-graph
has no auto-layout (callers hand-place every x/y, and the shipped fixtures clip labels
because nothing measures text against its box). Here every box is sized from a real
Pillow measurement of its own text before any coordinate is decided.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Sequence, Tuple

from PIL import ImageFont

Point = Tuple[float, float]
Bounds = Tuple[float, float, float, float]  # left, top, right, bottom

MARGIN = 44.0
GUTTER_PAD = 14.0
LAYER_PAD_Y = 22.0
LAYER_GAP_Y = 30.0
CELL_GAP_X = 26.0
GROUP_PAD = 16.0
GROUP_LABEL_H = 22.0
GROUP_INNER_GAP = 18.0
NODE_WIDTH_MIN = 140.0
NODE_WIDTH_MAX = 320.0
NODE_PAD_X = 16.0
NODE_PAD_Y = 12.0
NODE_MIN_HEIGHT = 56.0
LABEL_SIZE_START = 15
SUB_SIZE_START = 12
FLOOR_SIZE = 11
LAYER_LABEL_SIZE = 13
TITLE_SIZE_START = 26
SUBTITLE_SIZE_START = 14
TITLE_TOP = 16.0
TITLE_SUBTITLE_GAP = 8.0
TITLE_BLOCK_GAP = 26.0
LOOP_PAD = 16.0

# node.tint enum - 7 semantic categories, palette lives in svggen.STYLES[*]["tints"].
# A tint outside this set is ignored (rendered as if unset) rather than raising, since
# it is a cosmetic/optional field, not a referential one like an edge endpoint id.
NODE_TINTS = ("frontend", "backend", "database", "cloud", "security", "bus", "external")

FONT_FAMILY_CSS = "'PingFang SC','Hiragino Sans GB','Helvetica Neue',Arial,sans-serif"

# Ordered by preference; first existing path wins. PingFang.ttc is listed first because
# it is the canonical "PingFang SC" file on most macOS installs even though this
# particular build machine falls through to Hiragino Sans GB / STHeiti instead.
_CJK_FACES = [
    ("/System/Library/Fonts/PingFang.ttc", 0, 0),
    ("/System/Library/Fonts/Hiragino Sans GB.ttc", 0, 2),
    ("/System/Library/Fonts/STHeiti Light.ttc", 0, 0),
    ("/System/Library/Fonts/STHeiti Medium.ttc", 0, 0),
]
_LATIN_FACES = [
    ("/System/Library/Fonts/Helvetica.ttc", 0, 1),
    ("/System/Library/Fonts/Supplemental/Arial.ttf", 0, 0),
    ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", 0, 0),
]


def _has_cjk(text: str) -> bool:
    return any("㐀" <= ch <= "鿿" or "豈" <= ch <= "﫿" for ch in text)


def _pick_face(candidates: Sequence[Tuple[str, int, int]], bold: bool) -> Optional[Tuple[str, int]]:
    """candidates: (path, regular_index, bold_index). Returns (path, index) for first existing path."""
    for path, regular_idx, bold_idx in candidates:
        if os.path.exists(path):
            return path, (bold_idx if bold else regular_idx)
    return None


class Measurer:
    """Caches truetype fonts by (size, bold, script) and measures text with Pillow."""

    def __init__(self) -> None:
        self._cache: Dict[Tuple[int, bool, bool], ImageFont.FreeTypeFont] = {}
        self._cjk_face = _pick_face(_CJK_FACES, False)
        self._cjk_face_bold = _pick_face(_CJK_FACES, True)
        self._latin_face = _pick_face(_LATIN_FACES, False)
        self._latin_face_bold = _pick_face(_LATIN_FACES, True)

    def font(self, size: int, bold: bool, cjk: bool) -> ImageFont.FreeTypeFont:
        key = (size, bold, cjk)
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        face = (self._cjk_face_bold if bold else self._cjk_face) if cjk else (self._latin_face_bold if bold else self._latin_face)
        font: ImageFont.FreeTypeFont
        if face is None:
            font = ImageFont.load_default()
        else:
            path, index = face
            try:
                font = ImageFont.truetype(path, size, index=index)
            except OSError:
                font = ImageFont.load_default()
        self._cache[key] = font
        return font

    def font_for(self, text: str, size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
        return self.font(size, bold, _has_cjk(text))

    def width(self, text: str, size: int, bold: bool = False) -> float:
        if not text:
            return 0.0
        font = self.font_for(text, size, bold)
        box = font.getbbox(text)
        return float(box[2] - box[0])


_WRAP_TOKEN_RE = re.compile(r"[A-Za-z0-9]+|\s+|.")


def wrap_for_width(measurer: Measurer, text: str, size: int, bold: bool, max_width: float) -> List[str]:
    """Tokenizes per-character, not per-string, so mixed CJK/Latin text wraps correctly:
    a run of [A-Za-z0-9] is one atomic word (never split mid-word, e.g. "Incubating"),
    every CJK character or symbol is its own token (free to break between any two), and
    whitespace is its own token (dropped, not carried, when it would start a new line).
    Character-level fallback only kicks in for a single token wider than max_width."""
    if not text:
        return []
    tokens = _WRAP_TOKEN_RE.findall(text)
    lines: List[str] = []
    current = ""
    for tok in tokens:
        if not current and tok.isspace():
            continue
        candidate = current + tok
        if measurer.width(candidate, size, bold) <= max_width:
            current = candidate
            continue
        if current:
            lines.append(current)
        if tok.isspace():
            current = ""
            continue
        if measurer.width(tok, size, bold) <= max_width:
            current = tok
            continue
        # single token too wide even alone (long word / url) - break by character
        current = ""
        for ch in tok:
            piece = current + ch
            if measurer.width(piece, size, bold) <= max_width:
                current = piece
            else:
                if current:
                    lines.append(current)
                current = ch
    if current:
        lines.append(current)
    return lines or [""]


@dataclass
class FitText:
    lines: List[str]
    size: int
    width: float


def fit_text_block(measurer: Measurer, text: str, bold: bool, start_size: int, max_width: float) -> FitText:
    """Shrinks font size step by step, wrapping at each size, floor FLOOR_SIZE always
    preserves the full string (grows into more lines rather than clipping)."""
    if not text:
        return FitText([], start_size, 0.0)
    natural = measurer.width(text, start_size, bold)
    if natural <= max_width:
        return FitText([text], start_size, natural)
    for size in range(start_size, FLOOR_SIZE - 1, -1):
        lines = wrap_for_width(measurer, text, size, bold, max_width)
        widest = max((measurer.width(line, size, bold) for line in lines), default=0.0)
        if widest <= max_width:
            return FitText(lines, size, widest)
    lines = wrap_for_width(measurer, text, FLOOR_SIZE, bold, max_width)
    widest = max((measurer.width(line, FLOOR_SIZE, bold) for line in lines), default=0.0)
    return FitText(lines, FLOOR_SIZE, widest)


def line_height(size: int) -> float:
    return size * 1.32


@dataclass
class LayoutNode:
    node_id: str
    label_lines: List[str]
    label_size: int
    sub_lines: List[str]
    sub_size: int
    emphasis: bool
    layer_idx: int
    group_id: Optional[str] = None
    tint: Optional[str] = None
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
class LayoutGroup:
    group_id: str
    label: str
    layer_idx: int
    member_ids: List[str]
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0
    label_size: int = LAYER_LABEL_SIZE

    @property
    def bounds(self) -> Bounds:
        return (self.x, self.y, self.x + self.w, self.y + self.h)


@dataclass
class LayoutLayer:
    layer_id: str
    label: str
    label_lines: List[str]
    label_size: int
    x: float = 0.0
    y: float = 0.0
    w: float = 0.0
    h: float = 0.0

    @property
    def bounds(self) -> Bounds:
        return (self.x, self.y, self.x + self.w, self.y + self.h)


@dataclass
class LayoutEdge:
    edge_id: str
    from_id: str
    to_id: str
    kind: str
    animated: bool
    label: str
    points: List[Point] = field(default_factory=list)
    label_pos: Optional[Point] = None


@dataclass
class LayoutLoop:
    """A cross-layer 'loop/cycle boundary' (T2-1 finding): unlike LayoutGroup, which is
    constrained to members of a single layer (`groups[].layer`), a loop's members can
    span any layers - it is a pure bounds union over whatever nodes/groups are listed,
    computed after every other box is already placed."""

    loop_id: str
    label: str
    bounds: Bounds


@dataclass
class Layout:
    title: str
    subtitle: str
    style: str
    width: float
    height: float
    title_lines: List[str]
    title_size: int
    subtitle_lines: List[str]
    subtitle_size: int
    title_box: Bounds
    subtitle_box: Bounds
    gutter_box: Bounds
    nodes: Dict[str, LayoutNode]
    groups: Dict[str, LayoutGroup]
    layers: List[LayoutLayer]
    edges: List[LayoutEdge]
    loops: Dict[str, LayoutLoop]


def _slug(text: str) -> str:
    return "".join(ch.lower() if ch.isalnum() else "_" for ch in text).strip("_") or "g"


def _size_node(measurer: Measurer, node_spec: dict) -> Tuple[List[str], int, List[str], int, float, float]:
    """Fits label+sub text, then derives the node box directly from the fitted lines."""
    max_content_w = NODE_WIDTH_MAX - 2 * NODE_PAD_X
    label_fit = fit_text_block(measurer, str(node_spec.get("label", "")), True, LABEL_SIZE_START, max_content_w)
    sub_text = str(node_spec.get("sub", "") or "")
    sub_fit = fit_text_block(measurer, sub_text, False, SUB_SIZE_START, max_content_w) if sub_text else FitText([], 0, 0.0)
    width = max(NODE_WIDTH_MIN, min(NODE_WIDTH_MAX, max(label_fit.width, sub_fit.width) + 2 * NODE_PAD_X))
    height = 2 * NODE_PAD_Y + len(label_fit.lines) * line_height(label_fit.size)
    if sub_fit.lines:
        height += 6 + len(sub_fit.lines) * line_height(sub_fit.size)
    return label_fit.lines, label_fit.size, sub_fit.lines, sub_fit.size, width, max(height, NODE_MIN_HEIGHT)


def compute_layout(spec: dict) -> Layout:
    measurer = Measurer()
    style = str(spec.get("style", "clean-light"))

    nodes: Dict[str, LayoutNode] = {}
    node_owning_group: Dict[str, str] = {}
    groups: Dict[str, LayoutGroup] = {}

    layer_specs = spec.get("layers", [])
    layer_index_by_id = {str(l["id"]): idx for idx, l in enumerate(layer_specs)}

    for group_spec in spec.get("groups", []):
        layer_id = str(group_spec["layer"])
        label = str(group_spec.get("label", ""))
        group_id = f"grp_{layer_id}_{_slug(label)}"
        members = [str(m) for m in group_spec.get("members", [])]
        groups[group_id] = LayoutGroup(group_id, label, layer_index_by_id[layer_id], members)
        for member in members:
            node_owning_group[member] = group_id

    for layer_spec in layer_specs:
        layer_id = str(layer_spec["id"])
        layer_idx = layer_index_by_id[layer_id]
        for node_spec in layer_spec.get("nodes", []):
            node_id = str(node_spec["id"])
            label_lines, label_size, sub_lines, sub_size, w, h = _size_node(measurer, node_spec)
            tint = node_spec.get("tint")
            nodes[node_id] = LayoutNode(
                node_id=node_id,
                label_lines=label_lines,
                label_size=label_size,
                sub_lines=sub_lines,
                sub_size=sub_size,
                emphasis=bool(node_spec.get("emphasis", False)),
                layer_idx=layer_idx,
                group_id=node_owning_group.get(node_id),
                tint=str(tint) if tint else None,
                w=w,
                h=h,
            )

    # gutter: measured from every layer label so the sidebar can never clip (the bug
    # this skill exists to fix - fireworks ships a fixed-width side label column).
    gutter_w = 0.0
    layer_label_cache: Dict[str, Tuple[List[str], int, float]] = {}
    for layer_spec in layer_specs:
        label = str(layer_spec.get("label", ""))
        fit = fit_text_block(measurer, label, True, LAYER_LABEL_SIZE, 999.0)  # single-size, no wrap ceiling
        layer_label_cache[str(layer_spec["id"])] = (fit.lines, fit.size, fit.width)
        gutter_w = max(gutter_w, fit.width)
    gutter_w += 2 * GUTTER_PAD

    content_x0 = MARGIN + gutter_w + GUTTER_PAD

    # lay out each layer's cells (standalone nodes and repacked groups), left to right
    layers: List[LayoutLayer] = []
    max_content_w = 0.0
    cursor_y = 0.0  # relative; title offset added later

    for layer_spec in layer_specs:
        layer_id = str(layer_spec["id"])
        layer_idx = layer_index_by_id[layer_id]
        node_ids = [str(n["id"]) for n in layer_spec.get("nodes", [])]

        cells: List[Tuple[str, List[str]]] = []  # (kind:'node'|'group', ids)
        placed_groups: set = set()
        for node_id in node_ids:
            group_id = node_owning_group.get(node_id)
            if group_id and groups[group_id].layer_idx == layer_idx:
                if group_id in placed_groups:
                    continue
                placed_groups.add(group_id)
                cells.append(("group", groups[group_id].member_ids))
            else:
                cells.append(("node", [node_id]))

        # size each cell
        cell_sizes: List[Tuple[str, List[str], float, float]] = []
        for kind, ids in cells:
            if kind == "node":
                n = nodes[ids[0]]
                cell_sizes.append((kind, ids, n.w, n.h))
            else:
                group_id = next(gid for gid, g in groups.items() if g.layer_idx == layer_idx and g.member_ids == ids)
                member_nodes = [nodes[m] for m in ids]
                inner_w = sum(m.w for m in member_nodes) + GROUP_INNER_GAP * max(0, len(member_nodes) - 1)
                inner_h = max((m.h for m in member_nodes), default=NODE_MIN_HEIGHT)
                label_fit = fit_text_block(measurer, groups[group_id].label, True, LAYER_LABEL_SIZE, 999.0)
                group_w = max(inner_w, label_fit.width + 2 * GROUP_PAD) + 2 * GROUP_PAD
                group_h = inner_h + 2 * GROUP_PAD + GROUP_LABEL_H
                groups[group_id].w = group_w
                groups[group_id].h = group_h
                groups[group_id].label_size = label_fit.size
                cell_sizes.append((kind, [group_id], group_w, group_h))

        layer_content_w = sum(w for _, _, w, _ in cell_sizes) + CELL_GAP_X * max(0, len(cell_sizes) - 1)
        layer_h = max((h for _, _, _, h in cell_sizes), default=NODE_MIN_HEIGHT) + 2 * LAYER_PAD_Y
        max_content_w = max(max_content_w, layer_content_w)

        label_lines, label_size, _ = layer_label_cache[layer_id]
        layers.append(LayoutLayer(layer_id, str(layer_spec.get("label", "")), label_lines, label_size, y=cursor_y, h=layer_h))

        # position cells left-to-right, vertically centered in band
        cursor_x = content_x0
        band_cy = cursor_y + layer_h / 2
        for kind, ids, w, h in cell_sizes:
            top = band_cy - h / 2
            if kind == "node":
                n = nodes[ids[0]]
                n.x, n.y = cursor_x, top
            else:
                group_id = ids[0]
                g = groups[group_id]
                g.x, g.y = cursor_x, top
                inner_cursor = cursor_x + GROUP_PAD
                member_top = top + GROUP_LABEL_H + GROUP_PAD
                for member_id in g.member_ids:
                    m = nodes[member_id]
                    m.x = inner_cursor
                    m.y = member_top + (g.h - GROUP_LABEL_H - 2 * GROUP_PAD - m.h) / 2
                    inner_cursor += m.w + GROUP_INNER_GAP
            cursor_x += w + CELL_GAP_X

        cursor_y += layer_h + LAYER_GAP_Y

    canvas_w = content_x0 + max_content_w + MARGIN
    layers_h = cursor_y - LAYER_GAP_Y if layers else 0.0

    # title block: shrink-to-fit against the width the layers just produced
    content_w_for_title = canvas_w - 2 * MARGIN
    title_fit = fit_text_block(measurer, str(spec.get("title", "")), True, TITLE_SIZE_START, content_w_for_title)
    subtitle_text = str(spec.get("subtitle", "") or "")
    subtitle_fit = fit_text_block(measurer, subtitle_text, False, SUBTITLE_SIZE_START, content_w_for_title) if subtitle_text else FitText([], 0, 0.0)

    title_h = len(title_fit.lines) * line_height(title_fit.size) if title_fit.lines else 0.0
    subtitle_h = (TITLE_SUBTITLE_GAP + len(subtitle_fit.lines) * line_height(subtitle_fit.size)) if subtitle_fit.lines else 0.0
    title_block_h = TITLE_TOP + title_h + subtitle_h + TITLE_BLOCK_GAP

    canvas_h = title_block_h + layers_h + MARGIN

    # shift every layer/node/group down by the title block height
    for layer in layers:
        layer.y += title_block_h
    for node in nodes.values():
        node.y += title_block_h
    for group in groups.values():
        group.y += title_block_h

    title_box: Bounds = (MARGIN, TITLE_TOP, canvas_w - MARGIN, TITLE_TOP + title_h)
    subtitle_top = TITLE_TOP + title_h + TITLE_SUBTITLE_GAP
    subtitle_box: Bounds = (MARGIN, subtitle_top, canvas_w - MARGIN, subtitle_top + max(subtitle_h, 0.0))
    gutter_box: Bounds = (MARGIN, title_block_h, MARGIN + gutter_w, title_block_h + layers_h)

    edges = _layout_edges(spec, nodes, groups, layer_index_by_id)
    loops = _layout_loops(spec, nodes, groups)

    return Layout(
        title=str(spec.get("title", "")),
        subtitle=subtitle_text,
        style=style,
        width=canvas_w,
        height=canvas_h,
        title_lines=title_fit.lines,
        title_size=title_fit.size,
        subtitle_lines=subtitle_fit.lines,
        subtitle_size=subtitle_fit.size,
        title_box=title_box,
        subtitle_box=subtitle_box,
        gutter_box=gutter_box,
        nodes=nodes,
        groups=groups,
        layers=layers,
        edges=edges,
        loops=loops,
    )


def _layout_loops(spec: dict, nodes: Dict[str, LayoutNode], groups: Dict[str, LayoutGroup]) -> Dict[str, "LayoutLoop"]:
    """Cross-layer loop/cycle boundary (T2-1 finding: 'Hub+回路' topologies like a Turn
    main loop wrapping Session+tasks+run_turn+ToolRouter+ModelClient across 4 different
    layers cannot be expressed by `groups[].layer`, which is single-layer only). Runs
    after every node/group already has its final x/y/w/h, so a loop is nothing more
    than a bounds union over whichever members it names, +LOOP_PAD on every side.

    An unresolvable member id is *not* a hard error here - it is left out of the bounds
    union (so one typo doesn't crash the whole render) and instead surfaced as a
    reportable problem by validate.check_loops, which cross-references the same spec
    dict against layout.nodes/layout.groups. One LayoutLoop is still emitted per spec
    loop (even a fully-empty/invalid one, bounds collapse to (0,0,0,0)) so callers can
    zip(spec['loops'], layout.loops.values()) positionally without a length mismatch.
    """
    loops: Dict[str, LayoutLoop] = {}
    for idx, loop_spec in enumerate(spec.get("loops", [])):
        label = str(loop_spec.get("label", ""))
        loop_id = f"loop_{idx}_{_slug(label)}"
        member_bounds: List[Bounds] = []
        for member_ref in loop_spec.get("members", []):
            member_ref = str(member_ref)
            if member_ref in nodes:
                member_bounds.append(nodes[member_ref].bounds)
            elif member_ref in groups:
                member_bounds.append(groups[member_ref].bounds)
            # else: unresolved id, left for validate.check_loops to report.
        if member_bounds:
            lefts, tops, rights, bottoms = zip(*member_bounds)
            bounds: Bounds = (
                min(lefts) - LOOP_PAD,
                min(tops) - LOOP_PAD,
                max(rights) + LOOP_PAD,
                max(bottoms) + LOOP_PAD,
            )
        else:
            bounds = (0.0, 0.0, 0.0, 0.0)
        loops[loop_id] = LayoutLoop(loop_id=loop_id, label=label, bounds=bounds)
    return loops


def resolve_endpoint(ref: str, nodes: Dict[str, LayoutNode], groups: Dict[str, LayoutGroup]) -> Tuple[str, Bounds, List[str]]:
    """Returns (kind, bounds, member_node_ids_to_exclude_from_obstacles)."""
    if ref in nodes:
        return "node", nodes[ref].bounds, [ref]
    if ref in groups:
        g = groups[ref]
        return "group", g.bounds, list(g.member_ids)
    for gid, g in groups.items():
        if g.label == ref:
            return "group", g.bounds, list(g.member_ids)
    raise KeyError(f"edge endpoint '{ref}' is not a known node id, group id, or group label")


def _layout_edges(spec: dict, nodes: Dict[str, LayoutNode], groups: Dict[str, LayoutGroup], layer_index_by_id: Dict[str, int]) -> List[LayoutEdge]:
    edges: List[LayoutEdge] = []
    for idx, edge_spec in enumerate(spec.get("edges", [])):
        from_ref = str(edge_spec["from"])
        to_ref = str(edge_spec["to"])
        edges.append(
            LayoutEdge(
                edge_id=f"e{idx}",
                from_id=from_ref,
                to_id=to_ref,
                kind=str(edge_spec.get("kind", "flow")),
                animated=bool(edge_spec.get("animated", False)),
                label=str(edge_spec.get("label", "") or ""),
            )
        )
    return edges
