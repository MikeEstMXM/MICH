# Alpaca free plan: probe results

Run 2026-11-30 (17:05–17:35 UTC, a Monday, market open) against the free paper account (Market Data Basic) with
`mich_bars.probe`. Every request/response is cached (gzip JSON, **no keys**) in `~/data/mich/nasdaq/raw_api/alpaca_probe/`
(~960 responses, 100 MB); the numbers below are in `~/data/mich/nasdaq/reports/alpaca_probe_results.json`.
Reproduce: `uv run python -m mich_bars.probe` (cached, free; add `q5b_rate_limit q5c_sustained` to re-run the two live
rate tests). "Last full session" = **2026-11-27** (Friday after Thanksgiving, early close) is used as the fixed `end` so reruns hit the cache.

## Short answers

| # | Question | Answer |
|---|---|---|
| 1 | Earliest date | **2016-01-04** for everything (AAPL, MSFT, WFM). `start=1990-01-01`, `2010-01-01`, `2015-12-01` all return 2016-01-04 first; a window ending 2015-12-31 returns `{}` with status 200. No history before 2016 on this plan. |
| 2 | SIP recency | `feed=sip` works for any old date and up to **15 minutes ago**. `end=today` (date only), `end=tomorrow`, `end=now`, `end=now-5min` → **403** `subscription does not permit querying recent SIP data`; `end=now-20min` and `end=yesterday` → 200. **`end` omitted works** and the server clamps it: it returns today's *in-progress* daily bar (AAPL 2026-11-30: 13.4M shares at 17:07Z, vs 22.8M for a full day). So never pull "to today"; end at the last completed session. |
| 2 | IEX vs SIP | `feed=iex` has **no bars before 2020-07-27** (AAPL, MSFT), nothing for WFM/SHLD/XLNX 2016-17. On overlapping dates it is a sliver of SIP: AAPL 2024-03-01..12 IEX volume ≈ 1.3–2.1% of SIP (e.g. 1.18M vs 73.6M shares; 12.7k vs 911k trades). Closes differ by cents. **Use SIP only.** |
| 3 | Assets | `status=active`: **14,448** (NASDAQ 5,607; NYSE 2,877; ARCA 2,780; BATS 1,681; OTC 1,190; AMEX 291; TXSE 22). `status=inactive`: **19,136** (OTC 16,244; **NASDAQ 1,340**; NYSE 844; ARCA 472; BATS 138; AMEX 98), all `tradable=false`. 238 symbols are in both lists. Universe (distinct symbols 14,686): 6,233 in active, 1,266 in inactive, 7,352 in either, **7,334 in neither**. Universe `active` rows: 5,596/5,606 in Alpaca-active. Universe `delisted`: 2,217 of 9,544 symbols in either list. **WFM is in neither list, yet has 416 bars (2016-01-04 → 2017-08-25).** So the asset lists are *not* a coverage list for delisted names: bars exist for symbols the assets endpoint has forgotten. Pull by universe symbol, not by asset list. Inactive assets add very little (only 1,332 NASDAQ, 968 of them already in the universe). |
| 4 | Delisted names | Bars exist for delisted names from 2016-01-04 on; see the table below. Everything delisted before 2016 is gone. Ticker reuse is the big trap (below). |
| 5 | Batching | Pages are capped at **10,000 bars total** (`limit` max 10000; 10001 → 400). Pagination is by total bars, symbols are never split across pages (a symbol has ≤ 2,742 bars). A call with **8,000 symbols (41 kB URL) still worked** (79 pages). Cost is pages, not symbols: ~0.42 s/page. Details below. |
| 5 | Rate limit | 200 calls/min (`x-ratelimit-limit: 200`; `remaining` counts down and refills continuously, a token bucket, ~3.3/s). Exceeded deliberately: **275 back-to-back calls in 23 s succeeded** (bucket 200 + refill), then **429** `{"message": "too many requests."}` with **no Retry-After header**; the next call 0.1 s later was 200 again. Sustained through the client limiter at 150/min on 4 threads for 180 s: **454 calls, 151.1 calls/min, 0 × 429**. |
| 6 | Adjustments | See below. `all` = split + dividend adjusted, both volume (splits only) and price; **rebuildable from raw + `/v1/corporate-actions` to within 0.05%**. |
| 7 | Unknown symbols | Unknown but well-formed symbols (`NOSUCHSYM`, `ZXZZ`, pre-2016 delisteds like `DPTR`) are **silently omitted** (200, key absent). A symbol with an illegal character fails the **whole call**: 400 `invalid symbol: ZXZ~`. |
| 8 | Timestamps | Daily bar `t` is **NY midnight in UTC**: `05:00:00Z` in EST (921 bars), `04:00:00Z` in EDT (1,821 bars), 0 exceptions against the NY DST rule. `t[:10]` already *is* the session date for all 2,742 AAPL bars; `astimezone(America/New_York).date()` gives the same (client `session_date`). `start`/`end` dates are inclusive. |
| 9 | Calendar | `/v2/calendar?start=2016-01-01&end=2026-12-31` → 2,765 sessions (2,742 through 2026-11-27), 23 early closes (`close: 13:00`); saved to `~/data/mich/nasdaq/bars/calendar.parquet`. AAPL has a bar on **every** calendar session ≤ 2026-11-27 and on no non-session day. |

