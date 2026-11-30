# Decisions and dead ends (histdata/bars)

* **Own package `mich_bars` with its own `pyproject.toml`/uv env**, next to `mich_universe` (same pattern, no shared code). The brief
  named the subpackage `bars/`; the Python package is `mich_bars` so imports do not collide with other histdata packages.
* **One cache for the probe and the pull** (`raw_api/<source>/<xx>/<sha1>.json.gz`). The key is a hash of method + host kind + path +
  sorted non-null params, so the same logical request hits regardless of param order and `asof=None` equals "no asof". Keys are in headers only,
  so cache keys and files never contain credentials.
* **Errors as evidence:** the probe client is created with `cache_errors=True` (400/403/404/422 are deterministic answers worth keeping);
  the bulk pull should leave it off. 429 and 5xx are never cached.
* **Sliding-window limiter, not a fixed sleep:** Alpaca's bucket is 200/min with a burst; measured 275 calls in 23 s before the first 429. The
  client stays at 150/min on purpose (headroom: other histdata cards, e.g. the crosscheck branch, may share the same account) and treats a 429 as a
  pause for all threads. Alpaca sends no `Retry-After` on 429, so the fallback is 1 s, 2 s, 4 s...
* **`trading` host calls are read-only** (`/v2/assets`, `/v2/calendar` on the paper host). No order/account methods exist in the client.
* **`session_date` uses the NY timezone, not `t[:10]`**, even though they agreed on all 2,742 AAPL bars: if Alpaca ever changes the
  timestamp convention the conversion stays right for midnight-NY stamps in either DST regime.
* **`end` = last completed session in the probe** (2026-11-27) so every probe run is reproducible and cached.
* **Dead ends / limits of the probe:** the `asof` rule for reused tickers could not be inferred from 5 tickers (it separates some eras and
  not others), so PROBE.md recommends clipping to universe eras instead of trusting `asof`. IEX was compared only on AAPL/MSFT/WFM/SHLD/LK/XLNX.
  No Massive/Tiingo calls were made.
* **Lessons from the review pass:** (1) a page-structure check on a window that divides evenly (250 bars x 40 symbols = 10,000) wrongly showed
  "whole symbols per page"; in reality pages are cut at 10,000 bars and symbols continue across pages, so the merge must be by symbol. Always
  probe with the real window shape. (2) Re-running the probe from the cache overwrote the first live wall-time numbers, so `main` now keeps saved
  results unless `--rerun`, and live timing has its own question (`q10b_live_timing`). (3) Cached 4xx answers never expire (only the probe enables
  them); delete the file under `raw_api/alpaca_probe/` to re-ask.

## Bulk pull (decisions and dead ends)

* **Window frozen once** (`_state/run.json`: 2016-01-04 → last completed session, 2026-11-27). A moving `end` would re-key every cached page and make
  restarts re-fetch. Alpaca refuses `end` within ~5 min of now (403), so "yesterday's session" is the rule.
* **Unit = batch of 200 symbols × adjustment**, journal line per finished unit; 398 units. Pages are cut by total bars (10,000), so symbols continue across
  pages and the merge is per symbol. A unit that answers HTTP 400 with more than one symbol is split in halves down to single symbols; a single symbol that 400s is `rejected` (recorded, not dropped). Other errors (5xx, network) mark the unit `failed` and it is retried whole on the next run.
  This never triggered in the real run (0 failures, 0 splits, 0 429s, all HTTP 200).
* **Pull order by value** (tier 1 universe terminal delistings → 2 universe active → 3 other universe rows → 4 Alpaca-only assets), so a stopped run still has the important names.
* **Symbols skipped before calling** (kept in `symbol_manifest` with `skip_reason`): 1,143 that fail `^[A-Z]{1,5}(\.[A-Z])?$` (one illegal char 400s the whole call) and 97 test symbols.
  Universe rows with no symbol (926) cannot be pulled at all.
* **Weak (sec_ftd-only) symbols are pulled and flagged** (`weak_symbol`): 37 symbols, 20 returned bars. A hit is not proof the universe row is right.
* **Reused tickers: raw data stays "as returned, no asof"**; eras are a second dataset (`bars_asof/` with an `asof` column) plus `reuse_eras.parquet` that says, per universe row, whether
  asof changed anything (267 of the 886 pulled rows; 13 of them same row count, different prices, found by the review) and whether the era looks clean (870 ok / 16 not of the 886 rows pulled; 211 rows skipped). Nothing is cut out of the stored bars; consumers clip by (symbol, date range).
* **Stored as returned:** no forward fill, no dropping flat/zero-volume bars. `volume`/`trade_count` are int64; fractional values would be rounded and counted (`fractional_values` = 0 in this run).
* **`write_part` fixes the schema** so a unit with zero bars still writes typed (date32) columns; compaction skips legacy untyped empty parts. Found when a real unit came back empty during compaction.
* **`status` counts a planned unit as covered when it, or both its split halves, are final** (the first version counted journal lines and over-counted after a split).
* **Validation specifics:** `vwap` outside [low, high] is only counted for volume > 0 (Alpaca gives zero-volume bars vwap=0). Corrupt rows are also listed per symbol.
* **Not done:** Alpaca's data terms were not checked (flagged in PROBE.md); no incremental daily update job (refresh = re-pull with a new window, see README).
* **Review (fresh subagent) outcome:** numbers in BULKPULL.md reproduced from the parquet (rows, symbols, duplicates, calendar, raw-vs-all, coverage, flat/bridge/missing counts). Fixed after review: journal append after a half-written line,
  compaction of stale parts (now journal-filtered for main too), `asof_changes_era` now sees same-count/different-price eras, doc mislabels. Left as documented limits: era detection by CIK, `era_ok` weakness, garbage magnitudes in `all`.
