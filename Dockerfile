FROM python:3.12-slim

WORKDIR /app

# arch-diagram (FR-A4/A5, vendored in backend/vendor/arch_diagram/):
#   librsvg2-bin  — rsvg-convert CLI, used by the vendored animate.py to
#                   rasterize the generated SVG to PNG
#   fonts-noto-cjk — CJK glyphs for Pillow's text-measurement pass
#                    (layout.py) and for any CJK labels baked into the SVG
# weasyprint (FR-A2 正式档 PDF export): Pango-only dependency chain per the
# current upstream docs (Debian >= 11, "with wheels" case) — libpango-1.0-0 /
# libpangoft2-1.0-0 / libharfbuzz-subset0; libffi-dev/libjpeg-dev/
# libopenjp2-7-dev kept too as a safety net for the "without wheels" build
# path on less common platforms (this image is often built on Apple Silicon
# via Docker Desktop, arm64 wheel availability isn't guaranteed for every
# transitive dep).
#   fonts-noto-cjk — same package also covers weasyprint's PDF 中文渲染
#                    (Doc B FR-A2 AC: 容器内验证有中文字体，否则豆腐块)
RUN apt-get update && apt-get install -y --no-install-recommends \
        librsvg2-bin \
        fonts-noto-cjk \
        libpango-1.0-0 \
        libpangoft2-1.0-0 \
        libharfbuzz-subset0 \
        libffi-dev \
        libjpeg-dev \
        libopenjp2-7-dev \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt backend/requirements.txt
RUN pip install --no-cache-dir -r backend/requirements.txt

COPY backend/ backend/
COPY prototype/ prototype/

EXPOSE 8000
CMD ["uvicorn", "backend.app:app", "--host", "0.0.0.0", "--port", "8000"]
