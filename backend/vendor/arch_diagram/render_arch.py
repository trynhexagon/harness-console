#!/usr/bin/env python3
# --- vendored ---
# Vendored from ~/.claude/skills/arch-diagram/scripts/render_arch.py on 2026-07-12 for Hermes
# Console FR-A5 服务化适配（本次迭代 M2）。渲染/布局/路由/校验逻辑与上游 skill
# 保持一致，不在这里发散改动——需要改动请先改上游 skill，再重新执行本次 vendor
# 操作（整份复制 + 重加这段头注释）。运行方式固定为子进程
# (`python3 backend/vendor/arch_diagram/render_arch.py ...`)，不 import 进主进程，
# 因为这些模块用的是 flat `import layout` 风格，只有脚本自身作为 __main__ 执行、
# 该目录被解释器自动加入 sys.path[0] 时才解析得到。
# --- end vendored header ---
"""arch-diagram entry point: spec JSON -> layered architecture SVG/PNG, with an
optional --animate svg|gif overlay and a --check geometry/contrast/output contract.

    python3 render_arch.py --spec x.json --outdir out --basename name \
        [--animate none|svg|gif] [--check] [--png-scale 2]
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

import animate
import svggen
import validate
from layout import compute_layout
from routing import route_edges


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--outdir", required=True, type=Path)
    parser.add_argument("--basename", required=True)
    parser.add_argument("--animate", choices=("none", "svg", "gif"), default="none")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--png-scale", type=float, default=2.0)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    args.outdir.mkdir(parents=True, exist_ok=True)

    layout = compute_layout(spec)
    route_edges(layout)

    svg_path = args.outdir / f"{args.basename}.svg"
    svg_path.write_text(svggen.render_svg(layout, animate=False), encoding="utf-8")

    png_path = args.outdir / f"{args.basename}.png"
    animate.export_png(svg_path, png_path, scale=args.png_scale)

    result = {"svg": str(svg_path), "png": str(png_path)}
    gif_path = None

    if args.animate == "svg":
        anim_svg_path = args.outdir / f"{args.basename}-anim.svg"
        anim_svg_path.write_text(svggen.render_svg(layout, animate=True), encoding="utf-8")
        result["anim_svg"] = str(anim_svg_path)
    elif args.animate == "gif":
        gif_path = args.outdir / f"{args.basename}.gif"
        result["gif_meta"] = animate.render_gif(layout, png_path, gif_path, png_scale=args.png_scale)
        result["gif"] = str(gif_path)

    if args.check:
        report = validate.run_checks(spec, layout, svg_path, png_path, args.png_scale, args.animate, gif_path)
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
