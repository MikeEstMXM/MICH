# worker: `mich-options-worker`, the composer's backtest engine

Compiles a composed spec (JSON, see `api/mich_composer/CLAUDE.md` and `docs/composer-spec.md`) into a citronix strategy and runs it. **Read `api/mich_composer/CLAUDE.md` first: most worker edits depend on the spec rules there,**
and `api/mich_composer` is shared with the API, so a change in it needs `just check api worker`. How it runs and its env: `README.md`. Decisions: `docs/decisions.md` > Composer, > Composer on QQQ.
The API side (routes, priorities, matched runs): `api/mich_api/CLAUDE.md`.

## Shape

- Own `uv` project, python 3.12. citronix is **vendored at the pinned commit** (`CITRONIX_COMMIT` -> `build.sh --vendor` -> `vendor/citronix`, git-ignored); the image is built with `worker/build.sh`, build context = repo root. The weekly citronix sync rewrites the pin uncommitted and rebuilds the image.
- The API never imports citronix; it talks HTTP to this worker. The worker validates every spec again, queues jobs (served `user` first, then `prerun`, then `background`; one CPU-bound job at a time), runs each in a **child process killed on timeout**, and caches results by (citronix commit, code version, spec hash, dates).
- No internet, no secrets. Its results cache (`MICH_WORKER_CACHE`) is writable and safe to delete.
- **`MICH_OPTIONS_DIR` here is the folder of raw option chains** (`<dir>/<SYM>/*.parquet`, default `/data/mich/options`), not the API's pre-run results folder (root `CLAUDE.md`, "Data facts").

## The compiler is pinned to the built-ins (gates)

- **Gate A** `tests/test_gate.py` (real data, ~4 min, in `just check-full`) runs the three verified templates against `SPYCollar95_110Strategy`, `PartialCoveredCallStrategy`, `SPYPutSpreadCollarStrategy`:
  2010-2023 must be exact (every daily NAV), the other standard periods within 1e-5. `tests/test_compiler.py` is the same equality on a synthetic chain (fast, no data) plus every feature.
- `execution.no_quote` exists because the built-ins treat a missing quote three different ways. **Do not "simplify" `_quote` or the order of work in `on_step` (`compiler.py`) without rerunning Gate A.**
- Gate A must stay exact on SPY after any change to `underlying.py` or `compiler.py`.
- **Gate B** (`tests/test_gate_b.py`, `scripts/gate_b_table.py`) is the QQQ collar against citronix's collar logic on real QQQ data (exact on all five periods; skipped if `~/data/mich/options/QQQ` is missing). Its reference is `SPYCollar95_110Strategy` with only the SPY spots pointed at the symbol
  (`tests/gate_kit.py`); citronix's own `strategies/collar.py` takes a symbol but only writes orders with made-up OCC ids, so it cannot run through the engine.

## Symbols (SPY | QQQ)

- A symbol runs through citronix with a MICH-side mixin (`mich_worker/underlying.py`: shares key, dividends, early assignment, benchmark) and one store per symbol (`symbols.py`: SPY as always from citronix's fixtures; others from `$MICH_OPTIONS_DIR/<SYM>/`; shared `DGS3MO.csv`; QQQ dividends from `mich_worker/data/dividends/QQQ.csv`). citronix itself stays unedited.
  The SPY coupling in citronix (ledger key, `get_dividend("SPY")`, `{"SPY": spot}`, benchmark) is what the mixin overrides.
- Date windows come from the data (`/healthz` > `runner.symbols`). One bad non-SPY folder must not take SPY down: it is reported in `/healthz` and not served.
- **Dividend CSVs** need their `# covers: A..B` line (written by `scripts/fetch_dividends.py`); the worker checks it against the file's ex-dates and the data.
- **QQQ data comes from `scripts/ingest_optionsdx.py`** (rules, report, refusals: `docs/qqq-data-quality.md`, `docs/decisions.md` > QQQ data and screen). Never hand-edit the parquet; rerun the ingest.
- The runner refuses data past 2023 (real data only), so citronix's synthetic `QQQ_2024` can never be served; tests move it into 2023 with `conftest.make_mini_qqq`.

## Traps

- The worker needs citronix's whole `fixtures/` directory (it holds `DGS3MO.csv`), not just `options_data`. citronix finds the SPY `DGS3MO.csv` two folders above the data folder, so other symbols get their rates explicitly.
- Tests need `CITRONIX_FIXTURES` or the default host path to citronix's `options_backtester/fixtures/`; `just check` reports it if missing. Setup: `worker/build.sh --vendor && cd worker && uv sync --frozen --python 3.12`.
  The worker suite is ~9 min with the real-data gates. Docker reference: `docker build -f worker/Dockerfile --target test -t x .`, citronix's `fixtures/` mounted at `/app/citronix/options_backtester/fixtures:ro`; remove the image after.
- The repo `.gitignore` has `data/`: a CSV under `worker/mich_worker/data/` needs its `!` line or it never reaches git and the image.
- `InstrumentMaster._registry` is process-wide: a test that installs dividends must restore it.
- A script that imports both `api/tests` and `worker/tests` must put `worker` first on `sys.path`.
- Saved strategies come from older code: that is the API's job (`_load`), but a worker change to what a spec means needs a `SCHEMA_VERSION` bump (`api/mich_composer/CLAUDE.md`).
