"""FR-A2 MVP 档 — 打印友好 HTML 页：渲染后的文档 + `@media print` 内联样式
+ 屏显不打印的「打印 / 另存为 PDF」按钮（`window.print()`）。零后端重依赖
（只用 `markdown`，见 `md_render.py`），能最快上线；正式档见 `pdf_export.py`。
"""
from __future__ import annotations

from xml.sax.saxutils import escape as _esc

_PRINT_CSS = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body {
  margin: 0; background: #fbfbfa; color: #1a1a1a;
  font-family: -apple-system, "PingFang SC", "Microsoft YaHei", "Noto Sans CJK SC",
               "Heiti SC", system-ui, sans-serif;
  line-height: 1.7;
}
.print-bar {
  position: sticky; top: 0; z-index: 10;
  display: flex; align-items: center; gap: 12px;
  padding: 10px 24px; background: #111; color: #fff;
}
.print-bar .title { font-weight: 700; font-size: 13px; opacity: .85; }
.print-bar button {
  margin-left: auto; background: #1f5c3d; color: #fff; border: 0; border-radius: 8px;
  padding: 8px 18px; font: inherit; font-weight: 600; cursor: pointer;
}
.print-bar button:hover { opacity: .9; }
.doc { max-width: 860px; margin: 0 auto; padding: 36px 32px 64px; }
.doc h1 { font-size: 26px; border-bottom: 2px solid #111; padding-bottom: 10px; }
.doc h2 { font-size: 19px; margin-top: 32px; border-bottom: 1px solid #e2e2e2; padding-bottom: 6px; }
.doc h3 { font-size: 15px; margin-top: 20px; }
.doc table { border-collapse: collapse; width: 100%; margin: 14px 0; font-size: 13.5px; }
.doc th, .doc td { border: 1px solid #d8d8d8; padding: 6px 10px; text-align: left; vertical-align: top; }
.doc th { background: #f3f3f1; }
.doc pre { background: #f5f5f3; border-radius: 6px; padding: 12px 14px; overflow: auto; font-size: 12.5px; }
.doc code { font-family: "SF Mono", Menlo, Consolas, monospace; }
.doc blockquote { border-left: 3px solid #ccc; margin: 12px 0; padding: 2px 14px; color: #555; }
.doc a { color: #1f5c3d; }

@media print {
  .print-bar { display: none; }
  body { background: #fff; }
  .doc { max-width: none; padding: 0 6mm; }
  .doc h1, .doc h2, .doc h3 { break-after: avoid; }
  .doc table, .doc pre, .doc blockquote { break-inside: avoid; }
  .doc a { color: inherit; text-decoration: none; }
}
"""


def render_print_html(title: str, body_html: str) -> str:
    """`body_html` is trusted, server-rendered Markdown->HTML output
    (`md_render.render_markdown_html`) — not user-submitted at request time,
    so it is embedded as-is; only the `title` (used in two plain-text
    contexts: <title> and the on-screen bar) is escaped."""
    safe_title = _esc(title or "需求文档")
    return f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>{safe_title} · Harness Console</title>
<style>{_PRINT_CSS}</style>
</head>
<body>
<div class="print-bar">
  <span class="title">{safe_title}</span>
  <button onclick="window.print()">打印 / 另存为 PDF</button>
</div>
<article class="doc">
{body_html}
</article>
</body>
</html>"""
