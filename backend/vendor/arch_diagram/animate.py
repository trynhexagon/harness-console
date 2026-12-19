#!/usr/bin/env python3
# --- vendored ---
# Vendored from ~/.claude/skills/arch-diagram/scripts/animate.py on 2026-07-12 for Hermes
# Console FR-A5 服务化适配（本次迭代 M2）。渲染/布局/路由/校验逻辑与上游 skill
# 保持一致，不在这里发散改动——需要改动请先改上游 skill，再重新执行本次 vendor
# 操作（整份复制 + 重加这段头注释）。运行方式固定为子进程
# (`python3 backend/vendor/arch_diagram/render_arch.py ...`)，不 import 进主进程，
# 因为这些模块用的是 flat `import layout` 风格，只有脚本自身作为 __main__ 执行、
# 该目录被解释器自动加入 sys.path[0] 时才解析得到。
# --- end vendored header ---
"""PNG export (rsvg-convert -> cairosvg fallback) and GIF motion overlay.

GIF compositing generalizes lanshu-animated-architecture-diagram's overlay trick
(fixed 2x PNG base + Pillow-drawn glow dots walking a path via point-at-fraction)
to arbitrary layout-computed polylines instead of a hand-authored coordinate list.
"""
from __future__ import annotations

import math
import shutil
import subprocess
from pathlib import Path
from typing import List, Sequence, Tuple

from PIL import Image, ImageDraw

from layout import Bounds, Layout, Point
from svggen import style_tokens

GIF_FRAMES = 40
GIF_FRAMES_FALLBACK = 28
GIF_FPS = 20
GIF_MAX_WIDTH = 1400.0
GIF_MAX_BYTES = int(3.5 * 1024 * 1024)


def export_png(svg_path: Path, png_path: Path, scale: float = 2.0) -> None:
    rsvg = shutil.which("rsvg-convert")
    errors = ""
    if rsvg:
        result = subprocess.run([rsvg, "-z", str(scale), "-o", str(png_path), str(svg_path)], capture_output=True, text=True)
        if result.returncode == 0 and png_path.exists():
            return
        errors = f"rsvg-convert: {result.stderr.strip()}"
    else:
        errors = "rsvg-convert not found on PATH"
    try:
        import cairosvg  # type: ignore

        cairosvg.svg2png(url=str(svg_path), write_to=str(png_path), scale=scale)
        if png_path.exists():
            return
    except Exception as exc:  # pragma: no cover - environment dependent
        errors += f" | cairosvg fallback failed: {exc}"
    raise RuntimeError(f"PNG export failed via rsvg-convert and cairosvg: {errors}")


def _hex_rgba(value: str, alpha: int = 255) -> Tuple[int, int, int, int]:
    value = value.lstrip("#")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4)) + (alpha,)  # type: ignore[return-value]


def _path_length(points: Sequence[Point]) -> float:
    return sum(math.dist(a, b) for a, b in zip(points, points[1:]))


def _point_at_distance(points: Sequence[Point], distance: float) -> Point:
    remaining = distance
    for a, b in zip(points, points[1:]):
        seg = math.dist(a, b)
        if seg <= 1e-9:
            continue
        if remaining <= seg:
            t = remaining / seg
            return (a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t)
        remaining -= seg
    return points[-1]


def point_at_fraction(points: Sequence[Point], t: float) -> Point:
    total = _path_length(points)
    if total <= 1e-9:
        return points[0]
    return _point_at_distance(points, (t % 1.0) * total)


def _draw_glow_dot(draw: ImageDraw.ImageDraw, x: float, y: float, color_hex: str, strength: float) -> None:
    for radius, alpha in ((11, 40), (7, 75), (3, 210)):
        draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=_hex_rgba(color_hex, int(alpha * strength)))
    draw.ellipse((x - 1.6, y - 1.6, x + 1.6, y + 1.6), fill=_hex_rgba("#ffffff", int(235 * strength)))


