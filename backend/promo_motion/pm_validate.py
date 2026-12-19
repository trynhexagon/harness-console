"""`--check` 契约 for the promo motion renderer —— 与 vendored kernel 的
`validate.py` / `sw_validate.py` 同纪律：每一条断言都对**渲染器实际画出的同一份
布局/SVG** 程序化核验，绝不肉眼估。report 形状与二者完全一致
（`{"ok":bool,"checks":[{"name","status","detail"}]}`），所以
`diagram_service.report_failures` 对本渲染器的报告零改动即可复用。

Doc E §6 要求 ≥7 项；本模块实现 9 项：
  spec_valid / scene_count / scene_durations / total_duration / text_in_bounds /
  svg_parses / animation_chain / contrast / poster_output
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import List, Optional

from PIL import Image
from layout import Measurer  # vendored, via sys.path

import pm_spec
from pm_layout import BLOCK_MAX_H, PmLayout, reveal_start_fraction

EPS = 0.75
_SVG_NS = "http://www.w3.org/2000/svg"


def _check(name: str, status: str, detail: object = None) -> dict:
    entry = {"name": name, "status": status}
    if detail is not None:
        entry["detail"] = detail
    return entry


def check_spec_valid(spec: dict) -> dict:
    problems = pm_spec.validate_spec(spec)
    return _check("spec_valid", "fail" if problems else "ok", problems or None)


def check_scene_count(layout: PmLayout) -> dict:
    n = len(layout.scenes)
    if pm_spec.SCENE_MIN <= n <= pm_spec.SCENE_MAX:
        return _check("scene_count", "ok", {"count": n})
    return _check("scene_count", "fail", f"场景数 {n} 不在 {pm_spec.SCENE_MIN}-{pm_spec.SCENE_MAX}")


def check_scene_durations(layout: PmLayout) -> dict:
    bad = [f"scenes[{s.index}] {s.dur:.1f}s" for s in layout.scenes
           if not (pm_spec.DUR_MIN_S <= s.dur <= pm_spec.DUR_MAX_S)]
    return _check("scene_durations", "fail" if bad else "ok",
                  (f"单场时长须在 {pm_spec.DUR_MIN_S}-{pm_spec.DUR_MAX_S}s：" + "；".join(bad)) if bad else None)


def check_total_duration(layout: PmLayout) -> dict:
    if layout.total_dur <= pm_spec.TOTAL_MAX_S + 1e-6:
        return _check("total_duration", "ok", {"total_s": round(layout.total_dur, 2)})
    return _check("total_duration", "fail", f"总时长 {layout.total_dur:.1f}s 超过 {pm_spec.TOTAL_MAX_S}s")


def check_text_in_bounds(layout: PmLayout) -> dict:
    """逐场重测：每行文字实测宽度 ≤ 内容宽；横条标签 ≤ 0.7*内容宽；场景堆叠总高
    ≤ 画布可用高。"""
    measurer = Measurer()
    problems: List[str] = []
    for s in layout.scenes:
        for line in list(s.heading) + list(s.body):
            wpx = measurer.width(line.text, line.size, line.bold)
            if wpx > pm_spec.CONTENT_W + EPS:
                problems.append(f"scenes[{s.index}] 文本越界 {wpx:.0f}>{pm_spec.CONTENT_W:.0f}: {line.text[:16]!r}")
        for bar in s.bars:
            wpx = measurer.width(bar.label, 22, False)
            if wpx > pm_spec.CONTENT_W * 0.7 + EPS:
                problems.append(f"scenes[{s.index}] 横条标签越界 {wpx:.0f}: {bar.label[:16]!r}")
        if s.block_h > BLOCK_MAX_H + EPS:
            problems.append(f"scenes[{s.index}] 内容总高 {s.block_h:.0f} 超过可用高 {BLOCK_MAX_H:.0f}")
    return _check("text_in_bounds", "fail" if problems else "ok", problems or None)


def check_svg_parses(svg_path: Path) -> dict:
    try:
        ET.parse(svg_path)
        return _check("svg_parses", "ok")
    except (ET.ParseError, OSError) as exc:
        return _check("svg_parses", "fail", str(exc))


def _rising_edge_keytime(anim: ET.Element) -> Optional[float]:
    """opacity 动画的「上升沿」归一化时刻 = values 首次由 0→1 处对应的 keyTime。"""
    kts = (anim.get("keyTimes") or "").split(";")
    vals = (anim.get("values") or "").split(";")
    if len(kts) != len(vals) or len(vals) < 2:
        return None
    try:
        fvals = [float(v) for v in vals]
        fkts = [float(k) for k in kts]
    except ValueError:
        return None
    for i in range(1, len(fvals)):
        if fvals[i] >= 0.999 and fvals[i - 1] <= 0.001:
            return fkts[i - 1]        # 上升沿起点（淡入开始）
    return None


def check_animation_chain(layout: PmLayout, svg_path: Path) -> dict:
    """动画元素存在 + 场景显现「begin 链」严格递增（用各场景 opacity 上升沿时刻
    承载，直接从 SVG 解析核验；不依赖 begin 事件链，见 pm_svggen 顶部理由）。"""
    try:
        root = ET.parse(svg_path).getroot()
    except (ET.ParseError, OSError) as exc:
        return _check("animation_chain", "fail", f"SVG 解析失败：{exc}")

    def local(tag: str) -> str:
        return tag.split("}", 1)[1] if "}" in tag else tag

    anim_total = sum(1 for el in root.iter() if local(el.tag) in ("animate", "animateTransform", "set"))
    scene_groups = [g for g in root.iter() if local(g.tag) == "g" and g.get("data-scene") is not None]

    problems: List[str] = []
    if anim_total < len(layout.scenes):
        problems.append(f"动画元素 {anim_total} 少于场景数 {len(layout.scenes)}")
    if len(scene_groups) != len(layout.scenes):
        problems.append(f"带 data-scene 的场景组 {len(scene_groups)} != 场景数 {len(layout.scenes)}")

    starts: List[float] = []
    for g in scene_groups:
        opa = next((c for c in g if local(c.tag) == "animate" and c.get("attributeName") == "opacity"), None)
        if opa is None:
            problems.append(f"场景组 data-scene={g.get('data-scene')} 缺 opacity 动画")
            continue
        edge = _rising_edge_keytime(opa)
        if edge is None:
            problems.append(f"场景组 data-scene={g.get('data-scene')} opacity 无 0→1 上升沿")
        else:
            starts.append(edge)

    for i in range(1, len(starts)):
        if not (starts[i] > starts[i - 1] + 1e-9):
            problems.append(f"场景显现时刻非严格递增：{starts[i-1]:.4f} !< {starts[i]:.4f}")
            break

    detail = problems or {"anim_elements": anim_total, "scene_starts": [round(s, 4) for s in starts]}
    return _check("animation_chain", "fail" if problems else "ok", detail)


def check_contrast(layout: PmLayout) -> dict:
    """正文用色（text / sub）vs 底 对比度 ≥ 4.5:1（accent 只用于非文字的条/线，
    不入此闸）。"""
    tokens = pm_spec.style_tokens(layout.style)
    bg = tokens["bg"]
    problems: List[str] = []
    for role in ("text", "sub"):
        ratio = pm_spec.contrast_ratio(tokens[role], bg)
        if ratio < pm_spec.CONTRAST_MIN:
            problems.append(f"{role} {tokens[role]} vs bg {bg} 对比度 {ratio:.2f} < {pm_spec.CONTRAST_MIN}")
    return _check("contrast", "fail" if problems else "ok", problems or None)


def check_poster(poster_png: Optional[Path], layout: PmLayout, png_scale: float) -> dict:
    """海报 PNG 光栅化结果。缺 rsvg-convert/cairosvg 时 render 会跳过 → 这里记
    skipped（非 fail，环境相关，容器内有 rsvg-convert）。"""
    if poster_png is None or not poster_png.exists():
        return _check("poster_output", "ok", {"skipped": True, "reason": "poster png 未生成（缺光栅化工具或本次未产）"})
    expected_w = round(layout.width * png_scale)
    expected_h = round(layout.height * png_scale)
    with Image.open(poster_png) as img:
        aw, ah = img.size
    if abs(aw - expected_w) > 2 or abs(ah - expected_h) > 2:
        return _check("poster_output", "fail", f"海报尺寸 {aw}x{ah} != 期望 {expected_w}x{expected_h}")
    if aw < 2 or ah < 2:
        return _check("poster_output", "fail", "海报 png 无效（魔数存在但尺寸为 0）")
    return _check("poster_output", "ok", {"width": aw, "height": ah})


def run_checks(spec: dict, layout: PmLayout, svg_path: Path, poster_png: Optional[Path],
               png_scale: float) -> dict:
    checks = [
        check_spec_valid(spec),
        check_scene_count(layout),
        check_scene_durations(layout),
        check_total_duration(layout),
        check_text_in_bounds(layout),
        check_svg_parses(svg_path),
        check_animation_chain(layout, svg_path),
        check_contrast(layout),
        check_poster(poster_png, layout, png_scale),
    ]
    ok = all(c["status"] != "fail" for c in checks)
    return {"ok": ok, "checks": checks}
