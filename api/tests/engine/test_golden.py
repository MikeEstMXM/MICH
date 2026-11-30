"""Golden portfolios: every expected number below is worked out by hand in the comments."""
from __future__ import annotations

from datetime import date

import pytest

from mich_engine import RunConfig, get_strategy, run_backtest
from .helpers import market, security, weekdays

CLOSE = RunConfig(initial_cash=10_000, fill="close", fee_bps=0, slippage_bps=0)


def hold(weights):
    return get_strategy("hold").build(weights, {})


def rebal(weights, freq="M"):
    return get_strategy("rebal").build(weights, {"freq": freq})


def test_single_symbol_hold_same_day_close():
    # 100 -> 110 -> 99 -> 121 -> 132. 10,000 buys 100 shares at the day-0 close.
    s = weekdays(date(2024, 3, 4), 5)
    a = security("A", s, [100, 110, 99, 121, 132])
    r = run_backtest(market(s, a), hold({"A": 1.0}), CLOSE)
    assert r.equity == pytest.approx([10_000, 11_000, 9_900, 12_100, 13_200])
    assert r.metrics.total_return == pytest.approx(0.32)  # = 132/100 - 1, the close ratio
    assert r.drawdown == pytest.approx([0, 0, -0.10, 0, 0])
    dd = r.metrics.max_drawdown
    assert dd.depth == pytest.approx(-0.10)
    assert (dd.peak_date, dd.trough_date, dd.recovery_date) == (s[1], s[2], s[3])
    assert (dd.sessions_peak_to_trough, dd.sessions_trough_to_recovery) == (1, 1)
    h = r.holdings[0]
    assert h.shares_end == pytest.approx(100) and h.end_value == pytest.approx(13_200)
    assert h.pnl == pytest.approx(3_200) and h.contribution == pytest.approx(0.32) and h.ret == pytest.approx(0.32)


def test_single_symbol_hold_next_open_buys_at_first_open():
    # on_start orders fill at the first session's open: 10,000 / 50 = 200 shares, then valued at each close.
    s = weekdays(date(2024, 3, 4), 3)
    a = security("A", s, closes=[55, 60, 66], opens=[50, 58, 62])
    r = run_backtest(market(s, a), hold({"A": 1.0}), RunConfig(10_000, "next_open", 0, 0))
    assert r.equity == pytest.approx([11_000, 12_000, 13_200])  # 200 x 55, 60, 66
    assert r.fills[0].date == s[0] and r.fills[0].price == 50


def test_costs_two_assets_scaled_to_cash():
    # 50/50 of 10,000 at 100 and 50. Slippage 20 bps, fee 10 bps.
    # Wanted: A 50 sh, B 100 sh. Unit prices 100.2 / 50.1. Cost with fee = (50*100.2 + 100*50.1) * 1.001 = 10,030.02.
    # Cash 10,000 is short, so both buys are scaled by 10,000 / 10,030.02. Cash ends at 0.
    s = weekdays(date(2024, 3, 4), 2)
    a, b = security("A", s, [100, 100]), security("B", s, [50, 50])
    r = run_backtest(market(s, a, b), hold({"A": .5, "B": .5}), RunConfig(10_000, "close", fee_bps=10, slippage_bps=20))
    scale = 10_000 / 10_030.02
    assert [f.shares for f in r.fills] == pytest.approx([50 * scale, 100 * scale])
    assert r.fees_paid == pytest.approx(10_000 * 0.001 / 1.001)  # fee is 0.1% of the 9,990.02 actually bought
    # Equity at the close: shares valued at the unslipped close
    assert r.equity[0] == pytest.approx(50 * scale * 100 + 100 * scale * 50)
    assert r.equity[0] == pytest.approx(9_970.0698, abs=1e-3)
    assert sum(h.pnl for h in r.holdings) == pytest.approx(r.equity[-1] - 10_000)


