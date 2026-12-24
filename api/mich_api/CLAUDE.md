# api/mich_api: the HTTP layer

FastAPI + DuckDB over the Parquet files, in front of `../mich_engine/` (which it must be the only caller of; the engine never imports from here).
Catalogue of securities, validation, caps, JSON shaping, and every route: the public simulator, and the 14 private `/api/options/*` routes.
Tests: `just check api` (`tests/api/test_examples.py` pins every private answer (sentiment excepted) to its example in `../api-examples/`). Env and defaults: README "Config". How the web side reaches it: `web/CLAUDE.md` (proxy).

## Public API rules

- GET only, no write endpoint, no raw prices in responses, no docs/openapi routes, every input validated with a 422 that names the field. The private routes below are the only POST/DELETE.
- Rate limit keyed on `CF-Connecting-IP`; compute cap enforced inside the engine loop (a deadline, so a slow run stops instead of piling up threads).
- One uvicorn worker on purpose: the rate limiter and the result cache are in-process.
- Relative periods are resolved to dates before a run, and the URL stores the dates (`p` is only a label).
- **Add a test for any new endpoint in `tests/api/test_validation.py`** (the route-list test fails until you do; it also pins the exact set of non-GET routes and of private routes).

## Ticker reuse: how holdings are keyed

A ticker is not a company. A holding is a **security** = one continuous trading life of one ticker, found from the bars (`catalog.py`):

- A *life* breaks between two traded sessions (volume > 0) that are at least 20 sessions apart **and** whose adjusted
  closes differ by more than 2x. A long silence alone does not split (thin warrants and units go quiet and return at the
  same price). About 20.9k securities from 20.5k symbols; about 420 symbols have 2 to 4 lives.
- Ids: `AAPL` for a symbol with one life; `GPOR@2021-05-18` (first trade date) for each life of a reused ticker. A bare
  ticker in a request resolves to the one life that overlaps the period, and is a 422 `ambiguous_symbol` (with the options)
  when several do.
- Name, type and official delist date come from `universe.parquet` by date overlap; a universe row is only used if it
  ended no earlier than 60 days before the life began, and an official delist date only if it is not more than 30 days
  before the last trade (a SPAC that re-lists under the same ticker would otherwise inherit the old date).
- Known gaps: a reuse with no dormant gap or a similar price is not detected; a thin security that goes quiet and comes
  back at a very different price (ECACR, PRPLW ...) is split although it is the same one. Both are rare.
- The API refuses a security with negative adjusted prices (`bad_data`) and returns both the last trade and the universe's official delist date (data facts: root `CLAUDE.md`).

## Index filter (S&P 500 membership)

`indexes.py` loads `MICH_INDEX_DIR` (default `/data/mich/sp500`, read-only, **optional**: without it `u=` answers 422 and `indexes` is empty).
`u=sp500` sets the engine's `members_only`: a run can **buy** a stock only on sessions where it is a member (rules: `../mich_engine/CLAUDE.md`).
`/api/symbols` and `/api/securities` list each security's membership ranges, `/api/meta` the loaded indexes. The membership file's
signature is part of the result-cache version, so a new file is never served from results cached under the old one. Build, data
and traps of the tables: `histdata/sp500/CLAUDE.md`. After a rebuild the API container needs a restart (the daily job does it).

## Private routes (`/api/options/*`)

Behind a path-scoped Cloudflare Access app **and** verified by the API on every request (`access.py`, pattern of `~/code/MikeEstMXM/courses/api`).
All 14 answer `private, no-store`:

| Route | Part | Notes |
|---|---|---|
| `GET meta`, `GET result?strategy=&period=` | `options.py` | pre-run results; `result?strategy=MINE_...` is a saved strategy (`composer.py`) |
| `GET sentiment` | `sentiment.py` | |
| `GET paper`, `POST paper/start`, `paper/stop`, `paper/reinit` | `paper.py` | the paper bridge |
| `GET templates`, `POST preview`, `POST run`, `GET run/{id}`, `GET strategies`, `POST strategies`, `DELETE strategies/{id}` | `composer.py` | the composer |

- **JWT, every request:** `Cf-Access-Jwt-Assertion`, RS256 against `https://<team>/cdn-cgi/access/certs` (cached 1 h, 24 h grace), `aud`, `iss`, `exp`/`iat`, `email` on the allow-list.
  401 missing/invalid, 403 wrong person, 503 cannot fetch keys or not configured. It **fails closed**: a malformed setting is logged and disables the routes, the public site stays up.
  Env: `CF_ACCESS_TEAM_DOMAIN`, `CF_ACCESS_AUD`, `ALLOWED_EMAILS` (all three or none). The container needs outbound HTTPS to the team domain.
  Tests use `tests/api/access_kit.py` (fake certs; PyJWT tokens use real time, only the key cache runs on a fake clock).
