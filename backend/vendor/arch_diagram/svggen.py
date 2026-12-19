#!/usr/bin/env python3
# --- vendored ---
# Vendored from ~/.claude/skills/arch-diagram/scripts/svggen.py on 2026-07-12 for Hermes
# Console FR-A5 服务化适配（本次迭代 M2）。渲染/布局/路由/校验逻辑与上游 skill
# 保持一致，不在这里发散改动——需要改动请先改上游 skill，再重新执行本次 vendor
# 操作（整份复制 + 重加这段头注释）。运行方式固定为子进程
# (`python3 backend/vendor/arch_diagram/render_arch.py ...`)，不 import 进主进程，
# 因为这些模块用的是 flat `import layout` 风格，只有脚本自身作为 __main__ 执行、
# 该目录被解释器自动加入 sys.path[0] 时才解析得到。
# --- end vendored header ---
"""SVG assembly: two style-token dictionaries (clean-light, dark-tech) drive every
color decision, so `style` in the spec never branches the rendering code itself."""
from __future__ import annotations

from xml.sax.saxutils import escape as _escape

from layout import FONT_FAMILY_CSS, GROUP_PAD, LayoutEdge, LayoutGroup, LayoutLoop, LayoutNode, Layout, line_height
from routing import label_width, loop_label_bounds

STYLES = {
    "clean-light": {
        "bg": "#ffffff",
        "title_text": "#111827",
        "subtitle_text": "#4b5563",
        "layer_label": "#2563eb",
        "layer_divider": "#e5e7eb",
        "node_fill": "#ffffff",
        "node_stroke": "#d1d5db",
        "node_text": "#111827",
        "node_sub_text": "#4b5563",
        "emphasis_fill": "#eff6ff",
        "emphasis_stroke": "#2563eb",
        "group_stroke": "#93c5fd",
        "group_fill": "rgba(37,99,235,0.04)",
        "group_label": "#2563eb",
        "accent": "#2563eb",
        "muted": "#9ca3af",
        "edge_label_text": "#374151",
        "edge_label_bg": "#ffffff",
        "shadow": True,
        # node.tint left accent-bar palette (D-tint, T2-1 "repo1 内核并入"): hues follow
        # architecture-diagram-generator's semantic swatch discipline (frontend=cyan,
        # backend=green, database=violet, cloud=amber, bus=orange, external=slate),
        # tuned to Tailwind ~600 shades for enough weight against a white background;
        # security=rose is new (repo1's legend only covered 6 of these 7 categories).
        "tints": {
            "frontend": "#0284c7",
            "backend": "#059669",
            "database": "#7c3aed",
            "cloud": "#d97706",
            "security": "#e11d48",
            "bus": "#ea580c",
            "external": "#64748b",
        },
    },
    "dark-tech": {
        "bg": "#0d1117",
        "title_text": "#e6edf3",
        "subtitle_text": "#9198a1",
        "layer_label": "#22d3ee",
        "layer_divider": "#21262d",
        "node_fill": "#161b22",
        "node_stroke": "#30363d",
        "node_text": "#e6edf3",
        "node_sub_text": "#9198a1",
        "emphasis_fill": "#0e2a2e",
        "emphasis_stroke": "#22d3ee",
        "group_stroke": "#2dd4bf",
        "group_fill": "rgba(45,212,191,0.06)",
        "group_label": "#22d3ee",
        "accent": "#22d3ee",
        "muted": "#6e7681",
        "edge_label_text": "#c9d1d9",
        "edge_label_bg": "#0d1117",
        "shadow": False,
        # Same 7-category semantics as clean-light, Tailwind ~400 shades (dark-bg
        # legible weight, close to architecture-diagram-generator's own dark palette).
        # frontend uses sky (not the theme's own cyan `accent`) so a tinted node stays
        # visually distinct from an `emphasis` node's accent-colored border.
        "tints": {
            "frontend": "#38bdf8",
            "backend": "#34d399",
            "database": "#a78bfa",
            "cloud": "#fbbf24",
            "security": "#fb7185",
            "bus": "#fb923c",
            "external": "#94a3b8",
        },
    },
}