## 4. Delisted names (raw, SIP, 2016-01-04 → 2026-11-27)

"last traded" = last bar with volume > 0. "Universe delist" = Form 25 effective date from the universe table (a *later bound* on the last trade).
A flat bar = O=H=L=C = previous close, volume 0.

| Symbol | Why | Bars | First | Last traded | Last bar | Universe delist | Flat bars | Flat tail |
|---|---|---|---|---|---|---|---|---|
| WFM | merger | 416 | 2016-01-04 | 2017-08-25 | 2017-08-25 | 2017-08-28 | 0 | 0 |
| XLNX | merger | 1,540 | 2016-01-04 | 2022-02-11 | 2022-02-11 | 2022-02-14 | 0 | 0 |
| ZAGG | merger | 1,293 | 2016-01-04 | 2021-02-22 | 2021-02-22 | 2021-02-22 | 0 | 0 |
| LK (Luckin) | moved OTC | 281 | 2019-05-17 | 2020-06-26 | 2020-06-26 | 2020-07-11 | 30 (mid-series: Nasdaq halt 2020-04-07→05-19) | 0 |
| CRDS | bankruptcy | 413 | 2016-01-04 | 2017-08-22 | 2017-08-22 | 2017-09-10 | 0 | 0 |
| CYTR | moved OTC | 859 | 2016-01-04 | 2019-06-03 | 2019-06-03 | 2019-07-04 | 0 | 0 |
| **HEPA** | moved OTC | 2,603 | 2016-01-04 | **2025-05-12** | **2026-05-11** | 2025-08-01 | 250 | **250 (all after 2025-05-12, at 0.318)** |
| BBBY (Bed Bath) | bankruptcy | 2,086 | 2016-01-04 | 2026-08-14 | 2026-08-14 | 2023-07-20 | 0 | 0; **gap 2023-05-02 → 2025-08-29** (old BBBY ends 2023-05-02 at 0.0751; new bars are a different company that took the ticker) |
| IDMI, DPTR, RMKR | merger / bankr. / OTC, delisted 2009 / 2012 / 2014 | **0** | – | – | – | – | – | – |

* Last real trade is 0–3 days before the universe's Form 25 date for mergers, 15–31 days for OTC moves (LK, CYTR, CRDS), and 79–81 days for BBBY and HEPA. Use the last bar with volume > 0, not the Form 25 date, as "the end".
* **Flat forward-fill exists but is inconsistent.** WFM/XLNX/ZAGG/CYTR/CRDS end cleanly. HEPA gets 250 sessions of fake bars after its last trade (until 2026-05-11). Flat runs also show up *inside* series: halted names (LK, 30 days) and thin ETF/SPAC units (SHLD ETF, AACIU: 343 zero-volume bars of 478). A zero-volume flat bar cannot be told apart from a real "no trade" day, so keep a `flat` flag, never silently delete.
* Sample of 134 pre-2016 terminal delistings drawn from a 1,000-symbol random sample: 27 return bars, and **all 27 have their first bar after the universe delist date** (reused ticker, or a universe error such as a rename filed as a delisting), so none of them is the old company's history.