- **POST/DELETE** must be `application/json` and same-site (`json_body` / `check_same_site` in `main.py`: the Access cookie rides along on cross-site form posts, a form cannot send JSON). DELETE only on `strategies/MINE_XXXXXXXX`. Bodies: paper 4 KB, composer 16 KB.
- A new private route: `signed_in(request)` first, a 422 for unknown query parameters, `private, no-store`, a row in the route-list test, a row in the web proxy list (`web/app/api/[...path]/route.ts`, pinned by `web/tests/proxy.test.ts`), **its examples in `api-examples/`** (agreed and committed first; every answer and error state the page depends on, built in `tests/examples_kit.py`: root `CLAUDE.md`, "Adding a private feature"), and update this table.
- **Env name trap:** `MICH_OPTIONS_DIR` is the folder of pre-run **results** here; in the worker the same name means raw option chains (root `CLAUDE.md`, "Data facts").

### Options results (`options.py`)

Pre-run on the host by `../scripts/run_options.py` (see `api/scripts/CLAUDE.md`); never computed on request. `GET meta` (strategies, periods, labels, params, summary), `GET result`.

- **The manifest is the only authority:** names are matched against its lists, the file served is the one it lists (name pattern checked, no symlinks, size + sha256 verified), nothing from a request reaches a path.
  It re-reads when the manifest changes, so a script rerun needs no restart. 422 bad/unknown strategy or period, 503 data missing or mid-rewrite.
- Results have the shape of `/api/backtest` (series in dollars from `amount` = 10,000 at the period's first session, drawdowns, stats), but **stats come from `mich_engine.metrics` on citronix's daily NAV**, not from citronix, so they compare with the stock side.
  A period of >= 0.95 y (2020 is 0.997, 2022 is 0.988) gets the CAGR formula and `stats.*.cagr_under_year: true`.
- Citronix main carries a known defect (LIFE-P0-02) in two strategies, accepted by the owner until upstream merges develop; deliberately not flagged in data or UI.

### Sentiment (`sentiment.py`)

`GET /api/options/sentiment`; unknown query parameter = 422. `SentimentStore` re-reads `$MICH_FUTURES_DIR/sentiment.json` when its stat signature changes (the job renames a new file into place:
**mount the FOLDER read-only**, a single-file mount would keep the old inode), validates and **trims** it (`shape()`: only the fields the page uses; the job's `flags`, `identity_basis`, `dataset`, `code`, `text`, `thresholds` are dropped on purpose), and serves the bytes.
Missing, over 12 MB or malformed = 503 `sentiment_unavailable` (never a 500, never the previous file once the current one is bad). Numbers are bounded (`MAX_NUMBER`; JSON ints of 300+ digits raise OverflowError in `math.isfinite`, so `ArithmeticError` is caught).
No warnings, flags or caveat text as API fields. The page: `web/components/sentiment/CLAUDE.md`. The job: `histdata/futures/CLAUDE.md`.

### Paper bridge (`paper.py`)

The API holds **no keys** and shares **no database** with the trader (`paper/CLAUDE.md`). It writes `inbox/<id>.json` commands (start, stop, reinit) and reads `public/state.json` and `public/commands/<id>.json`; the trader re-validates every command.
Needs `MICH_PAPER_DIR` with two mounts: `public/` read-only and `inbox/` writable. Unset = those routes answer 503. Operator-only commands (`run`, `eod`, `minimums`) go through `cli/`, which the API does not mount.
Only the trader's own `accepted`/`pending` answer counts as sent. A snapshot older than 10 minutes means the trader is dead. Tests: `tests/api/test_paper_api.py`.

### Composer routes (`composer.py`) and matched runs (`matched.py`)

The API never imports citronix: it talks HTTP to `mich-options-worker` (`MICH_WORKER_URL`; `worker/CLAUDE.md`) and uses `api/mich_composer` for the spec (`api/mich_composer/CLAUDE.md`). Saved strategies live in SQLite `composer.db` under `MICH_COMPOSER_DIR` (writable mount owned by uid 10001; unset = save/run answer 503, preview still works; at most 50 saved).

- Saved ones show in `GET meta` as `mine` and are served by `result?strategy=MINE_...`. Rows saved by older code are read through `_load` (migrates v1 in memory, never rewritten); **never trust the `spec_hash` column** (`Composer._hash`); rows that no longer validate are skipped.
- **Pre-runs are picked up lazily** (`Composer.reconcile`, at most every 2 s, on any read), so the API keeps no state a restart could lose and a worker that forgot a job gets it again. A test that waits on `reconcile` needs 2 s.
- **Priorities** sent to the worker: a person's Run is `user`, the pre-runs of a save `prerun`, window-matched runs `background` (served last).
- **Window-matched runs** (table `matched_runs`; worker job kind `{builtin: KEY}`; keys in `mich_composer/builtins.py`): every SPY strategy (built-ins, saved) is also run over QQQ's window of each period chip that starts before QQQ's data. `meta` carries them as `matched` (+ `matched_pending`);
  a background loop in `main.py` keeps `reconcile` going, the page polls while pending; a dash = not done yet. At most 3 in flight, 3 attempts.
  **Editing `scripts/run_options.py` makes the host rerun everything** (its code version): change `builtins.py` instead and keep the two strategy lists equal (a test pins them).
- The preview prices with Black-Scholes at a stated volatility per symbol (in the response); only the curve's shape is exact. It needs the symbol's last close (`BarStore.last_close`, refreshed hourly); without it the preview still answers (strikes on a 100-dollar SPY, no minimum).
- Tests: the API tests run against a REAL worker server with a fake runner (no data needed). `test_composer_api.py` is ~80 s.
