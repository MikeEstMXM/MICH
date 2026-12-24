# api/scripts: `run_options.py`, the options pre-run

Runs on the **host**, in citronix's venv, never in a container and never on a request:

```
~/code/MikeEstMXM/citronix-f1/.venv/bin/python api/scripts/run_options.py [--force] [--jobs N]
```

citronix = fork `MikeEstMXM/citronix-f1`, branch main, **never edited**; the script refuses a dirty tree or a branch other than main (venv: `uv sync --frozen --python 3.12 --no-dev` there). About 6 min with 4 processes.
The weekly `citronix-sync` job reruns it after a non-bot upstream change to citronix.

- 10 strategies + `SPY_BUY_HOLD` x 5 periods (2010-2023, 2010-2015, 2016-2023, 2020, 2022), default constructor params, engine settings as citronix's own CLI (100,000 start, 4.5%).
- Each period is a separate run from its first session. The HMM governor preloads up to 859 earlier sessions by itself; the SMA-based strategies only see the run, as in citronix's CLI.
- Output goes to `--out`, default `$MICH_OPTIONS_DIR` or `~/data/mich/options-results/` (the **results** meaning of that name; the worker's meaning is raw chains, see the root `CLAUDE.md`):
  `<STRATEGY>__<period>.json` + `manifest.json`, written **last**: citronix commit, code version, strategies with labels and params as display text, periods, `summary` {period: {strategy|SPY_BUY_HOLD: {cagr, max_dd}}}, per-file size + sha256.
  Same citronix commit + same code version = no-op rerun. The API's reading rules for the files: `api/mich_api/CLAUDE.md`, "Options results".
- It locks `<out>/.run.lock`, deletes only its own `<STRATEGY>__<period>.json` files and builds everything in memory before writing.
- `SPY_BUY_HOLD` is citronix's benchmark (whole shares, dividends held as 4.5% cash, not total return), so it depends on the start date: see `docs/decisions.md`.
- Stats are computed by `mich_engine.metrics` on citronix's daily NAV; a period of >= 0.95 y gets CAGR with `cagr_under_year: true` (MICH blanks it under one year).
- **Only real data:** 2010-01-04..2023-12-29. The script refuses a store that reaches 2024+ (synthetic).
- **Editing this file changes its code version, which makes the host rerun everything.** Composer window-matched runs take their strategy list from `api/mich_composer/builtins.py` instead; keep the two lists equal (a test pins them).
- Tests: `api/tests/api/test_options_*.py` with `tests/options_kit.py`. The Docker test stage copies `scripts/`; the image has no git, so git-based tests skip there.
