# histdata/futures: the futures data jobs

Keeps `~/data/mich/futures/` current for the private **MICH Futures** pages (Prices and Trend); this first part is the closes and positioning job: daily futures bars for every symbol the vendor serves
(130 so far), weekly CFTC positioning where the CFTC reports that market, and one computed `sentiment.json`. Offline tool, like its
siblings: it is not part of the API or the web app. The schedule is a systemd user timer on the host (`CLAUDE.md`). Plan: `~/boss/projects/mich-sentiment/plan.md`.

```bash
cd /home/mharm/code/MikeEstMXM/MICH/histdata/futures
uv run --frozen python -m mich_futures            # the whole update; the systemd timer mich-futures.timer (06:30 UTC) runs exactly this
uv run --frozen python -m mich_futures --dry-run  # fetch + compute, write nothing (no files, log or lock)
uv run --frozen python -m mich_futures --today 2026-12-24
uv run --frozen pytest -q                          # about 300 tests, no network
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

The price job's main run also calls `yahoo/run.py refresh_front` every night (the last 10 days of each `ROOT=F`, nothing else, same client and pace) to keep the front series current for the API (`prices/front/`, below).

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

## Nightly contract prices (`mich_futures/prices/`, branch feat/futures-prices)

The price board of real contracts (ES Mar 2027 at 7,441.50), phone first. Plan: `~/boss/projects/mich-sentiment/plan-v2.md`. The v1 files above keep
updating unchanged (the Trend view and the live page need them): `python -m mich_futures.nightly` runs the v1 update and then this job, each with its own
status file and lock, and exits 1 if either failed.

**Two sources, split by evidence (`prices/split.py`).** Yahoo supplies **its group**: the markets where Yahoo carries the most active contract and every shared close of
the last 30 days (same contract, same day, Yahoo's `partial` and `spike` bars left out) is identical to FinzData's, at least 10 closes on 3 sessions (2026-12-25: 67 of 129 markets;
`prices/audit.json` > `groups` lists the others, each with its reason). FinzData supplies **the rest** (62), whose own calls come first. A market moves to FinzData's group the run after one
close differs and comes back when its last 30 days are clean; nothing is a fixed list. The group is recomputed from the bars held on every run. Each session:

* **Yahoo** (main run, `yahoo/daily.py`): for the markets of its group, the latest 5 days of every live contract we already know (about 650: most active contract of each market first, then the
  stalest), no discovery walk and no full history; now and then (every 14 days per market, at most 60 requests a run) it also asks for the contracts a market should have by last year's pattern
  and a new one is fetched in full once. 1.2 s plus jitter between requests, stops after three 429s, never fatal.
* **Never a doubtful Yahoo close**: an unfinished bar is never saved (`parse.py`), a `partial` or `spike` bar is not used, and a newest bar that jumped more than 20% from the contract's bar before
  cannot be told from a spike yet. A market with such a bar on its newest Yahoo session uses **none** of its Yahoo bars of that session (it keeps showing the session before, whole)
  and is not current, so it goes into FinzData's queue, behind FinzData's own group. A shortened session does this to most of the group.
* **FinzData** wins wherever both have a bar. Calls go to: its own group, full-size markets before their minis and duplicates (`relation` in `definitions.py`); then Yahoo-group markets that
  did not get the session; then, with what the key still allows, Yahoo-group markets in rotation (the one asked longest ago first; once a day each in a top-up), which keeps the agreement evidence fresh and refreshes the far
  expiries Yahoo lacks.
* **Volume**: Yahoo's newest bar of a contract can carry the day before's volume, and a bar flagged `vol_repeat` is a repeat. Such a bar is used for its close, with volume 0 and status
  `preliminary` (the board then ranks the contract by the bar before it, exactly as for a vendor bar whose volume is not in yet). The next day's refetch corrects it.
* **Current** = the date of the market's board row (its most active contract's last bar, from either source: `board.headlines`) is the newest session. So the hourly top-up sees a session that arrived from Yahoo, and a market whose most active contract missed the session is not current even if a thinner contract of it has the bar.

```bash
cd histdata/futures
uv run --frozen python -m mich_futures.nightly         # closes + positioning (v1), then contract prices: the one nightly command
uv run --frozen python -m mich_futures.prices          # the price job alone
uv run --frozen python -m mich_futures.prices --dry-run              # fetch + build, write nothing
uv run --frozen python -m mich_futures.prices --markets ES,CL --no-backup   # fetch only these (the board is still built from everything stored); no Yahoo at all
uv run --frozen python -m mich_futures.prices --topup                # the hourly top-up: at most 5 FinzData calls (not-current markets first, then the Yahoo group in rotation), none while blocked
uv run --frozen python -m mich_futures.nightly --topup               # the same through the nightly entry point (the v1 closes step is skipped)
```

Needs `~/sysop/secrets/finzdata.env` (mode 600, `FINZDATA_API_KEY=...`, a free FinzData account: personal use, last 30 days of daily bars). The key goes only into
one `X-API-Key` header, never into a URL, log or status file. With the split a normal session wants 63 FinzData calls (the list and the 62 markets of its own group, 1.6 s apart: 1.7 min of calls) and about 650 Yahoo requests (about 17 min); a few MB of downloads (the first night asks for the
whole 30 days, later nights for the last week of each market), a few hundred MB of RAM. **Call limits: see docs/decisions.md "Limits" and "The free-key allowance"**: the free key's real
allowance is about 5 calls an hour after its first ~115, far below the 1,000 a day it advertises. So the schedule is one **main run** (06:30 UTC, `mich_futures.nightly`) and then an **hourly
top-up** (`--topup`, timer proposal in `docs/topup-timer.md`). The main run takes Yahoo's group first and then asks FinzData for its own group, and stops at the first 429; a rate limit is remembered
in the status file as `finz_blocked_until_utc`, and neither mode calls during it.

| step | what | failure means |
|---|---|---|
| roots | `GET /v1/futures/roots`: the vendor's market list; a root whose newest bar is 10+ days old has ended | failed run |
| groups | `split.decide` from the bars held; the most active contract of each market from a first resolve | |
| yahoo | main run only: `yahoo/daily.py` for the Yahoo group (latest 5 days of every live contract we know, most active first; at most 1,320 s and 900 requests; never fatal) | warning; those markets wait for FinzData |
| fetch | `GET /v1/futures/daily?root=ES[&start=D]`: every contract of the market, one call per market; order: FinzData's group (full-size before minis, failed ones last, stalest first), Yahoo-group markets not current, then the Yahoo group in rotation; a market we hold is asked from 7 days before its newest bar, a new one for its whole 30 days | one market failing is skipped; a rate limit, or 10 minutes, stops the fetching (what arrived is published, the rest keep their last bars and go first next time); none of the asked markets answering, or more than half of them failing = failed run |
| merge | into `finzdata/contract_bars.parquet`: bars are never deleted; `preliminary` bars (the newest two sessions) are replaced, `final` ones corrected | |
| front | main run only: `yahoo/run.py refresh_front`: the last 10 days of `ROOT=F` for each held market with a Yahoo front series (about 71 requests, 1.2 s apart, back-off on 429, at most 100 requests and 15 min), merged into what is stored; never fatal | warning; the series held are used |
| resolve | FinzData wins; Yahoo fills what FinzData has not got where the two agree on shared days (`resolve.py`); doubtful, withheld and leading Yahoo bars left out as above | |
| build | board + one detail document per market, serialised in memory first | failed run |
| write | `finzdata/*`, `prices/front/<SYM>.json`, `prices/<version>/<SYM>.json`, `prices/audit.json`, then `prices/board.json` LAST (a market that lost its front series loses its file after it), then the status file | |

Exit code 0 = outputs are current (ok or warn), 1 = failed (nothing written, last good files stay). A main run inside a FinzData block (or refused on its first call or market) still takes Yahoo's group and publishes: exit 0, state `warn`, the block in the warnings. Only when it learned nothing from either source (no stored market list, or Yahoo made no request) is it **skipped**: exit 0, one `WARN ... blocked until ...` line, nothing published, and the status file keeps its last block (`state`, `markets_current`, `newest_session`, ...) with only a `note` added (the next run that gets past the block, top-up or main, drops it). One run at a time (`futures_prices.lock`). Re-running on
the same data changes no file (the version is a hash of everything served).

### The top-up (`--topup`)

Runs between two main runs, once an hour, and is built to spend nothing it has not got:

1. Reads the block from the status file first; while it holds, prints one line and returns (no network call, not even for the market list).
2. Works out which markets are **current** from the bars held, both sources: a market is current when it holds a bar and its newest bar date (FinzData's, or a Yahoo bar that is used) is >= the newest bar date over all markets. The markets
   considered are the vendor's live ones (`finzdata/roots.json`, the list the last main run stored); a market whose newest bar is 10+ days behind the others has ended and is neither current nor not current.
   A market never held has no bar: not current. When the first markets get a new session (from Yahoo's morning update or from FinzData), every other market is not current until its bars arrive.
3. Asks at most 5 markets: first the not-current ones (FinzData's group, then Yahoo-group markets that missed the session; full-size before minis; one not yet asked today before one already asked; none asked twice already today),
   then, with the calls left, Yahoo-group markets that are current and were not asked today (the one asked longest ago first). One try each (no retry, no sleep), stops at the first 429 and writes the block, then merges, builds and
   writes like the main run. No Yahoo request. Nothing new = no data file changes. Nothing to ask (no stored list; every market current and every Yahoo-group market already re-checked today) = no call, exit 0, one line;
   only the currency keys of the status file change, and only when they changed.

A market whose exchange was shut on the newest session stays not current; the twice-a-day cap keeps it from taking every hour's calls.
The status file carries `mode`, `markets_live`, `markets_current`, `markets_not_current[]` (names), `not_current_finz_only[]` (the not-current ones in FinzData's group: only it can supply them), `groups` (`yahoo`, `finzdata`, `reasons`),
`newest_session`, and for a main run `yahoo_daily` (requests, contracts, failed markets, why it stopped) and `yahoo_waiting[]` (Yahoo-group markets held back for a doubtful bar).

### Outputs (`~/data/mich/futures/prices/`, `finzdata/`; status `~/data/mich/status/futures_prices.json`, log `futures/logs/futures_prices.log`)

* `prices/board.json` (the opening payload, about 40 KB for 130 markets, 8 KB gzipped): `{schema, as_of, positioning_as_of, headline[], groups[], markets[], version}`; per
  market `symbol, name, group, subgroup, etf, main, relation, headline, currency, unit, decimals, contract, expiry, price, date, change, change_pct, volume, open_interest, expiries`
  (the most active contract; `change` is against the same contract's previous close; `decimals` is how many decimals the page shows the market's prices with: the most found in the price, the contract's last 20 closes and the other live expiries' prices (a deferred SR3 trades at 95.9325), capped at 6 significant figures but never below 2 for a price of 1 or more, `price_decimals` in `board.py`). Order as in v1 (headline markets first).
* `prices/front/<SYM>.json` (for the API, on demand): `{schema: 1, symbol, dates[], close[]}`, Yahoo's front-month series (`ROOT=F`, not roll-adjusted): ascending dates, one close per date, no `partial`
  bar, nothing for a market whose Yahoo mapping is a `mismatch` (ESG). Written before `board.json`; compact JSON; a file is rewritten only when its bytes change.
* `prices/<version>/<SYM>.json` (fetched when a market is opened; median 17 KB, largest 190 KB): the identity fields, `as_of`, `most_active`, `expiries[]` (every live expiry with
  `contract, expiry, price, date, change, change_pct, volume, open_interest`), `history{contract, dates[], close[], volume[]}` (the most active contract, all bars we hold),
  `curve{dates[], contracts{CODE: closes[]}}` (the last 260 sessions of every live expiry, null where it had no bar), `positioning` (the CFTC block of `sentiment.json`),
  `front` (`{first, last}` dates of `prices/front/<SYM>.json`, or `null` when the market has no front series) and `version`.
  The board's `version` names the folder: a reader takes the board first and the details of that version; the newest three versions are kept.
* `prices/audit.json` (not served): which sources hold each market, `groups` (the Yahoo group by name; every FinzData-group market with its reason and evidence), `yahoo_waiting`, FinzData/Yahoo conflicts, Yahoo contracts left out, markets that ended or have no live contract.
* `finzdata/fetch_state.json`: per market the date it was last asked and whether that failed (a failing market goes to the back of the queue; the stalest goes first).
* `finzdata/contract_bars.parquet`: every bar received (our_symbol, contract, expiry_month, date, source, open, high, low, close, volume, open_interest, status), as traded, never adjusted;
  `finzdata/roots.json`: the vendor's market list as last seen (names, exchange, currency, contract counts).

Definitions (code in `board.py`, each has a test): a contract is **live** if it has a bar on the market's newest session, or on the one before it unless its expiry month is
the current one; the **most active** is the live contract with a bar on the newest session and the highest volume, then open interest, then the nearest expiry; **change** is the
last close minus the previous close of the same contract (none across a gap of more than 7 days), so a roll never shows as a move; a market whose newest session is 10+ days behind
the others has ended and is not published; `open_interest` is null while the vendor has not published it (the newest session's bars carry 0 until the next night).

## Where things are decided

`mich_futures/definitions.py` is the one place for names, groups, ETF labels, main-market links and CFTC codes. A symbol the vendor adds
that is not in it still appears (code as name, no positioning). `docs/decisions.md`: why, and what is known to be shaky.

## Rollback

Delete `~/data/mich/futures/` and `~/data/mich/status/futures_update.json` (both only ours); nothing else reads them yet.
