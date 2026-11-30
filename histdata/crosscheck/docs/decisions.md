# Decisions and dead ends — histdata/crosscheck

**Tiingo vs the fallbacks.** The brief said to check first whether Tiingo returns delisted tickers (WFM, SHLD). It does (HTTP 200
with history), so the Massive/Polygon fallback (5 calls/min, ~2 years of history) and any yfinance scraping were not used.

**30 symbols, not 31.** The brief said "about 31". Picked 7 merger + 5 bankruptcy + 5 OTC/non-compliance + 3 other + 10 large caps = 30.
SHLD is counted once, as the Sears delisting (the ticker was later reused by an ETF, which the comparison then exposed).
The 3 "other" are deliberate: GTLS (Form 25 "voluntary" that is really a move to NYSE), AABA (liquidating fund), NATH (delisting date
only from Nasdaq status updates, no Form 25).

**One Tiingo request per symbol, 2016-01-01 → 2026-11-29.** Tiingo returns the whole range in one call, so 30 requests covers the
sample (the free tier allows ~50/hour). Pacing 4 s; the first 429 raises `RateLimited` and the run stops instead of retrying.
The token is sent as `Authorization: Token …`, so it is not in the URL, cache key or cache file (a test asserts this).

**One Alpaca request per symbol and adjustment**, not batched: keeps cache keys and per-symbol failures simple; 65 calls is far
below 200/min. Bars come back unpaged for every symbol (≤ 2,742 bars) but paging is implemented and tested.

**Cache format** matches histdata/universe (`{url, fetched_at, status, body}` gzip JSON). Not shared as code with that package:
separate pyproject on a separate branch, and the cache module is 40 lines.

**Dates.** Alpaca's daily timestamp is converted to the New York date; Tiingo's date is the first 10 characters of its timestamp.
Both match for all 52,869 common sessions, so no shift was needed.

**Exchange sessions** come from Alpaca `/v2/calendar` (a read-only call on the paper trading host, named in the brief). If it is
ever not cached, `sessions_from_cache` falls back to the union of large-cap bar dates.

**Adjusted comparison.** Compared as a ratio of normalised factors, not as absolute prices, so that Alpaca and Tiingo may adjust
to different base dates. This only checks the adjustment *factor*, not whether either source's dividend data is right.

**Cause labels are rules, not investigations.** Order: flat-fill (says "other source saw trades" only if its volume > 0), split near
date, sub-$5 difference under half a cent, "closing print" (open/high/low agree within 0.5%, close does not), else unexplained.
Cent rounding is tested before the closing-print rule because for sub-$1 prices a 0.5% tolerance on open/high/low is looser than
the rounding itself (first version mislabelled 37 TEUM days). The adjusted-close label deliberately does not name a cause: a first
version said "dividend adjustment" whenever any later dividend existed, which is true for nearly every stock.

**Dead ends / surprises.**
- First version of the day labels called every Tiingo-only/Alpaca-only session a "gap" (10,000+ rows, mostly the OTC period or a
  reused ticker). Now split into "inside the other source's range" (a real gap; there are none) and before/after its range.
- `last bar vs delist_date` alone was misleading for reused tickers (SHLD last bar 2026). Replaced by `last_traded` = last bar with
  volume > 0 on or before `delist_date`, plus counts of bars with volume after it.
- `analyse` leaves the hand-written text of RESULT.md alone and only replaces the block between its markers.

**Failures are never cached.** Tiingo caches only 200 and 404 (404 = unknown ticker), Alpaca only 200; any other status raises. A
review caught that an expired token would otherwise have been cached as "no bars" and reported as "Tiingo has no data".

**Missing sessions are counted inside a source's own first..last range only.** Alpaca has none anywhere (it emits zero-volume bars
on no-trade days, which is why flat fill is the real test). Tiingo has 28 (AABA 21, PHII 5, HMNY 2, PTRA 2) but on days Alpaca has
no bar either, so they never show as a cross-source gap.

**Not done.** No per-day check against an exchange/official source (e.g. the TSLA 2020-12-18 and MSFT 2020-03-18 closes); the
claim that Tiingo has the official close in those cases is unverified. No look-up of which security Tiingo/Alpaca return for a
reused ticker beyond the price evidence in RESULT.md.
