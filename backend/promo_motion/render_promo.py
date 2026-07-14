#!/usr/bin/env python3
"""promo motion renderer entry point: spec JSON -> 可循环播放的宣传动画 SVG
（`{basename}.svg`）+ 首场静帧海报 PNG（`{basename}_poster.png`）+ `--check`
校验报告（`{basename}.report.json`）。

与 `render_swimlane.py` / `render_arch.py` 完全同构——**以子进程运行、绝不 import
进主进程**（`diagram_service.run_render` shell 出本脚本）。sys.path 手术同
`render_swimlane.py`：把 vendored kernel 目录插到最前，好让本包的
`pm_layout`/`pm_svggen`/`pm_validate` 能 `from layout import ...`（文本测量）与
`import animate`（PNG 光栅化 rsvg-convert→cairosvg），同时 `import pm_*` 稳定
解析到本包兄弟模块。

    python3 render_promo.py --spec x.json --outdir out --basename name [--check] [--png-scale 2]

海报 PNG 为**尽力而为**：缺 rsvg-convert/cairosvg 时跳过 png（不失败整个渲染），
在 report 的 poster_output 记 skipped——容器内装了 rsvg-convert。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

_HERE = os.path.dirname(os.path.abspath(__file__))
_VENDOR_DIR = os.path.abspath(os.path.join(_HERE, "..", "vendor", "arch_diagram"))
if _VENDOR_DIR not in sys.path:
    sys.path.insert(0, _VENDOR_DIR)

import animate  # vendored — PNG 光栅化（export_png），不用其动画部分
import pm_svggen
import pm_validate
from pm_layout import compute_layout


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--outdir", required=True, type=Path)
    parser.add_argument("--basename", required=True)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--png-scale", type=float, default=2.0)
    return parser.parse_args()


def _render_poster(layout, poster_svg_path: Path, poster_png_path: Path, scale: float):
    """尽力而为地产海报 PNG：写首场静帧 SVG → 光栅化。任何失败（缺工具/渲染错）
    都吞掉并返回 None，让整体渲染仍成功（poster 是可选产物）。"""
    try:
        poster_svg_path.write_text(
            pm_svggen.render_svg(layout, animate=False, poster_index=0), encoding="utf-8")
        animate.export_png(poster_svg_path, poster_png_path, scale=scale)
        return poster_png_path if poster_png_path.exists() else None
    except Exception:
        return None


def main() -> int:
    args = parse_args()
    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    args.outdir.mkdir(parents=True, exist_ok=True)

    layout = compute_layout(spec)

    svg_path = args.outdir / f"{args.basename}.svg"
    svg_path.write_text(pm_svggen.render_svg(layout, animate=True), encoding="utf-8")

    poster_svg_path = args.outdir / f"{args.basename}_poster.svg"
    poster_png_path = args.outdir / f"{args.basename}_poster.png"
    poster_result = _render_poster(layout, poster_svg_path, poster_png_path, args.png_scale)

    result = {"svg": str(svg_path), "poster_png": str(poster_result) if poster_result else None}

    if args.check:
        report = pm_validate.run_checks(spec, layout, svg_path, poster_result, args.png_scale)
        report_path = args.outdir / f"{args.basename}.report.json"
        report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
        result["report"] = str(report_path)
        result["check_ok"] = report["ok"]

    print(json.dumps(result, ensure_ascii=False, indent=2))
    if args.check and not result["check_ok"]:
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
