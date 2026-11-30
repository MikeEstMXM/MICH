# Cross-check: Alpaca daily bars vs Tiingo (30 symbols)

Independent check of Alpaca `feed=sip` daily bars (raw and `adjustment=all`) against Tiingo daily prices, 2016-01-04 →
2026-11-27, on 20 delistings (7 merger, 5 bankruptcy, 5 OTC/non-compliance, 3 other) and 10 large caps. Why each symbol was
picked is in `mich_crosscheck/sample.py` and `~/data/mich/nasdaq/reports/crosscheck/sample.csv`. Everything below comes from
cached real API responses (`raw_api/tiingo/`, `raw_api/alpaca_crosscheck/`); rerun with `uv run python -m mich_crosscheck analyse`.

## Findings

**Sources.** Tiingo returned data for all 30 tickers including delisted ones (30 requests, all HTTP 200, no 429, no refusal).
Massive and yfinance were not needed and not used. Alpaca: 65 bar requests (5 were early exploratory probes) + 1 calendar
request, all 200.

**1. Where both sources have a bar they agree almost perfectly.** 52,869 common sessions on 28 symbols (PTRA and IDEX have no
overlap, see 4): raw close within 0.5% on 99.88% of days, within 0.05% on 99.62%. Large caps alone: 27,420 days, 99.993% within
0.5% (2 misses), adjusted close within 0.5% on 100% (largest gap 0.16%). All 9 split days among the large caps (AAPL, NVDA x2,
AMZN, GOOGL, TSLA x2, AVGO, NFLX) have identical raw closes, so both sources hold *unadjusted* prices. META (FB rename), GOOGL
and AVGO (two universe eras each) match over the whole window; Alpaca follows FB→META back to 2016.

**2. Alpaca keeps printing zero-volume bars for tickers that stop trading but stay "alive" (3 of 20 delistings).** Between its
first and last bar Alpaca has a bar for every session on all 30 symbols (zero missing sessions), even on illiquid days (HMNY:
44 flat bars), so a "missing day" test is blind here and the flat-fill test is the one that finds dead names:
- SHLD: Sears' last real bar is 2018-10-23 (708 real bars from 2016); then 513 flat bars at $0.3659 to 2020-11-05. From
  2020-11-06 the ticker is a different security (the universe has "VictoryShares Protect America ETF", delisted 2021-10-15): 135
  bars with trades interleaved with 580 zero-volume days, flat at $31.37 until 2023-09-12 (in total 1,093 zero-volume bars between
  2018-10-24 and 2023-09-12), then a third security, a new ETF, on 2023-09-13 at $24.74 (Alpaca still shows the flat 31.37 that day).
- GPOR: last real Gulfport bar 2020-11-25; 117 flat bars at $0.1383 (2020-11-27 → 2021-05-17); then $72.95 on 2021-05-18 (7,118
  shares), a 527x jump: the post-bankruptcy equity. Tiingo's series starts the next day at $68.01.
- IDEX: last real bar 2024-07-10, then 102 flat bars at $0.88 until Alpaca's data ends on 2024-12-03.
The other 17 delistings have no flat tail: Alpaca's last bar is its last bar with volume. A bar loader should cut each symbol at
its last bar with volume > 0 and use the universe date window, because the tail and the later reuse are both invisible to a
"missing day" check.

**3. Last bar vs `delist_date`.** Mergers: Alpaca's last bar is the session before `delist_date` (-1 to -3 days; EA 0). Tiingo
ends 12 of the 30 symbols with one extra bar (not in Alpaca) whose open=high=low=close equals the previous close, i.e. a
carry-forward bar: on `delist_date` for 6 of 7 mergers (ATRI, COUP, WBA zero volume; BSFT 19,000, XLNX 353, WFM 760,065
shares), and also NATH (2026-10-26) and GTLS (2026-07-16) with zero volume, AABA, PHII, HMNY and IDEX. I cannot tell whether the
non-zero volumes on those bars are real trades; with an unchanged price I would not count them. Alpaca's last bar is the safer
last-trade date in this sample, and Tiingo's last bar is not.
Exchange-initiated delistings (bankruptcy, non-compliance, other): Alpaca's last traded bar is 5 to 93 days before
`delist_date` (SHLD 33, PHII 18, GPOR 79, PTRA 33, TPIC 41, LK 15, HMNY 89, UPL 25, TEUM 93, IDEX 68, AABA 5, NATH 13), so
`delist_date` really is a late bound on the last trade, as the universe README says. NATH (no Form 25, Nasdaq status-update
date 2026-11-05): last bar with volume 2026-10-23 in both sources.

