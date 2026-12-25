# MICH Sim

A phone-first web app that backtests a portfolio of Nasdaq stocks over any period since 2016, **delisted companies
included**, against a benchmark (QQQ by default). It is the main project in this repo; the engine is built so daily
trading strategies (momentum, moving-average cross, mean reversion ...) can be added as small plug-ins.

Public, no login, read-only. Live at mich.g1zoolu.com once @system-manager has deployed it.

```
api/                 Python 3.12: mich_engine (the simulator), mich_api (FastAPI + DuckDB over the Parquet files), mich_composer (composer spec, shared with worker/), scripts/ (options pre-run)
worker/              mich-options-worker: runs composed options strategies through citronix (private)
paper/               mich-paper-trader: runs citronix strategies in an Alpaca paper account (private)
web/                 Next.js + Tailwind UI to the MikeEstMXM design system (vendored in web/ds, version in web/ds/VERSION)
deploy/              compose.example.yaml for @system-manager
histdata/            Offline tools that build and refresh the dataset (universe, bars, cross-checks, completeness report, S&P 500 membership, daily update, futures prices and closes)
archive/dashboard/   The old personal portfolio dashboard (Next.js + FastAPI), kept for reference and for the
                     mich-web / mich-api containers that still build from it
justfile, scripts/   `just check` / `just check-full`: the one way to run every test (scripts/check.py)
docs/decisions.md    What was chosen and why, dead ends, known limits
CLAUDE.md            Working notes for Claude Code and humans: the root file has the rules that hold everywhere and the data facts;
                     each folder (api/mich_engine, api/mich_api, api/mich_composer, api/scripts, worker, paper, web, histdata/*) has its own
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
just check              # quick, about 1.5 min: api, web (tests + typecheck), worker, paper, histdata tools, all at the same time
just check api          # one area: api, web, worker, paper or histdata
just check-full         # before handover, about 5 min: adds the real-data tests, the worker gates, slow tests and the web production build
```

