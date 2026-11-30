# MICH — Personal Multi-Account Portfolio Dashboard

Consolidates US + UK investment accounts into one view: total value over time,
allocation vs target, and benchmarking (portfolio + per-holding). Single user,
personal use. See [CLAUDE.md](./CLAUDE.md) for full architecture, conventions, and
current status.

## Stack

- **Frontend:** Next.js (App Router) + TypeScript + Tailwind (`web/`)
- **Backend:** Python FastAPI (`api/`)
- **DB:** Neon Postgres (SQLAlchemy async + Alembic)
- **Market data + FX:** Twelve Data
- **Ingestion:** pluggable source adapters — Plaid (Fidelity) + generic CSV (Scottish Widows)
- **Hosting:** Vercel (web project + Python function), Vercel Cron for daily jobs

## Quick start (local)

```bash
# 1. Backend
cd api
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
cp ../.env.example .env          # fill in secrets; SQLite works for local dev
python -c "import os,base64;print(base64.urlsafe_b64encode(os.urandom(32)).decode())"  # -> TOKEN_ENCRYPTION_KEY
uvicorn index:app --reload --port 8000
pytest                            # run core-logic tests

# 2. Frontend (separate terminal)
cd web
npm install
echo "NEXT_PUBLIC_API_BASE=http://localhost:8000" > .env.local
npm run dev                       # http://localhost:3000
```

Log in with `AUTH_EMAIL` / `AUTH_PASSWORD`. Create accounts, link Fidelity via
Plaid Sandbox, and import `api/sample_data/scottish_widows_sample.csv` for the UK
side.

## Deployment

Deploy `web/` and `api/` as two Vercel projects sharing one Neon database. The
`api/vercel.json` serves FastAPI as a Python function and schedules the daily
cron (`/api/jobs/daily`, guarded by `CRON_SECRET`). Run `alembic upgrade head` for
production schema migrations.

## Known v1 caveats

- UK fund/OEIC pricing + classification on Twelve Data is partial — the app
  degrades gracefully (missing data → "Unclassified" / warnings, never failure).
- Benchmarking is **approximate**: cash flows aren't netted out yet (no TWR/IRR),
  surfaced as a caveat in the UI. Transactions are captured from day one so true
  returns can be added later without a data migration.
