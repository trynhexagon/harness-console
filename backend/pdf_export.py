"""FR-A2 正式档 — 服务端 Markdown -> HTML -> PDF（`weasyprint`）。

`weasyprint` 是重依赖（pango/cairo 系统库），因此本模块只在被调用时才
`import` 它（惰性 import，函数体内而非模块顶层）——本机开发环境大概率没装
这些系统库，import 失败要在请求时转成明确的 JSON 错误（`app.py` 的路由负
责把本模块抛出的任何异常包成 `{error, message}` 500），而不是让整个 app 在
启动时就因为顶层 `import weasyprint` 失败而炸掉。

中文字体：这里不内嵌字体文件，而是在 CSS `font-family` 里把 Noto Sans CJK
放在最前——容器必须在系统层面装好 `fonts-noto-cjk`（见 Dockerfile），否则
即使这份 CSS 完全正确，PDF 里的中文仍会渲染成豆腐块（Doc B FR-A2 AC 明确
点名的坑）。
"""
from __future__ import annotations

from . import md_render

_PDF_CSS = """
@page { size: A4; margin: 18mm 16mm; }
* { box-sizing: border-box; }
body {
  font-family: "Noto Sans CJK SC", "PingFang SC", "Microsoft YaHei", "Heiti SC",
               "DejaVu Sans", sans-serif;
  color: #1a1a1a; line-height: 1.7; font-size: 11.5px;
}
h1 { font-size: 21px; border-bottom: 2px solid #111; padding-bottom: 8px; }
h2 { font-size: 15.5px; margin-top: 22px; border-bottom: 1px solid #ddd; padding-bottom: 5px;
     break-after: avoid; }
h3 { font-size: 13px; margin-top: 16px; break-after: avoid; }
table { border-collapse: collapse; width: 100%; margin: 10px 0; font-size: 10.5px; break-inside: avoid; }
th, td { border: 1px solid #ccc; padding: 5px 8px; text-align: left; vertical-align: top; }
th { background: #f0f0ee; }
pre { background: #f5f5f3; border-radius: 4px; padding: 8px 10px; font-size: 9.5px;
      white-space: pre-wrap; word-wrap: break-word; break-inside: avoid; }
code { font-family: "SF Mono", Menlo, Consolas, monospace; }
blockquote { border-left: 3px solid #ccc; margin: 8px 0; padding: 1px 12px; color: #555; }
"""


def render_pdf_bytes(title: str, markdown_text: str) -> bytes:
    """Raises whatever weasyprint raises (ImportError if the package or its
    system libs — libpango/libpangoft2 etc. — aren't available; any
    weasyprint-internal exception on a genuine render failure). The caller
    (`app.py`'s `/pdf` route) is responsible for catching and turning this
    into the AC-required `{error, message}` JSON 500 rather than a bare
    500/traceback."""
    from weasyprint import HTML  # lazy: heavy + system-dependent, see module docstring

    body_html = md_render.render_markdown_html(markdown_text)
    html_doc = (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\" />"
        f"<title>{title}</title><style>{_PDF_CSS}</style></head>"
        f"<body>{body_html}</body></html>"
    )
    return HTML(string=html_doc).write_pdf()
