FROM ghcr.io/astral-sh/uv:0.13.13 AS uv

FROM python:3.15-slim AS runtime

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    UV_HTTP_TIMEOUT=120

WORKDIR /app

COPY --from=uv /uv /uvx /bin/

COPY pyproject.toml uv.lock .python-version ./
COPY alembic.ini ./
COPY packages ./packages
COPY services ./services
COPY migrations ./migrations

RUN uv sync --frozen --no-dev --all-packages \
    && rm -rf /root/.cache/uv \
    && rm -f /usr/local/lib/python*/site-packages/pip/_vendor/bom.cdx.json \
    && find /app/.venv -type d -name sboms -prune -exec rm -rf {} +

ENV PATH="/app/.venv/bin:$PATH"

EXPOSE 8000

CMD ["sh", "-c", "alembic upgrade head && exec granian --interface asgi diffmind_api.main:app --host 0.0.0.0 --port 8000 --loop uvloop"]
