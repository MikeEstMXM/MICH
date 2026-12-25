# Decisions: histdata/futures

## Vendor: MarketParquet free plan (tested 2026-12-24)
* Free account = last 365 days of **daily** futures, 258 files, all symbols in each (130 symbols over the year, 129 on 2026-12-22; JB
  stopped 2026-02-06). Terms and data license allow personal and internal use; redistribution of raw files or a trivially transformed
  copy is not allowed. `sentiment.json` carries up to a year of closes per market: fine behind the login, **not** for a public page.
* Used the dated files through `manifest/futures_daily` (one API call + presigned downloads, 60 req/min limit). The per-symbol route
  (`/api/data/symbol/futures/{s}/daily.parquet`) only covers a curated list (no HG, DX, E6, VX) and was identical where it exists.
* Symbols differ from the plan in two places: 30-year bond `US`, euro `E6`. `AD` is the Canadian dollar (not Australian; `A6` is), found by ETF correlation.
* Daily bars are session bars (18:00-17:00 ET, settlement), so day moves differ from ETF moves; weekly return correlation with the ETF is
  0.97-1.0 for stocks, euro, bitcoin, 0.90-0.99 for the rest (UNG 0.92, UUP 0.91). Level checks against FRED: ES/SP500, NQ/NASDAQ100, YM/DJIA within 1 %, ZN/ZB move inversely to the 10y/30y yields (corr -0.95), CL vs WTI spot 0.92.

## The roll problem (the plan's "false jump" worry was right)
* The vendor says it re-bases only the trailing ~30 days at each roll. Measured: older bars stay on the old contract's level, so the series
  has a **step at the edge of the rewritten block**: ES +0.90 %, NQ +1.05 %, YM +0.42 % on 2026-11-16 (log(ES/SPX) jumps 0.28 -> 1.21 %). Bars
  before it are on the tick grid of the old contract; the block is off-grid (multiplied); bars after the roll are on the new grid.
  File `Last-Modified` shows files rewritten up to ~31 days back (most files date from the 2026-10-03 full re-base).
* Fix going forward (tested): `bars.py` keeps the vendor's raw bars and a factor `g` per date. A run of >= 3 consecutive dates rewritten by one
  constant factor R is a roll: every older bar (also those already out of the window) gets g x R. A lone changed bar is a correction.
  Raw is compared with raw, so a re-base is never undone the next night. Whole-history re-bases in pieces reset the window.
* **Not fixed: the step already inside today's window.** Bootstrap has no earlier snapshot. On ES/NQ/YM it was estimated by tick-grid search
  and moves the 50-day average by 0.2-0.4 %; the trend labels did not change (flat/flat/down either way). Other markets were not checked
  one by one (CL/NG/GC are rounded to the tick, so the grid trick shows nothing). Treat trends as slightly approximate until the next roll
  of each market passes through the job. The roll table is a paid feature (Complete Archive, $79 once); it would fix this exactly.
* Safety rules in the merge (from the independent review): a re-base must move the price by more than 5 rounding steps and all its dates must agree within 0.2 % of the
  run's first ratio (so tick-sized revisions and slow drifts are corrections); the newest run is the roll, other runs are corrections; the whole-history case joins older bars
  with (ratio at the oldest date) / (factor it already had). NaN, inf, None prices and rows dated after tomorrow are dropped; a partial newest day (< 20 symbols) is refused.
* One-bar vendor spikes (G on 2026-11-09 printed 1229.87 between 87.5 and 88.0) are dropped from every number (`flags.bad_bars`).

* A spike on the **newest** bar cannot be told from a real move until the next bar arrives, so it goes into that day's last close, moves and trend and is dropped a day later.

## Stale prices
`flags.repeats` (>= 25 % of the last 60 changes are zero, or 3+ unchanged in a row) shows, `flags.stale` withholds the trend (trend = null): 3+ unchanged
at the end, or repeats with median volume < 100. PRK (pork cutout, zero volume, 220 of 249 closes unchanged) is the only one today. Short-rate
futures (ZQ, SR1, SR3, ER...) repeat for real when rates do not move; they have volume, so they keep a trend. Settlement-only index series with
volume 0 (BFX, FDIV, PSI, FTDX, ZRPA) change every day and keep a trend, flagged `no_volume`.