def _pulse_outline(draw: ImageDraw.ImageDraw, bounds: Bounds, color_hex: str, phase: float, radius: float = 14.0) -> None:
    x0, y0, x1, y1 = bounds
    alpha = 80 + 90 * (0.5 + 0.5 * math.sin(phase))
    for grow, width in ((0, 2), (4, 2), (8, 1)):
        draw.rounded_rectangle(
            (x0 - grow, y0 - grow, x1 + grow, y1 + grow),
            radius=radius + grow,
            outline=_hex_rgba(color_hex, max(20, int(alpha) - grow * 7)),
            width=width,
        )


def _prepare_base(layout: Layout, png_path: Path, png_scale: float) -> Tuple[Image.Image, float]:
    base = Image.open(png_path).convert("RGBA")
    svg_w_px = layout.width * png_scale
    downsample = min(1.0, GIF_MAX_WIDTH / svg_w_px) if svg_w_px > 0 else 1.0
    target_w = max(1, round(layout.width * png_scale * downsample))
    target_h = max(1, round(layout.height * png_scale * downsample))
    resized = base.resize((target_w, target_h), Image.Resampling.LANCZOS)
    return resized, png_scale * downsample


def _animated_edges_px(layout: Layout, scale: float) -> List[Tuple[List[Point], str]]:
    tokens = style_tokens(layout.style)
    items: List[Tuple[List[Point], str]] = []
    for edge in layout.edges:
        if not edge.animated or edge.kind == "dep" or len(edge.points) < 2:
            continue
        pts = [(x * scale, y * scale) for x, y in edge.points]
        items.append((pts, tokens["accent"]))
    return items


def _emphasis_nodes_px(layout: Layout, scale: float) -> List[Tuple[Bounds, str]]:
    tokens = style_tokens(layout.style)
    items: List[Tuple[Bounds, str]] = []
    for node in layout.nodes.values():
        if not node.emphasis:
            continue
        x0, y0, x1, y1 = node.bounds
        items.append(((x0 * scale, y0 * scale, x1 * scale, y1 * scale), tokens["emphasis_stroke"]))
    return items


def _render_frame(base: Image.Image, idx: int, total: int, edges_px, nodes_px) -> Image.Image:
    frame = base.copy()
    overlay = Image.new("RGBA", frame.size, (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    progress = idx / total
    for points, color in edges_px:
        for trail, strength in ((0.0, 1.0), (-0.045, 0.62), (-0.09, 0.34)):
            x, y = point_at_fraction(points, progress + trail)
            _draw_glow_dot(draw, x, y, color, strength)
    phase = progress * math.tau * 2
    for bounds, color in nodes_px:
        _pulse_outline(draw, bounds, color, phase)
    frame.alpha_composite(overlay)
    return frame.convert("RGB")


def _build_frames(base: Image.Image, edges_px, nodes_px, frame_count: int) -> List[Image.Image]:
    return [_render_frame(base, i, frame_count, edges_px, nodes_px) for i in range(frame_count)]


def render_gif(layout: Layout, png_path: Path, out_path: Path, png_scale: float = 2.0) -> dict:
    base, scale = _prepare_base(layout, png_path, png_scale)
    edges_px = _animated_edges_px(layout, scale)
    nodes_px = _emphasis_nodes_px(layout, scale)
    duration_ms = round(1000 / GIF_FPS)

    frame_count = GIF_FRAMES
    frames = _build_frames(base, edges_px, nodes_px, frame_count)
    frames[0].save(out_path, save_all=True, append_images=frames[1:], duration=duration_ms, loop=0, optimize=False)

    if out_path.stat().st_size > GIF_MAX_BYTES:
        frame_count = GIF_FRAMES_FALLBACK
        frames = _build_frames(base, edges_px, nodes_px, frame_count)
        frames[0].save(out_path, save_all=True, append_images=frames[1:], duration=duration_ms, loop=0, optimize=False)

    return {"path": str(out_path), "frames": frame_count, "fps": GIF_FPS, "width": base.width, "height": base.height}