def test_buy_and_hold_never_trades_again_but_rebalance_does():
    # Mon 29 Jan..: A 100,100,120,120,120 ; B 100,100,100,100,150. Month changes on the 3rd session (Feb 1).
    s = [date(2024, 1, 30), date(2024, 1, 31), date(2024, 2, 1), date(2024, 2, 2), date(2024, 2, 5)]
    a, b = security("A", s, [100, 100, 120, 120, 120]), security("B", s, [100, 100, 100, 100, 150])
    w = {"A": .5, "B": .5}
    held = run_backtest(market(s, a, b), hold(w), CLOSE)
    assert held.equity[-1] == pytest.approx(50 * 120 + 50 * 150)  # 13,500
    assert len(held.fills) == 2
    # Rebalance at the Feb 1 close (same-day close fill): A 6,000 + B 5,000 = 11,000 -> 5,500 each:
    # sell 500/120 = 4.1667 A (45.8333 left), buy 5 B (55). Final: 45.8333*120 + 55*150 = 5,500 + 8,250 = 13,750.
    reb = run_backtest(market(s, a, b), rebal(w), CLOSE)
    assert reb.equity[-1] == pytest.approx(13_750)
    shares = {h.symbol: h.shares_end for h in reb.holdings}
    assert shares["A"] == pytest.approx(45.8333333) and shares["B"] == pytest.approx(55)
    assert [f.date for f in reb.fills[2:]] == [s[2], s[2]]


def test_rebalance_next_open_uses_the_next_sessions_open():
    # Same as above but orders from the Feb 1 close fill at the Feb 2 open (A 130, B 100). Start fills at day-0 open.
    s = [date(2024, 1, 30), date(2024, 1, 31), date(2024, 2, 1), date(2024, 2, 2), date(2024, 2, 5)]
    a = security("A", s, [100, 100, 120, 120, 120], opens=[100, 100, 110, 130, 120])
    b = security("B", s, [100, 100, 100, 100, 150], opens=[100, 100, 100, 100, 100])
    r = run_backtest(market(s, a, b), rebal({"A": .5, "B": .5}), RunConfig(10_000, "next_open", 0, 0))
    # at the Feb 2 open: A 50 sh x 130 = 6,500, B 50 x 100 = 5,000, equity 11,500 -> 5,750 each
    # sell A 750/130 = 5.76923 sh, buy B 7.5 sh
    late = [f for f in r.fills if f.date == s[3]]
    assert {f.security_id: f.shares for f in late} == pytest.approx({"A": -750 / 130, "B": 7.5})
    assert r.equity[-1] == pytest.approx((50 - 750 / 130) * 120 + 57.5 * 150)


def test_delisting_sells_at_last_bar_and_flags_it():
    # A: 100, 80, 60 then stops (last trade session 2). B flat 100. 50/50 hold, close fills.
    # Day 0: 50 A + 50 B. Delisting: sell 50 A at 60 = 3,000 cash, idle thereafter. Final = 3,000 + 5,000.
    s = weekdays(date(2024, 3, 4), 5)
    a = security("A", s, [100, 80, 60, None, None], delisted=True)
    b = security("B", s, [100, 100, 100, 100, 100])
    r = run_backtest(market(s, a, b), hold({"A": .5, "B": .5}), CLOSE)
    assert r.equity == pytest.approx([10_000, 9_000, 8_000, 8_000, 8_000])
    ev = [e for e in r.events if e.kind == "delisting"]
    assert len(ev) == 1 and ev[0].date == s[2] and ev[0].security_id == "A"
    assert ev[0].data["proceeds"] == pytest.approx(3_000) and ev[0].data["shares"] == pytest.approx(50)
    ha = next(h for h in r.holdings if h.symbol == "A")
    assert ha.delisted and ha.end_value == 0 and ha.pnl == pytest.approx(-2_000)


def test_rebalance_reinvests_delisting_cash_at_next_rebalance():
    # Same as above but crossing a month end; the Feb 1 rebalance spreads the 3,000 of cash over the one live name.
    s = [date(2024, 1, 30), date(2024, 1, 31), date(2024, 2, 1), date(2024, 2, 2)]
    a = security("A", s, [100, 60, None, None], delisted=True)  # last trade Jan 31: 50 sh sold at 60 -> 3,000
    b = security("B", s, [100, 100, 100, 200])
    r = run_backtest(market(s, a, b), rebal({"A": .5, "B": .5}), CLOSE)
    # Feb 1: only B is alive so its target weight rescales to 100%: 8,000 -> 80 B. Feb 2: 80 x 200 = 16,000.
    assert r.equity[-1] == pytest.approx(16_000)
    held = run_backtest(market(s, a, b), hold({"A": .5, "B": .5}), CLOSE)
    assert held.equity[-1] == pytest.approx(3_000 + 50 * 200)  # idle cash, 13,000