**4. Ticker reuse blocks the cross-check for 4 of 20 delistings.** PTRA: Tiingo's PTRA bars (2016-01-04 → 2018-07-17, $0.10 →
$0.026) are a different, older company; Proterra (2021-06-15 → 2023-08-16) is only in Alpaca, zero overlap. IDEX: Tiingo's only
bars are 127 bars from 2026-05-26, all $0.27 with zero volume (a frozen quote or placeholder; I did not identify it); Alpaca's
2016–2024 Ideanomics history is unchecked. SHLD and GPOR: Tiingo has only the later securities (SHLD from 2023-09-13, GPOR from
2021-05-19), so Sears' 708 real bars, the old Gulfport and Alpaca's 2020-11 → 2023-09 SHLD ETF segment are unchecked. For these
Alpaca's history is neither confirmed nor contradicted. Reverse case, AABA: Tiingo follows the company through the rename and has
the Yahoo history from 2016-01-04, Alpaca starts at the AABA ticker on 2017-06-19.

**5. After a Nasdaq delisting Alpaca stops; Tiingo continues on OTC.** Tiingo bars after `delist_date`: LK 1,604, HMNY 1,776,
TEUM 419, PHII 92 (first post-delisting close / last Nasdaq close: 0.78, 0.97, 0.92, 0.83, consistent with the same security
trading OTC; I did not verify it is the same security). Alpaca has none of these. A simulator holding a name through delisting
gets the post-delisting price loss only from a source like Tiingo (OTC price quality is unchecked: LK has a 16-bar flat run).

**6. The universe's `terminal_delisting` is wrong for GTLS.** Form 25 (12d2-2(c), "voluntary", 2021-02-08) is a move to the NYSE:
both sources keep trading GTLS for 1,363 more sessions (first post-date close ratio 1.022). I picked GTLS because it looked
suspect, so one in 20 is not a rate. A bar-based check ("bars continue well past delist_date at a similar price") can find
more of these. Both sources' GTLS bars end 2026-07-15/16, which suggests a second, NYSE-side delisting that a Nasdaq universe
cannot record (not investigated).

