"""FR-D1 · Swimlane process-diagram renderer (business_arch/product_arch stay
on the vendored arch-diagram kernel; `process_swimlane` uses this new,
independent module).

Every module in this package is named with an `sw_` prefix (`sw_layout.py`,
`sw_routing.py`, `sw_svggen.py`, `sw_validate.py`) specifically so its bare
module name never collides with the vendored `backend/vendor/arch_diagram/`
kernel's own flat modules (`layout.py`, `routing.py`, `svggen.py`,
`validate.py`) — `render_swimlane.py` (this package's own CLI entry, run as
a subprocess exactly like `render_arch.py`) puts the vendor directory on
`sys.path` so it can import the vendored text-measurement primitives
(`Measurer`, `fit_text_block`, `line_height`) and generic edge-routing
geometry primitives (`bounds_overlap`, `segment_crosses`, `label_bounds`,
`label_width`) *by reference* (no copy-pasted logic) while still being able
to unambiguously `import sw_layout` etc. for its own sibling modules,
regardless of sys.path ordering.
"""