def style_tokens(style_name: str) -> dict:
    return STYLES.get(style_name, STYLES["clean-light"])


def esc(text) -> str:
    return _escape(str(text))


def _edge_color(tokens: dict, edge: LayoutEdge) -> str:
    return tokens["muted"] if edge.kind == "dep" else tokens["accent"]


def render_defs(tokens: dict, animate: bool) -> str:
    lines = ["  <defs>"]
    lines.append(
        f'    <marker id="arrowEndAccent" markerWidth="10" markerHeight="8" refX="9" refY="4" orient="auto">'
        f'<polygon points="0,0 10,4 0,8" fill="{tokens["accent"]}"/></marker>'
    )
    lines.append(
        f'    <marker id="arrowEndMuted" markerWidth="10" markerHeight="8" refX="9" refY="4" orient="auto">'
        f'<polygon points="0,0 10,4 0,8" fill="{tokens["muted"]}"/></marker>'
    )
    lines.append(
        f'    <marker id="arrowStartAccent" markerWidth="10" markerHeight="8" refX="1" refY="4" orient="auto">'
        f'<polygon points="10,0 0,4 10,8" fill="{tokens["accent"]}"/></marker>'
    )
    if tokens.get("shadow"):
        lines.append('    <filter id="nodeShadow" x="-30%" y="-30%" width="160%" height="180%">')
        lines.append('      <feDropShadow dx="0" dy="2" stdDeviation="4" flood-color="#0f172a" flood-opacity="0.10"/>')
        lines.append("    </filter>")
    if animate:
        lines.append('    <filter id="glowBlur" x="-60%" y="-60%" width="220%" height="220%">')
        lines.append('      <feGaussianBlur stdDeviation="2.4"/>')
        lines.append("    </filter>")
        lines.append("    <style>")
        lines.append("      @keyframes archDashFlow { to { stroke-dashoffset: -24; } }")
        lines.append("      .edge-flow-anim { stroke-dasharray: 7 6; animation: archDashFlow 0.9s linear infinite; }")
        lines.append("      @keyframes archGlowPulse { 0%,100% { opacity: 0.28; } 50% { opacity: 0.7; } }")
        lines.append("      .node-glow { animation: archGlowPulse 2.4s ease-in-out infinite; }")
        lines.append("    </style>")
    lines.append("  </defs>")
    return "\n".join(lines)


def render_title(layout: Layout, tokens: dict) -> str:
    x0, y0, x1, _ = layout.title_box
    parts = []
    cursor_y = y0
    for line in layout.title_lines:
        cursor_y += line_height(layout.title_size)
        parts.append(f'  <text x="{x0}" y="{cursor_y - line_height(layout.title_size) * 0.28:.1f}" font-size="{layout.title_size}" font-weight="700" fill="{tokens["title_text"]}">{esc(line)}</text>')
    if layout.subtitle_lines:
        sx0, sy0, _, _ = layout.subtitle_box
        cursor_y = sy0
        for line in layout.subtitle_lines:
            cursor_y += line_height(layout.subtitle_size)
            parts.append(f'  <text x="{sx0}" y="{cursor_y - line_height(layout.subtitle_size) * 0.28:.1f}" font-size="{layout.subtitle_size}" font-weight="500" fill="{tokens["subtitle_text"]}">{esc(line)}</text>')
    return "\n".join(parts)


