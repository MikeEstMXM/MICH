# mich-options-worker

Runs **composed** options strategies (specs from `docs/composer-spec.md`) on citronix and answers the MICH API over HTTP on a private network.
Private: no published port, no internet, no secrets. The API is its only caller and never imports citronix.

## What it is
* `mich_worker/compiler.py`: spec -> a citronix `HistoricalStrategy` subclass (the engine's chain loading, fills through `ExecutionMatcher`,
  fees through `TransactionCostModel`, cash settlement through `OptionLifecycleManager`, NAV marks).
* `mich_worker/runner.py`: a long-lived **child process** that builds citronix's data store once (~6 s) and runs jobs; the parent kills it on a
  timeout and starts a new one (a thread cannot be interrupted). Results go through MICH's own `mich_composer.shape.convert_core` (same
  metrics code as the pre-run script): `{amount, range, series, stats}`; the API adds the header.
* `mich_worker/jobs.py`: one job at a time. A person's Run (`priority: user`) goes before save-time pre-runs (`prerun`), never interrupting what runs.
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

## Run, test
```
worker/build.sh                      # vendor citronix at the pin + docker build (mich-options-worker:local, context = repo root)
worker/build.sh --vendor && cd worker && uv sync --python 3.12
uv run pytest -q                     # synthetic-chain tests always; gate + runner + service tests when CITRONIX_FIXTURES (or the default host path) has the data
uv run python scripts/gate_table.py  # the correctness table (about 4 minutes)
```
Config (env): `MICH_WORKER_PORT` 8080, `MICH_WORKER_HOST` 0.0.0.0, `MICH_WORKER_CACHE` /cache, `MICH_WORKER_JOB_TIMEOUT_S` 240, `MICH_WORKER_MAX_QUEUE` 30,
`MICH_CITRONIX_COMMIT` (override the commit used in cache keys).

## Run times (this host: 8 cores, one run at a time, a person waits for these)
See `docs/decisions.md` > Composer > Run times.
