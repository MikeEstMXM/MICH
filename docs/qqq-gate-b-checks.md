# QQQ Gate B: independent checks (real data)

Written by `worker/scripts/gate_b_checks.py`; every number is from that run.

## 1. `QQQ_BUY_HOLD` against a series rebuilt from the bars

Convention (citronix's, written out in `independent_buy_hold`): $100,000 into whole shares at the first session, remainder in cash; cash earns the day's 3-month T-bill rate/252; a dividend is paid into cash on its ex-date session (`QQQ.csv`); value = cash + shares x price. It is price return plus dividends held as cash (not reinvested), the same as the SPY benchmark.

Run 2016-01-04 to 2023-12-29, 2003 sessions (0 of them without a bar: none).

| | Engine `QQQ_BUY_HOLD` (chain prices) | Rebuilt from MICH bars (official closes) | Rebuilt, but priced with the chain's own `underlying_last` |
|---|---|---|---|
| End value | $387,307.26 | $387,325.52 | $387,307.26 |
| Gap to the engine, end value | | $+18.26 (+0.005%) | $+0.00 |
| Largest daily gap to the engine | | $1,542.97 on 2020-03-13 (0.846% of value) | $0.00 |
| Mean absolute daily gap | | $37.97 | $0.00 |

The last column removes the one difference of source (the chain's 16:00 price against the official close, see the data-quality report): with the same prices the engine and the rebuild agree to the cent, so the benchmark's arithmetic (shares, cash interest, dividends) is as described. The middle column's gap is that price difference only.

## 2. Expiry cycles of the composed QQQ collar traced by hand

The composed collar (the Collar 95/110 template on QQQ) run over 2012-2023 through the engine: 106 cycles opened, final value $582,301.90. Each trace below reads the leg quantities, strikes and fills the strategy held (instrumented `on_step`) and checks them against the chain parquet for that day, QQQ's close in the MICH bars and `QQQ.csv`; the arithmetic is shown in full.

### Cycle opened 2020-02-07, expiring 2020-03-06

**Entry, 2020-02-07.** QQQ (chain `underlying_last`) 229.16; shares held 1,757 = 17 blocks, so 17 contracts per leg.

| Leg | Contract | Strike | Target | Chain bid / ask | Engine fill | Contracts |
|---|---|---|---|---|---|---|
| buy put | QQQ200306P00217500 | 217.5 (listed at or below 217.702 = 0.95 x spot: 217.5) | 217.702 | 1.45 / 1.47 | 1.46 (ask) | 17 |
| sell call | QQQ200306C00252500 | 252.5 (listed at or above 252.076 = 1.10 x spot: 252.5) | 252.076 | 0.03 / 0.04 | 0.03 (bid) | 17 |

Option cash at entry: -17 x 100 x put fill + 17 x 100 x call fill = **$-2,431.00**.
Cash on the entry day moved $-36,633.41 -> $-39,092.65 (-2,459.23); the difference from the option cash (-28.23) is that day's interest and commissions (citronix's cost model, 2 legs x 17 contracts).

**Expiry.** The legs are gone from the book after the 2020-03-06 session (an expiry date that is itself a session).
QQQ on 2020-03-06: chain 208.10, MICH official close 208.02. Put 217.5: 17 x 100 x max(217.5 - 208.10, 0) = **$+15,980.00**. Call 252.5: -17 x 100 x max(208.10 - 252.5, 0) = **$-0.00**. Settlement cash = **$+15,980.00**.
Dividends in the cycle: none (no ex-date between entry and expiry).

**NAV change, entry-day close to the close of the expiry session.**

| Piece | $ |
|---|---|
| NAV at 2020-02-07 close | 365,963.97 |
| Shares: 1,757 x (208.10 - 229.16) | -37,002.42 |
| Dividends credited | +0.00 |
| Options: settlement +15,980.00 less the legs' mark at the entry close (+2,422.50, midpoint) | +13,557.50 |
| Interest on cash at rate + 2% over the cycle's sessions (cash is negative: a cost; approximate) | -97.29 |
| Left over (commissions, rounding, interest not captured above) | -14.61 |
| NAV at 2020-03-06 close | 342,407.15 (change -23,556.82) |

### Cycle opened 2018-09-21, expiring 2018-10-19

**Entry, 2018-09-21.** QQQ (chain `underlying_last`) 183.66; shares held 1,757 = 17 blocks, so 17 contracts per leg.

| Leg | Contract | Strike | Target | Chain bid / ask | Engine fill | Contracts |
|---|---|---|---|---|---|---|
| buy put | QQQ181019P00174000 | 174 (listed at or below 174.477 = 0.95 x spot: 174) | 174.477 | 0.80 / 0.81 | 0.80 (ask) | 17 |
| sell call | QQQ181019C00210000 | 210 (listed at or above 202.026 = 1.10 x spot: 210) | 202.026 | 0.00 / 0.01 | 0.01 (bid) | 17 |

Option cash at entry: -17 x 100 x put fill + 17 x 100 x call fill = **$-1,343.00**.
Cash on the entry day moved $-23,325.86 -> $-24,695.80 (-1,369.94); the difference from the option cash (-26.94) is that day's interest and commissions (citronix's cost model, 2 legs x 17 contracts).

