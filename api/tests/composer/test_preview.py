"""Plain-words sentence, code line, payoff curve, per-leg resolution and minimum capital: no backtest, no data."""
from __future__ import annotations

import pytest

from mich_composer import preview as pv
from mich_composer.describe import code_line, describe, params
from mich_composer.templates import by_builtin, templates

from .kit import leg, spec

SPOT = 707.10


def curve(p):
    return {round(x["move"] * 100, 1): x["pnl"] for x in p["curve"]}


# ---- sentence ------------------------------------------------------------------------------------------------------------------
def test_sentences_follow_the_design_patterns():
    by = {t["id"]: describe(t["spec"]) for t in templates()}
    assert by["collar"] == "Hold SPY. Every 30 days, buy a put 5% below and sell a call 10% above."
    assert by["cc"] == "Hold SPY. Every 30 days, sell a call 10% above on 40% of the shares."
    assert by["psc"] == "Hold SPY. Every 30 days, buy a put 5% below, sell a put 20% below and sell a call 8% above."
    assert by["blank"] == "Hold SPY."


def test_sentence_pieces():
    assert describe({"version": 2, "core": {"pct": 0}, "legs": [leg("buy", "put", qty={"risk_budget_pct": 1})]}).startswith("Hold cash. Every 30 days")
    assert describe(spec(core=60)) == "Hold 60% SPY, the rest in cash."
    assert describe(spec(leg("buy", "call", {"pct_of_spot": 100}, qty={"per_100_shares": 1.5}))) == "Hold SPY. Every 30 days, buy a call at the money 1.5 times per 100 shares."
    assert describe(spec(leg("sell", "call", {"delta": 0.25}), dte=45)) == "Hold SPY. Every 45 days, sell a 0.25-delta call."
    s = spec(leg("buy", "put", {"pct_of_spot": 92}, qty={"risk_budget_pct": 1.5}, exit_={"type": "close_at_dte", "dte": 7}),
             leg("sell", "call", {"pct_of_spot": 110}, exit_={"type": "take_profit_pct", "pct": 50}),
             when={"vs_sma": {"side": "above", "days": 50}, "iv": {"side": "below", "pct": 25}})
    assert describe(s) == ("Hold SPY. Every 30 days, buy a put 8% below with 1.5% of capital a year and close it at 7 days left and "
                           "sell a call 10% above and take profit at 50%, only when SPY is above its 50-day average and implied volatility is below 25%.")
    assert describe(spec(leg("sell", "call", exit_={"type": "stop_loss_pct", "pct": 100}))).endswith("sell a call 10% above and close it at a 100% loss.")
    assert describe(spec(when={"iv": {"side": "above", "pct": 30}})) == "Hold SPY."   # conditions with no legs say nothing


def test_code_lines():
    by = {t["id"]: code_line(t["spec"]) for t in templates()}
    assert by == {"collar": "SPY \u00b7 +P95 \u2212C110 \u00b7 30d", "cc": "SPY \u00b7 \u2212C110\u00d70.4 \u00b7 30d", "psc": "SPY \u00b7 +P95 \u2212P80 \u2212C108 \u00b7 30d", "blank": "SPY"}
    assert code_line(spec(leg("buy", "put", {"delta": 0.25}, qty={"risk_budget_pct": 1.5}), core=60, when={"iv": {"side": "below", "pct": 25}}, dte=45)) \
        == "SPY \u00b7 60% \u00b7 +P\u0394.25 1.5% \u00b7 45d \u00b7 if 1"
    assert code_line(spec(core=60)) == "SPY \u00b7 60%"


def test_params_list_has_core_every_leg_and_conditions():
    p = params(by_builtin("SPY_PUT_SPREAD_COLLAR"))
    assert [x["key"] for x in p] == ["core", "dte", "leg1", "leg2", "leg3", "slippage"]
    assert p[0]["value"] == "100%" and p[2]["label"] == "Leg 1: buy put" and all(set(x) == {"key", "label", "value"} for x in p)


