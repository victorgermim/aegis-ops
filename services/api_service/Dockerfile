# Multi-stage non-root build for AegisOps api-service
# Build from repository root: docker build -f services/api_service/Dockerfile -t aegis-api .

FROM ghcr.io/astral-sh/uv:0.7-python3.12-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

COPY pyproject.toml uv.lock ./
COPY packages/aegis_core/pyproject.toml packages/aegis_core/pyproject.toml
COPY services/api_service/pyproject.toml services/api_service/pyproject.toml
COPY services/agent_worker/pyproject.toml services/agent_worker/pyproject.toml

RUN uv sync --package api-service --frozen --no-dev --no-install-workspace

COPY packages/aegis_core packages/aegis_core
COPY services/api_service services/api_service

RUN uv sync --package api-service --frozen --no-dev

FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

RUN groupadd --system aegis && useradd --system --gid aegis --home /app aegis

WORKDIR /app
COPY --from=builder --chown=aegis:aegis /app/.venv /app/.venv
COPY --from=builder --chown=aegis:aegis /app/services/api_service/alembic.ini /app/alembic.ini
COPY --from=builder --chown=aegis:aegis /app/services/api_service/migrations /app/migrations

USER aegis
EXPOSE 8000

CMD ["uvicorn", "aegis_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
