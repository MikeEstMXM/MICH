# CLAUDE.md

Guidance for Claude Code (and humans) working in this repository.

## Project Overview

A personal, single-user, cloud-hosted dashboard that consolidates investment
accounts across the US and UK into one view. It does three things:

1. **Track total portfolio value over time** across all accounts.
2. **Compare actual vs target allocation** across risk dimensions (sector,
   market-cap size, instrument type).
3. **Benchmark performance** — at the whole-portfolio level and per holding —
   against relevant market references.

This is about portfolio-level configuration, allocation, and benchmarking — **not**
executing or logging individual trades.

Two accounts at launch (more added over time without reworking the core):

- **Fidelity** (US, USD) — data via **Plaid** (Investments product). Develop
  against **Plaid Sandbox** first.
- **Scottish Widows** (UK, GBP) — data via **CSV import**. No API path exists;
  assume manual/CSV indefinitely.

## Tech Stack (with rationale)

| Layer | Choice | Why |
|---|---|---|
| Frontend | **Next.js (App Router) + TypeScript + Tailwind** | Native Vercel target; rich UI for time-series / allocation / benchmark charts. |
| Backend | **Python FastAPI** | Owns ingestion + financial math (pandas/numpy); deploys to Vercel as a Fluid-compute function. |
| Database | **Neon Postgres** (SQLAlchemy async + Alembic) | Serverless, scales to zero, strong Vercel integration. |
| Market data | **Twelve Data** | Single provider for prices, index/benchmark series, instrument metadata, **and FX** (no separate FX vendor). |
| Auth | Backend-owned JWT (argon2 + httpOnly cookie) | Single user; auth lives with the sensitive data. |
| Hosting | **Vercel** (+ Vercel Cron for daily jobs) | One deploy target for web + API. |

Tradeoffs / escape hatches:
- FastAPI on Vercel serverless has duration limits → keep jobs **incremental and
  idempotent**. If ingestion outgrows serverless, move only the API to
  Fly.io/Railway; Neon + frontend unaffected.
- Twelve Data UK fund/OEIC coverage is **partial** → degrade gracefully, never
  fail an import or view on missing data.

## Folder Structure

```
/
  CLAUDE.md
  vercel.json               # routes web + python function + cron
  web/                      # Next.js + TypeScript frontend
    app/                    # dashboard, allocation, benchmarks, accounts, import, login
    components/  lib/        # api client, currency/number formatting
  api/                      # FastAPI backend
    index.py                # Vercel ASGI entrypoint
    app/
      core/                 # config, db session, security (jwt, argon2, crypto)
      models/               # SQLAlchemy ORM = the normalized schema
      schemas/              # Pydantic DTOs (incl. normalized ingestion DTOs)
      adapters/             # pluggable source adapters (base, csv, plaid)
      marketdata/           # Twelve Data client (prices, indices, metadata, FX)
      services/             # currency, allocation, benchmark, snapshot
      routers/              # auth, accounts, import, holdings, allocation, benchmark
      jobs/                 # daily snapshot + price/FX refresh (cron entrypoints)
    migrations/             # Alembic
    tests/                  # pytest: mappers, currency, allocation/drift, benchmark
```

## Data Model (normalized; designed so TWR/IRR can be added later)

- **user** — single user; argon2 hash.
- **account** — name, institution, `source_type` (plaid|csv), `base_currency`,
  `plaid_item_id?`, `encrypted_access_token?`.
- **instrument** — symbol, `isin?`, name, currency, `instrument_type`
  (stock|fund|etf|bond|cash), provider metadata cache.
- **classification_tag** — (instrument, dimension [sector|cap|type], value,
  source [provider|manual]); manual overrides provider; missing allowed.
- **position_snapshot** — (account, instrument, quantity, market_value,
  `original_currency`, `snapshot_date`). Value-over-time backbone. **Store
  original currency; convert at display time.**
- **transaction** — (account, instrument?, type [buy|sell|contribution|
  withdrawal|dividend|fee], amount, currency, date). **Captured from day one** so
  TWR/IRR slot in later with no migration.
- **price** — (instrument, date, close, currency).
- **fx_rate** — (base, quote, date, rate).
- **benchmark** — broad indices + peer refs.
- **holding_benchmark_map** — (instrument → benchmark); user-configurable with
  sensible defaults, never hardcoded.
- **target_allocation** — (dimension, category, target_pct).

## Coding Conventions

- **Adapters are pluggable.** New institutions = new `SourceAdapter` returning
  normalized DTOs (`NormalizedHolding/Transaction/Balance`). Core consumes only
  normalized DTOs — never source-specific shapes.
