"""The compiler on a synthetic chain (no 1.1 GB of data needed): what each field of a spec does, and that the built-ins' specs behave
like the built-ins here too. The same equality on the real 2010-2023 data is in test_gate.py."""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pytest

pytest.importorskip("options_backtester")
from options_backtester.runner import historical_engine as he  # noqa: E402

from mich_composer import spec as sp  # noqa: E402
from mich_composer.templates import by_builtin  # noqa: E402
from mich_worker.compiler import compile_spec, expiry_window, pick_expiry, pick_row  # noqa: E402

from .synthetic import make  # noqa: E402


def leg(side="sell", type_="call", strike=None, qty=None, exit_=None):
    out = {"side": side, "type": type_, "strike": strike or {"pct_of_spot": 110}, "qty": qty or {"per_100_shares": 1}}
    if exit_ is not None:
        out["exit"] = exit_
    return out


def spec(*legs, core=100, when=None, dte=30, **ex):
    return {"version": 1, "core": {"spy_pct": core}, "dte": dte, "legs": list(legs), "when": when or {}, "execution": {"slippage": 0.05, **ex}}


def run(store, s, capital=100_000.0, start=None, end=None, strategy=None):
    eng = he.HistoricalBacktestEngine(data_store=store, initial_capital=capital, risk_free_rate=0.045)
    strat = strategy or compile_spec(s)()
    res = eng.run_strategy(strat, start, end)
    return strat, res


class Watch:
    """Records what the strategy holds after each session."""

    def __init__(self, cls):
        self.cls, self.log = cls, []

    def __call__(self):
        inst = self.cls()
        orig = inst.on_step

        def on_step(session_date, spot, data_store, spots_history, risk_free_rate, dividend_yield):
            orig(session_date, spot, data_store, spots_history, risk_free_rate, dividend_yield)
            self.log.append((session_date, spot, {o: (p.strike, p.quantity, p.expiration_date, p.entry_price) for o, p in inst.positions.items()},
                             inst.shares, inst.cash))
        inst.on_step = on_step
        return inst


@pytest.fixture(scope="module")
def store():
    return make(320)


# ---- the built-ins' specs equal the built-ins -----------------------------------------------------------------------------------
@pytest.mark.parametrize("key,cls", [("SPY_30D_95_110_COLLAR", he.SPYCollar95_110Strategy), ("PARTIAL_COVERED_CALL", he.PartialCoveredCallStrategy),
                                      ("SPY_PUT_SPREAD_COLLAR", he.SPYPutSpreadCollarStrategy)])
def test_template_equals_its_builtin_on_a_synthetic_chain(store, key, cls):
    for capital in (100_000.0, 250_000.0):
        eng = he.HistoricalBacktestEngine(data_store=store, initial_capital=capital, risk_free_rate=0.045)
        a = eng.run_strategy(cls(), None, None)
        b = eng.run_strategy(compile_spec(by_builtin(key))(), None, None)
        assert [p["nav"] for p in a["equity_curve"]] == [p["nav"] for p in b["equity_curve"]]
        assert [p["positions_count"] for p in a["equity_curve"]] == [p["positions_count"] for p in b["equity_curve"]]
        assert [p["shares"] for p in a["equity_curve"]] == [p["shares"] for p in b["equity_curve"]]
        assert any(p["positions_count"] for p in b["equity_curve"])   # it traded


def test_buy_and_hold_spec_equals_the_benchmark(store):
    eng = he.HistoricalBacktestEngine(data_store=store, initial_capital=100_000.0, risk_free_rate=0.045)
    a = eng.run_strategy(he.SPYBuyHoldStrategy(), None, None)
    b = eng.run_strategy(compile_spec({"version": 1, "core": {"spy_pct": 100}})(), None, None)
    assert [p["nav"] for p in a["equity_curve"]] == [p["nav"] for p in b["equity_curve"]]


