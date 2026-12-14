# MICH options worker. Build context: the REPO ROOT (it needs api/mich_engine and api/mich_composer too):
#   worker/build.sh            (vendors citronix at the pinned commit, then: docker build -f worker/Dockerfile -t mich-options-worker:local .)
FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app:/app/citronix
WORKDIR /app
COPY worker/pyproject.toml worker/uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
# citronix at the pinned commit (build.sh puts it in vendor/citronix), MICH's pure packages, then the worker itself
COPY worker/vendor/citronix ./citronix
COPY api/mich_engine ./mich_engine
COPY api/mich_composer ./mich_composer
COPY worker/mich_worker ./mich_worker

# Tests: docker build -f worker/Dockerfile --target test -t mich-worker-test . && docker run --rm -v <fixtures>:/app/citronix/options_backtester/fixtures:ro mich-worker-test
FROM base AS test
RUN uv sync --frozen --no-install-project
COPY worker/tests ./tests
COPY worker/pyproject.toml ./pyproject.toml
CMD ["pytest", "-q", "-p", "no:cacheprovider"]

# Runtime: non-root, read-only root fs, results cache on a mounted volume, data (citronix fixtures/) mounted read-only
FROM base AS runtime
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin appuser && mkdir /cache && chown 10001 /cache
USER 10001
ENV MICH_WORKER_CACHE=/cache MICH_WORKER_PORT=8080
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=120s --retries=3 \
  CMD ["python", "-c", "import json,sys,urllib.request; h=json.load(urllib.request.urlopen('http://127.0.0.1:8080/healthz', timeout=4)); sys.exit(0 if h['status']=='ok' else 1)"]
CMD ["python", "-m", "mich_worker", "serve"]