def render_layer_chrome(layout: Layout, tokens: dict) -> str:
    parts = []
    gx0, _, gx1, _ = layout.gutter_box
    for layer in layout.layers:
        cy = layer.y + layer.h / 2
        total_h = len(layer.label_lines) * line_height(layer.label_size)
        cursor_y = cy - total_h / 2
        for line in layer.label_lines:
            cursor_y += line_height(layer.label_size)
            parts.append(
                f'  <text x="{gx0}" y="{cursor_y - line_height(layer.label_size) * 0.28:.1f}" font-size="{layer.label_size}" '
                f'font-weight="700" letter-spacing="0.6" fill="{tokens["layer_label"]}">{esc(line)}</text>'
            )
        parts.append(f'  <line x1="{gx1}" y1="{layer.y}" x2="{layout.width - 44}" y2="{layer.y}" stroke="{tokens["layer_divider"]}" stroke-width="1" stroke-dasharray="2 4"/>')
    return "\n".join(parts)


def render_group(group: LayoutGroup, tokens: dict) -> str:
    parts = [
        f'  <rect x="{group.x:.1f}" y="{group.y:.1f}" width="{group.w:.1f}" height="{group.h:.1f}" rx="14" '
        f'fill="{tokens["group_fill"]}" stroke="{tokens["group_stroke"]}" stroke-width="1.4" stroke-dasharray="6 5"/>'
    ]
    label_y = group.y + GROUP_PAD * 0.5 + group.label_size * 0.85
    parts.append(f'  <text x="{group.x + GROUP_PAD:.1f}" y="{label_y:.1f}" font-size="{group.label_size}" font-weight="700" fill="{tokens["group_label"]}">{esc(group.label)}</text>')
    return "\n".join(parts)


def render_loop(loop: LayoutLoop, tokens: dict) -> str:
    """Dashed rounded-rect cross-layer loop/cycle boundary (T2-1) + top-left caption.
    Rendered after groups, before edges: a loop conceptually wraps whatever it names
    (nodes, or whole groups), so it must sit visually *behind* the edges/nodes that
    live inside it, but *in front of* the plain background/layer chrome."""
    x0, y0, x1, y1 = loop.bounds
    color = tokens["accent"]
    parts = [
        f'  <rect x="{x0:.1f}" y="{y0:.1f}" width="{x1 - x0:.1f}" height="{y1 - y0:.1f}" rx="10" '
        f'fill="none" stroke="{color}" stroke-width="1.6" stroke-dasharray="6 6"/>'
    ]
    lx0, ly0, _, ly1 = loop_label_bounds(loop)  # same box routing reserved in `occupied`
    baseline_y = ly0 + (ly1 - ly0) * 0.72
    parts.append(f'  <text x="{lx0:.1f}" y="{baseline_y:.1f}" font-size="12" font-weight="600" fill="{color}">{esc(loop.label)}</text>')
    return "\n".join(parts)


def render_node(node: LayoutNode, tokens: dict, animate: bool) -> str:
    fill = tokens["emphasis_fill"] if node.emphasis else tokens["node_fill"]
    stroke = tokens["emphasis_stroke"] if node.emphasis else tokens["node_stroke"]
    stroke_width = 2.4 if node.emphasis else 1.6
    filter_attr = ' filter="url(#nodeShadow)"' if tokens.get("shadow") else ""
    parts = []
    if animate and node.emphasis:
        parts.append(
            f'  <rect class="node-glow" x="{node.x - 6:.1f}" y="{node.y - 6:.1f}" width="{node.w + 12:.1f}" height="{node.h + 12:.1f}" '
            f'rx="16" fill="none" stroke="{tokens["emphasis_stroke"]}" stroke-width="3" filter="url(#glowBlur)"/>'
        )
    parts.append(
        f'  <rect x="{node.x:.1f}" y="{node.y:.1f}" width="{node.w:.1f}" height="{node.h:.1f}" rx="10" '
        f'fill="{fill}" stroke="{stroke}" stroke-width="{stroke_width}"{filter_attr}/>'
    )
    tint_color = tokens.get("tints", {}).get(node.tint) if node.tint else None
    if tint_color:
        # Left accent bar, inset from the node's own border so it never crosses the
        # rx=10 rounded corner; does not touch node_fill, so it is invisible to
        # check_contrast (fill/text pairs only - this is a decorative overlay).
        bar_h = max(0.0, node.h - 12.0)
        parts.append(f'  <rect x="{node.x + 4:.1f}" y="{node.y + 6:.1f}" width="4" height="{bar_h:.1f}" rx="2" fill="{tint_color}"/>')
    cursor_y = node.y + 12.0
    for line in node.label_lines:
        cursor_y += line_height(node.label_size)
        parts.append(
            f'  <text x="{node.cx:.1f}" y="{cursor_y - line_height(node.label_size) * 0.28:.1f}" text-anchor="middle" '
            f'font-size="{node.label_size}" font-weight="700" fill="{tokens["node_text"]}">{esc(line)}</text>'
        )
    if node.sub_lines:
        cursor_y += 6.0
        for line in node.sub_lines:
            cursor_y += line_height(node.sub_size)
            parts.append(
                f'  <text x="{node.cx:.1f}" y="{cursor_y - line_height(node.sub_size) * 0.28:.1f}" text-anchor="middle" '
                f'font-size="{node.sub_size}" font-weight="500" fill="{tokens["node_sub_text"]}">{esc(line)}</text>'
            )
    return "\n".join(parts)


