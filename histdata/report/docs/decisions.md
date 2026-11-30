# decisions.md: histdata/report

Built 2026-11-30 on branch `histdata/report` (off `histdata/bars`, with `histdata/crosscheck` merged in; not merged to main).

## Choices

* **Own package `mich_report` with its own `pyproject.toml`**, like `mich_bars` and `mich_crosscheck`, instead of `python -m histdata.report` from the brief: the siblings are separate uv projects and a `histdata` package would need a shared parent project. Run with `uv run python -m mich_report`.
* **Recompute, do not copy.** Per-symbol facts (missing sessions, flats, tails, bridges) are recomputed from the raw Parquet with numpy (about 10 s for 25.6 M rows) and checked against the bulk-pull card's `symbol_summary` / `bars_validation.json`: all 7 summary counts are equal (this is also written into `results.json`).
* **Row level, not symbol level.** The universe is rows (one security each); bars are per symbol. "Has bars" is the brief's test; the stricter "traded bars inside the row's own dates" is added because reused tickers make "the symbol has bars" misleading (255 of 396 pre-2016 delistings that "have bars" share their ticker with another row).
* **Own-date window** `[list_date - 60 d, delist_date + 5 d]`: `list_date` is a late bound (first snapshot that saw the symbol), `delist_date` is a later bound on the last trade (+5 days is the slack `mich_bars.eras` already uses). Rows with no delist date use `first_absent_date` if delisted, else an open end. No sensitivity test was run.
* **"Clean" subset** (single universe row on the symbol, no bridge) next to "all" for the last-bar-vs-delist-date statistics, because on reused tickers the last bar belongs to a later company (95th percentile 1,251 days on all rows vs 0 on clean rows).
* **Short hole vs dormant run at 60 sessions** (about 3 months). Of 365 gap runs, 280 are dormant (99.88% of missing sessions); the split is not sensitive to the exact threshold (3 runs between 60 and 250).
* **Rename check = identical closes on the overlap**, not name matching: for 1,869 old to new ticker pairs, compare raw closes on shared dates; >= 99% identical = "same history under both tickers".
* **Report numbers all come from `results.json`** through `render.py`; the only constants typed into the text are the Massive price list (read from massive.com/pricing on 2026-11-30, cited in the text), examples named from the data (MGPI/CASK, ABP/ABPWW, BRCM/AVGO) and quotes from `histdata/crosscheck/RESULT.md` (labelled).

## Findings the brief did not ask for (found while building)

* Alpaca re-labels a renamed company's whole history under the new ticker and keeps a copy under the old one: 811 of 1,869 rename pairs return identical closes on all shared days (627,872 bars). A symbol-keyed simulator double counts them.
* Dormant gaps (a ticker silent for 60+ sessions) are a detector for reused tickers: 100 single-row universe symbols have one that the CIK-based reuse test did not flag.
* Flat tails after the last trade are concentrated in delistings from 2023 on (18% to 33% per year vs about 2% for 2016 to 2022), and one day (2025-03-21) ends 82 of the 714 tails that stopped before the data ends. Cause unknown.
* The `asof` re-pull fully cleans 159 of 720 contaminated reuse rows and introduces foreign bars in 22: a hint, not a fix.
* Massive Stocks Starter ($29/month) has 5 years of history, i.e. less than the free Alpaca data already held; only Advanced ($199/month, 20+ years) reaches before 2016. Not tested (no keys spent).

## Review (fresh subagent, 2026-11-30)

A reviewer with no context re-derived about 35 numbers with its own pandas code (all matched) and read the report and code critically. It found 22 problems, none in the arithmetic; all fixed:
`list_date` is a late bound (31% of single-row symbols have bars more than 60 days before it), so the report no longer recommends cutting at it and now separates bars *after* a row's end (reliable)
from bars *before* its start (ambiguous), with a sensitivity line (721 / 671 / 402 reuse rows depending on the lower slack); the `asof` table splits "still outside" into unchanged / fewer / more;
the cause guess for bars after delisting is split traded vs flat first; rename pairs with partly identical closes get their own class and are counted as distinct companies by CIK;
the cross-check agreement is shown for the 18 non-large-cap symbols as well; several causal sentences were softened ("probably", "not tested"); typed-in quotes are marked *quoted*; rounding of .5 medians fixed.

## Dead ends / bugs found by the tests

* `pd.qcut(..., labels=5 names, duplicates="drop")` fails when ties collapse bins; ranks are used first.
* A tail is "still running" only if it ends on the last day of the *data*, not the last day any tail ends.

## Known limits

* Heuristic causes (which delistings "trade after the delist date" because of a wrong date vs reuse) are guesses from patterns, not checked name by name.
* Reuse is detected by CIK, so same-CIK reorganisations and the 2,046 rows without a CIK are invisible (true affected share is higher).
* The Tiingo section is a 30-symbol hand-picked sample.
* The report reads `adjustment=all` only for defect counts; it does not use it for any other number. Raw is the master.
* Memory: about 2-3 GB while running (bars as numpy arrays).
