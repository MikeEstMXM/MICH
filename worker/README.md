# mich-options-worker

Runs **composed** options strategies (specs from `docs/composer-spec.md`) on citronix and answers the MICH API over HTTP on a private network.
Private: no published port, no internet, no secrets. The API is its only caller and never imports citronix.

## What it is
* `mich_worker/underlying.py` + `symbols.py`: what makes the engine run any symbol, not only SPY (a mixin over citronix's strategy class, a symbol-aware buy-and-hold benchmark, one data store
  and dividend table per symbol). citronix is not edited. Details: `docs/decisions.md` > Composer on QQQ.
* `mich_worker/compiler.py`: spec -> a citronix `HistoricalStrategy` subclass (the engine's chain loading, fills through `ExecutionMatcher`,
  fees through `TransactionCostModel`, cash settlement through `OptionLifecycleManager`, NAV marks).
* `mich_worker/runner.py`: a long-lived **child process** that builds citronix's data store once (~6 s) and runs jobs; the parent kills it on a
  timeout and starts a new one (a thread cannot be interrupted). Results go through MICH's own `mich_composer.shape.convert_core` (same
  metrics code as the pre-run script): `{amount, range, series, stats}`; the API adds the header.
* `mich_worker/jobs.py`: one job at a time. A person's Run (`priority: user`) goes before save-time pre-runs (`prerun`), those before window-matched runs (`background`), never interrupting what runs.
  A job is a composer spec or `{builtin: KEY}` (one of the ten citronix built-ins over SPY's data; its summary carries the SPY buy-and-hold numbers too).
  Identical waiting jobs are joined; a finished one is answered from the cache. At most 30 waiting (429 after that).
* `mich_worker/cache.py`: `<MICH_WORKER_CACHE>/<citronix commit[:12]>-<code version>/<spec hash[:32]>__<from>__<to>.json`. The code version
  hashes the compiler, runner, spec rules, result shape and MICH's metrics, so editing any of them cannot serve a stale result.
* `mich_worker/server.py`: `GET /healthz`, `POST /jobs`, `GET /jobs/<id>[?result=1]`, `GET /results/<spec hash>?from=&to=`.

## Data and citronix
* citronix is vendored at the commit in `CITRONIX_COMMIT` by `build.sh` (`git archive`, strategy code only; never edited). A weekly citronix sync
  (`~/sysop/scripts/citronix-sync.sh`) updates this pin and `paper/CITRONIX_COMMIT` **uncommitted in the main checkout** (it never commits or
  pushes MICH), rebuilds the worker always and the paper trader only when idle (no live book, no run, empty inbox), and rolls back to the
  previous image if the health check fails. If you bump a pin by hand and commit it, the sync overwrites it only when the file is clean or
  equals the running commit; otherwise it refuses and notifies. Commit any `M */CITRONIX_COMMIT` you find (it equals the running image's commit).
* The options data is **not** in the image: mount citronix's whole `options_backtester/fixtures/` read-only at
  `/app/citronix/options_backtester/fixtures` (it holds `options_data/SPY` and `DGS3MO.csv`, the T-bill rates; without the csv every run
  would use a flat 4.5% and no longer match the pre-run). The runner refuses to start without the rates, or with data past 2023 (synthetic).

* **More symbols (QQQ):** `MICH_OPTIONS_DIR` (default `/data/mich/options`) holds `<SYMBOL>/*.parquet` in citronix's per-session schema; mount it read-only. A symbol with no folder is not served, and one whose folder is unusable (wrong symbol, past 2023, starts before the dividends, unreadable) is left out and listed in `/healthz` > `runner.problems`; SPY keeps running either way (the API says so;
  SPY alone is the deployment as it was). The T-bill rates are SPY's `DGS3MO.csv`, shared. Each symbol's first/last session comes from its data and is in `/healthz` > `runner.symbols`. QQQ's dividends are
  `mich_worker/data/dividends/QQQ.csv` (source and checks: `docs/decisions.md` > Composer on QQQ; rebuild with `scripts/fetch_dividends.py QQQ --write`, needs internet, the worker itself never does).
  The runner refuses to start if any symbol's data reaches past 2023 (citronix's synthetic sets).

## Run, test
```
worker/build.sh                      # vendor citronix at the pin + docker build (mich-options-worker:local, context = repo root)
worker/build.sh --vendor && cd worker && uv sync --python 3.12
just check worker                    # from the repo root: quick tests; `just check-full worker` adds the real-data gates (all tests need CITRONIX_FIXTURES or the default host path to citronix's fixtures/)
uv run python scripts/gate_table.py  # the correctness table (about 4 minutes)
uv run python scripts/gate_b_table.py # QQQ collar via the composer vs citronix's collar logic (needs ~/data/mich/options/QQQ)
uv run python scripts/gate_b_checks.py # independent checks on real QQQ (benchmark vs bars, a traced cycle): output is docs/qqq-gate-b-checks.md
# QQQ ingest (needs 7z): PYTHONPATH=vendor/citronix uv run --no-project --python 3.12 --with pandas --with pyarrow --with numpy --with exchange_calendars \
#   python scripts/ingest_optionsdx.py ingest --replace --days-csv ../docs/qqq-ingest-days.csv   (then the same with `report`)
```
Config (env): `MICH_OPTIONS_DIR` /data/mich/options, `MICH_WORKER_PORT` 8080, `MICH_WORKER_HOST` 0.0.0.0, `MICH_WORKER_CACHE` /cache, `MICH_WORKER_JOB_TIMEOUT_S` 240, `MICH_WORKER_MAX_QUEUE` 30,
`MICH_CITRONIX_COMMIT` (override the commit used in cache keys).

## Run times (this host: 8 cores, one run at a time, a person waits for these)
See `docs/decisions.md` > Composer > Run times.
