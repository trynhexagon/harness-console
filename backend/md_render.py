"""Markdown -> HTML rendering shared by the print view (FR-A2 MVP 档) and
the server-side PDF export (FR-A2 正式档) — same HTML body feeds both, only
the surrounding page shell + CSS differ (browser `@media print` vs.
weasyprint's `@page`)."""
from __future__ import annotations

import markdown as _markdown

# tables: 需求文档里的功能需求表格能正常渲染，不退化成纯文本管道符。
# fenced_code: ```mermaid 等围栏代码块（T5 新增）渲染成 <pre><code>，不做语法
# 高亮/图形渲染——mermaid.js 前端渲染是 FR-A3 的范围，这里只保证不裂版。
_EXTENSIONS = ["tables", "fenced_code"]


def render_markdown_html(text: str) -> str:
    return _markdown.markdown(text or "", extensions=_EXTENSIONS)
