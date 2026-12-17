# syntax=docker/dockerfile:1
# moodle-mcp as a remote MCP server (Streamable HTTP on :8000/mcp).
# The image contains no credentials: MOODLE_TOKEN or MOODLE_TOKEN_FILE and the
# Cloudflare Access settings are provided at run time (see deploy/).

FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.12.9 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /src
# Dependencies first, from the lock file, for layer caching.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM python:3.12-slim
# UID/GID 568 is TrueNAS's "apps" user: datasets owned by apps are writable.
RUN groupadd --gid 568 apps \
 && useradd --uid 568 --gid 568 --no-create-home --home-dir /nonexistent \
            --shell /usr/sbin/nologin moodle \
 && mkdir -p /data/cache \
 && chown 568:568 /data/cache
# Code and venv stay owned by root: the process cannot rewrite its own code.
COPY --from=build /app/.venv /app/.venv
ENV PATH=/app/.venv/bin:$PATH \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    HOME=/tmp \
    MOODLE_MCP_TRANSPORT=streamable-http \
    MOODLE_MCP_HOST=0.0.0.0 \
    MOODLE_MCP_PORT=8000 \
    MOODLE_MCP_CACHE_DIR=/data/cache
USER 568:568
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD ["python", "-c", "import os, sys, urllib.request; port = os.environ.get('MOODLE_MCP_PORT', '8000'); sys.exit(0 if urllib.request.urlopen(f'http://127.0.0.1:{port}/healthz', timeout=4).status == 200 else 1)"]
ENTRYPOINT ["moodle-mcp"]
