# Strategy spec, version 2

A composed options strategy is one small JSON document. The API validates it (`mich_composer.spec.validate`), describes it in words,
previews it, and hands it to the worker, which validates it again and compiles it into a citronix strategy. This page is the contract
(the code is `api/mich_composer/spec.py`; the tests are `api/tests/composer/test_spec.py` and `test_underlying.py`).

```json
{
  "version": 2,
  "name": "Wide collar",
  "underlying": "QQQ",
  "core": {"pct": 100},
  "dte": 30,
  "legs": [
    {"side": "buy",  "type": "put",  "strike": {"pct_of_spot": 92, "snap": "down"}, "qty": {"per_100_shares": 1}},
    {"side": "sell", "type": "call", "strike": {"pct_of_spot": 110, "snap": "up"},  "qty": {"per_100_shares": 1},
     "exit": {"type": "take_profit_pct", "pct": 50}}
  ],
  "when": {"vs_sma": {"side": "above", "days": 50}, "iv": {"side": "below", "pct": 25}},
  "execution": {"slippage": 0.05, "no_quote": "skip"}
}
```

Unknown keys are errors at every level. Numbers must be real numbers (not strings, not booleans). Validation returns the *normalised*
spec (every default filled in, `95.0` written as `95`), and `spec_hash` is the sha256 of that, **without the name**: equal behaviour,
equal hash, whatever the spelling or title.

| field | meaning | bounds | default |
|---|---|---|---|
| `version` | schema version; **1 is still read** (see below), the answer is always 2 | `2` (or `1`) | required |
| `name` | title (not part of the hash); Unicode-normalised (NFKC) and trimmed; control, zero-width and direction characters are refused | text, at most 40 characters | `""` |
| `underlying` | the one symbol the strategy holds and trades options on: `SPY` or `QQQ` (a per-leg symbol is not built; see below) | `SPY`, `QQQ` | `SPY` |
| `core.pct` | percent of capital held in the underlying's shares; the rest sits in cash at the T-bill rate | 0-100 | required |
| `dte` | days to expiry: **one setting for the whole strategy**, so every leg shares one expiry and "payoff at expiry" is one curve | whole days, 7-180 | 30 |
| `legs` | 0 to 4 legs, opened together each cycle | at most 4 | `[]` |
| `when` | conditions, all must hold (AND), checked when legs are about to be opened | see below | `{}` |
| `execution.slippage` | share of the half bid-ask spread paid beyond the mid (0 = mid, 1 = the touch) | 0-1 | 0.05 |
| `execution.no_quote` | what to do when the side you trade has no quote: `skip`, `use_last`, `use_last_or_zero` | see below | `skip` |

## Legs

| field | values |
|---|---|
| `side` | `buy` or `sell` |
| `type` | `put` or `call` |
| `strike` | one of `{"pct_of_spot": 50-200, "snap": "nearest"\|"down"\|"up"}` (`snap` optional, default `nearest`) or `{"delta": 0.02-0.95}` (absolute delta) |
| `qty` | one of `{"per_100_shares": 0.05-5}` or `{"risk_budget_pct": 0.1-5}` (**buy legs only**) |
| `exit` | optional, default `{"type": "expiry"}`; one of `expiry`, `{"type": "close_at_dte", "dte": 1..dte-1}`, `{"type": "take_profit_pct", "pct": 1-1000}`, `{"type": "stop_loss_pct", "pct": 1-500}` |

* **Strike.** `pct_of_spot` is a percent of the underlying's close on the day the leg is opened; `snap` says which listed strike: `nearest`, `down` (the
  listed strike at or below the target, like the collar's 95% put) or `up` (at or above, like its 110% call). `delta` takes the listed contract
  whose absolute delta is nearest.
