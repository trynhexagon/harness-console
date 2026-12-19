"""宣传动画 spec 的**纯数据 + schema 预校验**单一真相源。

刻意做成零依赖（只用 stdlib），所以两个进程都能安全 import 同一份文件：

* 主进程（`backend/promo_service.py`）以普通子包 import
  `from .promo_motion import pm_spec`，用 `validate_spec`（渲染前的廉价结构
  预检，等价 `swimlane_spec_schema.validate_spec` 之于泳道）与 `CANNED_SPEC`
  （fake 模式固定样例）。
* 子进程（`pm_svggen`/`pm_validate`，flat `import pm_spec`）用 `STYLES` 配色、
  `contrast_ratio` 与同一份 `validate_spec`（作为 `--check` 的第一项）。

单一真相源避免了泳道那种「schema 在 backend/ 顶层、几何在包内」的双份常量漂移
——本模块无 flat 兄弟依赖，故不必像 `swimlane_spec_schema` 那样被迫拆出包外。
"""
from __future__ import annotations

from typing import Any

# --- 画布与时间常量（1280×720，Doc E §6 FR-E1b）--------------------------
WIDTH = 1280.0
HEIGHT = 720.0
MARGIN_X = 96.0           # 内容左右安全边距 → 内容可用宽度
CONTENT_W = WIDTH - 2 * MARGIN_X
FADE_S = 0.5              # 每个场景淡入/淡出时长（秒）

SCENE_KINDS = ("title", "typewriter", "features", "stats", "cta")
STYLE_NAMES = ("tech", "minimal", "energetic")

SCENE_MIN = 3            # 场景数下限
SCENE_MAX = 8            # 场景数上限
DUR_MIN_S = 2.0         # 单场时长下限
DUR_MAX_S = 15.0        # 单场时长上限
TOTAL_MAX_S = 60.0      # 总时长上限
MAX_LINES = 6           # 单场 lines 上限（features/typewriter/stats 逐条渲染）

CONTRAST_MIN = 4.5       # 文字 vs 底 对比度下限（WCAG AA 正文近似）

# --- 三套配色（style 映射，Doc E §6：tech=深底青 / minimal=浅底墨字 /
#     energetic=深底橙紫）。text/sub 为正文色（须过对比度闸），accent/accent2
#     用于横条/下划线/脉冲等强调元素。-----------------------------------------
STYLES: dict[str, dict[str, str]] = {
    "tech": {
        "bg": "#0b1020", "panel": "#141d33", "text": "#e6edf3", "sub": "#9fb3c8",
        "accent": "#22d3ee", "accent2": "#38bdf8", "track": "#20304d",
    },
    "minimal": {
        "bg": "#f6f7f9", "panel": "#ffffff", "text": "#111827", "sub": "#4b5563",
        "accent": "#2563eb", "accent2": "#1d4ed8", "track": "#e5e7eb",
    },
    "energetic": {
        "bg": "#17121f", "panel": "#241a33", "text": "#f5f3ff", "sub": "#c9b8f5",
        "accent": "#fb923c", "accent2": "#a78bfa", "track": "#3a2c4d",
    },
}


def style_tokens(style_name: str) -> dict[str, str]:
    return STYLES.get(style_name, STYLES["tech"])


# --- 对比度（WCAG 相对亮度，与 vendored validate.contrast_ratio 同口径）-----

def _srgb_channel(c: float) -> float:
    c = c / 255.0
    return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4


