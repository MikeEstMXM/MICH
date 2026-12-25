# CLAUDE.md

Working notes for Claude Code and humans in this repo. Start with `README.md`; the reasons behind choices are in
`docs/decisions.md`.

**Each folder below has its own `CLAUDE.md` with the rules its code cannot tell you. Read the one for the folder you are
working in, plus this file.** Nested files hold rules and traps, not what the README or the code already says. A rule that
applies to every folder is in "Rules that hold everywhere" below, not repeated.

## What this repo is

**MICH Sim**: a public, read-only backtester over the MICH Nasdaq dataset (daily bars 2016-01-04 to the latest session,
about 20.5k symbols, about 8.5k of them delisted), plus a private `/options` section behind Cloudflare Access: SPY and QQQ
options strategies (pre-run results, a strategy composer, paper trading in an Alpaca paper account) and the futures
pages (a price board of real contracts, and a trend view with averages the user tunes).

## Folder map

| Folder | What | Notes to read |
|---|---|---|
| `api/mich_engine/` | The simulator. Pure Python, standard library only, no I/O. | `api/mich_engine/CLAUDE.md`: engine rules, adding a strategy |
| `api/mich_api/` | The HTTP layer: catalogue, DuckDB reads, validation, caps; every public and private route. | `api/mich_api/CLAUDE.md`: ticker reuse, index filter, private routes and JWT, options results, futures, paper bridge, composer routes, matched runs |
| `api/mich_composer/` | Composer spec, validation, sentence, payoff preview. Stdlib only; used by the API **and** the worker. | `api/mich_composer/CLAUDE.md` |
| `api/scripts/` | `run_options.py`: the host-side pre-run of the options strategies. | `api/scripts/CLAUDE.md` |
| `worker/` | `mich-options-worker`: the citronix compiler for composed strategies, gates, symbols. | `worker/CLAUDE.md` |
| `paper/` | `mich-paper-trader`: runs citronix strategies as books in an Alpaca paper account. | `paper/CLAUDE.md` |
| `web/` | Next.js + Tailwind: the public site, `/options`, paper, composer and futures pages; the proxy to the API. | `web/CLAUDE.md`, `web/components/compose/CLAUDE.md`, `web/components/futures/CLAUDE.md` |
| `histdata/` | Offline tools that build and refresh the data: universe, bars, crosscheck, report, sp500, daily, futures. Run on the host, not containers. | `histdata/CLAUDE.md`, `histdata/sp500/CLAUDE.md`, `histdata/daily/CLAUDE.md`, `histdata/futures/CLAUDE.md` |
| `api-examples/` | One JSON example per private API answer, checked by the API's tests, the web's tests and the trader's. | `api-examples/README.md`; "Adding a private feature" below |
| `deploy/` | `compose.example.yaml`: the whole deployment shape. | "Deploying" below |
| `scripts/`, `justfile` | `just check` / `just check-full` / `just examples`. | "Checks" below |
| `docs/` | `decisions.md` (why), `composer-spec.md`, QQQ data notes, design. | |
| `archive/dashboard/` | The old personal dashboard. The `mich-web` / `mich-api` containers still build from it. Do not mix it into the new app. | its own `CLAUDE.md` |

## Rules that hold everywhere

- **The data is read-only for the app.** `~/data/mich/nasdaq/` is never written by the API or web; only the `histdata` jobs write data, and only on the host.
- **Never join on the as-of ticker.** Bars are not stitched across renames or reused tickers; a ticker is not a company. Index membership is tied to the symbol the bars use for those dates (`histdata/sp500/CLAUDE.md`); holdings are keyed by security (`api/mich_api/CLAUDE.md`, "Ticker reuse").
- **Never take "today" from the calendar.** The calendar file runs to the end of next year; bars stop at the last completed session. The last session is whatever the data says (the app: the last bar; the daily job: `~/data/mich/status/daily_update.json`).
- **Private routes verify the Cloudflare Access JWT themselves, on every request.** Access in front of the site is not enough (other containers can reach the API). A new private route uses `mich_api/access.py` and gets a test; see `api/mich_api/CLAUDE.md`.
- **No link from the public site to a private page, ever.** `/options*` is reached by its address only; the site is `noindex` and `Disallow: /` (`web/app/robots.ts`) until the owner decides otherwise.
- **No warnings, disclaimers, flags or editorial text in the private UI** (options, paper, composer, futures), and none as fields in the private API's data (owner decision). Neutral state words only.
- **`/` (the public simulator) stays unchanged.** Shared components take optional props that render nothing when absent; a test pins the stats grid and headline. See `web/CLAUDE.md`.
- **citronix is never edited.** `~/code/MikeEstMXM/citronix-f1` (fork, branch main) must stay clean. It is only read (`api/scripts/run_options.py` runs in its venv) or vendored at a pinned commit (`paper/CITRONIX_COMMIT`, `worker/CITRONIX_COMMIT`; the weekly `citronix-sync.timer` rewrites both pins uncommitted in the main checkout: commit them). A change MICH needs goes in a MICH-side mixin or subclass.
- **Never test against the live `~/data/mich/paper`** (the real books). Use a throwaway `MICH_PAPER_DIR`.
- **The API holds no Alpaca keys and no vendor key,** and never calls a vendor. Keys live in the trader's mounted file and in the host jobs' env files, by name only; never in code, git, chat or logs.
- **Public API:** GET only, no write endpoint, no raw prices, every input validated. The private POST/DELETE routes are the listed exceptions (`api/mich_api/CLAUDE.md`).

