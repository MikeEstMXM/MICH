# histdata/report: completeness report for the Nasdaq universe + Alpaca daily bars

Step 4 of the MICH histdata project (plan: `~/boss/projects/mich-nasdaq-data/plan.md`). Reads the Parquet files the earlier steps wrote
(`../universe`, `../bars`, `../crosscheck`) and computes every number in the completeness report. **Offline: no network, no API keys, no secrets.**

The report Michael reads: `~/bot-work/default/YYYY-MM-DD-nasdaq-alpaca-completeness.md` (plain summary first, short tables), with long lists as CSVs
next to it. Machine-readable copies of every table and `results.json` go to `~/data/mich/nasdaq/reports/completeness/`.

## Run

```bash
cd histdata/report
uv sync
uv run pytest -q                                 # 18 tests on a tiny synthetic data folder (no real data needed)
uv run python -m mich_report --date 2026-11-30   # ~30 s, 2-3 GB RAM; writes the markdown + CSVs + results.json
```

Options: `--date` (date in the file name, default today), `--no-adjusted` (skip the `adjustment=all` checks), `--out-user DIR`
(default `~/bot-work/default`, env `MICH_REPORT_DIR`), `--out-data DIR` (default `~/data/mich/nasdaq/reports/completeness`), data folder env `MICH_DATA_DIR`.
(The brief wrote `python -m histdata.report`; the package is `mich_report`, like its siblings `mich_bars` / `mich_crosscheck`, each with its own `pyproject.toml`.)

## What is here

| File | What |
|---|---|
| `mich_report/load.py` | readers; `Bars` = all bars as sorted numpy arrays (25.6 M rows, about 1.5 GB) |
| `mich_report/barfacts.py` | per-symbol facts: missing sessions vs the Alpaca calendar, flat bars, flat runs, last traded day, bridges |
| `mich_report/coverage.py` | universe row -> outcome (no symbol / not pulled / pulled, no bars / has bars) + "traded bars inside the row's own dates"; tables by group, delist year, type |
| `mich_report/gaps.py` | missing-session distribution, dormant vs short runs, clustering, worst offenders |
| `mich_report/delisting.py` | last bar vs delist date, bars after delisting, OTC cut-offs, flat tails |
| `mich_report/reuse.py` | reused tickers (plain vs `asof` pull), rename pairs (same history under two tickers) |
| `mich_report/crosscheck.py` | recomputes the Tiingo cross-check headline numbers from its per-day file |
| `mich_report/limits.py` | numbers for the gaps/limits section, universe recall vs Alpaca's asset list, `adjustment=all` defects |
| `mich_report/run.py` | runs everything once -> `(numbers dict, tables dict)` |
| `mich_report/render.py` | markdown from those two objects (no hand-typed numbers except the vendor price list, with its source) |
| `mich_report/__main__.py` | CLI, file writing |
| `tests/` | synthetic world with known answers (`conftest.py`) + unit tests + an end-to-end run |

## Definitions (shared brief)

* **has bars** = the row's symbol returned >= 1 bar. **own dates** (stricter) = traded bars (volume > 0) inside `[list_date - 60 d, delist_date + 5 d]` (open ends when a date is unknown).
* **missing session** = exchange session between a symbol's first and last bar with no bar. Runs of >= 60 in a row are **dormant**, shorter ones **short holes**.
* **flat bar** = O=H=L=C = previous close and volume 0. **last traded** = last bar with volume > 0. **bridge** = flat run of >= 5 followed by a > 10x jump.
* **terminal** = `terminal_delisting` in the universe (real end; not a rename or exchange move). **exact date** = delist basis `form25_effective_date` or `nasdaq_status_updates`.
* **clean** = the symbol belongs to exactly one universe row and has no bridge.

## Where things live

* Inputs: `~/data/mich/nasdaq/{universe/universe.parquet, bars/adjustment=raw|all, bars/bars_asof, bars/reuse_eras.parquet, bars/calendar.parquet, bars/symbol_manifest.parquet, reports/crosscheck/*}`.
* Config: none beyond the two env vars above; constants (window start, slack days, dormant threshold) in `mich_report/config.py`.
* The numbers reconcile with the bulk-pull card's `reports/bars_validation.json` (missing sessions, flat rows, tails, bridges); `results.json` carries the comparison (`raw_vs_validation`).

## Deployment

None. Offline analysis run by hand.