**Expiry.** The legs are gone from the book after the 2018-10-19 session (an expiry date that is itself a session).
QQQ on 2018-10-19: chain 173.01, MICH official close 173.02. Put 174: 17 x 100 x max(174 - 173.01, 0) = **$+1,683.00**. Call 210: -17 x 100 x max(173.01 - 210, 0) = **$-0.00**. Settlement cash = **$+1,683.00**.
Dividends in the cycle: ex-date 2018-09-24 $0.32975 x 1,757 shares = $579.37.

**NAV change, entry-day close to the close of the expiry session.**

| Piece | $ |
|---|---|
| NAV at 2018-09-21 close | 299,346.32 |
| Shares: 1,757 x (173.01 - 183.66) | -18,712.05 |
| Dividends credited | +579.37 |
| Options: settlement +1,683.00 less the legs' mark at the entry close (+1,360.00, midpoint) | +323.00 |
| Interest on cash at rate + 2% over the cycle's sessions (cash is negative: a cost; approximate) | -80.46 |
| Left over (commissions, rounding, interest not captured above) | -14.62 |
| NAV at 2018-10-19 close | 281,441.56 (change -17,904.76) |

### Cycle opened 2023-03-17, expiring 2023-04-14

**Entry, 2023-03-17.** QQQ (chain `underlying_last`) 305.34; shares held 1,757 = 17 blocks, so 17 contracts per leg.

| Leg | Contract | Strike | Target | Chain bid / ask | Engine fill | Contracts |
|---|---|---|---|---|---|---|
| buy put | QQQ230414P00290000 | 290 (listed at or below 290.073 = 0.95 x spot: 290) | 290.073 | 4.09 / 4.12 | 4.11 (ask) | 17 |
| sell call | QQQ230414C00336000 | 336 (listed at or above 335.874 = 1.10 x spot: 336) | 335.874 | 0.41 / 0.43 | 0.42 (bid) | 17 |

Option cash at entry: -17 x 100 x put fill + 17 x 100 x call fill = **$-6,273.00**.
Cash on the entry day moved $-81,161.67 -> $-87,478.05 (-6,316.39); the difference from the option cash (-43.39) is that day's interest and commissions (citronix's cost model, 2 legs x 17 contracts).

**Expiry.** The legs are gone from the book after the 2023-04-14 session (an expiry date that is itself a session).
QQQ on 2023-04-14: chain 318.57, MICH official close 318.57. Put 290: 17 x 100 x max(290 - 318.57, 0) = **$+0.00**. Call 336: -17 x 100 x max(318.57 - 336, 0) = **$-0.00**. Settlement cash = **$+0.00**.
Dividends in the cycle: ex-date 2023-03-20 $0.47223 x 1,757 shares = $829.71.

**NAV change, entry-day close to the close of the expiry session.**

| Piece | $ |
|---|---|
| NAV at 2023-03-17 close | 455,268.83 |
| Shares: 1,757 x (318.57 - 305.34) | +23,245.11 |
| Dividends credited | +829.71 |
| Options: settlement +0.00 less the legs' mark at the entry close (+6,264.50, midpoint) | -6,264.50 |
| Interest on cash at rate + 2% over the cycle's sessions (cash is negative: a cost; approximate) | -437.17 |
| Left over (commissions, rounding, interest not captured above) | -23.12 |
| NAV at 2023-04-14 close | 472,618.85 (change +17,350.02) |

## 3. The chain's `underlying_last` against MICH's QQQ close, 20 random sessions (seed 20261215)

| Session | Chain | MICH close | Gap |
|---|---|---|---|
| 2016-07-19 | 112.13 | 112.13 | +0.00 |
| 2016-10-05 | 118.79 | 118.79 | +0.00 |
| 2016-12-23 | 120.20 | 120.22 | -0.02 |
| 2017-02-06 | 125.83 | 125.83 | +0.00 |
| 2017-11-17 | 153.95 | 153.95 | +0.00 |
| 2018-02-12 | 158.88 | 158.87 | +0.01 |
| 2018-03-12 | 174.08 | 174.08 | +0.00 |
| 2018-09-10 | 181.73 | 181.72 | +0.01 |
| 2018-11-27 | 163.47 | 163.44 | +0.03 |
| 2019-12-16 | 209.17 | 209.27 | -0.10 |
| 2020-03-10 | 204.17 | 204.11 | +0.06 |
| 2020-04-14 | 211.87 | 211.86 | +0.01 |
| 2020-05-07 | 221.89 | 221.82 | +0.07 |
| 2020-05-19 | 226.74 | 226.86 | -0.12 |
| 2020-06-25 | 246.05 | 246.03 | +0.02 |
| 2021-03-11 | 318.08 | 318.04 | +0.04 |
| 2021-03-15 | 318.83 | 318.83 | +0.00 |
| 2022-03-08 | 323.35 | 323.35 | +0.00 |
| 2022-11-18 | 284.85 | 284.82 | +0.03 |
| 2023-07-19 | 385.38 | 385.65 | -0.27 |

Largest of the 20: $0.27; within 5 cents on 15 of 20. All sessions 2016-2023: see docs/qqq-data-quality.md.