## Identity (130 symbols)
`definitions.py` says how each name was settled: `verified` (an independent series moves with it), `web` (an exchange or vendor sheet documents the code),
`convention` (usual exchange code and a plausible level, nothing independent). The four codes the plan called unidentified are documented: MURA = MSCI China
(Eurex FMCH), ZTWA = MSCI Emerging Markets Asia (Eurex FMEA), ZRPA = MSCI Europe NTR EUR (Eurex FMEU), PRK = CME Pork Cutout. Still shown under their code:
BFX (belongs with Belgian stocks, EWK weekly corr 0.96, but Euronext's BEL 20 code is BXF), FDIV, JB (ended). Duplicates confirmed by identical returns: all
in the plan's list, plus NIY/NKD (same index, yen vs dollar quote; linked NIY -> NKD).

## CFTC
* Codes come from the CFTC's own listing, matched by contract market code (never name). Current-name contracts have reports since 2022-02 (ES 13874A: 261
  weeks to 2026-12-21); all 15 headline markets have >= 156 reports. Report dates are not always one week apart near the end (12-14, 12-16, 12-21 for ES), so
  "change since the previous report" is not always exactly a week. Thin contracts report irregularly (XAI 110 reports in four years): their percentile is null.
* Participants follow the plan (Asset Manager for financial futures incl. currencies, Leveraged Funds for VIX, Managed Money for commodities). Not changed here,
  but note Asset Managers are structurally long Treasuries (ZN net +51 % of OI, 98th percentile) so the side rarely flips there.
* `positioning.stale` marks markets whose last report is 3+ weeks older than the newest (NKD 2026-12-08, ZO 2026-11-10 today).
* No mapping where the CFTC has no matching market: ER (CFTC has the CME Euro Short Term Rate, not Euribor), B (ICE Brent), TTF, PRK, CNH, KRW, NOK, SEK, SIR, PJY, MURA..., cash indexes in Europe.

## Dead ends
* The per-symbol file route (curated, 7 of 15 headline symbols missing). * Using the first 12-22 file only (no history). * Detecting the roll edge from file
  `Last-Modified` (it is per file, every symbol shares it). * Reconstructing R from SPX/ETF: works for index futures, not for the other 100 markets.

## Open
* Timer, API route, web page: later cards. The JSON is ~735 KB; if that is too heavy for the page, `chart` can be sent on request.


## Yahoo history (card 19, 2026-12-24; `mich_futures/yahoo/`)

Plan v2 asks for real contract prices. MarketParquet's free window and FinzData's free plan (30 days) both lose old bars, and Yahoo drops a contract
within days of its expiry, so what Yahoo lists today was saved once, completely, and the job can be re-run to keep it.

* **What Yahoo serves (measured 2026-12-24).** `chart/<symbol>?period1=0&interval=1d` returns the full life of a listed contract in one call (ESH27 from
  2023-08, CLG27 from 2018, NGF27 from 2014-11) and the `=F` front series from 1997-2000 for the big markets. Suffixes CME, CBT, NYM, CMX, NYB. No list of
  contracts exists, so codes are probed (`contracts.Discovery`). First run: 3,402 requests, 94 min; no 429. A second pass for last year's contracts
  (`--back-years 1`) found 6EN25/U25/X25/Z25 and GCZ25 (a few markets keep expired contracts for months, most do not): 972 more requests.
* **Result:** 81 of the 130 held markets have history: 71 front series (the big markets 6,000-6,800 daily bars from 2000; newer ones from 2017-2024) and 893 contracts with bars, 388,606 + 635,227 rows,
  38 MB. 43 held markets are not on Yahoo (Eurex, Euronext, ICE Europe, ICE US index futures, VIX, ICE Brent: `markets.NOT_ON_YAHOO`). Six more have a
  Yahoo root that holds only today's unfinished bar (EMD, J7, MET, PJY, SEK, SR1): nothing to save yet; the job picks them up when they grow history.
