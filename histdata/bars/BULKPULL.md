# Bulk pull results (Alpaca daily bars, feed=sip)

Window 2016-01-04 → 2026-11-27 (last completed session at pull time, 2026-11-30). Pulled 2026-11-30 17:39–18:23 UTC. All numbers
below come from `reports/bars_validation.json` and the manifests in `~/data/mich/nasdaq/bars/` (re-create with `python -m mich_bars validate`).

## Totals

| | raw | all |
|---|---|---|
| rows | 25,574,346 | 25,574,346 |
| symbols with ≥1 bar | 20,511 | 20,511 |
| size on disk (compacted, zstd parquet) | 588 MB | 472 MB |

* Symbols in plan 40,656; **attempted 39,416**; skipped 1,240 before calling (1,143 invalid shape, 97 test symbols).
* Network: 5,310 bar pages for the main pull + 804 for the asof re-pull ≈ 6,100 calls, **0 failed units, 0 splits, 0 × 429, 0 retries, every HTTP status 200**. Main pull 36 min (17:39:30 → 18:15:15), asof re-pull 6 min, ~150 calls/min.
* Raw API cache `raw_api/` 2.1 GB, working `_parts/` 1.4 GB (can be deleted after compaction; the cache is what makes reruns free).

## Coverage (symbols with ≥1 raw bar)

| group | attempted | with bars | zero bars |
|---|---|---|---|
| Nasdaq universe, active | 5,598 | 5,595 | 3 (CRACU, POWB, PTAC) |
| Nasdaq universe, no active row (delisted/renamed) | 8,978 | 6,905 | 2,073 |
| Other (Alpaca assets, not in universe) | 24,840 | 8,011 | 16,829 |
| **all** | **39,416** | **20,511** | **18,905** |

Universe rows with a **terminal** delisting and a symbol (7,959 rows) by delist date:

| delist date | rows | symbol has bars |
|---|---|---|
| 2016-01-04 or later | 5,164 | 5,135 (99.4%) |
| before 2016 | 1,953 | 396 (20%): 255 of these rows share their symbol with another universe row (195 rows are reused tickers, so the bars may belong to a later company); 141 are single-row symbols whose bars run on (e.g. CODI to 2026), i.e. probable undetected renames or wrong delist dates in the universe: not checked one by one |
| no delist date | 842 | 537 |

So the survivorship-bias fix works from 2016 on; for earlier delistings this source has nothing (PROBE.md §1). "Has bars" for a pre-2016 row does **not**
mean it is that company's data: check `reuse_eras.parquet` and the first/last bar vs the delist date. Zero-bar Alpaca-only symbols are mostly inactive assets with no sip history.

## Validation

* No duplicate (symbol, date); every date is an exchange session inside the window; no NaN; no negative volume.
* **raw vs all: identical symbol sets, identical row counts and identical dates for every symbol** (0 differences).
* raw: 0 high<low, 0 non-positive prices, 0 OHLC inconsistencies. 79 bars with volume>0 have vwap outside [low, high] (Alpaca's own values, kept).
* **all has a defect in 3 symbols**: JTAI (1,199 rows, 2021-10-01 → 2026-07-14), LDTC (710) and PRSR (710) (2021-03-01 → 2023-12-21) have negative adjusted prices (e.g. JTAI open −5,386.64 where raw is 9.82)
  and 933 high<low rows. Raw for these symbols is fine. Cause not investigated (looks like a corporate-action/dividend adjustment factor gone wrong on Alpaca's side). Treat `all` as unreliable there; rebuild from raw + `/v1/corporate-actions` if needed.
* **volume in `all` is split-adjusted and rounded**: 108,157 bars in 375 symbols have volume 0 in `all` but >0 in raw (heavy reverse-split names: WHLR, XXII, BINI, KUST, ZNB). Use raw volume for liquidity filters.
* Zero-volume bars: 1,684,124 (raw). Alpaca returns a bar for every session after a name stops trading, flat-filled, until the ticker is reused.
  10,135 symbols have flat rows (1,683,866 rows); 1,531 have flat bars after their last trade (the "dead ticker" tail); **128 symbols have a bridge** (≥5 flat bars then a >10× jump = two companies joined).
* Missing sessions (a session between a symbol's first and last bar with no bar): 321,997 across 363 symbols. Fine for most; check before using these names.
* No bar has a fractional volume/trade_count (0 rounded).

## Ticker reuse (asof)

510 universe symbols / 1,097 rows belong to ≥2 companies. `bars_asof/` holds a re-pull with `asof` set inside each era: 734 units (367 raw + 367 all; 1,017,771 rows per adjustment) covering 886 era rows; 210 rows end before 2016 and 1 has an empty window, so they are skipped (`skip_reason`).
Per pulled row in `reuse_eras.parquet`: `asof_changes_era` True for 267 (other rows in the era, or the same rows with other close/volume, vs the plain pull), `era_ok` True for 870 and False for 16
(11 have a bridge jump inside the era, 5 have no bars in it); `era_ok` is False/None on skipped rows. Use the era's `[era_lo, era_hi]` plus `era_ok` when choosing what to trust; unclean eras need a manual look or the other sources (Tiingo/Massive cross-check).

## Known limits

* **`era_ok` is a weak test** (era has bars, no bridge jump): it does not say the era is complete. Eras of one symbol overlap in places and a few have identical asof dates
  (GOOG, EAGL, HCAC, HCACW: re-CIK'd reorganisations, not true reuse), so asof cannot separate them. Check `era_first`/`era_last` against `era_lo`/`era_hi` before relying on a row.
* **Reuse detection is by distinct CIK**, so a same-CIK reorganisation or a row with no CIK (2,046 universe rows) is not flagged. Example GPOR: one universe row, delisted 2021-02-12, but raw bars are flat from 2020-11-27
  and jump 527× on 2021-05-18 (the later company). For any symbol use `symbol_summary.bridge_jumps` too. The 99.4% "has bars" for 2016+ delistings therefore means *the symbol has bars*, not *the delisted company's data is clean*.
  Among 2016+ terminal single-row common-stock symbols, 99 have bars more than 30 days after the universe delist date (e.g. CIFC, GSOL, ATHX, BBBY): wrong universe dates, renames or reuse, not checked one by one.
* **`adjustment=all` has absurd magnitudes beyond the 3 negative-price symbols**: 72,574 bars in 113 symbols have close > 1e6 (max 2.3e18; BINI, WHLR first bar ratio all/raw 1.7e13: repeated reverse splits compounded backwards). Use raw plus corporate actions for returns on those names.
* The 33% of dated terminal delistings before 2016 (PROBE.md) counts rows without a symbol; among rows that have a symbol it is 27.4% (1,953 of 7,117 dated).
* Four main-pull units (t4-9592f50219, t4-ffd9c20e23, raw and all) were re-run at 18:23 after the pull ended (a restart test); their manifest `fetched_at`/`cached_pages` describe the cache replay, rows are unchanged.
* `_parts/` is not disposable: `eras` and `compact` read it. If deleted, rerun `pull` (all from the raw_api cache, no network) to rebuild it.
* Nothing before 2016-01-04; delistings before that date are unserved. About 33% of dated terminal delistings in the universe fall there.
* `adjustment=all` is a moving target (it changes when new splits/dividends arrive); raw is the master. Pull ends at the last completed session; there is no daily updater yet.
* Alpaca's data license/terms were not checked.
* Flat zero-volume bars are real Alpaca output, not data: filter on volume > 0 when asking "did it trade".
