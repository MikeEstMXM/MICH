# MICH Sim API. Build context: api/
FROM python:3.12-slim AS base

COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv

ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

WORKDIR /app

# Dependencies first (cached layer), then the code.
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY mich_engine ./mich_engine
COPY mich_composer ./mich_composer
COPY mich_api ./mich_api

# Test image: `docker build --target test --build-context examples=api-examples -t mich-sim-api-test api && docker run --rm mich-sim-api-test`
# (run from the repo root: the shared API examples live outside this build context, so they come in as a named context and land in /api-examples,
# where tests/examples_kit.py looks for them. Only this stage uses it: the runtime image is built as before, from api/ alone.)
# The named context below replaces this empty stage; without it (a plain build, or the legacy builder) the stage is just empty.
FROM scratch AS examples

FROM base AS test
RUN uv sync --frozen --no-install-project
COPY scripts ./scripts
COPY tests ./tests
COPY --from=examples . /api-examples
CMD ["pytest", "-q", "-p", "no:cacheprovider"]

# Runtime image: non-root, no shell tools beyond the base, data is mounted read-only at /data/mich/nasdaq.
FROM base AS runtime
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin appuser \
 && mkdir /cache && chown 10001 /cache
USER 10001
ENV MICH_DATA_DIR=/data/mich/nasdaq \
    MICH_CACHE_DIR=/cache
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
  CMD ["python", "-c", "import sys,urllib.request; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).status == 200 else 1)"]
# One worker on purpose: the rate limiter and result cache live in this process.
CMD ["uvicorn", "--factory", "mich_api.main:create_app", "--host", "0.0.0.0", "--port", "8000", "--workers", "1", "--no-server-header", "--limit-concurrency", "200", "--timeout-keep-alive", "5"]
