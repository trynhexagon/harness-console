"""Spec -> geometry + 时间链 for the promo motion renderer.

与 `sw_layout.py` 同位：把 spec 变成一份可被 `pm_svggen`（画）与 `pm_validate`
（逐项核）共同消费的确定性布局。文本一律经 vendored `layout.Measurer` 实测宽度
后换行/缩号（`fit_text_block`），杜绝「猜宽度→标签越界」——这正是 arch-diagram
内核存在的理由，这里按引用复用，不另造一套测量。

时间设计（**单主时钟 + keyTimes 窗口**，见 pm_svggen 顶部注释的稳定性理由）：
每个场景占据 [t_start, t_end)（累加 duration_s）；淡入淡出各 FADE_S。布局只负责
算出每个场景的时间窗与该窗内的文本几何，SMIL 的具体写法交给 pm_svggen。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import List, Tuple

# vendored（子进程 sys.path 已插入 backend/vendor/arch_diagram）——按引用复用
from layout import Measurer, fit_text_block, line_height  # type: ignore

from pm_spec import (  # flat import（子进程）
    CONTENT_W, FADE_S, HEIGHT, MARGIN_X, WIDTH,
)

V_MARGIN = 72.0          # 内容上下安全边距
BLOCK_MAX_H = HEIGHT - 2 * V_MARGIN

# 各 kind 的起始字号（fit_text_block 会按需逐级缩到 FLOOR_SIZE=11，只增行不裁字）
_HEADING_SIZE = {"title": 56, "typewriter": 36, "features": 36, "stats": 36, "cta": 48}
_BODY_SIZE = {"title": 24, "typewriter": 27, "features": 28, "stats": 22, "cta": 26}
_BAR_H = 26.0
_BAR_GAP = 20.0
_LINE_GAP = 14.0
_HEAD_BODY_GAP = 30.0


@dataclass
class TextLine:
    text: str
    size: int
    bold: bool


@dataclass
class StatBar:
    label: str
    fraction: float          # 0..1，横条生长目标
    value_text: str          # 条尾显示的原值（"7%" / "不变差" / ""）


@dataclass
class PmScene:
    index: int
    kind: str
    t_start: float
    t_end: float
    heading: List[TextLine]
    body: List[TextLine]
    bars: List[StatBar]
    accent_note: str
    block_h: float           # heading+body/bars 垂直堆叠总高（居中用 + 越界检查）

    @property
    def dur(self) -> float:
        return self.t_end - self.t_start


@dataclass
class PmLayout:
    title: str
    style: str
    width: float
    height: float
    total_dur: float
    scenes: List[PmScene] = field(default_factory=list)


_PCT_RE = re.compile(r"^(\d{1,3})(?:\.\d+)?%$")


def parse_stat_line(line: str) -> StatBar:
    """「标签｜值」轻约定：竖线（半角|或全角｜）后若是可解析百分比 → 横条按该比例
    生长、条尾标该百分比；否则整条填满、条尾标原文（如「不变差」）。无竖线 → 整条
    填满、无条尾值。"""
    parts = re.split(r"[｜|]", line, maxsplit=1)
    label = parts[0].strip()
    if len(parts) == 1:
        return StatBar(label=label, fraction=1.0, value_text="")
    raw = parts[1].strip()
    m = _PCT_RE.match(raw)
    if m:
        frac = max(0.0, min(1.0, int(m.group(1)) / 100.0))
        return StatBar(label=label, fraction=frac, value_text=raw)
    return StatBar(label=label, fraction=1.0, value_text=raw)


def _fit_lines(measurer: Measurer, texts: List[str], size: int, bold: bool, max_w: float) -> List[TextLine]:
    out: List[TextLine] = []
    for t in texts:
        if not t:
            continue
        ft = fit_text_block(measurer, t, bold, size, max_w)
        for ln in ft.lines:
            out.append(TextLine(text=ln, size=ft.size, bold=bold))
    return out


def _scene_block_height(scene_kind: str, heading: List[TextLine], body: List[TextLine],
                        bars: List[StatBar]) -> float:
    h = sum(line_height(l.size) for l in heading)
    if body or bars:
        h += _HEAD_BODY_GAP
    if bars:
        h += len(bars) * _BAR_H + (len(bars) - 1) * _BAR_GAP if bars else 0.0
    else:
        h += sum(line_height(l.size) for l in body)
        h += max(0, len(body) - 1) * _LINE_GAP
    return h


def compute_layout(spec: dict) -> PmLayout:
    measurer = Measurer()
    style = str(spec.get("style", "tech"))
    scenes_spec = spec.get("scenes", []) or []
    content_w = CONTENT_W

    scenes: List[PmScene] = []
    cursor = 0.0
    for i, sc in enumerate(scenes_spec):
        kind = str(sc.get("kind", "title"))
        dur = float(sc.get("duration_s", 4) or 4)
        t_start = cursor
        t_end = cursor + dur
        cursor = t_end

        head_size = _HEADING_SIZE.get(kind, 36)
        body_size = _BODY_SIZE.get(kind, 24)
        heading = _fit_lines(measurer, [str(sc.get("heading", ""))], head_size, True, content_w)

        raw_lines = [str(x) for x in (sc.get("lines") or [])]
        bars: List[StatBar] = []
        body: List[TextLine] = []
        if kind == "stats":
            for ln in raw_lines:
                bar = parse_stat_line(ln)
                # 标签实测：确保标签 + 条尾值不越内容宽（条本身占满 content_w）
                fit = fit_text_block(measurer, bar.label, False, body_size, content_w * 0.7)
                bar.label = fit.lines[0] if fit.lines else bar.label
                bars.append(bar)
        else:
            body = _fit_lines(measurer, raw_lines, body_size, False, content_w)

        block_h = _scene_block_height(kind, heading, body, bars)
        scenes.append(PmScene(
            index=i, kind=kind, t_start=t_start, t_end=t_end,
            heading=heading, body=body, bars=bars,
            accent_note=str(sc.get("accent_note", "")), block_h=block_h,
        ))

    return PmLayout(
        title=str(spec.get("title", "")), style=style,
        width=WIDTH, height=HEIGHT, total_dur=cursor, scenes=scenes,
    )


# 供 pm_svggen / pm_validate 共用的 opacity 关键帧构造（单主时钟 dur=T）。
# 返回 (keyTimes:list[float], values:list[float])，keyTimes 严格递增、首0末1。
def scene_opacity_keyframes(scene: PmScene, total: float) -> Tuple[List[float], List[float]]:
    T = total if total > 0 else 1.0
    a = scene.t_start / T
    b = min((scene.t_start + FADE_S) / T, 1.0)
    d = scene.t_end / T
    c = max(b, (scene.t_end - FADE_S) / T)
    pts: List[Tuple[float, float]] = [(0.0, 0.0)]
    for k, v in ((a, 0.0), (b, 1.0), (c, 1.0), (d, 0.0), (1.0, 0.0)):
        if k <= pts[-1][0]:            # 去重/保序：合并到同一关键时刻取后值
            pts[-1] = (pts[-1][0], v if k >= pts[-1][0] else pts[-1][1])
            continue
        pts.append((round(k, 5), v))
    if pts[-1][0] < 1.0:
        pts.append((1.0, pts[-1][1]))
    keytimes = [p[0] for p in pts]
    values = [p[1] for p in pts]
    return keytimes, values


def reveal_start_fraction(scene: PmScene, total: float) -> float:
    """该场景「开始显现」的归一化时刻（= 淡入起点 a）——「begin 链严格递增」检查
    的判定量（场景可见顺序）。"""
    T = total if total > 0 else 1.0
    return scene.t_start / T
