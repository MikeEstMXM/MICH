# api/mich_engine: the simulator

Pure Python, standard library only, no I/O. It must never import `mich_api`, FastAPI, DuckDB, pandas or numpy
(`tests/engine/test_strategy_interface.py` enforces it). The HTTP layer is `../mich_api/` (see its `CLAUDE.md`).

Prices are the **adjusted series**, which is total-return (dividends reinvested at the ex-date; see the root `CLAUDE.md`, "Data facts").
Total return = final equity / starting cash - 1, costs included.

## Engine rules (what the tests pin down)

Per session: (1) orders waiting from yesterday fill at today's open; (2) record today's close (carried forward over gaps);
(3) a position in a security whose last trade is today is sold at that close and a `delisting` event is emitted; (4) equity
is recorded; (5) `Strategy.on_day` sees today's close and returns orders. With `fill=close` orders fill right away at that
close (look-ahead for signal strategies; fine for plain allocation).

- `Strategy.on_start` orders (the initial allocation) fill at the **first session's open** (or its close with `fill=close`),
  so a run "starting 4 Jan" invests on 4 Jan.
- Costs: buy at `price*(1+slip)` plus fee on that notional; sell at `price*(1-slip)` minus fee. Long-only, no leverage,
  fractional shares. Buys are scaled down pro rata when cash is short. Delisting liquidations pay slippage and fee too.
- Delisted holding: sold at its last bar. Buy and hold leaves the cash idle; rebalance spreads it at the next rebalance
  (target weights of the names still alive are rescaled to 100%). This is wrong for stock-for-stock mergers (holders got
  shares, not cash): the event text says "sold at its last price" and does not claim more.
- Holding that starts trading after the run start: its share stays cash until its first bar, then it is bought at the next
  open for weight x current equity, limited to the cash left (`late_start`).
- Session with no bar inside a security's life: price carried forward, no trading, flagged as `data_gap`. Orders for it
  wait for the next bar.
- Benchmark: the same engine, buy and hold of one security with the same costs and fill rule.
- Metrics (`metrics.py`): daily returns of [starting cash, equity at each close], 252 sessions a year, Sharpe with a 0% risk-free rate, CAGR
  over calendar years (365.25 days) and `null` under one year, drawdown against the highest value so far counting the starting
  cash as the first peak. The private options results reuse these metrics on citronix's NAV, so changing them changes both sides.
- Several orders for one security in a batch collapse into one net position change (target weight: last wins; shares and
  value add up), and an order delayed by a gap is dropped if the strategy ordered that security again.
- A rebalance due on a day when a held name has no bar waits (up to 5 sessions) instead of trading the rest against a stale price.
- With `members_only` set (`RunConfig.members_only`, the API's `u=sp500`), a purchase of a security that is not a member of
  that index on the **fill day** is refused (`order_rejected`, once per stretch); the target-weight strategies park that share in
  cash until the day it joins. Sales are never refused, a holding that leaves the index is kept, the benchmark is never limited.
  A run for an index the market data does not carry raises `ValueError`.
- Contribution per holding = (sells + end value - buys, fees included) / starting cash; they add up to the total return.

`strategies/target_weights.py` (buy and hold, rebalance) cites this section in its docstring.

## Adding a strategy

One file in `strategies/`, imported in its `__init__.py`:

```python
@register
class MovingAverageCross(Strategy):
    key = "ma"                                   # URL: ?s=ma&fast=20&slow=100
    label = "Moving-average cross"
    description = "Hold a stock while its fast average is above its slow one."
    params = (Param.int("fast", "Fast days", 20, 2, 250), Param.int("slow", "Slow days", 100, 5, 500))

    def on_day(self, ctx):                       # ctx: today and the past only
        h = ctx.history(sid, self.slow)          # closes, oldest first
        return [Order.target_weight(sid, 1.0)]   # or Order.shares / Order.value / Order.close
```

- Parameters are validated by the registry and listed by `/api/meta`, and the web app renders them from that list, so no API or
  UI change is needed. Param names may not reuse `RESERVED_PARAM_NAMES` in `strategy.py` (`h from to p a s b fee slip fill r u`: they are the URL's own keys).
- Strategies are forced to `fill=open` unless they set `allows_close_fill = True` (only fixed-weight ones may: same-day close
  would be look-ahead); the API answers 422 `fill_not_allowed` and the web app hides the option.
- Strategies see the index tag: `ctx.in_index(id, "sp500")`, `ctx.index_members("sp500")`, `ctx.eligible(id)` (member of the
  run's `members_only` index, or true when the run has none). `ctx` holds today and the past only.
