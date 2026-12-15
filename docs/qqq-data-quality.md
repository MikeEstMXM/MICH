# QQQ option chains: data quality

Source: OptionsDX end-of-day chains, 2012-01-03 to 2023-12-29 (as downloaded; `~/data/mich/options-raw/optionsdx/QQQ/`). Converted by `worker/scripts/ingest_optionsdx.py` into per-session parquet files in citronix's schema at `~/data/mich/options/QQQ/`. Every number below is computed from `docs/qqq-ingest-days.csv` (one row per vendor quote date) and the written files; `python scripts/ingest_optionsdx.py report` regenerates this file.

## Rules applied

| | Rule | Effect |
|---|---|---|
| R1 | A quote date that is not an NYSE session is dropped whole. | 12 dates, 32,305 vendor rows |
| R2 | Strike <= 0, underlying <= 0, or a repeated (date, expiry, strike) row is dropped. | 0 bad rows, 0 duplicates |
| R3 | A call or put side is written only if ask > 0 and ask >= bid (citronix's rule). One-sided markets (bid 0, ask > 0) are kept. | 9,597 crossed, 38,893 zero ask, 14,495 empty quotes not written |
| R4 | Empty IV / greeks get citronix's defaults (IV 0.20, delta +-0.50, other greeks 0), as in the SPY set; vendor IV <= 0 is kept. | 637,709 IVs, 0 deltas filled |
| R5 | Nothing else is invented: no chain for a missing day, no interpolated price. | |

Vendor strike lines: 5,595,453 (each is a call and a put). Contract rows written: 11,066,101 of 11,126,296 on kept sessions (99.46%); on the sessions dropped by R1 a further 64,610 were not read into the output.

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

Sessions the vendor has and SPY's set also lacks or has are a property of the vendor, not of this ingest; see `worker/vendor/citronix/options_backtester/data/vendor_session_exceptions.json` for SPY's.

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

## Underlying price against MICH's daily bars

The chain's `underlying_last` (the vendor's 16:00 price) against the official close in `bars/adjustment=raw`, 2016-01-04 to 2023-12-29 (2003 sessions in common): median gap $0.02 (0.009%), 90th percentile $0.11, 99th $0.28, largest 2020-03-13 $1.69 (0.88%), 2020-02-28 $0.95 (0.46%), 2022-05-05 $0.58 (0.19%). Within one cent on 876 sessions (43.73%), within 5 cents on 74.19%. The chain price is what the engine uses for strikes and settlement; it is not replaced by the bar close.