def render_edge(edge: LayoutEdge, tokens: dict, animate: bool) -> str:
    if len(edge.points) < 2:
        return ""
    color = _edge_color(tokens, edge)
    d = "M " + " L ".join(f"{x:.1f} {y:.1f}" for x, y in edge.points)
    dash = 'stroke-dasharray="5 5" ' if edge.kind == "dep" else ""
    css_class = ""
    if animate and edge.animated and edge.kind != "dep":
        css_class = ' class="edge-flow-anim"'
    marker_end = 'marker-end="url(#arrowEndMuted)"' if edge.kind == "dep" else 'marker-end="url(#arrowEndAccent)"'
    marker_start = ' marker-start="url(#arrowStartAccent)"' if edge.kind == "bidir" else ""
    parts = [f'  <path d="{d}" fill="none" stroke="{color}" stroke-width="2"{css_class} {dash}{marker_end}{marker_start}/>']
    if edge.label and edge.label_pos:
        lx, ly = edge.label_pos
        w = label_width(edge.label)  # same formula routing used to place/clear this box - must never drift apart
        parts.append(f'  <rect x="{lx - w / 2:.1f}" y="{ly - 10:.1f}" width="{w:.1f}" height="20" rx="5" fill="{tokens["edge_label_bg"]}" opacity="0.92"/>')
        parts.append(f'  <text x="{lx:.1f}" y="{ly + 4:.1f}" text-anchor="middle" font-size="12" font-weight="600" fill="{tokens["edge_label_text"]}">{esc(edge.label)}</text>')
    return "\n".join(parts)


def render_svg(layout: Layout, animate: bool) -> str:
    tokens = style_tokens(layout.style)
    w, h = layout.width, layout.height
    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w:.1f} {h:.1f}" width="{w:.0f}" height="{h:.0f}">',
        render_defs(tokens, animate),
        f'  <rect width="{w:.1f}" height="{h:.1f}" fill="{tokens["bg"]}"/>',
        f'  <g font-family="{FONT_FAMILY_CSS}">',
        render_title(layout, tokens),
        render_layer_chrome(layout, tokens),
    ]
    for group in layout.groups.values():
        parts.append(render_group(group, tokens))
    for loop in layout.loops.values():
        if loop.label and loop.bounds != (0.0, 0.0, 0.0, 0.0):
            parts.append(render_loop(loop, tokens))
    for edge in layout.edges:
        parts.append(render_edge(edge, tokens, animate))
    for node in layout.nodes.values():
        parts.append(render_node(node, tokens, animate))
    parts.append("  </g>")
    parts.append("</svg>")
    return "\n".join(p for p in parts if p)
