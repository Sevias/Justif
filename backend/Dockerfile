FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.13 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never \
    PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1
WORKDIR /app
# The worker image adds the OCR pipeline: docker build --build-arg EXTRAS="--extra pipeline"
ARG EXTRAS=""

COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv \
    uv sync --frozen --no-dev --no-install-project $EXTRAS
COPY README.md alembic.ini ./
COPY migrations ./migrations
COPY src ./src
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev $EXTRAS

RUN useradd --system --uid 1001 justif
USER justif
EXPOSE 8000
CMD ["uvicorn", "justif_api.main:app", "--host", "0.0.0.0", "--port", "8000"]
