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
