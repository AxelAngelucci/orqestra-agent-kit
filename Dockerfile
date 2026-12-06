# syntax=docker/dockerfile:1
# Single image for both compose services (api and worker); only the command differs.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /uvx /bin/

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

WORKDIR /app

# Dependencies first: this layer survives source-only changes.
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-install-project --no-dev

COPY src ./src
RUN uv sync --frozen --no-dev

# Run as a non-root user.
RUN groupadd --gid 10001 app \
    && useradd --uid 10001 --gid app --create-home --shell /usr/sbin/nologin app \
    && chown -R app:app /app
USER app

EXPOSE 8000

# The api service runs the gateway; the worker service overrides this command with
# `python -m agent_kit.worker` (see deploy/docker-compose.yml).
CMD ["uv", "run", "uvicorn", "agent_kit.gateway.main:app", "--host", "0.0.0.0", "--port", "8000"]
