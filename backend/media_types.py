"""Artifact media-type resolution (T2/FR-A4 二进制安全修缮).

Before this module existed, `GET /api/artifacts/{id}` and `/download`
always opened the artifact file as UTF-8 text (`app._read_text`) — correct
for the only artifact type that existed pre-M2 (`doc`, always Markdown),
but wrong once FR-A4 starts producing binary `.png` artifacts (decoding a
PNG as UTF-8 raises `UnicodeDecodeError`) alongside `.svg` (text-safe XML,
but needs an `image/svg+xml` content-type — not `text/plain` — for a
browser tab/`<img>` to treat it as an image rather than raw markup).

Keyed off the file *extension*, not the DB `artifact.type` column: `type`
answers "what is this for" (doc / diagram_arch / diagram_flow / agent_md /
memory_md / eval_report / feedback_report / …), the extension answers "what
bytes are actually on disk" — the latter is what determines safe decoding +
the correct `Content-Type` header, and stays correct even as new `type`
values are added later without needing this table updated in lockstep (e.g.
FR-E2's `feedback_report` writes `.md`, already covered by the `.md` row).
"""
from __future__ import annotations

import os

_BY_EXT = {
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".pdf": "application/pdf",
    ".md": "text/plain; charset=utf-8",
    ".markdown": "text/plain; charset=utf-8",
    ".srt": "text/plain; charset=utf-8",  # FR-E1b T5 · 宣传动画字幕（remotion-ready）
    ".json": "application/json",
}

DEFAULT_MEDIA_TYPE = "application/octet-stream"


def guess_media_type(filename: str) -> str:
    ext = os.path.splitext(filename or "")[1].lower()
    return _BY_EXT.get(ext, DEFAULT_MEDIA_TYPE)