* **Size.** `per_100_shares` is a ratio to the blocks of 100 shares held: contracts = `round(blocks x ratio)` (Python rounding: 0.5 rounds
  down to 0, so 5 blocks x 0.1 is no contract at all). A leg that rounds to zero is not opened. `risk_budget_pct` is the percent of capital a
  *bought* leg may spend on premium **in a year**; each cycle gets `capital x pct x dte/365`, divided by the contract's ask, rounded down.
  A budget that cannot buy one contract buys none.
  Rounding is per leg, so the compiler then trims sold calls to the cover (blocks held + bought calls held to expiry) and sold puts to the bought puts: two 0.5 calls on 3 blocks sell 3 contracts, not 2+2.
  The backtest starts with $100,000, so the number of blocks follows the underlying's price in the year (3 blocks of SPY at $300, 2 of QQQ at $400): a ratio of 0.2 sells nothing when there are fewer than 3 blocks.
  A package that would cost more than the cash on hand plus 5% of the account is not traded that cycle (no unlimited borrowing; the preview says when a strategy does that).
* **Exit.** `expiry`: held to expiry and settled in cash. `close_at_dte`: closed at the first session with that many days or fewer left.
  `take_profit_pct`: a sold option is bought back once `pct`% of its premium is earned (at most 99), a bought one sold once it is up `pct`%.
  `stop_loss_pct`: a sold option bought back once the loss reaches `pct`% of its premium, a bought one sold once it is down `pct`% (at most
  100). Early closes trade at the natural side (ask to buy back, bid to sell) with the spec's slippage and the engine's fees, using the day's
  mid to decide. A leg that exits early is **not** opened again until its cycle's original expiry.

## Conditions (`when`)

* `vs_sma`: `{"side": "above"|"below", "days": 5-400}`. The underlying's close against the average of the last `days` closes **of this run** (like
  citronix's own SMA strategies; with fewer sessions than `days` the condition is false). `above` means close >= average, `below` means below.
* `iv`: `{"side": "above"|"below", "pct": 5-150}`. The chain's ATM implied volatility: at the expiry nearest 30 days, the strike nearest spot,
  the mean of the call and the put.

Conditions gate **opening** legs. A position already open is never closed because a condition stopped holding. With no legs a condition does
nothing (the preview says so).

## Rules that refuse a spec

Each is a 422 naming the field (`legs[1].qty.per_100_shares`), the leg index, and a short message.

1. At most 4 legs; `core.pct` 0 with no legs ("nothing to run").
2. **No naked calls.** Sold calls sized per 100 shares need cover: 1 contract per 100 for the shares held (core > 0) plus the per-100 size of
   bought calls (same expiry, so a call spread is limited whatever the strikes), **only counting bought legs held to expiry** (one that can exit early could close while the sold one stays). `Needs 100 shares per short call`. Paper level 3 does not
   allow naked calls, so neither does this.
3. **No naked puts by share count.** Sold puts sized per 100 shares must not exceed bought puts per 100 held to expiry (a spread).
4. `per_100_shares` with `pct` 0 (no shares to size against): `Sized per 100 shares · none held`.
5. `risk_budget_pct` on a sold leg: sold legs are sized per 100 shares.
6. Duplicate legs, and a leg that cancels another (the same put or call bought and sold): `Cancels leg 1` (legs are numbered from 1 in messages,
   from 0 in `legs[n]` paths).
7. `exit.pct` above 99 for a sold option's take profit or a bought option's stop loss ("all of it" can never trigger); `close_at_dte` not less than `dte`.

## `execution.no_quote`

The three built-ins differ when the contract they trade has no quote, and the composer must be able to say each of them:

* `skip` (default, cautious): a package with a leg that has no quote on the side you trade (no ask to buy, no bid to sell) is not traded. A one-sided market is traded at the side that is quoted (a bought put with no bid costs its ask, not half of it).
  The partial covered call.
* `use_last`: the missing side is priced at the last trade with the other side made 10% away; if the option never traded it is not priced.
  The collar 95/110.
* `use_last_or_zero`: the missing side is priced at the last trade, or zero, and the other side stays as quoted: a call with no bid is sold
  at about half its ask. The put-spread collar. (Optimistic: it sells something with no buyer.)