# ---- curve -------------------------------------------------------------------------------------------------------------------
def test_curve_has_121_points_from_minus_30_to_plus_30_percent_as_fractions():
    p = pv.payoff(by_builtin("SPY_30D_95_110_COLLAR"), SPOT)
    assert len(p["curve"]) == 121 and p["curve"][0]["move"] == -0.3 and p["curve"][-1]["move"] == 0.3 and p["curve"][60]["move"] == 0.0
    assert p["reference"][0] == {"move": -0.3, "pnl": -0.3} and p["reference"][-1] == {"move": 0.3, "pnl": 0.3}


def test_buy_and_hold_curve_is_the_diagonal_and_scales_with_the_core():
    full, half = curve(pv.payoff(spec(), SPOT)), curve(pv.payoff(spec(core=50), SPOT))
    assert full[10.0] == pytest.approx(0.10) and full[-30.0] == pytest.approx(-0.30)
    assert half[10.0] == pytest.approx(0.05) and half[-20.0] == pytest.approx(-0.10)


def test_collar_is_flat_below_the_put_and_above_the_call():
    p = curve(pv.payoff(by_builtin("SPY_30D_95_110_COLLAR"), SPOT))
    assert p[-30.0] == pytest.approx(p[-10.0], abs=1e-6) == pytest.approx(p[-6.0], abs=1e-6)
    assert p[11.0] == pytest.approx(p[30.0], abs=1e-6) == pytest.approx(p[15.0], abs=1e-6)
    assert p[0.0] > p[-10.0] and p[10.0] > p[0.0]
    assert -0.065 < p[-30.0] < -0.04 and 0.08 < p[30.0] < 0.105


def test_partial_covered_call_keeps_60_percent_of_the_upside():
    p = curve(pv.payoff(by_builtin("PARTIAL_COVERED_CALL"), SPOT))
    assert (p[30.0] - p[20.0]) / 0.10 == pytest.approx(0.6, abs=0.01) and (p[5.0] - p[0.0]) / 0.05 == pytest.approx(1.0, abs=0.01)


def test_put_spread_collar_loses_the_hedge_below_the_short_put():
    p = curve(pv.payoff(by_builtin("SPY_PUT_SPREAD_COLLAR"), SPOT))
    assert p[-12.0] == pytest.approx(p[-19.0], abs=1e-6) and p[-30.0] < p[-21.0] - 0.05


def test_budget_leg_curve_loses_about_its_cycle_budget_at_worst():
    s = spec(leg("buy", "put", {"pct_of_spot": 95}, qty={"risk_budget_pct": 5}), core=0, dte=30)
    p = curve(pv.payoff(s, SPOT))
    cycle = 0.05 * 30 / 365
    assert min(p.values()) == pytest.approx(-cycle, rel=0.02) and max(p.values()) > 0.0   # the premium is lost in a rally, the put pays in a fall


def test_notes_say_what_the_curve_leaves_out():
    n = pv.payoff(spec(leg("sell", "call", exit_={"type": "close_at_dte", "dte": 7}), when={"iv": {"side": "above", "pct": 20}}), SPOT)["notes"]
    assert any("early exits" in x for x in n) and any("conditions" in x for x in n)


def test_the_expiry_is_the_strategys():
    short = curve(pv.payoff(spec(leg("buy", "put", {"pct_of_spot": 100}), dte=7), SPOT))
    long = curve(pv.payoff(spec(leg("buy", "put", {"pct_of_spot": 100}), dte=90), SPOT))
    assert short[0.0] > long[0.0]    # a 7-day at-the-money put costs far less than a 90-day one


# ---- legs today --------------------------------------------------------------------------------------------------------------
def test_each_leg_resolves_to_a_strike_and_a_premium_today():
    legs = pv.legs_today(by_builtin("SPY_30D_95_110_COLLAR"), SPOT)
    assert [(l["leg"], l["side"], l["type"]) for l in legs] == [(0, "buy", "put"), (1, "sell", "call")]
    assert legs[0]["strike"] == 671.0 and legs[1]["strike"] == 778.0           # 95% snaps down, 110% snaps up (whole dollars)
    assert legs[0]["strike_pct"] == pytest.approx(100 * 671 / SPOT, abs=1e-3) and 0 < legs[0]["premium"] and legs[0]["premium_pct"] == pytest.approx(100 * legs[0]["premium"] / SPOT, abs=1e-3)


