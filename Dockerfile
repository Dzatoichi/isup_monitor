FROM python:3.13-slim-trixie AS runtime

COPY --from=ghcr.io/astral-sh/uv:0.12.9 /uv /uvx /bin/

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=0 \
    PLAYWRIGHT_BROWSERS_PATH=/ms-playwright \
    PATH="/app/.venv/bin:$PATH"

WORKDIR /app

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-install-project

COPY README.md alembic.ini ./
COPY migrations/ migrations/
COPY src/ src/
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --locked --no-dev --no-editable \
    && useradd --create-home --shell /usr/sbin/nologin appuser \
    && mkdir -p /app/output/exports \
    && chown -R appuser:appuser /app/output

USER appuser

# Веб API и планировщик работают только с HTTP и не устанавливают браузер.
FROM runtime AS api

# Парсер использует Playwright только как HTTP-клиент; браузерные бинарники не устанавливаются.
FROM runtime AS parser

ENTRYPOINT ["sh", "-c", "alembic upgrade head && exec isup-monitor \"$@\"", "--"]
CMD ["--save-db"]