## What happens each session (compiled strategy)

In this order, as the built-ins do: buy the core once on the first session; accrue interest on cash (at the T-bill rate; negative cash pays
the rate + 2%) and credit the underlying's dividends (SPY: citronix's table; QQQ: `worker/mich_worker/data/dividends/QQQ.csv`, see decisions.md > Composer on QQQ); settle what expired (cash payoff); run early exits; restore shares if some were called away early;
open the legs that are due. A leg is **due** on the first session on or after its slot's date (empty at the start, then the expiry of
the last package chosen). All legs due on the same session go to the engine's order matcher as **one package** (net debit or credit, fees
per contract). Choosing the expiry: the listed expiry nearest `dte` among those 2/3 to 11/6 of it away (20 to 55 days for 30). No expiry or
contract found: try again next session. Package chosen but not filled (no quote, crossed market): the cycle is skipped until its expiry,
as the built-ins do.

## Templates

`GET /api/options/templates`: `collar` (Collar 95/110), `cc` (Partial covered call: 0.4 per 100 shares at 110%), `psc` (Put-spread collar),
`blank`. The three verified ones reproduce their built-ins: see `docs/decisions.md` > Composer for the table.

## Sentence and code line

The API writes both (`describe.py`): `Hold SPY. Every 30 days, buy a put 5% below and sell a call 10% above.` and `+P95 −C110 · 30d`; for a QQQ strategy the sentence says QQQ (`Hold QQQ. ... only when QQQ is above its 50-day average.`).

## Underlying, data windows and the benchmark

* One underlying per strategy. Its options are the only ones traded, its shares the only core, its closes the only prices (`pct_of_spot`, `vs_sma`).
  The seam for later: a leg may one day carry its own optional `underlying` that defaults to the strategy's (`spec.leg_underlying`); that is a validator change,
  not a change of shape. Nothing reads or accepts a leg-level `underlying` today (it is an unknown field).
* **Date window per symbol.** SPY: 2010-01-04 to 2023-12-29 (fixed). QQQ: from its first loaded session (read from the data by the worker, reported in `/healthz` and
  in `/api/options/meta` > `composer.symbols`) to 2023-12-29. A run outside the window is a 422 naming `from` or `to`; a symbol the worker holds no data for is a 422 naming `underlying`.
  A saved QQQ strategy's standard periods are clipped to its window ("2010-2015" runs from QQQ's first session); a period with no data at all fails with "no QQQ data in this period".
* **Benchmark** is buy and hold of the strategy's own symbol (`SPY_BUY_HOLD` / `QQQ_BUY_HOLD`, "QQQ buy and hold"), dividends kept as cash at the T-bill rate like citronix's SPY benchmark.
* **Preview** prices with one stated set of assumptions per symbol (SPY 20% volatility and 1.3% yield; QQQ 25% and 0.6%), and the spot is the symbol's last real close in the MICH bars.

## Version 1

Version 1 specs (the only kind before QQQ, and every saved strategy made then) are read as version 2: `core.spy_pct` becomes `core.pct`, `when.spy_vs_sma` becomes
`when.vs_sma`, `underlying` is `SPY`. This happens in memory, every time a spec is read: **reading never rewrites anything** (the saved-strategies database keeps the text it was given,
and its `spec_hash` column is never used to look anything up: the hash is computed from the migrated spec). Saving that strategy again (even a rename) writes it back in version 2 form;
the code before QQQ cannot read such a row, so a rollback to it would lose sight of strategies saved or re-saved since. A stored spec this version cannot read at all (a future version, a hand edit) is skipped and logged, not an error for the others. A spec that says `version: 1` may not use version 2's words
(`underlying`, `core.pct`, `when.vs_sma` are errors in it), and its errors name its own fields (`core.spy_pct`). The same strategy written either way has the same hash. The API answers in version 2 only.
