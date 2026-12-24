# histdata/futures: the sentiment data job

Keeps `~/data/mich/futures/` current for the private **MICH Sentiment** page: daily futures bars for every symbol the vendor serves
(130 so far), weekly CFTC positioning where the CFTC reports that market, and one computed `sentiment.json`. Offline tool, like its
siblings: it is not part of the API or the web app, and nothing here schedules itself. Plan: `~/boss/projects/mich-sentiment/plan.md`.

```bash
cd /home/mharm/code/MikeEstMXM/MICH-wt/sentiment/histdata/futures   # worktree of branch feat/sentiment; after the merge: MICH/histdata/futures
uv run --frozen python -m mich_futures            # the whole update; a timer would run exactly this
uv run --frozen python -m mich_futures --dry-run  # fetch + compute, write nothing (no files, log or lock)
uv run --frozen python -m mich_futures --today 2026-12-24
uv run --frozen pytest -q                          # 92 tests, no network
```

Needs outbound internet and `~/sysop/secrets/marketparquet.env` (mode 600, `MARKETPARQUET_API_KEY=...`; a free MarketParquet
account). The key is read inside the process and goes only into one Authorization header; it is never printed or logged.
Takes about 13 s, 4 MB of downloads, ~1.8 MB of output, a few hundred MB of RAM. The vendor publishes after the US close (about
midnight ET); run it after that, once a day.

## What it does

| step | source | failure means |
|---|---|---|
| fetch | MarketParquet `futures_daily`, the last 365 days (free window), one parquet file per day, all symbols | **failed run** (nothing is written) |
| merge | into the accumulated bars; re-bases older bars when the vendor rewrote a block at a roll (`mich_futures/bars.py`) | |
| cftc | `publicreporting.cftc.gov` (Socrata, no key): Traders in Financial Futures `gpe5-46if`, Disaggregated `72hh-3qpy`, about 4 years | warning; the last good reports are used |
| build | `sentiment.json` in memory (`build.py`, `compute.py`) | **failed run** |
| write | `bars.parquet`, `cftc.parquet`, then `sentiment.json` last, each atomic and only if the bytes changed | |

Exit code 0 = outputs are current (state `ok` or `warn`), 1 = failed; a failed run leaves the last good files in place. Only one run
at a time (`~/data/mich/status/futures.lock`; a second exits 0 and says so). Re-running the same day changes no data file.

## Outputs (`MICH_FUTURES_DIR`, default `~/data/mich/futures/`; data never goes in git)

* `sentiment.json`: what the API will serve. `{schema, as_of, positioning_as_of, headline[], groups[], summary{}, markets[], version}`.
  Per market: `symbol, name, group, subgroup, etf, headline, main, relation (mini|micro|duplicate|alt-quote), identified,
  identity_basis (verified|web|convention), last_date, last_close, bars, moves{d1,d5,d21}, trend (up|flat|down|null), flags{repeats,
  stale, no_volume, ended, unchanged_run, unchanged_share_60, bad_bars}, chart{dates,close} (up to 252 sessions), positioning{side,
  net_pct, percentile, change_pts, report_date, reports, stale, participant, dataset, code} or null` (`stale`: last report 3+ weeks behind the newest). Headline markets come first in plan
  order; then the groups, each main market followed by its smaller listings. `summary` carries the text, the state and every input.
* `bars.parquet`: the vendor's values as last seen plus our factor `g` per date (bar used = raw x g on the prices). `cftc.parquet`: the weekly rows.
* `~/data/mich/status/futures_update.json` (`MICH_STATUS_DIR`): `state` ok|warn|failed, `last_date`, `positioning_as_of`, `symbols`,
  `new_bars`, `rebased[]`, `cftc`, `warnings`, `errors`, `finished_utc`, `last_success_utc`, `duration_s`. One log line also goes to
  `~/data/mich/futures/logs/futures_update.log`. `warn` is normal: it lists symbols that stopped trading or have stale prices.
  Suggested alert: `failed`, or `last_date` more than 4 days behind, or `finished_utc` older than 36 h.

## Definitions (the code is `mich_futures/compute.py`; every one has a test)

Moves: close against 1, 5, 21 sessions earlier. Trend: up if close > 20-day average > 50-day average, down if the reverse, else flat; null
under 50 bars or when the price is stale or the market ended. Positioning: (long - short) / open interest, futures-only; percentile
(mid-rank) within the latest 156 reports, null when fewer; change = points since the previous report. Summary: see the module docstring.

## Where things are decided

`mich_futures/definitions.py` is the one place for names, groups, ETF labels, main-market links and CFTC codes. A symbol the vendor adds
that is not in it still appears (code as name, no positioning). `docs/decisions.md`: why, and what is known to be shaky.

## Rollback

Delete `~/data/mich/futures/` and `~/data/mich/status/futures_update.json` (both only ours); nothing else reads them yet.