### Ticker reuse (this is the survivorship trap)

510 universe symbols (1,097 rows, 7% of rows with a symbol) belong to ≥ 2 companies by CIK. Alpaca returns bars per **symbol**, and the result depends on `asof`:

| Case | What comes back |
|---|---|
| SHLD, no asof | One series 2016-01-04 → 2026-11-27, 2,742 bars: **Sears** (19.79 → 0.37 by 2018-10-24), then **513 flat zero-volume bars** (2018-10-24 → 2020-11-05 at 0.3659), then the **VictoryShares ETF** (+6,935% overnight 2020-11-06: 0.3659 → 25.74), then, after that ETF's 2021 delisting, more bars to 2026-11-27 (presumably the later Global X SHLD; I did not verify). 1,094 zero-volume bars in total. |
| SHLD, `asof=2017-01-03` or `asof=2021-01-04` | The **same** series cut at 2021-10-12 (end of the VictoryShares ETF). `asof` did not separate Sears from the ETF. |
| FB, no asof | Meta from 2016 to 2022-06-08 (close 102.22 on 2016-01-04), gap to 2025-06-26, then a different "FB" at ~43. |
| FB, `asof=2016-06-01` or `2021-06-01` | **Meta's entire history** to 2026-11-27 at 628.96 (the symbol is mapped to the entity, which continues under META). Same as `META` with no asof. Ticker changed 2022-06-09 (the name changed in Oct 2021). |
| META, `asof=2022-06-01` | A different entity (first bar 2021-06-30 at ~$15), not Meta. |
| ACET, no asof | Only **Adicet** (first bar 2018-01-26 at 16.88). Aceto, which owned ACET 2016-2019, is missing. |
| ACET, `asof=2016-01-04` | Aceto 2016 → 2019-04-02, **367 flat bars** at 0.1345 to 2020-09-15, then **+11,350% jump** to 15.40 (Adicet). |
| BBBY no asof / `asof=2016-01-04` | both eras with a 2023-05-02 → 2025-08-29 gap / old company only, 1,845 bars, clean. |
| AKTS, ALF | `asof` changes nothing: both eras returned in one series regardless. |
| AACI (three SPACs) | `asof` changes the tail (last close 0.911 vs 10.14) but each series still spans 2021-11 → 2026-11 with 231–598 flat bars. |

Pattern: when a ticker is reused, Alpaca **concatenates the eras and fills the dead time between them with flat zero-volume bars at the old company's last price**, then jumps to the new company. A backtest that reads this naively sees a stock go 0.13 → 15.40 overnight. `asof` helps only sometimes, and I could not work out its rule from 5 tickers, so don't depend on it.

## 5. Batching and cost

1-year window (2023), SIP, raw, `limit=10000`. Symbols come from the universe in different slices each, so bar counts are not comparable between rows; the point is calls and time.

| Symbols per call | with bars | bars | pages | wall s | URL chars (`symbols`) |
|---|---|---|---|---|---|
| 1 | 1 | 250 | 1 | 0.28 | 4 |
| 10 | 7 | 1,570 | 1 | 0.22 | 48 |
| 50 | 40 | 10,000 | 1 | 0.58 | 245 |
| 100 | 74 | 18,090 | 2 | 0.79 | 490 |
| 200 | 160 | 38,818 | 4 | 1.53 | 981 |
| 500 | 399 | 97,507 | 10 | 3.9 | 2,431 |
| 1,000 | 779 | 189,654 | 19 | 7.5 | 4,855 |
| 2,000 | 842 | 188,202 | 19 | 10.4 | 10,254 |
| 3,000 | 1,310 | 290,669 | 30 | 14.8 | 15,432 |
| 5,000 | 2,230 | 497,181 | 50 | 21.4 | 25,732 |
| 8,000 | 3,514 | 781,993 | 79 | 39.8 | 41,297 |

