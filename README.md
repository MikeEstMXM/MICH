# MICH Sim

A phone-first web app that backtests a portfolio of Nasdaq stocks over any period since 2016, **delisted companies
included**, against a benchmark (QQQ by default). It is the main project in this repo; the engine is built so daily
trading strategies (momentum, moving-average cross, mean reversion ...) can be added as small plug-ins.

Public, no login, read-only. Live at mich.g1zoolu.com once @system-manager has deployed it.

```
api/                 Python 3.12: mich_engine (the simulator) and mich_api (FastAPI + DuckDB over the Parquet files)
web/                 Next.js + Tailwind UI to the MikeEstMXM design system
deploy/              compose.example.yaml for @system-manager
histdata/            Offline tools that built the dataset (universe, bars, cross-checks, completeness report)
archive/dashboard/   The old personal portfolio dashboard (Next.js + FastAPI), kept for reference and for the
                     mich-web / mich-api containers that still build from it
docs/decisions.md    What was chosen and why, dead ends, known limits
CLAUDE.md            Working notes for Claude Code and humans: data facts, engine rules, how to extend
```

## How it works

1. `histdata/` produced `~/data/mich/nasdaq/` (Parquet: daily bars raw + adjusted, NYSE calendar, a universe of listed
   and delisted symbols). The app only reads it, never writes.
2. `mich_engine` is a pure-Python daily event loop (standard library only; it knows nothing about files or HTTP).
   A `Strategy` returns orders each day; fills happen at the next open or the same close, with fees and slippage.
3. `mich_api` loads a catalogue of securities at startup (about 16 s the first time, cached after), reads prices with
   DuckDB, runs the engine twice (your portfolio and the benchmark) and returns one JSON document.
4. `web` renders the builder, charts, stats, events and contribution table. The URL holds the whole run, so a link
   re-opens the same result.

## Run it locally

```bash
# API (needs the data folder; MICH_DATA_DIR defaults to /data/mich/nasdaq inside the container)
cd api
uv sync
MICH_DATA_DIR=~/data/mich/nasdaq MICH_CACHE_DIR=/tmp/mich-sim-cache \
  uv run uvicorn --factory mich_api.main:create_app --host 127.0.0.1 --port 8105

# Web, in another terminal (proxies /api/* to the API)
cd web
npm ci
API_URL=http://127.0.0.1:8105 npm run dev        # http://localhost:3005
```

## Tests

```bash
cd api && uv run pytest -q          # engine golden/property tests, API validation and caps, real-data checks
cd web && npm test && npm run typecheck
```

`tests/api/test_real_data.py` runs against the real files (set `MICH_REAL_DATA` to override the path) and is skipped
if they are missing. Everything else uses a tiny synthetic data folder built by `tests/api/world.py`.
To test exactly what ships: `docker build --target test -t mich-sim-api-test api && docker run --rm -v ~/data/mich/nasdaq:/data/mich/nasdaq:ro -e MICH_REAL_DATA=/data/mich/nasdaq mich-sim-api-test`.

## API

All GET, JSON, errors as `{"error": {"code", "message", "field"?}}`. Through the web container it is under `/api/`.

| Endpoint | Purpose |
|---|---|
| `GET /healthz` | Liveness (also on the web container, which does not depend on the API) |
| `GET /api/meta` | Data range, limits, defaults and the strategy list with their parameters |
| `GET /api/range?p=5Y` or `?from=&to=` | Resolve a period to real sessions and a session count |
| `GET /api/symbols?q=&limit=` | Search by symbol or name; delisted and reused tickers included |
| `GET /api/securities?ids=A,B` | Look up securities by id (restores a shared link) |
| `GET /api/backtest?h=AAPL:60,MSFT:40&from=&to=&a=10000&s=rebal&freq=Q&b=QQQ&fee=0&slip=5&fill=open` | Run a simulation |

Caps: at most 50 holdings; weights add up to 100 (+/-0.05); amount $100 to $100M; fee and slippage 0 to 500 bps;
compute capped at 10 s counted from arrival (HTTP 504); per-visitor rate limit keyed on `CF-Connecting-IP` (an IPv6
visitor is one /64; HTTP 429 with `Retry-After`) and one computing run per visitor; a whole-site cap on fresh
computations (240 a minute) and at most 3 computing at once (HTTP 503 with `Retry-After`); repeat runs come from a cache
and skip both. No write endpoint, no raw price endpoint, no API docs page. Strategies that react to prices must fill at the next open (422 `fill_not_allowed` otherwise).

## Deploy

Not deployed from here. See `deploy/compose.example.yaml` and "Deploying" in `CLAUDE.md`. In short: build `api/` and
`web/`, mount the data folder read-only, publish only the web container on a loopback port, point the Cloudflare
tunnel for mich.g1zoolu.com at it, health checks on `/healthz`.

## Config

| Variable | Container | Default | Meaning |
|---|---|---|---|
| `MICH_DATA_DIR` | api | `/data/mich/nasdaq` | Parquet folder (mount read-only) |
| `MICH_CACHE_DIR` | api | `/cache` | Where the catalogue cache is written (tmpfs is fine) |
| `MICH_COMPUTE_TIMEOUT_S` | api | `10` | Per-run compute cap |
| `MICH_MAX_CONCURRENT_RUNS` | api | `3` | Runs computing at once |
| `MICH_RUN_RATE_BURST` / `_PER_MIN` | api | `10` / `20` | Per-visitor run limit |
| `MICH_GLOBAL_RUN_BURST` / `_PER_MIN` | api | `30` / `240` | Whole-site cap on fresh computations |
| `MICH_LIGHT_RATE_BURST` / `_PER_MIN` | api | `60` / `240` | Per-visitor limit for search, range, meta |
| `API_URL` | web | `http://mich-sim-api:8000` | Where the web container proxies `/api/*` |

There are no secrets. Data is refreshed by hand (re-run the `histdata/` tools); the API picks up new files at the
next restart because the catalogue cache is keyed on the data files.