- **Currency:** always persist a holding's original currency; convert only at
  display time via the `currency` service.
- **Degrade gracefully:** missing market data / classification → null-safe paths,
  "Unclassified" buckets, surfaced caveats — never a hard failure.
- **Secrets:** Plaid tokens AES-GCM encrypted at rest; **never logged**; secrets
  from env only; commit `.env.example`, never `.env`.
- Python: type hints, `ruff` + `black`; async SQLAlchemy. TS: strict mode.
- Tests live in `api/tests/`; test **core logic only** (mappers, currency,
  allocation/drift, benchmark) — not UI/config/boilerplate.

## Key Commands

```bash
# Backend
cd api && python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
uvicorn index:app --reload          # run API locally
alembic upgrade head                # apply migrations
pytest                              # run core-logic tests

# Frontend
cd web && npm install
npm run dev                         # run Next.js locally
npm run build                       # production build

# Deploy: Vercel (web + api), Neon for DB, Vercel Cron for daily jobs.
```

## Known Constraints / Gotchas

- **UK fund/OEIC data is partial** on Twelve Data — degrade gracefully.
- **Benchmarking is approximate in v1** — no TWR/IRR; cash flows distort
  portfolio-vs-index. Surface the caveat in the UI.
- **Fund classification:** manual tags + provider defaults; no look-through in v1
  (schema permits adding it later).
- **Plaid:** Sandbox first; production needs an approved app + usage cost. Encrypt
  tokens at rest; never log them.
- **Vercel serverless duration limits** — keep cron jobs incremental.

## histdata (historical Nasdaq data, separate from the dashboard)

`histdata/` holds offline data tools for a future strategy-simulation engine; none of it is deployed and `api/` / `web/` do not import it.
Each package has its own `pyproject.toml` (uv): `histdata/universe` (`mich_universe`, Nasdaq listed + delisted symbols from public sources) and
`histdata/bars` (`mich_bars`, Alpaca daily bars: client, probe `PROBE.md`, resumable bulk pull `BULKPULL.md`; `uv run python -m mich_bars plan|pull|status|compact|validate|eras`; bars in `~/data/mich/nasdaq/bars/adjustment=raw|all/`, join on (symbol, date range), raw is the master). Rules: data lives in `~/data/mich/nasdaq/` (`MICH_DATA_DIR`),
**never in git**; secrets are env files in `~/data/mich/secrets/` read in code, **never printed, logged, cached or committed**; only read-only
market-data calls; the Alpaca free plan has bars from **2016-01-04** only and 200 calls/min. Run tests with `cd histdata/<pkg> && uv run pytest -q`.
Start with each package's README and `PROBE.md`.

## Current Status

- [x] Tech stack approved; CLAUDE.md created.
- [x] Backend scaffold: config, async DB, security (argon2/JWT/AES-GCM), normalized
      models, Alembic config (dev uses `create_all` on startup).
- [x] Pluggable source adapters: normalized DTOs + `SourceAdapter`, forgiving CSV
      adapter, Plaid Investments adapter (pure mapper + client wrapper).
- [x] Twelve Data client (prices, indices, metadata, FX) with parse helpers.
- [x] Services: currency conversion (direct/inverse/triangulation), allocation +
      drift, benchmark compare (rebased, cash-flow caveat), snapshot consolidation,
      FX rate map, ingestion persistence.
- [x] Routers + auth: login/logout/me, accounts, CSV + Plaid imports, Plaid Link,
      portfolio (value/allocation/benchmark), config (targets/classification/
      benchmark-map), cron `daily` job.
- [x] Tests: 26 passing — CSV mapper, Plaid mapper, currency, allocation/drift,
      benchmark math, Twelve Data parsers.
- [x] Frontend scaffold: Next.js + Tailwind, login, dashboard (value + currency
      toggle + sparkline), allocation, benchmarks, accounts. `npm run build` green.
- [x] Vercel config (`api/vercel.json`) + daily cron; `.env.example`; sample SW CSV.
- [x] Verified end-to-end on SQLite: auth → create accounts → CSV import →
      allocation/drift → value-over-time → graceful FX degradation.

### Next up (not yet built)
- Plaid Sandbox live link flow (frontend Plaid Link UI + real token exchange).
- Load benchmark index price series into `Price` so per-benchmark comparison has
  data; per-holding benchmark overlay UI.
- Manual classification + target-allocation editor UI (API endpoints exist).
- Generate the initial Alembic migration for production (`alembic revision
  --autogenerate`); switch off dev `create_all`.
- Wire real Neon + Twelve Data + Plaid credentials and deploy to Vercel.

_Last updated: 2026-06-07 — v1 foundation complete; core logic tested; both apps build._
