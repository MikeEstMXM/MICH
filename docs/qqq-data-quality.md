# QQQ option chains: data quality

Source: OptionsDX end-of-day chains, 2012-01-03 to 2023-12-29 (as downloaded; `~/data/mich/options-raw/optionsdx/QQQ/`). Converted by `worker/scripts/ingest_optionsdx.py` into per-session parquet files in citronix's schema at `~/data/mich/options/QQQ/`. Every number below is computed from `docs/qqq-ingest-days.csv` (one row per vendor quote date) and the written files; `scripts/ingest_optionsdx.py report --days-csv docs/qqq-ingest-days.csv --report docs/qqq-data-quality.md` regenerates this file.

## Rules applied

| | Rule | Effect |
|---|---|---|
| R1 | A quote date that is not an NYSE session is dropped whole. | 12 dates, 32,305 vendor rows |
| R2 | Strike <= 0, underlying <= 0, or a repeated (date, expiry, strike) row is dropped. | 0 bad rows, 0 duplicates |
| R3 | A call or put side is written only if ask > 0 and ask >= bid (citronix's rule). One-sided markets (bid 0, ask > 0) are kept. | 9,597 crossed, 38,887 zero ask, 11,711 empty quotes not written |
| R4 | Empty IV / greeks get citronix's defaults (IV 0.20, delta +-0.50, other greeks 0), as in the SPY set; vendor IV <= 0 is kept. | 631,867 IVs, 0 deltas filled |
| R5 | Nothing else is invented: no chain for a missing day, no interpolated price. | |

Vendor strike lines: 5,595,453 (each is one call and one put), of which 32,305 are on dates dropped by R1. On the kept sessions: 11,126,296 contract quotes, **11,066,101 written (99.46%)**.

## Sessions against the NYSE calendar

NYSE regular sessions 2012-2023: **3018**. Sessions written: **3005**. Missing: **13**. Vendor dates that were not sessions (dropped): **12**.

| Year | NYSE sessions | Written | Missing | Vendor dates dropped (not sessions) | Contract rows/day min | median | max |
|---|---|---|---|---|---|---|---|
| 2012 | 250 | 248 | 2 | 2 | 1,042 | 1,168 | 1,438 |
| 2013 | 252 | 252 | 0 | 0 | 1,308 | 1,463 | 1,640 |
| 2014 | 252 | 250 | 2 | 0 | 1,490 | 2,140 | 2,542 |
| 2015 | 252 | 252 | 0 | 0 | 1,658 | 2,021 | 2,746 |
| 2016 | 252 | 251 | 1 | 0 | 1,720 | 1,974 | 2,211 |
| 2017 | 251 | 250 | 1 | 0 | 2,119 | 2,579 | 2,973 |
| 2018 | 251 | 251 | 0 | 1 | 2,362 | 3,054 | 3,601 |
| 2019 | 252 | 252 | 0 | 0 | 2,407 | 3,161 | 4,413 |
| 2020 | 253 | 250 | 3 | 0 | 4,181 | 5,945 | 7,585 |
| 2021 | 252 | 252 | 0 | 0 | 5,484 | 7,362 | 8,710 |
| 2022 | 251 | 247 | 4 | 9 | 4,878 | 6,904 | 8,129 |
| 2023 | 250 | 250 | 0 | 0 | 5,258 | 6,846 | 9,039 |
| **All** | 3018 | 3005 | 13 | 12 | 1,042 | 2,782 | 9,039 |

Missing NYSE sessions (no vendor file for the day): 2012-02-29, 2012-10-24, 2014-01-02, 2014-08-04, 2016-04-18, 2017-09-27, 2020-06-18, 2020-11-27, 2020-12-24, 2022-05-11, 2022-06-17, 2022-06-24, 2022-12-16.
Vendor dates dropped by R1 (the exchange was closed): 2012-10-29, 2012-10-30, 2018-12-05, 2022-01-17, 2022-02-21, 2022-04-15, 2022-05-30, 2022-06-20, 2022-07-04, 2022-09-05, 2022-11-24, 2022-12-26.

The gaps and the closed-day snapshots come from the vendor's files, not from this ingest. SPY's set from the same vendor (3004 sessions in this window) lacks 13 of the 13 days missing here and 4 more (2019-03-01, 2019-05-24, 2019-06-07, 2019-09-30), and keeps 3 dates that were not sessions (2012-10-29, 2012-10-30, 2018-12-05), not the other 9 that QQQ's files carry; see `worker/vendor/citronix/options_backtester/data/vendor_session_exceptions.json`. The engine simply has no session on a missing day.

## Quote quality (per side, kept sessions)

| | Calls | Puts |
|---|---|---|
| Strike lines | 5,563,148 (100.00%) | 5,563,148 (100.00%) |
| Empty bid/ask | 5,861 (0.11%) | 5,850 (0.11%) |
| Zero ask (not written) | 17,291 (0.31%) | 21,596 (0.39%) |
| Crossed, ask < bid (not written) | 3,573 (0.06%) | 6,024 (0.11%) |
| Written | 5,536,423 (99.52%) | 5,529,678 (99.40%) |
| of which one-sided (bid 0, ask > 0) | 421,549 (7.58%) | 347,099 (6.24%) |

Days with the most crossed quotes: 2023-08-24 (183), 2023-07-14 (174), 2023-10-04 (153), 2023-10-27 (127), 2023-08-11 (126).

## IV and greeks coverage (written rows)

| | Calls | Puts |
|---|---|---|
| IV empty at the vendor (filled 0.20) | 287,125 (5.19%) | 344,742 (6.23%) |
| IV <= 0 at the vendor (kept) | 116,997 (2.11%) | 55,043 (1.00%) |
| Delta empty (filled +-0.50) | 0 (0.00%) | 0 (0.00%) |
| Gamma/vega/theta empty (filled 0) | 0 (0.00%) | 0 (0.00%) |

## Where strategies trade (strikes 80-120% of spot, 20-45 days to expiry)

Rows: 1,617,954. Zero bid (one-sided): 2.40%. IV <= 0: 0.80%. IV exactly 0.20 (mostly fills): 2.50%. Delta exactly +-0.50: 0.00%. Relative bid-ask spread of two-sided quotes: median 1.62%, 90th percentile 10.53%. Days whose at-the-money IV (the 30-day expiry, strike nearest spot) has no positive value: 0 of 3005.

## The strikes a 95/110 collar actually gets

A leg is asked for a percent of spot and takes the nearest listed strike on the right side of it (call: first strike at or above 110%; put: last at or below 95%), in the expiry nearest 30 days among 20-55. Where the chain is sparse that strike lies further out than asked. Per session (the sample: every session, not a trace of the engine), the gap beyond the target in percentage points:

| Year | Sessions | Call more than 1 pt above 110% | Median call gap (pts) | Put more than 1 pt below 95% | Median put gap (pts) |
|---|---|---|---|---|---|
| 2012 | 248 | 33.47% | 0.79 | 41.53% | 0.86 |
| 2013 | 252 | 15.08% | 0.58 | 17.06% | 0.45 |
| 2014 | 250 | 6.00% | 0.47 | 1.60% | 0.28 |
| 2015 | 252 | 5.95% | 0.41 | 1.19% | 0.26 |
| 2016 | 251 | 3.59% | 0.37 | 0.40% | 0.24 |
| 2017 | 250 | 6.40% | 0.44 | 4.80% | 0.21 |
| 2018 | 251 | 17.13% | 0.39 | 3.98% | 0.20 |
| 2019 | 252 | 19.44% | 0.48 | 1.19% | 0.17 |
| 2020 | 250 | 4.40% | 0.22 | 0.00% | 0.17 |
| 2021 | 252 | 13.49% | 0.26 | 3.17% | 0.15 |
| 2022 | 247 | 10.93% | 0.23 | 0.81% | 0.19 |
| 2023 | 250 | 10.00% | 0.27 | 0.00% | 0.14 |
| **All** | 3005 | 12.15% | 0.37 | 6.29% | 0.22 |

## Underlying price against MICH's daily bars

The chain's `underlying_last` (the vendor's 16:00 price) against the official close in `bars/adjustment=raw`, 2016-01-04 to 2023-12-29 (2003 sessions in common): median gap $0.02 (0.009%), 90th percentile $0.11, 99th $0.28, largest 2020-03-13 $1.69 (0.88%), 2020-02-28 $0.95 (0.46%), 2022-05-05 $0.58 (0.19%). Within one cent on 876 sessions (43.73%), within 5 cents on 74.19%. The chain price is what the engine uses for strikes and settlement; it is not replaced by the bar close.

