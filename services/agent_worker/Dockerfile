# Multi-stage non-root build for AegisOps agent-worker
# Build from repository root: docker build -f services/agent_worker/Dockerfile -t aegis-worker .

FROM ghcr.io/astral-sh/uv:0.7-python3.12-bookworm-slim AS builder

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

COPY pyproject.toml uv.lock ./
COPY packages/aegis_core/pyproject.toml packages/aegis_core/pyproject.toml
COPY services/api_service/pyproject.toml services/api_service/pyproject.toml
COPY services/agent_worker/pyproject.toml services/agent_worker/pyproject.toml

RUN uv sync --package agent-worker --frozen --no-dev --no-install-workspace

COPY packages/aegis_core packages/aegis_core
COPY services/agent_worker services/agent_worker

RUN uv sync --package agent-worker --frozen --no-dev

FROM python:3.12-slim-bookworm AS runtime

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PATH="/app/.venv/bin:$PATH"

RUN groupadd --system aegis && useradd --system --gid aegis --home /app aegis

WORKDIR /app
COPY --from=builder --chown=aegis:aegis /app/.venv /app/.venv
COPY --chown=aegis:aegis scenarios /app/scenarios
COPY --chown=aegis:aegis sample_data/runbooks /app/sample_data/runbooks

USER aegis
EXPOSE 8001

CMD ["uvicorn", "aegis_worker.main:app", "--host", "0.0.0.0", "--port", "8001"]