* Pages hold whole symbols only: 40–45 symbols × 250 bars = the 10,000 cap, in non-alphabetical order, last page the remainder. Every call after the first re-sends the symbol list plus `page_token`.
* **Pages, not symbols, are the cost**, and each page is ~0.4 s whatever the size. Packing more symbols per call saves nothing but the final partial page.
* A symbol list with one malformed symbol kills the entire call (400), so a big batch loses everything for one bad name. Filter symbols to `^[A-Z]{1,5}(\.[A-Z])?$` first.
* Real sample of the bulk pull: 1,000 random universe symbols (valid shape, not test), 2016-01-04 → 2026-11-27, 5 calls of 200 symbols = **94 pages, 925,317 bars, 42 s**; 853 of them had ≥ 1 bar (all 340 active, 513 of 660 delisted), 1,085 bars per symbol that has bars. **Terminal-delisted symbols by delist year (per symbol, latest delist date): every sampled one from 2016-2026 had bars (30/30, 14/14, 11/11, 12/12, 22/22, 23/23, 47/47, 70/70, 43/43, 52/52, 54/54); 2008-2015: 15 of 122 have bars, none of them the old company (see §4).** (50 more have no delist date; 30 of those have bars.)

### Estimate for the full pull (extrapolated from that sample, not measured)

| Item | Number |
|---|---|
| Eligible distinct symbols in the universe (valid shape, not test) | 14,576 (of 14,686 with a symbol; 14 odd shapes, below) |
| Pages per adjustment | ≈ 94 / 1,000 symbols → **≈ 1,370** |
| Bars per adjustment | ≈ **13.5 M** (≈ 1.0 M per 1,000 symbols) |
| raw + all | ≈ 2,740 pages |
| Extra for reused tickers (one `asof` call per era; ≤ 1,097 rows) | ≤ ~1,100 per adjustment |
| Total | ≈ 3,000–5,000 calls = **≈ 20–35 min at 150 calls/min** (0.42 s per call sequentially ≈ 140/min, so one thread nearly saturates the limit) |

The estimate has real uncertainty: the sample is 7% of symbols, and bar counts vary a lot between symbols.

## 6. Adjustments

* `raw`: as traded. `split`: split-adjusted prices **and volume** (NVDA 2024-06-07: raw 1,208.88 / 41.2 M → split 120.89 / 412.4 M). `dividend`: dividend-adjusted prices only. `all`: both (NVDA 120.54, AAPL 2020-08-28: raw 499.23, split 124.81, dividend 483.46, all 120.86).
* Adjustment is **as of the pull date** (cumulative back to the first bar): NVDA all/raw ratio at 2016-01-04 is 0.0243 → 1.0 now, with steps at 2021-07-20 (4:1) and 2024-06-10 (10:1). Every future split/dividend changes all older `all` bars, so `all` goes stale; `raw` bars do not.
* Prices are **rounded to cents** in adjusted series (4 decimals under $1), so deep history loses precision.
* `GET {data}/v1/corporate-actions?symbols=&types=forward_split|reverse_split|cash_dividend` works on the free plan (200), including for delisted WFM (7 dividends). Rebuilding `all` from raw + actions with the plain back-adjustment formula (split ratio, dividend `1 - div/prev raw close`): AAPL, NVDA, WFM all within **0.1% on 100% of bars** (max 0.045% NVDA 2016-05-16; median 0.002–0.008%).
* Recommendation: **store `raw` as the master; pull `all` too** (cheap, ~1,370 calls) and store the corporate actions so the simulation engine can rebuild/verify adjustments itself and re-pull `all` whenever it likes.

## 7. Symbol formats

* Nasdaq-style suffix symbols work as they are: warrants `AACIW`, units `AACIU`, preferred `ACGLO` all return bars. Dotted class shares work: `BRK.B`, `BF.B`. These **fail the whole call (400)**: `BRK-B`, `BRK/B`, `BF-B`, `ACGL-PO`. These return nothing (200, key absent): `BRKB`, `AACI.WS`, `AACI.U`, `AACP.RT`, `ACGL.PRO`. Lowercase and empty list elements are accepted and ignored (the response key is uppercase).
* Rights `AACPR` worked but it only started 2026-05-28.
* 14 universe symbols are not `[A-Z]{1,5}`: 7 Nasdaq test symbols (`TESTBOND`, `ZXYZ.A`, `ZXZ@`, `ZXZZ A`, `ZXZZ#`, `ZXZZ$`, `ZXZ~`) and 7 notes (`PEP21A` … `WBA26`). 12 of 14 are 400. **`ZXYZ.A`, a Nasdaq test symbol, returns 955 real-looking bars** (and `TESTBOND` returns `{}`): the probe found fake data in the SIP archive, so test rows must be excluded by `security_type`, never by "has bars".