`just examples` rewrites the shared API examples (`api-examples/`, one JSON file per private API answer, checked by the API's, the web's and the trader's tests) from what the API answers now and shows the diff. `just` alone lists the commands (install: `~/.local/bin/just`). Both commands print one line per area, details only for failures, and exit non-zero if anything failed.
A missing prerequisite (venv, `paper/vendor`, `web/node_modules`, real data) is reported with the command that fixes it. `paper/scripts/e2e.py` (a real paper account, market hours) is never run by them.

`tests/api/test_real_data.py` runs against the real files (set `MICH_REAL_DATA` to override the path) and is skipped
if they are missing. Everything else uses a tiny synthetic data folder built by `tests/api/world.py`.
To test exactly what ships (from the repo root; the test stages take the shared API examples, `api-examples/`, as a named build context): `docker build --target test --build-context examples=api-examples -t mich-sim-api-test api && docker run --rm -v ~/data/mich/nasdaq:/data/mich/nasdaq:ro -e MICH_REAL_DATA=/data/mich/nasdaq mich-sim-api-test`.

## API

All GET, JSON, errors as `{"error": {"code", "message", "field"?}}`. Through the web container it is under `/api/`.

| Endpoint | Purpose |
|---|---|
| `GET /healthz` | Liveness (also on the web container, which does not depend on the API) |
| `GET /api/meta` | Data range, limits, defaults, the strategy list with their parameters, and the loaded indexes (`indexes`) |
| `GET /api/range?p=5Y` or `?from=&to=` | Resolve a period to real sessions and a session count |
| `GET /api/symbols?q=&limit=` | Search by symbol or name; delisted and reused tickers included; each result lists its index membership ranges (`indexes`) |
| `GET /api/securities?ids=A,B` | Look up securities by id (restores a shared link) |
| `GET /api/backtest?h=AAPL:60,MSFT:40&from=&to=&a=10000&s=rebal&freq=Q&b=QQQ&fee=0&slip=5&fill=open&u=sp500` | Run a simulation; `u=sp500` (optional) limits purchases to S&P 500 members on the day |

Caps: at most 50 holdings; weights add up to 100 (+/-0.05); amount $100 to $100M; fee and slippage 0 to 500 bps;
compute capped at 10 s counted from arrival (HTTP 504); per-visitor rate limit keyed on `CF-Connecting-IP` (an IPv6
visitor is one /64; HTTP 429 with `Retry-After`) and one computing run per visitor; a whole-site cap on fresh
computations (240 a minute) and at most 3 computing at once (HTTP 503 with `Retry-After`); repeat runs come from a cache
and skip both. No write endpoint, no raw price endpoint, no API docs page. Strategies that react to prices must fill at the next open (422 `fill_not_allowed` otherwise).

## S&P 500 membership (point in time)

`histdata/sp500` turns the researcher's membership spells into two tables in `~/data/mich/sp500/`: `index_membership_spans.parquet`
(one row per spell, symbol and date range: the truth) and `index_membership_daily.parquet` (one row per (symbol, date) that is a
member **and** has a bar: the tag itself, 1.33 M rows). Member on `added_date` through the day before `removed_date`. The tag is
attached to the symbol our bars use for those dates, never to the as-of ticker (see `histdata/sp500/README.md`). Build and
refresh: `cd histdata/sp500 && uv run python -m mich_sp500 build` (about 6 s), then restart the API.

In the app: `u=sp500` on `/api/backtest` limits a run to members on the day. A stock is **bought** only on sessions where it is in
the index (checked on the fill day); a purchase on any other day is skipped, listed under events (`order_rejected`) and the money
stays in cash until the stock joins; sales are never blocked and a holding that leaves the index is kept. The benchmark is not limited.
Strategies get the tag too: `ctx.in_index(id, "sp500")`, `ctx.index_members("sp500")`, `ctx.eligible(id)`.
Coverage today: 99.81% of member-days have a bar (99.3% in 2016, 99.99% in 2026; was 96.07% before the 48 NYSE names were pulled on 2026-12-01); some membership spells still lack bars
(a few, mostly with reused tickers: STI, SKYD/PARA, FTI, TE, SNDK, have none): a `u=sp500` run cannot hold those.

## Options section (private)

SPY options strategies from the owner's citronix fork (`MikeEstMXM/citronix-f1`, main), shown in MICH's interface. **Not public**: the
paths `/options` and `/api/options/*` sit behind a Cloudflare Access app and the API checks the Access token itself.

- **Pre-run, host-side.** `~/code/MikeEstMXM/citronix-f1/.venv/bin/python api/scripts/run_options.py` (about 6 min on 4 cores; `--force` to rerun
  the same commit, `--jobs N`, `--out`, `--citronix`) runs 10 strategies + the SPY buy-and-hold benchmark over 5 periods and writes
  `~/data/mich/options-results/` (`<STRATEGY>__<period>.json` + `manifest.json`). citronix needs its own venv (`cd ~/code/MikeEstMXM/citronix-f1 && uv sync --frozen --python 3.12 --no-dev`)
  and is never edited; the script refuses a dirty tree or a branch other than main. The API container never sees citronix or its 1.1 GB of data.
  Stats are computed by MICH's own `mich_engine.metrics` from citronix's daily NAV; series are dollars from $10,000 at each period's first session.
- **API:** `GET /api/options/meta` (strategies, periods, labels, params, per-period `summary` of CAGR and max drawdown for every strategy and SPY) and
  `GET /api/options/result?strategy=&period=`. Both need a valid `Cf-Access-Jwt-Assertion` (401 without, 403 for another person, 503 if the keys cannot be fetched
  or the settings are absent). Env: `MICH_OPTIONS_DIR` (default `/data/mich/options-results`, mount read-only), `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD`, `ALLOWED_EMAILS`.
  The container must be able to reach `https://<team>/cdn-cgi/access/certs`. The web proxy forwards the token header for these two routes only.
- **Page:** `/options` (`web/components/Options.tsx`, styles `web/app/options.css`). The simulator's results screen with the builder swapped for a
  strategy picker: strategy title (a sheet on phones, the left column from 960 px), period switch, headline, equity + drawdown charts (SPY's drawdown
  as a thin second line), stats, then the strategy's Settings. The picker lists every strategy's CAGR and max drawdown for the chosen period, SPY last:
  that is the comparison. State is in the URL (`?s=CODE&p=2010-2023`) and `localStorage` key `mich-options`. A 401 (or Access's login redirect) shows
  "Signed out" with a Sign in button that reloads the page; any other failure shows "Can't reach MICH". Nothing on the public site links to it.
  Headline, charts and stats are shared with `/` through `web/components/ResultParts.tsx`.
- Undo: delete the results dir; revert the commits.

## Paper trading (private)

`paper/` is the `mich-paper-trader` service: it runs citronix strategies as books in the owner's Alpaca **paper** account (see `paper/README.md`).
The API side is `mich_api/paper.py`: `GET /api/options/paper` (books, NAV vs SPY since start, positions, recent fills, status, unallocated cash, per-strategy minimum allocations),
`POST /api/options/paper/start` `{strategy, settings?, amount?}` (amount defaults to, and may not be below, the strategy's minimum, and may not exceed the unallocated cash),
`POST /api/options/paper/stop` `{book}`, `POST /api/options/paper/reinit` `{confirm: "reinit"}` (only after an account reset or when out of sync). All need the Access JWT and an allowed email.
The API holds no Alpaca keys: it writes command files into `$MICH_PAPER_DIR/inbox` and reads `$MICH_PAPER_DIR/public`; the trader validates and executes. Env: `MICH_PAPER_DIR` (unset = 503).

Pages (private, same Access gate as `/options`): **Start paper trading** at the end of a strategy's results on `/options` (amount defaults to the strategy's minimum, never above the free cash; "Not available" for a strategy with
no minimum) and **`/options/paper`**: the account (running strategies with return and SPY since start, unallocated cash), each running strategy (growth vs SPY, positions, recent trades, settings as started, Stop), and the
out-of-sync / account-reset states with Re-initialise. Files: `web/components/Paper*.tsx`, `StartBlock.tsx`, `ConfirmPanel.tsx`, `OptionsBar.tsx`, `web/lib/paper.ts`, `web/app/paper.css`. The web proxy passes the three POSTs
(JSON, same origin) and nothing else. Design and screenshots: `~/boss/projects/mich-options/design/paper/`.

## Strategy composer (private)

Compose an SPY or QQQ options strategy (one index per strategy) from blocks (core, up to four legs, optional conditions), preview it, backtest it (SPY 2010-2023, QQQ 2012-2023) and save it next to the
built-ins. QQQ data: `worker/scripts/ingest_optionsdx.py` turns the OptionsDX files into `~/data/mich/options/QQQ/` (report `docs/qqq-data-quality.md`; how and why: `docs/decisions.md` > QQQ data and screen).
The worker mounts `~/data/mich/options` read-only; without a QQQ folder only SPY is offered. Spec: `docs/composer-spec.md`. Plan: `~/boss/projects/mich-options/composer-plan.md`; design: `~/boss/projects/mich-options/design/composer/spec.md`.
Built: the spec, the compiler, the worker, the API and the screen `/options/compose` (web). Not deployed from here.

- `api/mich_composer/` (stdlib only): the spec (`spec.py`), the sentence and code line (`describe.py`), the preview (`preview.py`: payoff curve, per-leg strike and premium today, minimum
  capital), the templates, and the result shape shared with the pre-run script (`shape.py`).
- `worker/` is **`mich-options-worker`**: citronix (vendored at `worker/CITRONIX_COMMIT`) + the options data mounted read-only, a one-at-a-time queue, a results cache keyed by
  (citronix commit, code version, spec hash, from, to), and `mich_worker/compiler.py`, which compiles a spec into a citronix `HistoricalStrategy` subclass. See `worker/README.md`.
- `api/mich_api/composer.py` + routes in `main.py` (all Access JWT + allowed email, JSON and same-site only; the API never imports citronix):
  `GET /api/options/templates`, `POST /api/options/preview` `{spec}`, `POST /api/options/run` `{spec|strategy, from, to}` -> `{id, status, ahead, ...}`,
  `GET /api/options/run/<id>` (status, `ahead`, short `error`, and the `/api/options/result` shape when done),
  `GET|POST /api/options/strategies` (POST with `id` overwrites), `DELETE /api/options/strategies/<id>`. Saved strategies (SQLite `composer.db` in `MICH_COMPOSER_DIR`, host `~/data/mich/composer/`) appear in
  `/api/options/meta` as `mine` entries (key `MINE_XXXXXXXX`) with the five standard periods pre-run by the worker on save, and `/api/options/result?strategy=MINE_...&period=...` serves them.
  A person's own Run goes ahead of the save-time pre-runs in the worker queue. Strategies on an earlier-starting index (every SPY built-in and saved one) are also run over QQQ's window
  (`2010-2023` -> 2012-23, `2010-2015` -> 2012-15) at the lowest priority, so the picker on a QQQ page compares like with like (`matched` in `/api/options/meta`; see decisions.md > Window-matched pre-runs).
- Env: `MICH_COMPOSER_DIR` (API, writable, SQLite), `MICH_WORKER_URL` (API, e.g. `http://mich-options-worker:8080`). Unset = saved strategies and runs answer 503; preview and templates still work.
- **The screen** `/options/compose` (a third tab next to backtest and paper; design and screenshots in `~/boss/projects/mich-options/design/composer/`): pick a template or Blank, then edit rows (Holding, up to four Legs, Only when,
  Period). The shape of the payoff at expiry redraws as you change anything (drag a strike on the chart or on its price line) and the sentence under the title rewrites itself with the changed words underlined; the
  minimum capital comes with it. Run shows the `/options` result with an optional overlay of another strategy; Save names it and puts it under **Mine** in the `/options` picker; a saved strategy's `/options` page has Edit.
  Files: `web/components/compose/*` (the page and its parts), `web/lib/compose.ts` (API client), `web/lib/compose-draft.ts` (editing rules and words), `web/lib/overlay.ts`, `web/app/compose.css`. The web proxy passes
  the composer's routes (GET templates, strategies, run/<id>; POST preview, run, strategies; DELETE strategies/MINE_XXXXXXXX), JSON and same origin only. The draft (the spec, period, saved id) is kept in this browser's
  `localStorage` (`mich-compose-draft`).

## Futures (private)

Two views of the same futures markets, behind the existing login like the rest of `/options` (fourth tab in the options bar, `futures`; no link from the public site; `/options/sentiment` redirects here):

- **`/options/futures` (Prices):** every market with its most active contract (ES Mar 2027 at 7,441.50), the day's change and a search by name, code or ETF. Open a market: every live expiry with its price and change, price history of the contract (or the front-month series since 2000, loaded when asked for), prices across expiries against 20 sessions earlier, fund positioning (CFTC), and its smaller listings.
- **`/options/futures/trend` (Trend):** price against a short and a long average (20 and 50 days at first). Two sliders with steppers set the lengths, and every market, tally and chart follows at once (computed in the browser from the closes already loaded); the choice is remembered in the browser.

The data is built offline by `histdata/futures` and only read here: contract prices from FinzData (free key, nightly main run plus hourly top-ups) and Yahoo (history and front-month series), roll-adjusted closes from MarketParquet (Trend), weekly CFTC positioning. The API holds no vendor key and never calls a vendor.

- **API** (Access JWT + allowed email like its siblings, `private, no-store`): `GET /api/options/futures` (the board, 45 KB), `/futures/<SYM>` (one market, fetched when it opens), `/futures/<SYM>/front` (the front-month series), `/futures/closes` (the Trend closes, 0.67 MB raw, 104 KB gzipped). `mich_api/futures.py` checks each document, keeps only the fields the page uses and matches any market named in a request against the board's own list;
  it re-reads files when they change (no restart) and answers 503 `futures_unavailable` when one is missing, too big or malformed. Env: `MICH_FUTURES_DIR` (default `/data/mich/futures`, mount the **folder** read-only).
- **Page:** `web/components/futures/*`, `web/lib/futures*.ts`, `web/app/futures.css`. **Every market and every live expiry is reachable**, and one the vendor adds later appears with no code change. Spec and shots: `~/boss/projects/mich-sentiment/design-v2/` and `.../build-shots-v2/`.
- Tests: `just check api web histdata` (`tests/api/test_futures_api.py`, `web/tests/futures*.test.ts`, `proxy.test.ts`, the shared examples in `api-examples/futures/`).

## Deploy

Not deployed from here. See `deploy/compose.example.yaml` and "Deploying" in `CLAUDE.md`. In short: build `api/` and
`web/`, mount the data folder read-only, publish only the web container on a loopback port, point the Cloudflare
tunnel for mich.g1zoolu.com at it, health checks on `/healthz`.

## Config

| Variable | Container | Default | Meaning |
|---|---|---|---|
| `MICH_DATA_DIR` | api | `/data/mich/nasdaq` | Parquet folder (mount read-only) |
| `MICH_INDEX_DIR` | api | `/data/mich/sp500` | Index-membership tables from `histdata/sp500` (mount read-only; optional: without it `u=` answers 422 and `indexes` is empty) |
| `MICH_CACHE_DIR` | api | `/cache` | Where the catalogue cache is written (tmpfs is fine) |
| `MICH_COMPUTE_TIMEOUT_S` | api | `10` | Per-run compute cap |
| `MICH_MAX_CONCURRENT_RUNS` | api | `3` | Runs computing at once |
| `MICH_RUN_RATE_BURST` / `_PER_MIN` | api | `10` / `20` | Per-visitor run limit |
| `MICH_GLOBAL_RUN_BURST` / `_PER_MIN` | api | `30` / `240` | Whole-site cap on fresh computations |
| `MICH_LIGHT_RATE_BURST` / `_PER_MIN` | api | `60` / `240` | Per-visitor limit for search, range, meta |
| `MICH_OPTIONS_DIR` | api | `/data/mich/options-results` | Pre-run options results (mount read-only; optional) |
| `MICH_FUTURES_DIR` | api | `/data/mich/futures` | Folder `histdata/futures` writes (`prices/`, `sentiment.json`; mount the folder read-only; optional: missing = `/api/options/futures*` answer 503). No vendor key in the container |
| `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD`, `ALLOWED_EMAILS` | api | unset | Cloudflare Access check for `/api/options/*`; all three or none (none = those routes answer 503) |
| `MICH_PAPER_DIR` | api, paper trader | unset (api) / `/data/mich/paper` (trader) | Spool directory: the API mounts `inbox/` read-write and `public/` read-only; the trader mounts the whole directory |
| `MICH_COMPOSER_DIR` | api | unset | Saved strategies (SQLite `composer.db`); writable mount, host `~/data/mich/composer/`, directory owned by uid 10001. Unset = save/run answer 503 |
| `MICH_WORKER_URL` | api | unset | The options worker, `http://mich-options-worker:8080` on the private `composer` network |
| `MICH_WORKER_CACHE` / `MICH_WORKER_JOB_TIMEOUT_S` / `MICH_WORKER_MAX_QUEUE` | worker | `/cache` / `240` / `30` | Results cache directory (writable), per-job timeout, waiting jobs allowed |
| `API_URL` | web | `http://mich-sim-api:8000` | Where the web container proxies `/api/*` |

The API and web containers hold no secrets (the Access AUD tag and team domain are identifiers, not credentials); the paper trader reads an Alpaca paper key file (`ALPACA_API_KEY`, `ALPACA_SECRET_KEY`), and the host jobs read their own env files. Data is refreshed daily by `histdata/daily` (`uv run python -m mich_daily`, see its README; the status file is `~/data/mich/status/daily_update.json`); restart the API afterwards, it picks up new files at the
next restart because the catalogue cache is keyed on the data files.
