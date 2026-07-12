"""Swimlane SVG assembly. Reuses the vendored arch-diagram kernel's
`style_tokens()` color dictionary (via sys.path import) so a swimlane
process diagram and an arch-diagram share one visual language, rather than
re-deriving a second brand palette — the two diagram families are meant to
sit side by side in the same product.
"""
from __future__ import annotations

from xml.sax.saxutils import escape as _escape

from svggen import style_tokens  # vendored, via sys.path — reused, not copied

from sw_layout import FLOOR_SIZE, SwEdge, SwLane, SwLayout, SwNode
from layout import line_height  # vendored, via sys.path


def esc(text) -> str:
    return _escape(str(text))


def render_defs(tokens: dict, animate: bool) -> str:
    lines = ["  <defs>"]
    lines.append(
        f'    <marker id="swArrow" markerWidth="10" markerHeight="8" refX="9" refY="4" orient="auto">'
        f'<polygon points="0,0 10,4 0,8" fill="{tokens["accent"]}"/></marker>'
    )
    if animate:
        lines.append("    <style>")
        lines.append("      @keyframes swDashFlow { to { stroke-dashoffset: -22; } }")
        lines.append("      .sw-edge-flow { stroke-dasharray: 7 6; animation: swDashFlow 0.9s linear infinite; }")
        lines.append("    </style>")
    lines.append("  </defs>")
    return "\n".join(lines)


def render_title(layout: SwLayout, tokens: dict) -> str:
    x0, y0, x1, _ = layout.title_box
    parts = []
    cursor_y = y0
    for line in layout.title_lines:
        cursor_y += line_height(layout.title_size)
        parts.append(
            f'  <text x="{x0}" y="{cursor_y - line_height(layout.title_size) * 0.28:.1f}" '
            f'font-size="{layout.title_size}" font-weight="700" fill="{tokens["title_text"]}">{esc(line)}</text>'
        )
    return "\n".join(parts)


def render_lanes(layout: SwLayout, tokens: dict) -> str:
    """One `<rect>` per lane, always (not just alternating rows) — every
    lane gets its own explicit background band (odd rows tinted via
    `group_fill`, even rows the plain canvas `bg`) rather than only the
    zebra-striped rows getting a rect and the rest being implied by
    dividers alone. This both reads better (a lane's full extent is an
    explicit, inspectable shape) and gives a deterministic 1:1
    lane-count:rect-count for the renderer's own self-check contract."""
    parts = []
    gx0, _, gx1, _ = layout.gutter_box
    right_edge = layout.width - 20.0
    for i, lane in enumerate(layout.lanes):
        lx0, ly0, lx1, ly1 = lane.bounds
        fill = tokens["group_fill"] if i % 2 == 1 else tokens["bg"]
        parts.append(
            f'  <rect x="{gx1:.1f}" y="{ly0:.1f}" width="{right_edge - gx1:.1f}" height="{ly1 - ly0:.1f}" '
            f'fill="{fill}"/>'
        )
        cy = lane.y + lane.h / 2
        total_h = len(lane.label_lines) * line_height(lane.label_size)
        cursor_y = cy - total_h / 2
        for line in lane.label_lines:
            cursor_y += line_height(lane.label_size)
            parts.append(
                f'  <text x="{gx0}" y="{cursor_y - line_height(lane.label_size) * 0.28:.1f}" '
                f'font-size="{lane.label_size}" font-weight="700" letter-spacing="0.4" '
                f'fill="{tokens["layer_label"]}">{esc(line)}</text>'
            )
        parts.append(
            f'  <line x1="{gx0}" y1="{ly1:.1f}" x2="{right_edge}" y2="{ly1:.1f}" '
            f'stroke="{tokens["layer_divider"]}" stroke-width="1"/>'
        )
    parts.append(f'  <line x1="{gx1}" y1="{layout.lanes[0].y if layout.lanes else 0:.1f}" x2="{gx1}" '
                 f'y2="{layout.lanes[-1].bounds[3] if layout.lanes else 0:.1f}" '
                 f'stroke="{tokens["layer_divider"]}" stroke-width="1.4"/>')
    return "\n".join(parts)