* **Mapping is proven by price, never by name** (`verify.py`). 74 of 81 are `confirmed`: front-series return correlation >= 0.95 with the level within 3 %, or
  the contract's close equals the vendor's raw close to the tick on >= 50 % of the last 30 dates (>= 3 dates) or >= 60 % of the last 5. All 14 markets
  spot-checked by hand match our 2026-12-23 close to the tick on one specific contract (ES 7441.5 = ESH27, CL 81.29 = CLG27, ZN 105.890625 = ZNH27, DX 106.059 = DXH27...).
  Prices need no unit change anywhere: ratios sit at 1.00 (cents for grains, decimal Treasuries, dollars per yen), a 1-5 % difference is the two series rolling on different days.
  `ESG` is **mismatched**: Yahoo's `ESG=F` history sits at 0.28 of our level and does not follow our returns (today's live bar is 633, our close 627.94), so its
  history is saved but should not be used. Illiquid dairy (CB, CSC, DC), HRC, ALI, ZQ and CNH correlate badly or not at all on returns and are confirmed by exact matches instead.
  `weak` (E7, NOK, SR3) and `unchecked` (HH, MBT, MCL): Yahoo holds only a few stale prints of far contracts, none of the one our vendor follows, so there is nothing to compare; the level fits where it can be tested.
* **Early-close days are frozen morning snapshots.** Yahoo stamps shortened sessions (day after Thanksgiving, July 3, Christmas Eve) at 09:30 with volume 0 or a few
  hundred. First version dropped every non-midnight bar as "unfinished"; that threw away real days. Now only a bar dated today before 17:00 ET (or in the future) is dropped,
  and a past bar not stamped at midnight is flagged `partial` and kept. Dead end: trusting the stamp to find today's bar.
* **Flags instead of deletions** for `ohlc`, `zero_ohl`, `vol_repeat`, `spike`, `partial`. `ohlc` is not an error in 99 % of cases: cash-settled index futures close outside the day's range on
  expiry day, and old COMEX data (2001-2011) has settlements outside the range (441 gold bars). Only empty, zero, duplicate and unfinished bars are removed, and a negative price on anything but crude oil.
* **User-Agent.** The first full attempt got 429 on the third call: Yahoo refuses `python-urllib` and long browser strings but serves `Mozilla/5.0` and `mich-futures/0.1 (personal research)`. The client uses the honest one.
* **Float noise.** Yahoo sends 32-bit floats (1120.1800537109375). They are mapped back to the shortest decimal with the same float32 value. First version also rounded Treasury fractions
  (104.12890625 became 104.12891); exact multiples of 1/256 are now left alone and ZT/ZF were refetched. Old Yahoo history is itself rounded to 4-5 decimals (ZT 2000-2005 98.95313): not ours to fix.
* **`expiry_month`** is the month in the contract's name (what the exchange calls "Dec 27"). Yahoo gives no last-trading-day, which for CL, NG, HO, RB, BZ falls in the month before.
* **State machine** (from an independent review that found these): a 404 on a found symbol is a blip (front series never leave; a contract is `gone` once its month has passed or it has had no bar for 14 days);
  an error never overwrites a symbol's earlier status; 5 failing requests in a row stop the run; a malformed answer marks one symbol and the run goes on; the catalogue's `updated_utc` and
  `markets.json` carry no run time, so a re-run that learns nothing rewrites nothing; a run on some markets still verifies all.
* **Not done on purpose.** Years before last year are not probed (5 hits in 216 calls on six markets for 2023-2025, all of them 2025). The `=F` series is not roll-adjusted, so it is only for
  checking and for old history; a roll is a jump in it, never a move. Nothing is scheduled: one-time fill plus on-demand refresh. Yahoo is unofficial; no write path depends on it.
* **Open.** Whether a nightly refresh should use Yahoo at all once FinzData is tested (card 20). The `ESG` mapping (another Yahoo root, or leave it out). Yahoo's contract bars have no settlement/last distinction we can see.


## FinzData and the nightly price job (card 20, 2026-12-24; `mich_futures/prices/`)

Plan v2: the board shows real contracts (ES Mar 2027 at 7,441.50). MarketParquet gives one roll-adjusted series per market, Yahoo has history of what is listed today, FinzData's free plan has
**every contract of a market, the last 30 days, one call per market**. The job keeps the free window's bars (they are gone from the vendor 30 days later), merges Yahoo history behind them and writes a small board.

* **Terms.** FinzData's terms (finzdata.com/terms, section 4 and 5, read 2026-12-24): the Free plan is "use by one individual, for that individual's own research, including research for their own trading"; we may
  make our own analysis, charts and signals and share those if the data "cannot reasonably be extracted or reconstructed from what you share"; we may not redistribute, publish or make the data available through another
  product, feed or service. Personal use is allowed. **The price board must stay behind the owner's login** (`/options`); it shows per-contract prices and daily bars, which are the data itself. Never a public page,
  never a public API.
