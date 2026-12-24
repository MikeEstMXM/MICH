# MICH paper trader. Build with paper/build.sh (it vendors citronix at the pinned commit first); context: paper/
FROM python:3.12-slim AS base
COPY --from=ghcr.io/astral-sh/uv:0.13.7 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PROJECT_ENVIRONMENT=/app/.venv PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app:/app/citronix
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
# citronix at the pinned commit (build.sh puts it in vendor/citronix); only its strategy classes are used
COPY vendor/citronix ./citronix
COPY mich_paper ./mich_paper

# Tests: docker build --target test --build-context examples=api-examples -t mich-paper-test paper && docker run --rm mich-paper-test
# (from the repo root: the shared API examples live outside this build context, so they come in as a named context and land in /api-examples; only this stage uses it)
# The named context below replaces this empty stage; without it (a plain build, or the legacy builder) the stage is just empty.
FROM scratch AS examples

FROM base AS test
RUN uv sync --frozen --no-install-project
COPY tests ./tests
COPY --from=examples . /api-examples
CMD ["pytest", "-q", "-p", "no:cacheprovider"]

# Runtime: non-root, no inbound port, keys mounted read-only at /run/secrets/alpaca-paper.env
FROM base AS runtime
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin appuser
USER 10001
ENV MICH_PAPER_DIR=/data/mich/paper
HEALTHCHECK --interval=60s --timeout=10s --start-period=120s --retries=3 \
  CMD ["python", "-c", "import json,sys,datetime as d; s=json.load(open('/data/mich/paper/public/state.json')); a=d.datetime.now(d.timezone.utc)-d.datetime.fromisoformat(s['generated_at'].replace('Z','+00:00')); sys.exit(0 if a.total_seconds()<300 else 1)"]
CMD ["python", "-m", "mich_paper", "serve"]