def _render_label_lines(node: SwNode, tokens: dict) -> str:
    parts = []
    total_h = len(node.label_lines) * line_height(node.label_size)
    cursor_y = node.cy - total_h / 2
    for line in node.label_lines:
        cursor_y += line_height(node.label_size)
        parts.append(
            f'  <text x="{node.cx:.1f}" y="{cursor_y - line_height(node.label_size) * 0.28:.1f}" '
            f'text-anchor="middle" font-size="{node.label_size}" font-weight="600" '
            f'fill="{tokens["node_text"]}">{esc(line)}</text>'
        )
    return "\n".join(parts)


def render_node(node: SwNode, tokens: dict) -> str:
    if node.kind == "start":
        r = node.w / 2
        parts = [
            f'  <circle cx="{node.cx:.1f}" cy="{node.cy:.1f}" r="{r:.1f}" '
            f'fill="{tokens["emphasis_fill"]}" stroke="{tokens["accent"]}" stroke-width="2.2"/>'
        ]
    elif node.kind == "end":
        r = node.w / 2
        parts = [
            f'  <circle cx="{node.cx:.1f}" cy="{node.cy:.1f}" r="{r:.1f}" '
            f'fill="{tokens["node_fill"]}" stroke="{tokens["accent"]}" stroke-width="2.2"/>',
            f'  <circle cx="{node.cx:.1f}" cy="{node.cy:.1f}" r="{max(r - 5.0, 4.0):.1f}" '
            f'fill="none" stroke="{tokens["accent"]}" stroke-width="1.6"/>',
        ]
    elif node.kind == "decision":
        cx, cy = node.cx, node.cy
        hw, hh = node.w / 2, node.h / 2
        d = f"M {cx:.1f} {cy - hh:.1f} L {cx + hw:.1f} {cy:.1f} L {cx:.1f} {cy + hh:.1f} L {cx - hw:.1f} {cy:.1f} Z"
        parts = [f'  <path d="{d}" fill="{tokens["node_fill"]}" stroke="{tokens["node_stroke"]}" stroke-width="1.8"/>']
    else:  # activity
        parts = [
            f'  <rect x="{node.x:.1f}" y="{node.y:.1f}" width="{node.w:.1f}" height="{node.h:.1f}" rx="10" '
            f'fill="{tokens["node_fill"]}" stroke="{tokens["node_stroke"]}" stroke-width="1.6"/>'
        ]
    parts.append(_render_label_lines(node, tokens))
    return "\n".join(p for p in parts if p)


def render_edge(edge: SwEdge, tokens: dict, animate: bool) -> str:
    if len(edge.points) < 2:
        return ""
    d = "M " + " L ".join(f"{x:.1f} {y:.1f}" for x, y in edge.points)
    css_class = ' class="sw-edge-flow"' if animate else ""
    dash = ' stroke-dasharray="5 4"' if edge.is_back else ""
    color = tokens["muted"] if edge.is_back else tokens["accent"]
    parts = [f'  <path d="{d}" fill="none" stroke="{color}" stroke-width="2"{css_class}{dash} marker-end="url(#swArrow)"/>']
    if edge.label and edge.label_pos:
        from routing import label_width  # vendored, via sys.path
        lx, ly = edge.label_pos
        w = label_width(edge.label)
        parts.append(f'  <rect x="{lx - w / 2:.1f}" y="{ly - 10:.1f}" width="{w:.1f}" height="20" rx="5" '
                     f'fill="{tokens["edge_label_bg"]}" opacity="0.94"/>')
        parts.append(f'  <text x="{lx:.1f}" y="{ly + 4:.1f}" text-anchor="middle" font-size="12" '
                     f'font-weight="600" fill="{tokens["edge_label_text"]}">{esc(edge.label)}</text>')
    return "\n".join(parts)


def render_svg(layout: SwLayout, animate: bool = False, style: str = "clean-light") -> str:
    tokens = style_tokens(style)
    w, h = layout.width, layout.height
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.1f} {h:.1f}" width="{w:.0f}" height="{h:.0f}">',
        render_defs(tokens, animate),
        f'  <rect width="{w:.1f}" height="{h:.1f}" fill="{tokens["bg"]}"/>',
        "  <g font-family=\"'PingFang SC','Hiragino Sans GB','Helvetica Neue',Arial,sans-serif\">",
        render_title(layout, tokens),
        render_lanes(layout, tokens),
    ]
    for edge in layout.edges:
        parts.append(render_edge(edge, tokens, animate))
    for node in layout.nodes.values():
        parts.append(render_node(node, tokens))
    parts.append("  </g>")
    parts.append("</svg>")
    return "\n".join(p for p in parts if p)
