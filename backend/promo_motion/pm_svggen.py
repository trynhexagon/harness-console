"""宣传动画 SVG 合成（单主时钟 SMIL + 首场静帧海报）。

**为什么用「单主时钟 + keyTimes 窗口」而不是 begin 链**（选实现最稳的一种并注明
理由，Doc E §6）：SMIL 的 `begin="prev.end"` 事件链在不同渲染器（浏览器 vs
rsvg vs cairosvg）对 `indefinite` 循环与事件依赖的支持参差，链一旦断，后续场景
永不出现。改为**所有动画共享一个 `dur=总时长 repeatCount="indefinite"` 的时钟**，
用 `keyTimes` 在这条时钟上为每个场景「切」出它的显隐窗口——没有跨元素事件依赖、
天然无限循环、且严格同步。场景显现顺序（「begin 链」）由各场景 opacity 关键帧的
上升沿时刻承载，`pm_validate` 直接从 SVG 解析这些时刻核其严格递增。

逐字显现（typewriter）用**从左到右的 clip 擦除**实现：per-char `<set>` 链在
非浏览器渲染器里最脆，clip 宽度动画是其稳定等价物（视觉上就是逐字敲出）。

海报（poster_index）= 只画该场景、全不透明、无任何 SMIL —— 供 rsvg-convert
光栅化成首场静帧 PNG。
"""
from __future__ import annotations

from typing import List, Optional
from xml.sax.saxutils import escape as _escape

from layout import line_height  # vendored, via sys.path

import pm_spec
from pm_layout import PmLayout, PmScene, TextLine, scene_opacity_keyframes

V_MARGIN = 72.0
_STAGGER = 0.28          # 逐条/逐字入场错峰（秒）
_HEAD_BODY_GAP = 30.0
_LINE_GAP = 14.0
_BAR_H = 26.0
_BAR_GAP = 20.0


def esc(text) -> str:
    return _escape(str(text))


def _fmt(x: float) -> str:
    return f"{x:.4f}".rstrip("0").rstrip(".")


def _kt(keytimes: List[float]) -> str:
    return ";".join(_fmt(k) for k in keytimes)


def _vals(values) -> str:
    return ";".join(str(v) for v in values)


def _win_keytimes(w0: float, w1: float, total: float) -> List[float]:
    """把绝对秒窗 [w0,w1] 映射为 dur=total 时钟上的 4 段 keyTimes（0;k1;k2;1），
    保证 0<k1<k2<1 严格递增。"""
    T = total if total > 0 else 1.0
    k1 = max(1e-4, min(w0 / T, 1 - 2e-4))
    k2 = min(1 - 1e-4, max(k1 + 1e-4, w1 / T))
    return [0.0, k1, k2, 1.0]


def _text(x: float, baseline: float, line: TextLine, fill: str, anchor: str) -> str:
    weight = 700 if line.bold else 500
    return (f'    <text x="{_fmt(x)}" y="{_fmt(baseline)}" text-anchor="{anchor}" '
            f'font-size="{line.size}" font-weight="{weight}" fill="{fill}">{esc(line.text)}</text>')


def _scene_active_window(scene: PmScene) -> tuple:
    """场景「内容入场」可用窗口（去掉首尾淡入淡出）。"""
    w0 = scene.t_start + pm_spec.FADE_S
    w1 = max(w0 + 0.5, scene.t_end - pm_spec.FADE_S)
    return w0, w1


