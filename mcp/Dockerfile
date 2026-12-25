ARG PYTHON_VERSION=3.11

# ---- builder: resolve deps into a venv with uv ----
FROM python:${PYTHON_VERSION}-slim AS builder

COPY --from=ghcr.io/astral-sh/uv:0.14.0 /uv /usr/local/bin/uv

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    PYC_INVALIDATION_MODE=UNCHECKED_HASH \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv

COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY homehub_mcp ./homehub_mcp
RUN uv sync --frozen --no-dev && python -m compileall -q --invalidation-mode unchecked-hash homehub_mcp

# ---- runtime ----
FROM python:${PYTHON_VERSION}-slim AS runtime

RUN useradd --create-home --shell /bin/bash --uid 10001 app \
    && mkdir -p /data \
    && chown app:app /data \
    && python -m compileall -q --invalidation-mode unchecked-hash /usr/local/lib/python3*

WORKDIR /app
COPY --from=builder /app/.venv .venv
COPY --from=builder /app/homehub_mcp homehub_mcp
ENV PATH="/app/.venv/bin:${PATH}" \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    MCP_DB=/data/mcp.db

USER app
EXPOSE 8100

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --start-interval=1s --retries=3 \
    CMD ["bash", "-c", "exec 3<>/dev/tcp/127.0.0.1/8100 && printf 'GET /healthz HTTP/1.0\\r\\n\\r\\n' >&3 && read -r _ code _ <&3 && [ \"$code\" = 200 ]"]

CMD ["homehub-mcp", "--http"]