* **What it serves (measured).** 142 markets listed (the site says 139; 13 stopped between 2014 and 2026-02, 3 have no name or asset class). **All 130 markets we hold are on it**, under our own codes (the three we could not name:
  BFX = Bel 20, FDIV = DivDAX, JB = SGX Mini JGB, now named in `definitions.py`). Live: 129 (JB stopped 2026-02-06). The 12 it lists that we do not hold are all dead: CPO, FBTM, FID, FNMY, FOAM, JG, L, NK, RU, ST, TWN, ZK (last bars
  2014-2024), so there is no market to add. The same codes as MarketParquet, down to settlement-only index series with zero volume (BFX, FDIV, PSI, FTDX, GSCI), so MarketParquet and FinzData probably share an upstream:
  their agreement says little about accuracy. Yahoo is the independent check.
* **Shape.** `GET /v1/futures/daily?root=ES` returns every contract (ES: 13, CL: 36, NG: 37; far contracts with volume 0 are settlement prices), last 30 days, `status` final or **preliminary for the newest two sessions** (the newest
  also has open interest 0). Preliminary bars are replaced the next nights; a final bar can still be corrected. Dates arrive as `2026-12-23T00:00:00`.
* **Limits (measured, and worse than advertised).** The header says 1,000 calls a day and 60 a minute (a 429 `rate limit` with a ~25 s retry). Behind that there is a second limit that answers 429 `Limit reached` with a `Retry-After` to the top of
  the next hour. In the first 25 minutes of using the key (2026-12-24 20:36-20:57 UTC) about 115 calls passed; **since then only about 5 calls pass per hour** (21:00: 5, 22:00: 4, 23:00: 5, 00:00: 5, roots included), and the daily counter
  reset at midnight (`x-ratelimit-remaining` back to 995) changed nothing. It looks like a token bucket of about 120 that refills at about 5 an hour (= 120 a day), not 1,000 a day; not confirmed. If so, a night's 130 calls (129 markets + the list) is slightly
  more than the free key earns (120), and the nights after the bucket was emptied (our own testing did that) get even fewer: about 30 calls by 06:30 UTC. Dead end: fetching all 142 roots at 0.3 s intervals in my own test, which emptied the bucket.
  How the job copes (all tested): the stalest market goes first (a market never fetched, then the oldest newest-bar, then the one asked longest ago; a failing market goes to the back), a market we hold is asked only for the last 7 days
  (`start=`), a rate limit stops the fetching and is written to the status file at once (`finz_blocked_until_utc`; the next run makes no call until it has passed), what was not fetched keeps its last bars and goes to the Yahoo backup, and the
  next night starts where this one stopped. With about 10 markets short each night every market is still refreshed at least every other night. Any purchase removes the limit (their words); Futures Complete is $79 once and also brings every contract back to 2007: a decision for the owner, out of scope here.
* **Agreement.** FinzData against Yahoo, same contract and day: 9,377 of 9,538 shared closes identical, 93 within 0.02 %, 49 within 0.1 %, 19 further apart: **every difference above 0.1 % is a Yahoo bar flagged `partial`** (a frozen
  morning snapshot of a shortened session), so FinzData's settlement is the right one there. FinzData against MarketParquet (the vendor's raw close vs the contract it sits on): see the card report.