def _render_scene_body(scene: PmScene, tokens: dict, total: float, animate: bool) -> List[str]:
    """场景内文本/横条的绘制 + （animate 时）各自 windowed 内部动效。返回 SVG 行。
    垂直居中堆叠：heading → gap → body/bars。"""
    parts: List[str] = []
    centered = scene.kind in ("title", "cta")
    anchor = "middle" if centered else "start"
    x = pm_spec.WIDTH / 2 if centered else pm_spec.MARGIN_X

    start_y = (pm_spec.HEIGHT - scene.block_h) / 2
    y = start_y
    w0, w1 = _scene_active_window(scene)

    # --- heading（title=淡入上滑；其余=直接随场景淡入）---
    head_lines_svg: List[str] = []
    for line in scene.heading:
        y += line_height(line.size)
        baseline = y - line_height(line.size) * 0.28
        head_lines_svg.append(_text(x, baseline, line, tokens["text"], anchor))
    if animate and scene.kind == "title":
        # 上滑：group translateY 26→0，窗口 [t_start, t_start+FADE+0.4]
        kt = _win_keytimes(scene.t_start, scene.t_start + pm_spec.FADE_S + 0.4, total)
        parts.append('    <g>')
        parts.append(f'      <animateTransform attributeName="transform" type="translate" '
                     f'dur="{_fmt(total)}s" repeatCount="indefinite" calcMode="spline" '
                     f'keySplines="0.2 0.7 0.3 1;0 0 1 1;0 0 1 1" '
                     f'keyTimes="{_kt(kt)}" values="0 26;0 26;0 0;0 0"/>')
        parts.extend("  " + s for s in head_lines_svg)
        parts.append('    </g>')
    else:
        parts.extend(head_lines_svg)

    if scene.body or scene.bars:
        y += _HEAD_BODY_GAP

    # --- body（typewriter=clip 擦除；features=逐条左滑；title/cta=随场景淡入）---
    if scene.kind == "stats":
        bar_w_full = pm_spec.CONTENT_W
        for j, bar in enumerate(scene.bars):
            top = y
            label_line = TextLine(text=bar.label, size=22, bold=False)
            parts.append(_text(pm_spec.MARGIN_X, top + 16, label_line, tokens["sub"], "start"))
            # 值（条尾）—— 用 text 主色保证对比度达标（accent 只用于非文字的条/线）
            if bar.value_text:
                val_line = TextLine(text=bar.value_text, size=20, bold=True)
                parts.append(_text(pm_spec.MARGIN_X + bar_w_full, top + 16, val_line, tokens["text"], "end"))
            bar_y = top + 24
            parts.append(f'    <rect x="{_fmt(pm_spec.MARGIN_X)}" y="{_fmt(bar_y)}" '
                         f'width="{_fmt(bar_w_full)}" height="10" rx="5" fill="{tokens["track"]}"/>')
            fill_w = max(6.0, bar_w_full * bar.fraction)
            fill_rect = (f'    <rect x="{_fmt(pm_spec.MARGIN_X)}" y="{_fmt(bar_y)}" height="10" rx="5" '
                         f'fill="{tokens["accent"]}"')
            if animate:
                gw0 = w0 + j * _STAGGER
                gw1 = min(w1, gw0 + 0.9)
                kt = _win_keytimes(gw0, gw1, total)
                parts.append(fill_rect + ' width="0">')
                parts.append(f'      <animate attributeName="width" dur="{_fmt(total)}s" '
                             f'repeatCount="indefinite" calcMode="spline" '
                             f'keySplines="0.2 0.8 0.2 1;0 0 1 1;0 0 1 1" '
                             f'keyTimes="{_kt(kt)}" values="0;0;{_fmt(fill_w)};{_fmt(fill_w)}"/>')
                parts.append('    </rect>')
            else:
                parts.append(fill_rect + f' width="{_fmt(fill_w)}"/>')
            y = bar_y + 10 + _BAR_GAP
    elif scene.kind == "typewriter":
        for j, line in enumerate(scene.body):
            y += line_height(line.size)
            baseline = y - line_height(line.size) * 0.28
            if animate:
                clip_id = f"pmwipe-{scene.index}-{j}"
                gw0 = w0 + j * (_STAGGER * 1.6)
                gw1 = min(w1, gw0 + 1.1)
                kt = _win_keytimes(gw0, gw1, total)
                parts.append(f'    <clipPath id="{clip_id}"><rect x="{_fmt(pm_spec.MARGIN_X)}" '
                             f'y="{_fmt(y - line_height(line.size))}" height="{_fmt(line_height(line.size) + 6)}" width="0">')
                parts.append(f'      <animate attributeName="width" dur="{_fmt(total)}s" '
                             f'repeatCount="indefinite" calcMode="linear" '
                             f'keyTimes="{_kt(kt)}" values="0;0;{_fmt(pm_spec.CONTENT_W)};{_fmt(pm_spec.CONTENT_W)}"/>')
                parts.append('    </rect></clipPath>')
                parts.append(f'    <g clip-path="url(#{clip_id})">')
                parts.append("  " + _text(pm_spec.MARGIN_X, baseline, line, tokens["text"], "start"))
                parts.append('    </g>')
            else:
                parts.append(_text(pm_spec.MARGIN_X, baseline, line, tokens["text"], "start"))
            y += _LINE_GAP
    else:  # title / cta / features
        for j, line in enumerate(scene.body):
            y += line_height(line.size)
            baseline = y - line_height(line.size) * 0.28
            fill = tokens["sub"] if scene.kind in ("title", "cta") else tokens["text"]
            if animate and scene.kind == "features":
                kt = _win_keytimes(w0 + j * _STAGGER, min(w1, w0 + j * _STAGGER + 0.6), total)
                parts.append('    <g>')
                parts.append(f'      <animateTransform attributeName="transform" type="translate" '
                             f'dur="{_fmt(total)}s" repeatCount="indefinite" calcMode="spline" '
                             f'keySplines="0.2 0.7 0.3 1;0 0 1 1;0 0 1 1" '
                             f'keyTimes="{_kt(kt)}" values="-46 0;-46 0;0 0;0 0"/>')
                # 项目符号
                parts.append(f'      <circle cx="{_fmt(pm_spec.MARGIN_X - 22)}" cy="{_fmt(baseline - line.size*0.32)}" '
                             f'r="5" fill="{tokens["accent"]}"/>')
                parts.append("  " + _text(pm_spec.MARGIN_X, baseline, line, fill, "start"))
                parts.append('    </g>')
            else:
                if scene.kind == "features":
                    parts.append(f'    <circle cx="{_fmt(pm_spec.MARGIN_X - 22)}" cy="{_fmt(baseline - line.size*0.32)}" '
                                 f'r="5" fill="{tokens["accent"]}"/>')
                parts.append(_text(x, baseline, line, fill, anchor))
            y += _LINE_GAP

    # --- cta 脉冲强调：标题下方一根脉冲下划线 ---
    if scene.kind == "cta":
        underline_y = start_y + sum(line_height(l.size) for l in scene.heading) + 10
        uw = pm_spec.CONTENT_W * 0.36
        ux = pm_spec.WIDTH / 2 - uw / 2
        pulse = (f'    <rect x="{_fmt(ux)}" y="{_fmt(underline_y)}" width="{_fmt(uw)}" height="6" rx="3" '
                 f'fill="{tokens["accent"]}"')
        if animate:
            parts.append(pulse + ' opacity="1">')
            parts.append(f'      <animate attributeName="opacity" dur="1.2s" repeatCount="indefinite" '
                         f'values="1;0.35;1" keyTimes="0;0.5;1" calcMode="spline" '
                         f'keySplines="0.4 0 0.6 1;0.4 0 0.6 1"/>')
            parts.append('    </rect>')
        else:
            parts.append(pulse + '/>')

    return parts