**7. Volume: Alpaca SIP is higher than Tiingo until mid-2023, equal since.** Median Alpaca/Tiingo ratio 1.049 over 52,676 common
days with volume; large-cap medians per year 1.055 (2016), 1.076, 1.071, 1.075, 1.079, 1.083, 1.082 (2022). The break is in
2023: monthly medians 1.085 (Mar), 1.071 (Apr), 1.053 (May), then 1.000 from June 2023 (2026 median 1.003). Only 50% of days
agree within 5%. I do not know why (a guess: Tiingo's earlier volume feed excluded some prints); not tested. Pick one volume
source for any volume filter and do not mix them.

**8. The remaining raw-close differences are small and mostly explained** (labels are heuristic, see below):
- 37 days of sub-$5 prices (TEUM, HMNY) where one source carries 4 decimals and the other cents (Tiingo is the cent-rounded one
  on 36 of them; on TEUM 2016-08-12 it is Alpaca's close 0.13 vs Tiingo 0.1278 with identical open/high/low).
- 12 days where Alpaca prints a zero-volume flat bar: 11 in HMNY Jan–May 2016 where Tiingo records 1–40 shares (differences up to
  18.5%), plus SHLD 2023-09-13 where both sources have zero volume and different securities.
- 7 days where open/high/low agree but the close differs, e.g. TSLA 2020-12-18 Alpaca 658.34 vs Tiingo 695.00 (-5.3%) and MSFT
  2020-03-18 143.60 vs 140.40. Alpaca's close looks like a late or off-auction print rather than the official close. I believe
  Tiingo's TSLA 695.00 is the official close but did not verify it against an exchange source.
- 5 days unexplained: AABA 2017-08-01, NATH 2020-01-22, PHII 2018-11-23, HMNY 2016-03-01 and 2016-05-26 (open/high/low also
  differ).
- Adjusted close: only AABA (569 days, ratio of ratios 0.992) and NATH (120 days, 1.005) differ beyond 0.5%, each a constant
  offset before one date, which fits one source adjusting a dividend/distribution the other doesn't. Which one is not checked.

**9. Tiingo has 28 sessions missing inside its own range** (AABA 21 from 2019-10-07, PHII 5, HMNY 2, PTRA 2) that the cross-source
labels do not show, because Alpaca has no bar on those days either (they fall after Alpaca's last bar, or in the other-company
PTRA range). So there is no session that one source has and the other lacks *inside the range both cover*.

## What this 30-symbol sample can and cannot tell us

- It is a *picked* sample, skewed to well-known, liquid names that had Tiingo coverage. Many of the 11,107 delisted universe rows
  are microcaps, SPACs, warrants and units; this says nothing about their data quality.
- Window is 2016 onward (Alpaca free history). Nothing about 2008–2015 delistings.
- Two sources agreeing does not prove both are right: both may draw on the same consolidated tape. It shows internal
  consistency, and where they differ it shows what to look at.
- "Probable cause" labels are rule-based guesses (split dates, flat-fill, open/high/low agreement, cent rounding), not per-day
  investigations; the adjusted-close label does not say why.
- Tiingo's free limits (about 50 requests/hour, 500 unique symbols/month) make it a spot-check tool, not a way to verify the full
  universe. This run used 30 requests and 30 symbols.
- Per-day results are in `~/data/mich/nasdaq/reports/crosscheck/` (`symbols.csv` one row per symbol, `days.parquet` every session
  with both sources side by side and the cause label, `disagreements.csv` days where both sources have the bar but disagree).
  The tables below are generated.

<!-- TABLE START (generated by `analyse`) -->

### Headline numbers (generated)

- Symbols: 30; sessions compared (both sources): 52,869; raw close within 0.5%: 99.88% (within 0.05%: 99.62%).
- Volume ratio Alpaca SIP / Tiingo over 52,676 days: median 1.049, p10 1.000, p90 1.155.
- Adjusted close agreement (normalised ratio of ratios) within 0.5%: 98.69% of 52,869 days.

### Per-symbol table (generated)

| symbol | type | universe delist_date (reason) | Alpaca first / last | Tiingo first / last | days compared | close within 0.5% | volume ratio A/T median | flags |
|---|---|---|---|---|---|---|---|---|
| WFM | merger | 2017-08-28 (merger) | 2016-01-04 / 2017-08-25 | 2016-01-04 / 2017-08-28 | 416 | 100.00% | 1.059 |  |
| XLNX | merger | 2022-02-14 (merger) | 2016-01-04 / 2022-02-11 | 2016-01-04 / 2022-02-14 | 1540 | 100.00% | 1.104 |  |
| BSFT | merger | 2018-02-02 (merger) | 2016-01-04 / 2018-02-01 | 2016-01-04 / 2018-02-02 | 525 | 100.00% | 1.058 |  |
| COUP | merger | 2023-02-28 (merger) | 2016-10-06 / 2023-02-27 | 2016-10-06 / 2023-02-28 | 1608 | 100.00% | 1.051 |  |
| ATRI | merger | 2024-08-21 (merger) | 2016-01-04 / 2024-08-20 | 2016-01-04 / 2024-08-21 | 2172 | 99.95% | 1.095 |  |
| WBA | merger | 2025-08-28 (merger) | 2016-01-04 / 2025-08-27 | 2016-01-04 / 2025-08-28 | 2427 | 100.00% | 1.102 |  |
| EA | merger | 2026-08-04 (merger) | 2016-01-04 / 2026-08-04 | 2016-01-04 / 2026-08-04 | 2661 | 100.00% | 1.075 |  |
| SHLD | bankruptcy | 2018-11-25 (bankruptcy) | 2016-01-04 / 2026-11-27 | 2023-09-13 / 2026-11-27 | 806 | 99.88% | 1.000 | first bar Alpaca -2809d vs Tiingo; Alpaca flat-fill run of 513 bars; Alpaca trades after delist_date: 940 bars; Tiingo trades after delist_date: 805 bars |
| PHII | bankruptcy | 2019-04-12 (bankruptcy) | 2016-01-04 / 2019-03-25 | 2016-01-04 / 2019-08-30 | 811 | 99.88% | 1.008 | last bar Alpaca -158d vs Tiingo; Tiingo trades after delist_date: 92 bars |
| GPOR | bankruptcy | 2021-02-12 (bankruptcy) | 2016-01-04 / 2026-11-27 | 2021-05-19 / 2026-11-27 | 1389 | 100.00% | 1.000 | first bar Alpaca -1962d vs Tiingo; Alpaca flat-fill run of 117 bars; Alpaca trades after delist_date: 1390 bars; Tiingo trades after delist_date: 1389 bars |
| PTRA | bankruptcy | 2023-09-18 (bankruptcy) | 2021-06-15 / 2023-08-16 | 2016-01-04 / 2018-07-17 | 0 | – | – | NO OVERLAP (different entity under the ticker?); first bar Alpaca +1989d vs Tiingo; last bar Alpaca +1856d vs Tiingo |
| TPIC | bankruptcy | 2025-09-28 (bankruptcy) | 2016-07-22 / 2025-08-18 | 2016-07-22 / 2025-08-18 | 2281 | 99.96% | 1.051 |  |
| LK | otc_noncompliance | 2020-07-11 (moved_otc) | 2019-05-17 / 2020-06-26 | 2019-05-17 / 2026-11-27 | 281 | 100.00% | 1.018 | last bar Alpaca -2345d vs Tiingo; Alpaca flat-fill run of 30 bars; Tiingo flat-fill run of 16 bars; Tiingo trades after delist_date: 1604 bars |
| HMNY | otc_noncompliance | 2019-05-12 (noncompliance) | 2016-01-05 / 2019-02-12 | 2016-01-04 / 2026-11-27 | 782 | 98.21% | 1.010 | last bar Alpaca -2845d vs Tiingo; Alpaca flat-fill run of 9 bars; Tiingo flat-fill run of 5 bars; Tiingo trades after delist_date: 1776 bars |
| UPL | otc_noncompliance | 2019-09-01 (moved_otc) | 2017-04-13 / 2019-08-07 | 2017-04-13 / 2019-08-07 | 583 | 100.00% | 1.046 |  |
| TEUM | otc_noncompliance | 2021-02-12 (moved_otc) | 2016-01-04 / 2020-11-11 | 2016-01-04 / 2022-10-21 | 1225 | 96.90% | 1.008 | last bar Alpaca -709d vs Tiingo; Tiingo trades after delist_date: 419 bars |
| IDEX | otc_noncompliance | 2024-09-16 (noncompliance) | 2016-01-04 / 2024-12-03 | 2026-05-26 / 2026-11-23 | 0 | – | – | NO OVERLAP (different entity under the ticker?); first bar Alpaca -3795d vs Tiingo; last bar Alpaca -720d vs Tiingo; Alpaca flat-fill run of 102 bars; Tiingo flat-fill run of 126 bars |
| GTLS | other | 2021-02-08 (voluntary) | 2016-01-04 / 2026-07-15 | 2016-01-04 / 2026-07-16 | 2647 | 100.00% | 1.057 | Alpaca trades after delist_date: 1363 bars; Tiingo trades after delist_date: 1363 bars |
| AABA | other | 2019-10-07 (unknown) | 2017-06-19 / 2019-10-02 | 2016-01-04 / 2019-11-06 | 577 | 99.83% | 1.066 | first bar Alpaca +532d vs Tiingo; last bar Alpaca -35d vs Tiingo; Tiingo trades after delist_date: 2 bars |
| NATH | other | 2026-11-05 (unknown) | 2016-01-04 / 2026-10-23 | 2016-01-04 / 2026-10-26 | 2718 | 99.93% | 1.047 |  |
| AAPL | large_cap | – | 2016-01-04 / 2026-11-27 | 2016-01-04 / 2026-11-27 | 2742 | 100.00% | 1.061 |  |
| MSFT | large_cap | – | 2016-01-04 / 2026-11-27 | 2016-01-04 / 2026-11-27 | 2742 | 99.96% | 1.098 |  |
| NVDA | large_cap | – | 2016-01-04 / 2026-11-27 | 2016-01-04 / 2026-11-27 | 2742 | 100.00% | 1.037 |  |
| AMZN | large_cap | – | 2016-01-04 / 2026-11-27 | 2016-01-04 / 2026-11-27 | 2742 | 100.00% | 1.046 |  |
| GOOGL | large_cap | – | 2016-01-04 / 2026-11-27 | 2016-01-04 / 2026-11-27 | 2742 | 100.00% | 1.079 |  |
| META | large_cap | – | 2016-01-04 / 2026-11-27 | 2016-01-04 / 2026-11-27 | 2742 | 100.00% | 1.051 |  |
| TSLA | large_cap | – | 2016-01-04 / 2026-11-27 | 2016-01-04 / 2026-11-27 | 2742 | 99.96% | 1.016 |  |
| AVGO | large_cap | – | 2016-01-04 / 2026-11-27 | 2016-01-04 / 2026-11-27 | 2742 | 100.00% | 1.082 |  |
| COST | large_cap | – | 2016-01-04 / 2026-11-27 | 2016-01-04 / 2026-11-27 | 2742 | 100.00% | 1.089 |  |
| NFLX | large_cap | – | 2016-01-04 / 2026-11-27 | 2016-01-04 / 2026-11-27 | 2742 | 100.00% | 1.035 |  |

### Every labelled day, by cause (generated)

| probable cause (heuristic label) | days | symbols |
|---|---|---|
| Alpaca-only, before Tiingo's first bar | 4,222 | 3 |
| Tiingo-only, after Alpaca's last bar | 4,046 | 9 |
| Alpaca-only, before Tiingo's first bar (flat-fill, no trades) | 1,312 | 3 |
| Tiingo-only, before Alpaca's first bar | 895 | 3 |
| adjusted close differs, raw agrees (adjustment factor; cause not determined) | 689 | 2 |
| Alpaca-only, after Tiingo's last bar | 547 | 1 |
| Tiingo-only, after Alpaca's last bar (flat-fill, no trades) | 258 | 9 |
| Tiingo-only, before Alpaca's first bar (flat-fill, no trades) | 110 | 1 |
| sub-$5 price differs by under half a cent (one source rounds to cents) | 37 | 2 |
| flat-filled bar in Alpaca (other source saw trades) | 11 | 1 |
| closing print differs (open/high/low agree) | 7 | 6 |
| unexplained raw close difference | 5 | 4 |
| flat-filled bar in Alpaca, other source has zero volume too (different price) | 1 | 1 |

### Raw-close disagreements where both sources have the bar (generated)

| symbol | date | Alpaca raw close | Tiingo close | diff | probable cause |
|---|---|---|---|---|---|
| AABA | 2017-08-01 | 58.5 | 60.03 | -2.55% | unexplained raw close difference |
| ATRI | 2020-01-22 | 748.12 | 743 | +0.69% | closing print differs (open/high/low agree) |
| HMNY | 2016-01-25 | 1.4 | 1.43 | -2.10% | flat-filled bar in Alpaca (other source saw trades) |
| HMNY | 2016-01-26 | 1.4 | 1.41 | -0.71% | flat-filled bar in Alpaca (other source saw trades) |
| HMNY | 2016-02-03 | 1.6 | 1.58 | +1.27% | flat-filled bar in Alpaca (other source saw trades) |
| HMNY | 2016-02-08 | 1.6 | 1.35 | +18.52% | flat-filled bar in Alpaca (other source saw trades) |
| HMNY | 2016-02-26 | 1.5 | 1.34 | +11.94% | flat-filled bar in Alpaca (other source saw trades) |
| HMNY | 2016-02-29 | 1.5 | 1.31 | +14.50% | flat-filled bar in Alpaca (other source saw trades) |
| HMNY | 2016-03-01 | 1.43 | 1.35 | +5.93% | unexplained raw close difference |
| HMNY | 2016-03-02 | 1.43 | 1.4 | +2.14% | flat-filled bar in Alpaca (other source saw trades) |
| HMNY | 2016-04-01 | 1.2 | 1.32 | -9.09% | flat-filled bar in Alpaca (other source saw trades) |
| HMNY | 2016-05-05 | 1.42 | 1.24 | +14.52% | flat-filled bar in Alpaca (other source saw trades) |
| HMNY | 2016-05-06 | 1.42 | 1.24 | +14.52% | flat-filled bar in Alpaca (other source saw trades) |
| HMNY | 2016-05-20 | 1.35 | 1.34 | +0.75% | flat-filled bar in Alpaca (other source saw trades) |
| HMNY | 2016-05-26 | 1.13 | 1.14 | -0.88% | unexplained raw close difference |
| HMNY | 2018-10-04 | 0.021 | 0.02 | +5.00% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| MSFT | 2020-03-18 | 143.604 | 140.4 | +2.28% | closing print differs (open/high/low agree) |
| NATH | 2020-01-22 | 72.82 | 74.72 | -2.54% | unexplained raw close difference |
| NATH | 2025-08-29 | 104.03 | 104.7 | -0.64% | closing print differs (open/high/low agree) |
| PHII | 2018-11-23 | 4.62 | 4.7 | -1.70% | unexplained raw close difference |
| SHLD | 2023-09-13 | 31.37 | 24.739 | +26.80% | flat-filled bar in Alpaca, other source has zero volume too (different price) |
| TEUM | 2016-08-12 | 0.13 | 0.1278 | +1.72% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-02-02 | 0.1225 | 0.12 | +2.08% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-02-03 | 0.1167 | 0.12 | -2.75% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-02-06 | 0.108 | 0.11 | -1.82% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-02-07 | 0.1063 | 0.11 | -3.36% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-02-08 | 0.1018 | 0.1 | +1.80% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-02-14 | 0.1078 | 0.11 | -2.00% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-02-15 | 0.105 | 0.11 | -4.55% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-02-16 | 0.1044 | 0.1 | +4.40% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-02-17 | 0.1022 | 0.1 | +2.20% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-02-21 | 0.106 | 0.11 | -3.64% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-02-22 | 0.107 | 0.11 | -2.73% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-02-23 | 0.1282 | 0.13 | -1.38% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-04-03 | 0.8151 | 0.82 | -0.60% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-04-04 | 0.7851 | 0.79 | -0.62% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-04-07 | 0.715 | 0.72 | -0.69% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-04-11 | 0.6936 | 0.69 | +0.52% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-04-18 | 0.735 | 0.74 | -0.68% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-04-24 | 0.715 | 0.72 | -0.69% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-04-28 | 0.775 | 0.78 | -0.64% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-05-02 | 0.7944 | 0.79 | +0.56% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-05-03 | 0.7859 | 0.79 | -0.52% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-05-25 | 0.765 | 0.77 | -0.65% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-05-30 | 0.7149 | 0.71 | +0.69% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-06-20 | 0.5851 | 0.59 | -0.83% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-06-21 | 0.5866 | 0.59 | -0.58% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-06-26 | 0.5659 | 0.57 | -0.72% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-06-27 | 0.5551 | 0.56 | -0.88% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-08-25 | 0.9352 | 0.94 | -0.51% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-11-07 | 0.8255 | 0.83 | -0.54% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2017-11-14 | 0.855 | 0.86 | -0.58% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2018-08-07 | 2.96 | 2.83 | +4.59% | closing print differs (open/high/low agree) |
| TEUM | 2020-07-08 | 0.5753 | 0.58 | -0.81% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2020-07-14 | 0.6537 | 0.65 | +0.57% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2020-07-16 | 0.7451 | 0.75 | -0.65% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2020-07-20 | 0.7154 | 0.72 | -0.64% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2020-07-21 | 0.6764 | 0.68 | -0.53% | sub-$5 price differs by under half a cent (one source rounds to cents) |
| TEUM | 2020-11-11 | 0.2711 | 0.279 | -2.83% | closing print differs (open/high/low agree) |
| TPIC | 2020-03-18 | 9.575 | 9.63 | -0.57% | closing print differs (open/high/low agree) |
| TSLA | 2020-12-18 | 658.34 | 695 | -5.27% | closing print differs (open/high/low agree) |

### Adjusted-close disagreements (generated)

| symbol | days | first | last | normalised ratio of ratios (min–max) |
|---|---|---|---|---|
| AABA | 569 | 2017-06-19 | 2019-09-23 | 0.9918–0.9925 |
| NATH | 120 | 2016-01-04 | 2017-11-29 | 1.0050–1.0051 |

<!-- TABLE END -->