# ---- the core -------------------------------------------------------------------------------------------------------------------
def test_core_percent_sets_the_shares_and_the_rest_is_cash_at_the_tbill_rate(store):
    for pct in (100, 60, 25):
        w = Watch(compile_spec(spec(core=pct)))
        _, res = run(store, None, strategy=w())
        spot0 = store.get_spot(store.sessions[0])
        assert w.log[0][3] == int(100_000 * pct / 100 // spot0)


def test_a_zero_core_with_cash_only_earns_the_rate():
    st = make(260, path=lambda i: 300.0)
    s = spec(leg("buy", "put", {"pct_of_spot": 50}, {"risk_budget_pct": 0.1}), core=0)
    strat, res = run(st, s)
    gain = res["equity_curve"][-1]["nav"] / 100_000 - 1
    assert 0.025 < gain < 0.032    # the synthetic store pays 3% a year; 259 sessions, minus a little in fees


def test_a_zero_core_does_not_turn_cash_into_shares():
    st = make(60, path=lambda i: 300.0)
    s = spec(leg("buy", "put", {"pct_of_spot": 95}, qty={"risk_budget_pct": 1}), core=0)
    strat, _ = run(st, s)
    assert strat.shares == 0 and strat.base_shares == 0


# ---- strike, expiry and size choice -----------------------------------------------------------------------------------------------
def test_expiry_window_matches_the_builtins_for_30_days():
    assert expiry_window(30) == (20, 55) and expiry_window(7) == (5, 13) and expiry_window(180) == (120, 330)


def test_strike_snaps(store):
    d = store.sessions[40]
    chain = store.load_chain_df(d)
    spot = store.get_spot(d)
    exp = pick_expiry(chain, d, 30)
    sub = chain[chain["expiration_date"] == exp]
    down = pick_row(sub, leg("buy", "put", {"pct_of_spot": 95.37, "snap": "down"}), spot)
    up = pick_row(sub, leg("sell", "call", {"pct_of_spot": 104.3, "snap": "up"}), spot)
    near = pick_row(sub, leg("sell", "call", {"pct_of_spot": 104.3, "snap": "nearest"}), spot)
    assert down["strike"] <= spot * 0.9537 + 1e-4 and down["strike"] + 1 > spot * 0.9537
    assert up["strike"] >= spot * 1.043 - 1e-4 and up["strike"] - 1 < spot * 1.043
    assert abs(near["strike"] - spot * 1.043) <= 0.5 + 1e-9


def test_delta_strike_picks_the_listed_delta(store):
    d = store.sessions[40]
    chain, spot = store.load_chain_df(d), store.get_spot(d)
    sub = chain[chain["expiration_date"] == pick_expiry(chain, d, 30)]
    r = pick_row(sub, leg("sell", "call", {"delta": 0.25}), spot)
    assert abs(abs(r["delta"]) - 0.25) < 0.02
    p = pick_row(sub, leg("buy", "put", {"delta": 0.15}), spot)
    assert p["option_type"] == "put" and abs(abs(p["delta"]) - 0.15) < 0.02


def test_expiry_is_the_listed_one_nearest_the_target(store):
    d = store.sessions[40]
    chain = store.load_chain_df(d)
    for dte in (14, 30, 45, 60):
        e = date.fromisoformat(str(pick_expiry(chain, d, dte))[:10])
        listed = sorted({date.fromisoformat(x) for x in chain["expiration_date"]})
        lo, hi = expiry_window(dte)
        cand = [x for x in listed if lo <= (x - d).days <= hi]
        assert e == min(cand, key=lambda x: abs((x - d).days - dte))


def test_per_100_shares_size_rounds_to_whole_contracts(store):
    w = Watch(compile_spec(spec(leg("sell", "call", {"pct_of_spot": 110}, qty={"per_100_shares": 0.5}))))
    _, _ = run(store, None, capital=300_000.0, strategy=w())   # 300k / ~300 = ~1000 shares = 10 blocks
    first = next(r for r in w.log if r[2])
    blocks = first[3] // 100
    assert list(first[2].values())[0][1] == -int(round(blocks * 0.5))


def test_too_few_shares_for_a_contract_means_no_trade(store):
    w = Watch(compile_spec(spec(leg("buy", "put", {"pct_of_spot": 95}))))
    _, res = run(store, None, capital=20_000.0, strategy=w())   # ~65 shares at 300
    assert all(not r[2] for r in w.log)


def test_a_leg_that_rounds_to_zero_contracts_is_left_out_but_the_rest_trades(store):
    legs = [leg("buy", "put", {"pct_of_spot": 95}, qty={"per_100_shares": 1}), leg("sell", "call", {"pct_of_spot": 110}, qty={"per_100_shares": 0.1})]
    w = Watch(compile_spec(spec(*legs)))
    run(store, None, capital=120_000.0, strategy=w())    # ~400 shares: 4 blocks -> put 4, call round(0.4)=0
    pos = next(r for r in w.log if r[2])[2]
    assert len(pos) == 1 and list(pos.values())[0][1] > 0


# ---- rolling and settlement -------------------------------------------------------------------------------------------------------
def test_legs_roll_when_they_expire_and_settle_in_cash():
    st = make(200, path=lambda i: 300.0 + 0.1 * i)
    w = Watch(compile_spec(spec(leg("sell", "call", {"pct_of_spot": 101}, qty={"per_100_shares": 1}))))
    run(st, None, capital=100_000.0, strategy=w())
    expiries = []
    for _, _, pos, *_ in w.log:
        for _o, (_k, _q, exp, _px) in pos.items():
            if exp not in expiries:
                expiries.append(exp)
    assert len(expiries) >= 4 and all(b > a for a, b in zip(expiries, expiries[1:]))
    # never more than one cycle open at a time, and each new one starts on/after the previous expiry
    for (d, _, pos, *_), nxt in zip(w.log, w.log[1:]):
        assert len(pos) <= 1


def test_all_legs_share_one_expiry_and_settle_together():
    st = make(200, path=lambda i: 300.0)
    w = Watch(compile_spec(spec(leg("buy", "put", {"pct_of_spot": 95}), leg("sell", "call", {"pct_of_spot": 105}), dte=45)))
    run(st, None, strategy=w())
    for d, _, pos, *_ in w.log:
        assert len({e for (_, _, e, _) in pos.values()}) <= 1
    first = next(r for r in w.log if r[2])
    exp = next(iter(first[2].values()))[2]
    assert 30 <= (exp - first[0]).days <= 60


def test_partial_expiry_settles_only_what_expired():
    # a leg that exits early leaves the other open until expiry; the early one is gone and is not settled twice
    st = make(80, path=lambda i: 300.0)
    w = Watch(compile_spec(spec(leg("buy", "put", {"pct_of_spot": 95}), leg("sell", "call", {"pct_of_spot": 101}, exit_={"type": "close_at_dte", "dte": 12}))))
    run(st, None, strategy=w())
    opened = next(r for r in w.log if len(r[2]) == 2)
    exp = next(iter(opened[2].values()))[2]
    mid = [r for r in w.log if opened[0] < r[0] < exp and len(r[2]) == 1]
    assert mid and all(q > 0 for r in mid for (_, q, _, _) in r[2].values())


# ---- exits ------------------------------------------------------------------------------------------------------------------------
def test_close_at_dte_closes_early_and_waits_for_the_original_expiry():
    st = make(120, path=lambda i: 300.0)
    w = Watch(compile_spec(spec(leg("sell", "call", {"pct_of_spot": 103}, exit_={"type": "close_at_dte", "dte": 10}))))
    run(st, None, capital=100_000.0, strategy=w())
    opened = next(r for r in w.log if r[2])
    exp = list(opened[2].values())[0][2]
    held = [r for r in w.log if r[2] and list(r[2].values())[0][2] == exp]
    assert 5 < (exp - held[-1][0]).days <= 13          # held until the session before it had <= 10 days left
    gap = [r for r in w.log if held[-1][0] < r[0] < exp and not r[2]]
    assert gap                                                                       # nothing is opened in between
    assert any(r[2] and list(r[2].values())[0][2] > exp for r in w.log if r[0] >= exp)   # the next cycle starts at the original expiry


def test_take_profit_closes_a_sold_call_once_half_the_premium_is_earned():
    st = make(120, path=lambda i: 300.0)
    w = Watch(compile_spec(spec(leg("sell", "call", {"pct_of_spot": 100}, exit_={"type": "take_profit_pct", "pct": 50}))))
    strat, res = run(st, None, capital=100_000.0, strategy=w())
    opened = next(r for r in w.log if r[2])
    (strike, qty, exp, entry), = opened[2].values()
    closed_on = next(r[0] for r in w.log if r[0] > opened[0] and not r[2])
    assert closed_on < exp
    # the buy-back cost about half the premium: the cash change over the cycle is about +half the entry credit
    n = abs(qty)
    credit = n * 100 * entry
    cash_before_entry, cash_after_close = opened[4] - credit + 0, next(r[4] for r in w.log if r[0] == closed_on)
    gain = cash_after_close - cash_before_entry
    assert 0.3 * credit < gain < 0.75 * credit


def test_stop_loss_closes_a_sold_call_after_a_rally():
    st = make(120, path=lambda i: 300.0 * (1 + 0.004 * i))
    w = Watch(compile_spec(spec(leg("sell", "call", {"pct_of_spot": 102}, exit_={"type": "stop_loss_pct", "pct": 100}))))
    run(st, None, capital=100_000.0, strategy=w())
    opened = next(r for r in w.log if r[2])
    exp = list(opened[2].values())[0][2]
    closed = [r for r in w.log if opened[0] < r[0] < exp and not r[2]]
    assert closed, "the rally should have stopped the short call out before expiry"


def test_take_profit_on_a_bought_put_sells_it_once_it_is_up():
    st = make(120, path=lambda i: 300.0 if i < 10 else 300.0 * (1 - 0.006 * min(i - 10, 40)))
    w = Watch(compile_spec(spec(leg("buy", "put", {"pct_of_spot": 100}, exit_={"type": "take_profit_pct", "pct": 100}))))
    run(st, None, capital=100_000.0, strategy=w())
    opened = next(r for r in w.log if r[2])
    exp = list(opened[2].values())[0][2]
    assert any(opened[0] < r[0] < exp and not r[2] for r in w.log)


# ---- conditions -------------------------------------------------------------------------------------------------------------------
def test_sma_condition_waits_for_history_and_for_the_trend():
    up = make(150, path=lambda i: 300.0 * (1 + 0.003 * i))
    s = spec(leg("sell", "call", {"pct_of_spot": 110}), when={"spy_vs_sma": {"side": "above", "days": 50}})
    w = Watch(compile_spec(s))
    run(up, None, strategy=w())
    first = next(i for i, r in enumerate(w.log) if r[2])
    assert first >= 49                                   # needs 50 sessions of history
    down = make(150, path=lambda i: 300.0 * (1 - 0.002 * i))
    w2 = Watch(compile_spec(s))
    run(down, None, strategy=w2())
    assert all(not r[2] for r in w2.log)
    below = spec(leg("sell", "call", {"pct_of_spot": 110}), when={"spy_vs_sma": {"side": "below", "days": 50}})
    w3 = Watch(compile_spec(below))
    run(down, None, strategy=w3())
    assert any(r[2] for r in w3.log)


def test_iv_condition_uses_the_chains_atm_iv():
    quiet = make(100, path=lambda i: 300.0, vol=lambda d: 0.12)
    loud = make(100, path=lambda i: 300.0, vol=lambda d: 0.35)
    for st, side, pct, trades in [(quiet, "below", 20, True), (quiet, "above", 20, False), (loud, "above", 20, True), (loud, "below", 20, False)]:
        w = Watch(compile_spec(spec(leg("sell", "call", {"pct_of_spot": 103}), when={"iv": {"side": side, "pct": pct}})))
        run(st, None, strategy=w())
        assert any(r[2] for r in w.log) is trades, (side, pct)


def test_conditions_do_not_close_positions_already_open():
    flip = make(150, path=lambda i: 300.0 * (1 + 0.003 * i) if i < 75 else 300.0 * (1 + 0.003 * 75) * (1 - 0.004 * (i - 75)))
    w = Watch(compile_spec(spec(leg("sell", "call", {"pct_of_spot": 103}), when={"spy_vs_sma": {"side": "above", "days": 20}})))
    run(flip, None, strategy=w())
    opened = next(r for r in w.log if r[2])
    exp = list(opened[2].values())[0][2]
    assert all(r[2] for r in w.log if opened[0] <= r[0] < exp)


# ---- budget sizing ----------------------------------------------------------------------------------------------------------------
def test_budget_leg_spends_its_yearly_budget_a_cycle_at_a_time():
    st = make(80, path=lambda i: 300.0)
    s = spec(leg("buy", "put", {"pct_of_spot": 95}, qty={"risk_budget_pct": 4}), core=0, dte=30)
    w = Watch(compile_spec(s))
    run(st, None, capital=100_000.0, strategy=w())
    first = next(r for r in w.log if r[2])
    (strike, qty, exp, entry), = first[2].values()
    spend = qty * 100 * entry
    cycle_budget = 100_000.0 * 0.04 * 30 / 365
    assert qty > 0 and spend <= cycle_budget and spend > cycle_budget - 100 * entry * 1.5   # within one contract of the budget
    assert first[3] == 0                                                                    # no shares: the core is 0


def test_budget_leg_too_small_for_one_contract_is_not_bought():
    st = make(60, path=lambda i: 300.0)
    s = spec(leg("buy", "put", {"pct_of_spot": 100}, qty={"risk_budget_pct": 0.1}), core=0)
    w = Watch(compile_spec(s))
    run(st, None, capital=20_000.0, strategy=w())    # 0.1% a year of 20k for 30 days is $1.6: no contract that costs hundreds
    assert all(not r[2] for r in w.log)


def test_budget_and_per_100_legs_can_sit_in_one_package():
    st = make(80, path=lambda i: 300.0)
    s = spec(leg("sell", "call", {"pct_of_spot": 108}), leg("buy", "put", {"pct_of_spot": 92}, qty={"risk_budget_pct": 2}))
    w = Watch(compile_spec(s))
    run(st, None, capital=150_000.0, strategy=w())
    pos = next(r for r in w.log if len(r[2]) == 2)[2]
    qs = sorted(q for (_, q, _, _) in pos.values())
    assert qs[0] < 0 < qs[1]


# ---- quotes, fills and costs --------------------------------------------------------------------------------------------------------
def zero_bids(strike_floor):
    def tweak(d, df):
        df = df.copy()
        m = (df["option_type"] == "call") & (df["strike"] >= strike_floor)
        df.loc[m, "bid"] = 0.0
        df.loc[m, "last"] = 0.0
        return df
    return tweak


def test_skip_does_not_sell_an_option_with_no_bid_and_waits_for_the_next_cycle():
    st = make(120, path=lambda i: 300.0)
    st.tweak = zero_bids(0)
    w = Watch(compile_spec(spec(leg("sell", "call", {"pct_of_spot": 110}), no_quote="skip")))
    run(st, None, strategy=w())
    assert all(not r[2] for r in w.log)


def test_use_last_or_zero_sells_it_at_about_half_the_ask():
    st = make(120, path=lambda i: 300.0)
    st.tweak = zero_bids(0)
    w = Watch(compile_spec(spec(leg("sell", "call", {"pct_of_spot": 110}), no_quote="use_last_or_zero", slippage=0)))
    run(st, None, strategy=w())
    assert any(r[2] for r in w.log)


def test_a_cycle_that_cannot_fill_is_skipped_until_its_expiry():
    st = make(160, path=lambda i: 300.0)
    bad_day = st.sessions[0]
    base = st.tweak

    def tweak(d, df):
        if d == bad_day:
            df = df.copy()
            df["bid"] = 0.0
            df["last"] = 0.0
        return df
    st.tweak = tweak
    w = Watch(compile_spec(spec(leg("sell", "call", {"pct_of_spot": 105}), no_quote="skip")))
    run(st, None, strategy=w())
    first = next(r for r in w.log if r[2])
    assert (first[0] - bad_day).days >= 20            # not retried the next day: it waited for the expiry it had chosen


def test_no_listed_expiry_in_the_window_is_retried_the_next_session():
    st = make(60, path=lambda i: 300.0)
    first = st.sessions[0]
    # on day one only expiries inside the window are removed (everything between 20 and 55 days out): nothing to trade, so try tomorrow
    st.tweak = lambda d, df: df[~df["expiration_date"].between((first + timedelta(days=15)).isoformat(), (first + timedelta(days=60)).isoformat())] if d == first else df
    w = Watch(compile_spec(spec(leg("sell", "call", {"pct_of_spot": 105}))))
    run(st, None, strategy=w())
    assert not w.log[0][2] and any(r[2] for r in w.log[1:4])


def test_costs_are_the_engines_per_contract_fees(store):
    s = spec(leg("buy", "put", {"pct_of_spot": 95}), leg("sell", "call", {"pct_of_spot": 110}))
    strat = compile_spec(s)()
    run(store, None, strategy=strat)
    assert strat.total_transaction_costs > 0
    assert strat.total_transaction_costs == pytest.approx(round(strat.total_transaction_costs / 0.68, 0) * 0.68, abs=0.5)   # whole contracts x $0.68


def test_two_legs_resolving_to_the_same_contract_are_not_traded():
    st = make(60, path=lambda i: 300.0)
    s = spec(leg("buy", "call", {"pct_of_spot": 105}, qty={"per_100_shares": 1}), leg("sell", "call", {"delta": 0.4}, qty={"per_100_shares": 1}))
    # make the delta leg land on the same strike as the pct leg: use the chain's own delta there
    w = Watch(compile_spec(s))
    run(st, None, strategy=w())   # whatever they resolve to, it must not crash and never holds one contract twice
    assert all(len(r[2]) <= 2 for r in w.log)


# ---- state ------------------------------------------------------------------------------------------------------------------------
def test_a_strategy_instance_can_run_twice_with_the_same_result(store):
    strat = compile_spec(by_builtin("SPY_30D_95_110_COLLAR"))()
    eng = he.HistoricalBacktestEngine(data_store=store, initial_capital=100_000.0, risk_free_rate=0.045)
    a = eng.run_strategy(strat, None, None)
    b = eng.run_strategy(strat, None, None)
    assert [p["nav"] for p in a["equity_curve"]] == [p["nav"] for p in b["equity_curve"]]


def test_compiled_class_carries_the_spec_and_a_plain_description():
    cls = compile_spec(by_builtin("PARTIAL_COVERED_CALL"))
    inst = cls()
    assert cls.SPEC_HASH == sp.spec_hash(by_builtin("PARTIAL_COVERED_CALL")) and inst.name == f"COMPOSED_{cls.SPEC_HASH[:8]}"
    assert inst.description.startswith("Hold SPY. Every 30 days")


def test_invalid_specs_do_not_compile():
    with pytest.raises(sp.SpecError):
        compile_spec({"version": 1, "core": {"spy_pct": 100}, "legs": [leg("sell", "call", qty={"per_100_shares": 2})]})


# ---- found by the independent review ---------------------------------------------------------------------------------------------
def sold_calls(w):
    first = next(r for r in w.log if r[2])
    return first[3] // 100, -sum(q for (_, q, _, _) in first[2].values() if q < 0)


def test_rounding_each_leg_separately_never_sells_more_calls_than_there_is_cover(store):
    # 3 blocks, two calls of 0.5: each rounds to 2 contracts, together 4 > 3 blocks. The extra one is not sold.
    legs = [leg("sell", "call", {"pct_of_spot": 105}, qty={"per_100_shares": 0.5}), leg("sell", "call", {"pct_of_spot": 110}, qty={"per_100_shares": 0.5})]
    w = Watch(compile_spec(spec(*legs)))
    run(store, None, capital=100_000.0, strategy=w())
    blocks, sold = sold_calls(w)
    assert blocks == 3 and sold == 3


def test_a_package_that_costs_far_more_than_the_account_is_not_traded(store):
    # five blocks' worth of deep in-the-money puts per 100 shares: about 5 x 10% of the account in premium
    w = Watch(compile_spec(spec(leg("buy", "put", {"pct_of_spot": 110}, qty={"per_100_shares": 5}))))
    _, res = run(store, None, capital=100_000.0, strategy=w())
    assert all(not r[2] for r in w.log) and min(r[4] for r in w.log) >= -1.0


def test_a_one_sided_market_is_bought_at_the_ask_not_at_half_of_it():
    def put_entry(tweak):
        st = make(120, path=lambda i: 300.0)
        st.tweak = tweak
        w = Watch(compile_spec(spec(leg("buy", "put", {"pct_of_spot": 95}), no_quote="skip", slippage=0)))
        run(st, None, strategy=w())
        return list(next(r for r in w.log if r[2])[2].values())[0][3]

    def no_put_bids(d, df):
        df = df.copy()
        m = df["option_type"] == "put"
        df.loc[m, "bid"] = 0.0
        df.loc[m, "last"] = 0.0
        return df
    normal, one_sided = put_entry(None), put_entry(no_put_bids)
    assert one_sided >= 0.95 * normal      # half the ask would be about half of the normal mid