## Data facts (verified, not assumed)

Data lives in `~/data/mich/nasdaq/` (`MICH_DATA_DIR`), **read-only**: `bars/adjustment=all|raw/letter=X/part-0.parquet`,
`bars/calendar.parquet`, `universe/universe.parquet`, `bars/symbol_summary.parquet`. Everything under `~/data/mich/`:

| Folder | Content | Written by | Read by |
|---|---|---|---|
| `nasdaq/` | bars, calendar, universe | `histdata/daily` | API (read-only) |
| `sp500/` | index membership (`MICH_INDEX_DIR` in the API, `MICH_SP500_DIR` in the build) | `histdata/sp500`, via daily | API (read-only, optional) |
| `options-results/` | pre-run results + `manifest.json` | `api/scripts/run_options.py` | API (read-only) |
| `options/` | raw option chains per symbol (`<SYM>/*.parquet`, QQQ) | `worker/scripts/ingest_optionsdx.py` | worker (read-only) |
| `futures/` | `prices/` (board, per-market documents, front-month files), `sentiment.json`, `bars.parquet`, `cftc.parquet`; beside them the jobs' own `finzdata/`, `yahoo/` | `histdata/futures` | API (the folder, read-only; only `prices/` and `sentiment.json`) |
| `composer/` | `composer.db`: saved strategies, matched runs | the API | the API (**writable**) |
| `paper/` | `books.db`, `public/`, `inbox/`, `cli/`, `notify/`, `archive/` | the trader (the API writes `inbox/` only) | both |
| `status/` | `daily_update.json`, `futures_update.json` | the jobs | the watchers |
| `secrets/` | key files | the owner | the host jobs |

- **`MICH_OPTIONS_DIR` means two things.** In the API it is the folder of **pre-run results** (default `/data/mich/options-results`). In the worker it is the folder of **raw option chains**, `<dir>/<SYM>/*.parquet` (default `/data/mich/options`). `run_options.py --out` takes the results meaning. Never point one at the other's folder.
- **Dividends: `adjustment=all` includes them.** Checked on KO: the adjusted/raw ratio is 0.716 on 2016-01-04, steps up by
  0.6-0.9% on each of ~43 quarterly ex-dates and ends at 1.000. Nothing else moves it (KO had no split). So adjusted prices
  are **total-return** prices: splits and dividends reinvested at the ex-date. `tests/api/test_real_data.py::test_adjusted_series_includes_dividends` pins this.
- `all` is a moving target (each new split or dividend rewrites history), so the same run can differ slightly after a data
  refresh. Raw is the master and is used only to show real prices next to the maths.
- **The calendar runs to the end of next year but bars stop at the last completed session.** The app takes its sessions from the calendar only up to the last bar.
- Three symbols (JTAI, LDTC, PRSR) have negative adjusted prices; the API refuses to simulate them (`bad_data`). About a
  hundred symbols have adjusted prices above 1e6 from compounded reverse splits; their returns are consistent with the
  series (checked on BINI) but they were not validated one by one.
- ~8.4k symbols have bars but no universe row (Alpaca-only: NYSE names such as KO, ETFs such as SPY, many warrants). They
  are searchable and simulatable but have no name. Universe names are cleaned (`- Common Stock` removed).
- **Delisting dates:** Alpaca flat-fills untraded sessions after a delisting with volume 0. The app treats the last session
  with volume > 0 as the last trade. The universe's official `delist_date` can be weeks later (SIVB: last trade
  2023-03-09, delisted 2023-05-12); the API returns both.
- Counts in these notes are approximate and move with the daily update. Current numbers: `~/data/mich/status/daily_update.json`, `~/data/mich/sp500/BUILD.json`.

## Adding a private feature (an API answer and a page)

The agreement between the two sides is a committed example, `api-examples/<area>/<name>.json` (format and who checks it: `api-examples/README.md`). **Agree and commit the example first, then build the API and the page in parallel.**

