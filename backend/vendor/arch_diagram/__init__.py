"""backend/vendor/arch_diagram — vendored copy of the local `arch-diagram`
Claude Skill's rendering kernel (~/.claude/skills/arch-diagram/scripts/),
vendored 2026-07-12 for Hermes Console FR-A4/FR-A5 (Doc B M2).

Contents: animate.py / layout.py / render_arch.py / routing.py / svggen.py /
validate.py (byte-identical to upstream aside from a one-block provenance
comment inserted after each file's shebang line) + webapp-arch.json (the
skill's own example spec, reused here as the few-shot example baked into
diagram_service's planner prompt AND as the fixed fake-mode spec).

Do NOT `import` these modules into the main FastAPI process — they use flat,
non-relative imports (`import layout`, `from routing import ...`) that only
resolve when the containing directory is sys.path[0], which is only true
when `render_arch.py` itself is launched as a subprocess's __main__ entry
point (`python3 backend/vendor/arch_diagram/render_arch.py ...` — see
`backend/diagram_service.py`). This __init__.py exists only so the directory
is a proper package for tooling/packaging purposes; it is never imported by
application code either.

To refresh: re-copy the 6 .py files + webapp-arch.json from the upstream
skill, re-apply the provenance header block, bump the date above.
"""