* **Rules in the code** (`resolve.py`, `board.py`, `store.py`): FinzData wins; Yahoo fills older days only where it agrees on the days both have (one disagreeing day per ten shared is tolerated), never its `partial`/`spike` bars, never a market whose mapping is
  a `mismatch` (ESG); a contract is a (market, expiry month) because the vendors' codes differ (E6H27 / 6EH27). The change is against the same contract's previous close and only when that is the market's previous session; the most
  active contract is the live one with the highest volume on its last bar (a thin back month on a part-sent day cannot take the front's place); a contract is dropped when it stops, with one session of grace only where it cannot have expired.
* **Size for a phone.** Opening payload `board.json` ~42 KB (8 KB gzipped) for 122-130 markets; a market's detail file is fetched when opened (median 17 KB, largest ~190 KB for natural gas with 71 expiries and 12 years of its most active contract).
* **Not done on purpose.** The Yahoo `=F` front series (not roll-adjusted) is not in the board; the history chart is the most active contract's own bars. No MarketParquet fallback in the board (it has no per-contract price); markets with a
  single price source are listed in `prices/audit.json`. The API (`api/mich_api/futures.py`) and the Futures pages read the output; the price job has no timer yet (the proposal is `docs/topup-timer.md`). The store is written right after the merge, before the build, because the free window is only 30 days.
* **Arrival time.** 2026-12-23's bar was listed by 20:36 UTC on the 24th; 2026-12-24's (a CME half day, then Christmas) was still not listed at 23:00, 01:00, 02:00, 03:00, 04:00, 05:00 and 06:00 UTC (12 h after the 18:15 UTC close). Not representative of a normal day; `futures_prices.json` `last_date` after the first scheduled nights will say whether the bar is there by 06:30 UTC. **Open:** whether the Yahoo backup should also refresh every night (it only runs for markets FinzData fails). Open interest on the board is blank for the newest session by design.


## The free-key allowance, the top-up and the front files (card 20 follow-up, 2026-12-25; `mich_futures/prices/run.py`, `yahoo/run.py`)

* **Allowance model.** Free key = about 115 calls at once (once), then about 5 per clock hour with a 429 and a `Retry-After` to the top of the hour (measured 2026-12-24, see "Limits"; a rolling bucket that refills 5 an hour would behave the same for a call every hour).
  Plain arithmetic: 5 x 24 = **120 calls a day**; a full night wants 130 (129 live markets + the list, 42 of them not on Yahoo); the main run's list call leaves **119 market calls a day for 129 live markets**, 92 %. So the key alone cannot keep every market daily; Yahoo
  (87 of the 129 are mapped) has to cover the rest, and what FinzData-only markets (42) need must come first. One main run (06:30 UTC) takes whatever is available (the burst, or one hour's five) and stops at the first 429; an hourly top-up at :35 spends the next hour's five.
  The 06:35 top-up comes right after the main run, finds the block it earned and asks nothing, so the timer can fire at every hour of the day.
* **Simulated day** (`tests/test_prices_topup.py`, fake key and fake clock, every market needing a new session at 06:30; Yahoo's backup assumed to cover the markets it carries; these are simulation numbers, not measurements):
  burst already spent: 120 calls pass (main: list + 4 markets, then the one 429; 23 top-ups x 5), at most 5 in any hour, **119 of 129 current** at the end of the day (all 42 FinzData-only by 14:35; 77 of 87 Yahoo-carried), the 10 others are Yahoo-carried and left to the backup;
  burst available: main passes the list + 114 markets, three top-ups finish the other 15 by 09:35, **129 of 129 current**, and the 21 other top-ups of the day make no call. Four markets whose exchange was shut: 125 of 129 current, the four cost at most 4 calls each in a day that crosses a UTC midnight.
* **"Current".** A market is current when it holds a bar and its newest bar date is >= the newest over all stored markets. Chosen because it needs no call (a call to learn it costs one of five), is stable (it only moves when bars arrive) and is cheap to reason about. Edges, all tested: an empty store (nobody is current),
  a market never held (not current, asked first), an ended market (not in the vendor's live list stored by the main run: counted in neither group and never asked), the first markets to get the new session (everyone else becomes not current). **Limits of the rule:** a top-up cannot see a new session that
  no market holds yet (only the main run, which asks without checking currency, finds it); a market whose exchange was shut stays not current until its next session. Dead ends: taking the list's `last_date` from a fresh `roots` call (one of the five, every hour); a rule against the vendor's own newest date per market (also a call);
  a wall-clock "asked at" in `fetch_state.json` for the rotation (it changes a file every hour and breaks "a re-run changes no file").
* **Order.** `order_calls`: markets not in `markets.YAHOO` first (nobody else can fill them), then the rest; each group by the old `order` (failed last, stalest newest bar, asked longest ago, headline). Top-up only: a market already asked today goes behind the unasked ones of its group, and a market asked twice today is skipped until the next UTC day
  (`n` in `fetch_state.json`, written from the second ask on, so the main run's file is unchanged). Without the cap a handful of stuck markets (exchange holiday, vendor late) would take every hour's five. Not done: treating the seven Yahoo-mapped markets with no usable Yahoo history
  (EW, J7, MET, PJY, SEK, SR1 hold only today's bar; ESG is a mismatch) as "Yahoo lacks": the spec's rule is the mapping, and the Yahoo backup has no history for them either.
* **Never over the limit by design.** The top-up reads the block first and builds no client while it holds, asks at most 5 markets, with `tries=1` (no sleep, no second request after a 429 or an error), sequentially, under the same lock as the main run (a top-up that meets a running main run exits 0). The main run keeps the client's
  old retries (5xx, and a 429 whose Retry-After is under 2 minutes: the 60-a-minute limit, or the hour limit in its last two minutes); the hour limit at any other time answers with up to an hour and stops it at once. It hits the hour limit once a day on purpose: it cannot know how much is left. A top-up with no stored list or with all markets current is silent; one that gets a 429 at once changes no data file.
* **A main run inside a block, or refused at once, is a warn (card t_44cf703a).** It used to raise, which wrote a bare `failed` shell over the status file (the board lost `markets_current` and `newest_session`) and fired the alert; that happens on a boot catch-up run (the timer is `Persistent=true`) or a hand run inside a block. Now `run.Skipped` (a standing block; a 429 on the market list; a 429 on the first market) ends the run like a quiet top-up: exit 0, no data file touched, the status file gets only a `note` and keeps everything else, including `finished_utc` (no run finished, so the watch's 36 h age check still measures the last real one). Zero markets fetched for any other reason (errors) is still a failed run. Trade-off: a main run lost to a block means no new-session discovery that day (only the main run discovers one); the top-up catches up the markets it already knows to be behind, not a session it has not seen.
* **No Yahoo in the top-up.** The contract backup runs `yahoo/run.py run`, which also reflags, rebuilds the combined files and verifies every market: too heavy to do hourly, and its symbols are asked at most every 20 h anyway. The board built after a top-up uses the Yahoo history the main run saved.
* **Front files.** The API needs Yahoo's front-month series on demand: `prices/front/<SYM>.json` = `{schema, symbol, dates, close}` and `front: {first, last} | null` in every detail document (null, not absent, so the shape is stable; it is in the version hash, so a new last date moves the board).
  Read from `yahoo/front_bars.parquet`; `partial` bars (frozen morning snapshots) are dropped, a Yahoo `mismatch` market (ESG, the level is 0.28 of ours) gets none, other flags (`ohlc`, `spike`) are kept: a spike flag also marks real extremes (crude oil on 2020-04-20), so dropping them would be a guess.
  Order of writes: front files, version folder, audit, board, then removal of the files of markets that lost their series (a reader that holds the older board may still ask for them for a moment). If the Yahoo file cannot be read the files already served stay.
* **Nightly front refresh.** Main run only, after the backup and before the build (the detail's `front.last` must be right): `yahoo/run.py refresh_front` asks `ROOT=F` for the last 10 days (never later than 3 days before the stored newest bar, so a pause leaves no hole; a series we do not hold yet is asked in full) for the held markets with a front series
  (86 mapped, 71 with a series, so about 71 requests a night at the Yahoo client's pace, 1.2 s plus jitter, back-off 30/90 s on 429, stops at the third), merged by the existing Store, least recently checked first, capped at 100 requests and 15 minutes. Any failure is a warning. A found series is due again after 20 h, so a second run the same morning asks nothing.
  Dead end: reusing `yrun.run(only=...)`: it also discovers every contract (hundreds of requests), refetches the full history of each and rewrites the status file of the one-time fill. `markets.json` ("front" first/last) is the full run's and is not refreshed by the nightly one; the catalogue and `front_bars.parquet` are.
* **Open.** The Yahoo contract backup (200-request cap, headline markets first, a symbol refreshed at most every 20 h) cannot cover 85+ markets a night: by an estimate (10-45 requests a market to rediscover its contracts, not measured) it reaches the first dozen or so by headline order and the rest keep the contract history of the last full run. "Yahoo covers the markets it carries" in the simulation is therefore generous.
  Whether the vendor has the newest session by 06:30 UTC is still unmeasured (see "Arrival time"); if it publishes later, the first top-ups of the morning find nothing and the day's allowance moves later.

## `decimals` on every market (card 22, 2026-12-25)

The page shows 7,441.50 for ES (quarter-point ticks) and 105.891 for ZN (a 64th-point price), so the number of decimals depends on the market's own last closes, which the board does not carry. The job computes it once per market (`price_decimals`: the most decimals in the price, the most active contract's last 20 closes and every live expiry's price, capped at 6 significant figures, never below 2 for a price of 1 or more, leading zeros of a price under 1 not counted; float noise past 10 significant digits ignored) and writes it into the board row and the detail document (so it is in the version hash). The page and the API never infer it from a float.