def test_gap_carries_price_forward_and_is_flagged():
    s = weekdays(date(2024, 3, 4), 5)
    a = security("A", s, [100, 110, None, None, 132], first=0, last=4)
    r = run_backtest(market(s, a), hold({"A": 1.0}), CLOSE)
    assert r.equity == pytest.approx([10_000, 11_000, 11_000, 11_000, 13_200])
    gaps = [e for e in r.events if e.kind == "data_gap"]
    assert len(gaps) == 1 and gaps[0].date == s[2] and gaps[0].data == {"to": s[3], "sessions": 2}


def test_late_listing_waits_in_cash_then_buys_on_first_bar():
    # B first trades on session 2 at 50. 50/50 hold, close fills, A flat 100.
    # Day 0: A 50 sh, 5,000 cash held back. Session 2 close: B target = 50% x 10,000 = 5,000 -> 100 sh.
    s = weekdays(date(2024, 3, 4), 5)
    a, b = security("A", s, [100] * 5), security("B", s, [None, None, 50, 55, 60], first=2)
    r = run_backtest(market(s, a, b), hold({"A": .5, "B": .5}), CLOSE)
    assert r.equity == pytest.approx([10_000, 10_000, 10_000, 10_500, 11_000])
    assert [e.kind for e in r.events] == ["late_start"] and r.events[0].date == s[2]
    assert next(h for h in r.holdings if h.symbol == "B").shares_end == pytest.approx(100)


def test_late_listing_next_open_fills_the_session_after_first_bar():
    s = weekdays(date(2024, 3, 4), 5)
    a = security("A", s, [100] * 5)
    b = security("B", s, closes=[None, None, 50, 55, 60], opens=[None, None, 50, 52, 60], first=2)
    r = run_backtest(market(s, a, b), hold({"A": .5, "B": .5}), RunConfig(10_000, "next_open", 0, 0))
    buy = [f for f in r.fills if f.security_id == "B"]
    assert len(buy) == 1 and buy[0].date == s[3] and buy[0].price == 52  # next open after the first bar
    assert buy[0].shares == pytest.approx(5_000 / 52)


def test_order_for_a_security_in_a_gap_waits_for_its_next_bar():
    from mich_engine import Order, Strategy, register
    from mich_engine.strategy import REGISTRY

    @register
    class BuyDay1(Strategy):
        key, label = "test_buy_day1", "x"

        def on_day(self, ctx):
            return [Order.target_weight("A", 1.0)] if ctx.index == 0 else []

    try:
        s = weekdays(date(2024, 3, 4), 4)
        a = security("A", s, [100, None, 100, 110], first=0, last=3)
        r = run_backtest(market(s, a), BuyDay1({"A": 1.0}), RunConfig(10_000, "next_open", 0, 0))
        assert [f.date for f in r.fills] == [s[2]]  # session 1 has no bar, so the fill waits to session 2
    finally:
        REGISTRY.pop("test_buy_day1")


def test_order_for_delisted_security_is_rejected():
    from mich_engine import Order, Strategy, register
    from mich_engine.strategy import REGISTRY

    @register
    class BuyLate(Strategy):
        key, label = "test_buy_late", "x"

        def on_day(self, ctx):
            return [Order.target_weight("A", 1.0)] if ctx.index == 1 else []

    try:
        s = weekdays(date(2024, 3, 4), 4)
        a = security("A", s, [100, 100, None, None], delisted=True)  # last trade session 1: order would fill on 2
        r = run_backtest(market(s, a), BuyLate({"A": 1.0}), RunConfig(10_000, "next_open", 0, 0))
        assert r.fills == [] and [e.kind for e in r.events] == ["order_rejected"]
    finally:
        REGISTRY.pop("test_buy_late")


def test_rebalance_on_the_delisting_day_does_not_buy_the_dead_stock_back():
    # Regression: A's last trade is Feb 1, which is also a rebalance day. A is sold at 60, then must not be re-bought.
    s = [date(2024, 1, 31), date(2024, 2, 1), date(2024, 2, 2)]
    a = security("A", s, [100, 60, None], delisted=True)
    b = security("B", s, [100, 100, 100])
    r = run_backtest(market(s, a, b), rebal({"A": .5, "B": .5}), CLOSE)
    assert [f.shares for f in r.fills if f.security_id == "A"] == pytest.approx([50, -50])
    assert next(h for h in r.holdings if h.symbol == "A").shares_end == 0
    assert r.equity[-1] == pytest.approx(8_000)  # 3,000 from A's sale went into B at 100 on the same close