def test_delta_legs_resolve_to_the_strike_with_that_delta():
    legs = pv.legs_today(spec(leg("sell", "call", {"delta": 0.25}), leg("buy", "put", {"delta": 0.15})), SPOT)
    c, p = legs
    assert 100 < c["strike_pct"] < 110 and c["delta"] == pytest.approx(0.25, abs=0.01)
    assert 88 < p["strike_pct"] < 99 and p["delta"] == pytest.approx(0.15, abs=0.01)


def test_strikes_snap_to_the_listed_grid():
    for snap, expect in (("nearest", 778.0), ("down", 777.0), ("up", 778.0)):
        got = pv.legs_today(spec(leg("sell", "call", {"pct_of_spot": 110, "snap": snap})), 706.99)[0]["strike"]
        assert got == expect, (snap, got)


def test_facts():
    assert pv.facts(spec(when={"iv": {"side": "above", "pct": 30}})) == [{"leg": None, "text": "No legs to switch", "blocking": False}]
    assert pv.facts(spec(leg("buy", "put", {"pct_of_spot": 95}))) == []
    deep = pv.facts(spec(leg("buy", "put", {"pct_of_spot": 110})), SPOT)       # a deep in-the-money put costs about 10% of capital a cycle
    assert len(deep) == 1 and deep[0]["leg"] is None and not deep[0]["blocking"] and "not traded" in deep[0]["text"]


# ---- minimum capital -----------------------------------------------------------------------------------------------------------
def test_minimum_capital_of_a_collar_is_one_block_plus_the_paper_traders_cushions():
    m = pv.min_capital(by_builtin("SPY_30D_95_110_COLLAR"), 700.0)
    expect = 100 * 700.0 * 1.03 / 0.98 + 25
    assert m["shares"] == 100 and expect <= m["amount"] <= expect + 100 and m["amount"] % 100 == 0
    assert 73_000 < m["amount"] < 74_200   # the paper trader's own figure at SPY ~700 is ~73.9k


def test_minimum_capital_of_the_partial_covered_call_needs_two_blocks():
    m = pv.min_capital(by_builtin("PARTIAL_COVERED_CALL"), 700.0)
    assert m["shares"] == 200 and 146_000 < m["amount"] < 148_500   # paper: ~147.8k


@pytest.mark.parametrize("ratio,blocks", [(1, 1), (0.4, 2), (0.5, 2), (0.3, 2), (0.2, 3), (0.1, 6)])
def test_blocks_needed_until_every_leg_rounds_to_a_contract(ratio, blocks):
    # contracts = round(blocks * ratio), Python rounding like the built-in partial covered call: 0.5 rounds down to 0, so 5 x 0.1 is not enough
    m = pv.min_capital(spec(leg("sell", "call", {"pct_of_spot": 105}, qty={"per_100_shares": ratio})), 700.0)
    assert m["shares"] == blocks * 100


def test_smaller_core_needs_proportionally_more_capital():
    full = pv.min_capital(spec(leg("buy", "put", {"pct_of_spot": 95})), 700.0)["amount"]
    half = pv.min_capital(spec(leg("buy", "put", {"pct_of_spot": 95}), core=50), 700.0)["amount"]
    assert half == pytest.approx(2 * full, rel=0.01)


def test_a_budget_leg_alone_can_be_sized_and_has_no_shares():
    m = pv.min_capital(spec(leg("buy", "put", {"pct_of_spot": 95}, qty={"risk_budget_pct": 1}), core=0), 700.0)
    assert m["amount"] and m["shares"] == 0
    # one contract (~$3.8 x 100) must fit in the cycle's share of a 1% yearly budget: capital >= 377 / (0.01 * 30/365)
    assert 300_000 < m["amount"] < 700_000
