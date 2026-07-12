#!/usr/bin/env python3
"""swimlane renderer entry point: spec JSON -> business-process swimlane
SVG/PNG, with an optional `--animate svg` flow-dash overlay (self-implemented
CSS animation — see `sw_svggen.render_defs` — unlike arch-diagram's `--animate
svg/gif`, this renderer never calls into the vendored kernel's `animate.py`
for the animation itself, only for PNG export, per Doc D §2 决策记录) and a
`--check` geometry/output contract.

Run as a subprocess exactly like `backend/vendor/arch_diagram/render_arch.py`
(never imported into the main process — see `diagram_service.py`'s module
docstring for why): `backend/diagram_service.py` shells out to this script
the same way it shells out to `render_arch.py`.

    python3 render_swimlane.py --spec x.json --outdir out --basename name \
        [--animate none|svg] [--check] [--png-scale 2]

sys.path surgery: this script's own directory (`backend/swimlane/`) is
sys.path[0] by default (Python's standard behavior for a run-as-script
file) — inserting the vendored kernel's directory *ahead* of it below makes
`import layout` / `import routing` / `import svggen` / `import animate`
resolve to the **vendored** kernel (needed by this package's own
`sw_layout.py`/`sw_routing.py`/`sw_svggen.py`, which do exactly those
imports) while this script's own sibling modules stay reachable under their
distinct `sw_*` names — see the package `__init__.py` docstring for the full
naming-collision rationale.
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

import animate  # vendored — PNG export only (export_png), never the vendored --animate overlay
import sw_svggen
import sw_validate
from sw_layout import compute_layout
from sw_routing import route_edges


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--spec", required=True, type=Path)
    parser.add_argument("--outdir", required=True, type=Path)
    parser.add_argument("--basename", required=True)
    parser.add_argument("--animate", choices=("none", "svg"), default="none")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--png-scale", type=float, default=2.0)
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    spec = json.loads(args.spec.read_text(encoding="utf-8"))
    args.outdir.mkdir(parents=True, exist_ok=True)

    style = str(spec.get("style", "clean-light"))
    layout = compute_layout(spec)
    route_edges(layout)

    svg_path = args.outdir / f"{args.basename}.svg"
    svg_path.write_text(sw_svggen.render_svg(layout, animate=False, style=style), encoding="utf-8")

    png_path = args.outdir / f"{args.basename}.png"
    animate.export_png(svg_path, png_path, scale=args.png_scale)

    result = {"svg": str(svg_path), "png": str(png_path)}

    if args.animate == "svg":
        anim_svg_path = args.outdir / f"{args.basename}-anim.svg"
        anim_svg_path.write_text(sw_svggen.render_svg(layout, animate=True, style=style), encoding="utf-8")
        result["anim_svg"] = str(anim_svg_path)

    if args.check:
        report = sw_validate.run_checks(spec, layout, svg_path, png_path, args.png_scale)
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