def _render_scene(scene: PmScene, tokens: dict, total: float, animate: bool) -> str:
    body = _render_scene_body(scene, tokens, total, animate)
    if not animate:
        return "\n".join(['  <g class="pm-scene">'] + body + ['  </g>'])
    keytimes, values = scene_opacity_keyframes(scene, total)
    opa = (f'    <animate attributeName="opacity" dur="{_fmt(total)}s" repeatCount="indefinite" '
           f'calcMode="linear" keyTimes="{_kt(keytimes)}" values="{_vals(values)}"/>')
    head = f'  <g class="pm-scene" data-scene="{scene.index}" opacity="0">'
    return "\n".join([head, opa] + body + ['  </g>'])


def render_svg(layout: PmLayout, animate: bool = True, poster_index: Optional[int] = None) -> str:
    tokens = pm_spec.style_tokens(layout.style)
    w, h = layout.width, layout.height
    total = layout.total_dur

    parts = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_fmt(w)} {_fmt(h)}" '
        f'width="{w:.0f}" height="{h:.0f}">',
        f'  <rect width="{_fmt(w)}" height="{_fmt(h)}" fill="{tokens["bg"]}"/>',
        "  <g font-family=\"'PingFang SC','Hiragino Sans GB','Helvetica Neue',Arial,sans-serif\">",
    ]

    if poster_index is not None:
        # 海报：单场景、静态、全不透明
        scene = layout.scenes[poster_index]
        body = _render_scene_body(scene, tokens, total, animate=False)
        parts.append('  <g class="pm-scene">')
        parts.extend(body)
        parts.append('  </g>')
    else:
        for scene in layout.scenes:
            parts.append(_render_scene(scene, tokens, total, animate))

    parts.append("  </g>")
    parts.append("</svg>")
    return "\n".join(parts)