## Surprises and risks

1. **Nothing before 2016-01-04.** 2,630 of the universe's 8,043 dated terminal-delisting rows (33%) are before 2016-01-04 and cannot be served by this source. Survivorship bias for 2008-2015 cannot be fixed from this source; the report must say the bars start in 2016 and that the delisted set is only complete from then. (Massive/Tiingo free tiers cannot fill it either, per the brief.)
2. **Ticker reuse produces fake continuous series** with a flat zero-volume bridge and a huge jump (SHLD, ACET, ALF, FB). 510 symbols are affected. Pull must clip every bar to the universe security's `[list_date, last trade]` window and verify continuity; `asof` is unreliable.
3. **Flat zero-volume bars appear after a delisting (HEPA, 250) and between ticker eras (up to ~2 years)**, and inside series (halts, thin ETFs). The completeness report's "flat fill" and "OTC cutoff" metrics will be driven by these. Keep a `flat` column and compute "last traded day" from volume > 0.
4. **The assets endpoint is useless as a delisted-coverage list** (WFM absent but fully served). No dependency on it.
5. **End dates:** `end=today` is a 403; the last bar returned with `end` omitted is a partial day. Pull to the last completed session (the calendar date before today). I did not test when a day's bar becomes final or whether Alpaca amends it later.
6. `adjustment=all` is a moving target. Treat raw as master.
7. **Test symbols carry data** (`ZXYZ.A`). Exclude by `security_type == test`.
8. Not tested: intraday timeframes, `adjustment=spin-off`, whether historical bars are ever revised, whether the 200/min limit differs for `/v1/corporate-actions`, whether this free-plan access is within Alpaca's terms for a derived archive (the account was approved by the owner, but I did not read the data license; worth a look before anything is shared).

## Bulk-pull design recommendation

1. **Symbols:** all universe rows with a symbol matching `^[A-Z]{1,5}(\.[A-Z])?$` and `security_type != 'test'` → 14,576 distinct symbols (plain `[A-Z]{1,5}`; the universe has no real dotted ones). Do **not** restrict to Alpaca assets (active or inactive): WFM proves they miss delisted names. Alpaca-active symbols that the universe lacks (8,215, mostly NYSE/ARCA/OTC, 3 on NASDAQ) are out of scope for a Nasdaq-only archive.
2. **Calls:** batches of **200 symbols**, `timeframe=1Day`, `feed=sip`, `limit=10000`, window **2016-01-04 → last completed session** in one request (no windowing needed: a symbol has ≤ 2,742 bars; one page = 40 symbols of full history). Sort symbols so that each batch is stable between runs: the cache key then makes reruns free.
3. **Both** `adjustment=raw` and `adjustment=all`; plus corporate actions per symbol batch. Raw is the master.
4. **Rate:** limiter at 150/min (measured 151/min, zero 429s), 1–4 threads; keep the client's 429 back-off (starts at 1 s, no Retry-After is sent).
5. **Resume:** every page is cached under its request key, so a killed run restarts at the first uncached page; the final write of `bars/adjustment=raw|all/` happens from the cache. If a batch gets a 400 (bad symbol), split it in half and retry; log the symbol.
6. **Ticker-reuse symbols (510)** (untested design, to be validated on the real pull): pull with `asof` set inside each universe era, then keep only bars within `[list_date, last traded day + 5 days]` of that era, and drop eras whose first bar follows a ≥ 5-session flat run with a > 10× jump. Treat as low-confidence in the report.
7. **After pulling:** strip nothing, add `flat` (O=H=L=C=prev close, V=0) and `era_ok` flags; the report computes completeness with the brief's definitions.
8. **Where to stop each series:** last bar with volume > 0 (not the Form 25 date).
9. **Re-pulls:** `all` and corporate actions are refreshed on demand (stale after any new split/dividend). Raw only needs the new sessions appended.
