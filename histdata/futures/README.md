# histdata/futures: the sentiment data job

Keeps `~/data/mich/futures/` current for the private **MICH Sentiment** page: daily futures bars for every symbol the vendor serves
(130 so far), weekly CFTC positioning where the CFTC reports that market, and one computed `sentiment.json`. Offline tool, like its
siblings: it is not part of the API or the web app, and nothing here schedules itself. Plan: `~/boss/projects/mich-sentiment/plan.md`.

```bash
cd /home/mharm/code/MikeEstMXM/MICH-wt/sentiment/histdata/futures   # worktree of branch feat/sentiment; after the merge: MICH/histdata/futures
uv run --frozen python -m mich_futures            # the whole update; a timer would run exactly this
uv run --frozen python -m mich_futures --dry-run  # fetch + compute, write nothing (no files, log or lock)
uv run --frozen python -m mich_futures --today 2026-12-24
uv run --frozen pytest -q                          # 194 tests, no network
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

## Yahoo history (`mich_futures/yahoo/`, branch feat/futures-prices)

A one-time fill that is also safe to re-run: the futures history Yahoo's unofficial chart endpoint still serves, saved before listed contracts
expire and vanish. Plan: `~/boss/projects/mich-sentiment/plan-v2.md`. Separate from the v1 job above: it reads `sentiment.json` and `bars.parquet`
(to know which markets we hold and to check the mapping) and writes only under `~/data/mich/futures/yahoo/`. The v1 files are never touched.

```bash
cd histdata/futures
uv run --frozen python -m mich_futures.yahoo                      # every held market Yahoo carries (first run: 3,402 requests, 94 min, no 429; `--back-years 1` added 972 more)
uv run --frozen python -m mich_futures.yahoo --markets ES,CL      # some markets
uv run --frozen python -m mich_futures.yahoo --back-years 1       # also last year's expired contracts, if Yahoo still has them
uv run --frozen python -m mich_futures.yahoo --max-calls 500      # stop after 500 requests, resume later
uv run --frozen python -m mich_futures.yahoo --verify-only        # no requests: rebuild combined files, markets.json, status
uv run --frozen pytest -q                                          # the whole folder, no network
```

No account or key. One request at a time, 1.2 s apart (plus jitter), back-off 30/90/240 s on 429 and 5xx, and the run **stops** after 3 rate-limit
answers or 5 failing requests in a row (nothing saved is lost; the next run carries on). Yahoo answers 429 to `python-urllib` and to long browser
User-Agent strings; the client sends `mich-futures/0.1 (personal research)`, which is served.

| step | what |
|---|---|
| front | `ROOT=F` (e.g. `ES=F`) from its first bar; not roll-adjusted |
| contracts | every listed expiry, `ROOT<month><yy>.<EXCH>` (`ESH27.CME`), found by asking for each code (`contracts.Discovery`: current and next year month by month, later years only for the root's cycle, stop at the first empty year); full history in one call each |
| verify | the Yahoo root is checked against our own series by price (`verify.py`), result in `markets.json` |
| write | per-symbol files first (a stopped run loses nothing), then `catalogue.json`, the two combined files, `markets.json`, the status file |

Which Yahoo root is which of our markets is `yahoo/markets.py` (euro `6E` there / `E6` here, 30-year bond `ZB` / `US`, `LBR` / `LBS`, `EMD` / `EW`, `GD` / `GSCI`...).
Suffixes: CME, CBT, NYM, CMX, NYB. `NOT_ON_YAHOO` lists held markets Yahoo does not carry (all Eurex and Euronext, ICE Europe, VIX, ICE Brent...).

### Outputs (`~/data/mich/futures/yahoo/`; data never goes in git)

* `contract_bars.parquet`, `front_bars.parquet`: columns `our_symbol, yahoo_symbol, contract ('ESH27' or 'ES=F'), expiry_month ('2027-03'; empty for a
  front series), kind, date, source ('yahoo'), open, high, low, close, volume, flag`. Prices as traded, never adjusted. `expiry_month` is the month
  the exchange puts in the name; crude oil, natural gas, heating oil, gasoline and Brent stop trading in the month before it.
* `bars/<yahoo symbol>.parquet`: the same rows, one file per symbol; these are the working files, the two combined files are rebuilt from them.
* `catalogue.json`: every symbol ever asked for: `status` found|missing|gone|error, when it was checked, first/last date, bars, what was dropped and flagged, Yahoo's name and currency.
* `markets.json`: per held market the front series and each contract saved, the mapping check, and the held markets Yahoo lacks.
* `~/data/mich/status/futures_yahoo.json`: `state` ok|warn|partial|failed, calls, rows, markets whose mapping is weak, errors. Exit code 1 only when failed.

### What is dropped, what is flagged (`parse.py`)

Dropped: today's unfinished bar (a bar dated today before the 17:00 New York close), a bar with no close, a zero close, a second bar for a date, a negative
close on anything but crude oil (CL, MCL, QM: -37.63 on 2020-04-20 is real and kept). Flagged and kept (`flag` column, comma-joined): `partial`
(a past bar not stamped at the exchange's midnight: shortened sessions such as the day after Thanksgiving come as a frozen 09:30 snapshot), `ohlc`
(close or open outside the high-low range, or high below low: also real on index-future expiry days and in old COMEX settlement data), `zero_ohl`,
`vol_repeat` (same volume above 1,000 as the day before), `spike` (a close that jumps over 20 % and jumps back). Prices from Yahoo went through 32-bit floats
(1120.1800537109375): they are restored to the decimal Yahoo meant, Treasury fractions down to 1/256 are left exact.

### Resuming

`catalogue.json` is the state. A found symbol is asked again after `--refresh-hours` (20); a missing contract that has already expired is never asked
again, a missing future one after 7 days (new listings); a 404 on a found symbol is a blip until the contract has expired or has had no new bar for 14 days
(then `gone`, its bars stay); a front series never goes `gone`. Old bars Yahoo no longer serves are kept, the dates it still serves are replaced.
A re-run that learns nothing changes no file.

## Where things are decided

`mich_futures/definitions.py` is the one place for names, groups, ETF labels, main-market links and CFTC codes. A symbol the vendor adds
that is not in it still appears (code as name, no positioning). `docs/decisions.md`: why, and what is known to be shaky.

## Rollback

Delete `~/data/mich/futures/` and `~/data/mich/status/futures_update.json` (both only ours); nothing else reads them yet.