def relative_luminance(hex_color: str) -> float:
    v = hex_color.lstrip("#")
    if len(v) == 3:
        v = "".join(ch * 2 for ch in v)
    r, g, b = (int(v[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * _srgb_channel(r) + 0.7152 * _srgb_channel(g) + 0.0722 * _srgb_channel(b)


def contrast_ratio(fg_hex: str, bg_hex: str) -> float:
    l1, l2 = relative_luminance(fg_hex), relative_luminance(bg_hex)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


# --- 结构预校验（渲染前的廉价 in-process 闸；几何/越界/对比度的深检是
#     pm_validate 的活）----------------------------------------------------

def validate_spec(spec: Any) -> list[str]:
    """返回人读问题清单（中文，直接喂回 LLM 当重试反馈）；空 = 通过。

    只做结构层（字段/枚举/计数/时长），不做几何。与 `pm_validate.run_checks`
    的第一项复用同一函数，保证「预检」与「渲染闸」口径一致。"""
    problems: list[str] = []
    if not isinstance(spec, dict):
        return ["spec 必须是一个 JSON object"]

    if not spec.get("title") or not isinstance(spec["title"], str):
        problems.append("缺少必填字段 title（非空字符串）")

    style = spec.get("style")
    if style not in STYLE_NAMES:
        problems.append(f"style 取值非法：{style!r}，只能是 {list(STYLE_NAMES)} 之一")

    scenes = spec.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        problems.append("缺少必填字段 scenes（非空数组）")
        return problems

    if not (SCENE_MIN <= len(scenes) <= SCENE_MAX):
        problems.append(f"场景数应为 {SCENE_MIN}-{SCENE_MAX} 个（当前 {len(scenes)} 个）")

    total = 0.0
    for i, sc in enumerate(scenes):
        if not isinstance(sc, dict):
            problems.append(f"scenes[{i}] 必须是 object")
            continue
        kind = sc.get("kind")
        if kind not in SCENE_KINDS:
            problems.append(f"scenes[{i}] kind 取值非法：{kind!r}，只能是 {list(SCENE_KINDS)} 之一")
        if not sc.get("heading") or not isinstance(sc["heading"], str):
            problems.append(f"scenes[{i}]（kind={kind!r}）缺少必填字段 heading（非空字符串）")
        dur = sc.get("duration_s")
        if not isinstance(dur, (int, float)) or isinstance(dur, bool):
            problems.append(f"scenes[{i}] duration_s 必须是数字（当前 {dur!r}）")
        else:
            total += float(dur)
            if not (DUR_MIN_S <= dur <= DUR_MAX_S):
                problems.append(f"scenes[{i}] duration_s 应在 {DUR_MIN_S}-{DUR_MAX_S}s（当前 {dur}s）")
        lines = sc.get("lines")
        if lines is not None:
            if not isinstance(lines, list):
                problems.append(f"scenes[{i}] lines 必须是字符串数组")
            elif len(lines) > MAX_LINES:
                problems.append(f"scenes[{i}] lines 过多（{len(lines)} 条，上限 {MAX_LINES}）")
            elif any(not isinstance(x, str) for x in lines):
                problems.append(f"scenes[{i}] lines 每项必须是字符串")

    if total > TOTAL_MAX_S:
        problems.append(f"场景总时长 {total:.1f}s 超过上限 {TOTAL_MAX_S}s")

    return problems


# --- fake 模式固定样例（5 场景，含全部 5 种 kind）-------------------------
# stats 场景的 lines 采用「标签｜NN%」轻约定：竖线后若是可解析百分比，横条按
# 该比例生长；否则整条填满。见 pm_layout.parse_stat_line。
CANNED_SPEC: dict[str, Any] = {
    "title": "一句话，生成结构化需求",
    "style": "tech",
    "scenes": [
        {
            "kind": "title",
            "heading": "一句话，生成结构化需求",
            "lines": ["Harness Console · 从想法到需求文档"],
            "duration_s": 5,
            "accent_note": "深底青调，标题淡入上滑",
        },
        {
            "kind": "typewriter",
            "heading": "输入产品想法",
            "lines": ["需求分析 → PRD → 原型 → 宣传方案", "四段自动生成，逐字展开"],
            "duration_s": 8,
        },
        {
            "kind": "features",
            "heading": "它替你做完",
            "lines": ["结构化需求分析", "带验收标准的 PRD", "可交互原型描述", "可落地宣传方案"],
            "duration_s": 10,
        },
        {
            "kind": "stats",
            "heading": "效率对比",
            "lines": ["人工整理｜100%", "Harness 生成｜7%", "首 token 时延｜不变差"],
            "duration_s": 8,
            "accent_note": "横条生长，复用 ProgressBar 语义",
        },
        {
            "kind": "cta",
            "heading": "30 分钟的活，2 分钟搞定",
            "lines": ["立即试用 Harness Console"],
            "duration_s": 5,
            "accent_note": "脉冲强调",
        },
    ],
}