1. Copy the closest example and edit it into the answer you want (`request`, `sent` for a POST, `status`, `body`), and its error and waiting states (a 422, "pending", "unavailable", "not ready yet"). Synthetic data only. List the new names in `api-examples/pending.txt` (so `just check` stays green until the API builds them) and commit. `just examples` never deletes a file listed there.
2. **API:** make the real answer equal it. Add the builder and the name to `api/tests/examples_kit.py` (`PLAIN_EXAMPLES`, or `WORKER_EXAMPLES` when it needs the worker) and take the name off `pending.txt`; `just check api` fails with a diff until the API answers exactly the example. Then the route's own rules: `api/mich_api/CLAUDE.md`, "Private routes".
3. **Page:** in a test, `fits<Type>(example.body)` (it does not compile if the type in `web/lib` and the example disagree) and `replay(example, () => client())` (checks the client asks the way the example says and reads the answer). The page can be built before the API exists. `npm test` alone does not type-check; `just check web` (`npm run typecheck`) does. Proxy row and `web/CLAUDE.md` rules as for any private route.
4. A mismatch is a decision, not a regeneration: either the API or the example is wrong. When the API is right, `just examples` rewrites the files and prints the diff, and the page follows it. Never edit an expected value to make a test pass.

## Checks

- **`just check`** (quick, about 1.5 min: api, web, worker, paper and the histdata tools at the same time; leaves out real-data tests, tests over 3-5 s and the paper fuzz files) and **`just check-full`**
  (about 6 min, before handover: adds the real-data and worker gates, every slow test, `next build`; leaves out `paper/scripts/e2e.py`). One area: `just check api` (also `web`, `worker`, `paper`, `histdata`).
  `just` is in `~/.local/bin`. A missing venv, vendor folder, `node_modules` or real data is reported with its fix, never counted as a pass. The logic is `scripts/check.py`; which tests are "slow" is its `slow` lists. Why: `docs/decisions.md` > One check command.
- A fresh worktree has no venvs, `node_modules` or vendored citronix (all git-ignored): `paper/build.sh --vendor && (cd paper && uv sync --frozen --python 3.12)`, `(cd api && uv sync --frozen)`, `worker/build.sh --vendor && (cd worker && uv sync --frozen --python 3.12)`, `uv sync --frozen` in each `histdata/*`, `(cd web && npm ci)`.
- **`just examples`** rewrites `api-examples/` from what the API answers now and shows the diff (above; `api-examples/README.md`). The API, web and paper tests check those files, so `just check` runs them.
- The Docker images are the reference (`node:22-alpine`, `python:3.12-slim`). Their test stages take `api-examples/` as a named build context: `docker build --target test --build-context examples=api-examples -t x api` (also `web`, `paper`).
- Don't run `next build` (also part of `check-full`) while a `next start` from `web/` is running.
- Stop only processes you started, by PID or port (`ss -ltnp | grep :8105`). Never `pkill -f <pattern>`: it matches your own shell, and live app containers run as the same user.

## Deploying (done by @system-manager, not from here)

`deploy/compose.example.yaml` has the whole shape: API (non-root uid 10001, read-only root fs, tmpfs `/cache`, 1.5 GB), web
(loopback port, proxies `/api/*`, 384 MB), health checks on `/healthz`. The paper trader, the options worker and the
private `/options` settings are commented blocks, enabled together. Env and defaults: README "Config".

- **Secrets.** The API and web containers hold none (the Access AUD tag and team domain are identifiers, not credentials). The paper trader reads an **Alpaca paper key file** (`ALPACA_API_KEY`, `ALPACA_SECRET_KEY`; mounted read-only, never in compose or git). The host jobs read their own env files: `~/data/mich/secrets/alpaca.env` (daily), `~/sysop/secrets/marketparquet.env` (futures).
- **Mounts.** Data folders are read-only in the API (`nasdaq`, `sp500`, `options-results`, `futures`, paper `public/`). **Writable:** the API's paper `inbox/` and `composer/` folder (host dirs owned by uid 10001), the worker's `/cache`, and the trader's whole `paper/` folder.
- **State.** `~/data/mich/composer/composer.db` (saved strategies, matched runs) and `~/data/mich/paper/books.db` (the books: real paper positions) are state to back up (both are in restic). The catalogue cache and the worker's results cache are regenerable.
- **Rollback.** Point the compose at the previous commit and `docker compose up -d --build`, or remove the tunnel ingress rule and DNS record. The trader: Stop every book first (it closes the positions), and restart it only when no book is live and no run is in flight; `books.db` stays, re-init archives it and never deletes.
- The API needs outbound HTTPS to the Access team domain to fetch signing keys (the `egress` network); the worker has no network at all.
- Host timers (systemd user units, owned by @system-manager): `mich-daily.timer` 07:00 UTC (`histdata/daily`), `mich-futures.timer` 06:30 UTC (`histdata/futures`), `citronix-sync.timer` weekly.

## Conventions

- Python 3.12 in the containers; `uv` projects with `--frozen` lockfiles; TypeScript stays on 5.x (7 breaks Next's path aliases).
- Every project keeps a short `README.md` (how to run) and `docs/decisions.md` (why, dead ends); nested `CLAUDE.md` files hold rules and traps only.
- When a rule moves or changes, edit the file that owns it and fix the references to it (`grep -rn "CLAUDE.md"`).
