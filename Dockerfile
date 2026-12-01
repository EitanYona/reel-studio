# reel-studio image: one image for every role (migrate, orchestrator, llm/tts/render workers).
# Works with the classic builder (Docker 20.10+). No secrets are baked in: they come from .env at run time.

# ---------- builder: build the package into a self-contained venv ----------
FROM python:3.12-slim-bookworm AS builder

ENV PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN python -m venv /opt/venv
ENV PATH="/opt/venv/bin:$PATH"

WORKDIR /src
COPY pyproject.toml ./
COPY studio ./studio
RUN pip install --upgrade pip setuptools wheel \
 && pip install .

# ---------- Claude Code CLI (for llm.provider: claude-code) ----------
# npm installs a single native binary for this platform; only that file is copied below.
FROM node:22.12-bookworm-slim AS claude
ARG CLAUDE_CODE_VERSION=2.1.323
RUN npm install -g --silent "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" \
 && cp "$(readlink -f /usr/local/bin/claude)" /claude

# ---------- runtime ----------
FROM python:3.12-slim-bookworm

# ffmpeg for the renderer, a bold font for on-screen text (Inter, DejaVu as fallback). (compose runs it with init: true for clean signals.)
RUN apt-get update \
 && apt-get install -y --no-install-recommends ffmpeg fonts-inter fonts-dejavu-core \
 && rm -rf /var/lib/apt/lists/*

RUN groupadd --system --gid 10001 studio \
 && useradd --system --uid 10001 --gid studio --home-dir /app --shell /usr/sbin/nologin studio \
 && mkdir -p /app /data \
 && chown -R studio:studio /app /data

COPY --from=builder /opt/venv /opt/venv
COPY --from=claude /claude /usr/local/bin/claude

ENV PATH="/opt/venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    STORAGE_PATH=/data \
    RENDER_FONT=/usr/share/fonts/opentype/inter/Inter-Bold.otf

# studio.yaml and channels/ are read from the working directory.
# The copies below are defaults; compose mounts your own read-only over them.
WORKDIR /app
COPY --chown=studio:studio studio.yaml ./studio.yaml
COPY --chown=studio:studio channels ./channels
COPY --chown=studio:studio templates ./templates

USER studio
VOLUME ["/data"]

ENTRYPOINT ["studio"]
CMD ["--help"]
