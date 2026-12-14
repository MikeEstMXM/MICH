"""The spec schema: what is accepted, what is refused (and with which field), and that equal specs hash equal."""
from __future__ import annotations

import copy
import json

import pytest

from mich_composer import spec as sp
from mich_composer.templates import templates

from .kit import fields, leg, spec


def bad(s):
    with pytest.raises(sp.SpecError) as e:
        sp.validate(s)
    return e.value


def test_every_template_is_valid_and_already_normalised():
    for t in templates():
        assert sp.validate(t["spec"]) == t["spec"]


def test_minimal_spec_and_defaults_are_filled_in():
    out = sp.validate({"version": 1, "core": {"spy_pct": 100}})
    assert out == {"version": 1, "name": "", "core": {"spy_pct": 100}, "dte": 30, "legs": [], "when": {},
                   "execution": {"slippage": 0.05, "no_quote": "skip"}}


def test_leg_defaults_exit_and_snap():
    out = sp.validate(spec(leg("buy", "put", {"pct_of_spot": 95}, qty={"per_100_shares": 1})))
    assert out["legs"][0]["exit"] == {"type": "expiry"} and out["legs"][0]["strike"] == {"pct_of_spot": 95, "snap": "nearest"}


def test_validation_does_not_change_its_argument_and_is_idempotent():
    s = spec(leg("buy", "put", {"pct_of_spot": 95.0}), leg("sell", "call", {"delta": 0.25}), name="  x ")
    before = copy.deepcopy(s)
    once = sp.validate(s)
    assert s == before and sp.validate(once) == once and once["name"] == "x"


@pytest.mark.parametrize("bad_spec,field", [
    ([], ""), ("x", ""), (None, ""),
    ({"core": {"spy_pct": 100}}, "version"),
    ({"version": 2, "core": {"spy_pct": 100}}, "version"),
    ({"version": True, "core": {"spy_pct": 100}}, "version"),
    ({"version": 1}, "core"),
    ({"version": 1, "core": []}, "core"),
    ({"version": 1, "core": {}}, "core.spy_pct"),
    ({"version": 1, "core": {"spy_pct": 101}}, "core.spy_pct"),
    ({"version": 1, "core": {"spy_pct": -1}}, "core.spy_pct"),
    ({"version": 1, "core": {"spy_pct": "100"}}, "core.spy_pct"),
    ({"version": 1, "core": {"spy_pct": True}}, "core.spy_pct"),
    ({"version": 1, "core": {"spy_pct": float("nan")}}, "core.spy_pct"),
    ({"version": 1, "core": {"spy_pct": float("inf")}}, "core.spy_pct"),
    ({"version": 1, "core": {"spy_pct": 100, "qqq_pct": 5}}, "core.qqq_pct"),
    ({"version": 1, "core": {"spy_pct": 100}, "extra": 1}, "extra"),
    ({"version": 1, "core": {"spy_pct": 100}, "name": 5}, "name"),
    ({"version": 1, "core": {"spy_pct": 100}, "name": "x" * 41}, "name"),
    ({"version": 1, "core": {"spy_pct": 100}, "name": "a\nb"}, "name"),
    ({"version": 1, "core": {"spy_pct": 100}, "legs": {}}, "legs"),
    ({"version": 1, "core": {"spy_pct": 100}, "legs": [5]}, "legs[0]"),
    ({"version": 1, "core": {"spy_pct": 100}, "when": []}, "when"),
    ({"version": 1, "core": {"spy_pct": 100}, "execution": 3}, "execution"),
])
def test_refused_with_the_field_named(bad_spec, field):
    e = bad(bad_spec)
    assert field in fields(e), e.errors


def test_nothing_to_run_is_refused():
    assert "core.spy_pct" in fields(bad(spec(core=0)))


def test_at_most_four_legs():
    legs = [leg("buy", "call", {"pct_of_spot": 100 + 5 * i}, qty={"per_100_shares": 0.1}) for i in range(5)]
    assert "legs" in fields(bad(spec(*legs)))
    assert sp.validate(spec(*legs[:4]))


@pytest.mark.parametrize("mutate,field", [
    (lambda l: l.update(side="hold"), "legs[0].side"),
    (lambda l: l.update(type="future"), "legs[0].type"),
    (lambda l: l.pop("side"), "legs[0].side"),
    (lambda l: l.pop("strike"), "legs[0].strike"),
    (lambda l: l.update(extra=1), "legs[0].extra"),
    (lambda l: l.update(strike={"pct_of_spot": 49.9}), "legs[0].strike.pct_of_spot"),
    (lambda l: l.update(strike={"pct_of_spot": 200.1}), "legs[0].strike.pct_of_spot"),
    (lambda l: l.update(strike={"delta": 0.01}), "legs[0].strike.delta"),
    (lambda l: l.update(strike={"delta": 0.96}), "legs[0].strike.delta"),
    (lambda l: l.update(strike={"pct_of_spot": 100, "delta": 0.3}), "legs[0].strike"),
    (lambda l: l.update(strike={}), "legs[0].strike"),
    (lambda l: l.update(strike={"pct_of_spot": 100, "snap": "round"}), "legs[0].strike.snap"),
    (lambda l: l.update(strike={"delta": 0.3, "snap": "down"}), "legs[0].strike.snap"),
    (lambda l: l.update(dte=30), "legs[0].dte"),   # days to expiry is the strategy's, not the leg's
    (lambda l: l.update(qty={"per_100_shares": 0}), "legs[0].qty.per_100_shares"),
    (lambda l: l.update(qty={"per_100_shares": 5.1}), "legs[0].qty.per_100_shares"),
    (lambda l: l.update(qty={"risk_budget_pct": 1}), "legs[0].qty.risk_budget_pct"),         # the leg is a sold call: no budget sizing
    (lambda l: l.update(side="buy", qty={"risk_budget_pct": 0.05}), "legs[0].qty.risk_budget_pct"),
    (lambda l: l.update(side="buy", qty={"risk_budget_pct": 5.5}), "legs[0].qty.risk_budget_pct"),
    (lambda l: l.update(qty={"per_100_shares": 1, "risk_budget_pct": 1}), "legs[0].qty"),
    (lambda l: l.update(qty={}), "legs[0].qty"),
    (lambda l: l.update(exit={"type": "later"}), "legs[0].exit.type"),
    (lambda l: l.update(exit={"type": "close_at_dte"}), "legs[0].exit.dte"),
    (lambda l: l.update(exit={"type": "close_at_dte", "dte": 30}), "legs[0].exit.dte"),   # not less than the strategy's 30 days
    (lambda l: l.update(exit={"type": "close_at_dte", "dte": 0}), "legs[0].exit.dte"),
    (lambda l: l.update(exit={"type": "take_profit_pct", "pct": 101}), "legs[0].exit.pct"),   # a sold option earns at most its premium
    (lambda l: l.update(exit={"type": "take_profit_pct", "pct": 0}), "legs[0].exit.pct"),
    (lambda l: l.update(exit={"type": "stop_loss_pct", "pct": 501}), "legs[0].exit.pct"),
    (lambda l: l.update(exit={"type": "expiry", "pct": 5}), "legs[0].exit.pct"),
])
def test_leg_fields_are_checked_strictly(mutate, field):
    l = leg("sell", "call", {"pct_of_spot": 110}, qty={"per_100_shares": 0.5})
    mutate(l)
    assert field in fields(bad(spec(l))), bad(spec(l)).errors


def test_a_bought_option_cannot_lose_more_than_its_cost_and_a_sold_one_cannot_earn_more_than_its_premium():
    assert sp.validate(spec(leg("buy", "put", {"pct_of_spot": 95}, exit_={"type": "take_profit_pct", "pct": 300})))
    assert "legs[0].exit.pct" in fields(bad(spec(leg("buy", "put", {"pct_of_spot": 95}, exit_={"type": "stop_loss_pct", "pct": 150}))))
    assert sp.validate(spec(leg("buy", "call", {"pct_of_spot": 105}, qty={"risk_budget_pct": 1}, exit_={"type": "take_profit_pct", "pct": 300}), core=0))


@pytest.mark.parametrize("when,field", [
    ({"spy_vs_sma": {"side": "up", "days": 50}}, "when.spy_vs_sma.side"),
    ({"spy_vs_sma": {"side": "above", "days": 4}}, "when.spy_vs_sma.days"),
    ({"spy_vs_sma": {"side": "above", "days": 401}}, "when.spy_vs_sma.days"),
    ({"spy_vs_sma": {"side": "above"}}, "when.spy_vs_sma.days"),
    ({"spy_vs_sma": {"side": "above", "days": 50, "x": 1}}, "when.spy_vs_sma.x"),
    ({"iv": {"side": "below", "pct": 4}}, "when.iv.pct"),
    ({"iv": {"side": "below", "pct": 151}}, "when.iv.pct"),
    ({"iv": {"pct": 20}}, "when.iv.side"),
    ({"vix": {}}, "when.vix"),
    ({"iv": 20}, "when.iv"),
])
def test_when_conditions_are_checked(when, field):
    assert field in fields(bad(spec(when=when)))


def test_when_accepts_both_conditions():
    out = sp.validate(spec(when={"spy_vs_sma": {"side": "above", "days": 50}, "iv": {"side": "below", "pct": 25.0}}))
    assert out["when"] == {"spy_vs_sma": {"side": "above", "days": 50}, "iv": {"side": "below", "pct": 25}}


@pytest.mark.parametrize("ex,field", [({"slippage": -0.1}, "execution.slippage"), ({"slippage": 1.5}, "execution.slippage"),
                                       ({"no_quote": "guess"}, "execution.no_quote"), ({"fees": 0}, "execution.fees")])
def test_execution_is_checked(ex, field):
    assert field in fields(bad(spec(execution=ex)))


# ---- the safety rules ------------------------------------------------------------------------------------------------------
def test_days_to_expiry_is_one_setting_for_the_strategy():
    for good in (7, 30, 180):
        assert sp.validate(spec(dte=good))["dte"] == good
    for bad_dte in (6, 181, 30.5, "30", True, None):
        assert "dte" in fields(bad(spec(dte=bad_dte)) if bad_dte is not None else bad({**spec(), "dte": None}))
    assert "legs[0].dte" in fields(bad(spec({**leg("buy", "put"), "dte": 30})))


def test_no_uncovered_short_calls():
    two = [leg("sell", "call", {"pct_of_spot": 105}, qty={"per_100_shares": 0.6}), leg("sell", "call", {"pct_of_spot": 110}, qty={"per_100_shares": 0.6})]
    e = bad(spec(*two))
    assert "legs[1].qty.per_100_shares" in fields(e) and e.errors[0]["message"] == "Needs 100 shares per short call" and e.errors[0]["leg"] == 1
    assert sp.validate(spec(leg("sell", "call", {"pct_of_spot": 105}, qty={"per_100_shares": 1})))   # exactly covered
    assert "legs[0].qty.per_100_shares" in fields(bad(spec(leg("sell", "call", qty={"per_100_shares": 1.5}))))
    e = bad(spec(leg("sell", "call", qty={"per_100_shares": 1}), core=0))     # no shares at all
    assert e.errors[0]["message"] == "Sized per 100 shares \u00b7 none held" and fields(e) == ["legs[0].qty"]


def test_bought_calls_cover_sold_calls():
    spread = [leg("buy", "call", {"pct_of_spot": 120}, qty={"per_100_shares": 1}), leg("sell", "call", {"pct_of_spot": 105}, qty={"per_100_shares": 2})]
    assert sp.validate(spec(*spread))       # shares cover one, the bought call covers the other
    spread[1]["qty"]["per_100_shares"] = 2.5
    assert "legs[1].qty.per_100_shares" in fields(bad(spec(*spread)))


def test_budget_sizing_is_for_bought_legs_only():
    e = bad(spec(leg("sell", "put", {"pct_of_spot": 95}, qty={"risk_budget_pct": 1}), leg("buy", "put", {"pct_of_spot": 90}, qty={"per_100_shares": 1})))
    assert "legs[0].qty.risk_budget_pct" in fields(e)
    assert sp.validate(spec(leg("buy", "put", {"pct_of_spot": 90}, qty={"risk_budget_pct": 2}), core=0))
    assert sp.validate(spec(leg("buy", "put", {"pct_of_spot": 90}, qty={"risk_budget_pct": 2}), leg("buy", "call", {"pct_of_spot": 110}, qty={"risk_budget_pct": 1}), core=0))


def test_no_naked_short_puts_by_share_count():
    assert "legs[0].qty.per_100_shares" in fields(bad(spec(leg("sell", "put", {"pct_of_spot": 90}))))
    ok = spec(leg("buy", "put", {"pct_of_spot": 95}), leg("sell", "put", {"pct_of_spot": 80}))
    assert sp.validate(ok)
    bigger = spec(leg("buy", "put", {"pct_of_spot": 95}, qty={"per_100_shares": 0.5}), leg("sell", "put", {"pct_of_spot": 80}, qty={"per_100_shares": 1}))
    assert "legs[1].qty.per_100_shares" in fields(bad(bigger))


def test_duplicate_and_cancelling_legs_are_refused():
    a = leg("buy", "put", {"pct_of_spot": 95})
    assert "legs[1]" in fields(bad(spec(a, copy.deepcopy(a))))
    cancel = copy.deepcopy(a)
    cancel["side"] = "sell"
    e = bad(spec(a, cancel))
    assert "legs[1]" in fields(e) and e.errors[0]["message"] == "Cancels leg 1"
    other = copy.deepcopy(a)
    other["strike"]["pct_of_spot"] = 90
    assert sp.validate(spec(a, other))   # a different strike is not a duplicate


def test_all_problems_are_reported_not_just_the_first():
    e = bad(spec(leg("hold", "put"), leg("buy", "call", {"pct_of_spot": 10}), core=150))
    assert {"core.spy_pct", "legs[0].side", "legs[1].strike.pct_of_spot"} <= set(fields(e))


# ---- identity ------------------------------------------------------------------------------------------------------------
def test_errors_know_their_leg():
    e = bad(spec(leg("buy", "put", {"pct_of_spot": 10}), leg("hold", "put"), core=500))
    assert {(x["field"], x["leg"]) for x in e.errors} >= {("core.spy_pct", None), ("legs[0].strike.pct_of_spot", 0), ("legs[1].side", 1)}


def test_hash_ignores_name_and_spelling():
    a = spec(leg("buy", "put", {"pct_of_spot": 95}), name="one")
    b = spec(leg("buy", "put", {"pct_of_spot": 95.0, "snap": "nearest"}), name="two")
    b["when"], b["execution"] = {}, {"slippage": 0.050, "no_quote": "skip"}
    assert sp.spec_hash(a) == sp.spec_hash(b) and len(sp.spec_hash(a)) == 64
    c = spec(leg("buy", "put", {"pct_of_spot": 94}))
    assert sp.spec_hash(c) != sp.spec_hash(a)
    assert sp.spec_hash(spec(leg("buy", "put", {"pct_of_spot": 95}), dte=45)) != sp.spec_hash(a)
    d = spec(leg("buy", "put", {"pct_of_spot": 95}), execution={"slippage": 0.0})
    assert sp.spec_hash(d) != sp.spec_hash(a)


def test_canonical_json_is_stable_and_plain():
    s = sp.validate(spec(leg("buy", "put", {"pct_of_spot": 95})))
    assert sp.canonical(s) == sp.canonical(json.loads(json.dumps(s)))
    assert "name" not in json.loads(sp.canonical(s))


def test_dates():
    assert sp.check_dates("2010-01-04", "2023-12-29") == ("2010-01-04", "2023-12-29")
    for a, b, f in [("2009-12-31", "2015-01-01", "from"), ("2015-01-01", "2024-01-02", "to"), ("2015-01-01", "2015-01-20", "to"),
                    ("2015-1-1", "2016-01-01", "from"), (20150101, "2016-01-01", "from"), ("2015-02-30", "2016-01-01", "from"), ("2016-01-01", "2015-01-01", "to")]:
        with pytest.raises(sp.SpecError) as e:
            sp.check_dates(a, b)
        assert f in fields(e.value), (a, b, e.value.errors)


# ---- found by the independent review ---------------------------------------------------------------------------------------------
def test_a_json_integer_too_big_for_a_float_is_a_refusal_not_a_crash():
    s = spec(leg("buy", "put", {"pct_of_spot": 95}))
    s["core"]["spy_pct"] = 10 ** 400
    assert "core.spy_pct" in fields(bad(s))
    s = spec(leg("buy", "put", {"pct_of_spot": 95}))
    s["dte"] = 10 ** 400
    assert "dte" in fields(bad(s))


def test_names_are_normalised_and_invisible_characters_refused():
    assert sp.validate(spec(name="\uff21\uff22\uff23"))["name"] == "ABC"                  # full-width letters fold to plain ones
    for sneaky in ("a\u200bb", "a\u202eb", "a\x7fb", "a\x00b"):                           # zero-width, bidi override, DEL, NUL
        assert "name" in fields(bad(spec(name=sneaky))), repr(sneaky)


def test_only_cover_that_is_held_to_expiry_counts():
    early = leg("buy", "call", {"pct_of_spot": 120}, exit_={"type": "take_profit_pct", "pct": 50})
    short = leg("sell", "call", {"pct_of_spot": 105}, qty={"per_100_shares": 2})
    assert "legs[1].qty.per_100_shares" in fields(bad(spec(early, short)))               # the bought call could close while the sold one stays
    held = leg("buy", "call", {"pct_of_spot": 120})
    assert sp.validate(spec(held, short))
    bp = leg("buy", "put", {"pct_of_spot": 95}, exit_={"type": "close_at_dte", "dte": 10})
    sput = leg("sell", "put", {"pct_of_spot": 80})
    assert "legs[1].qty.per_100_shares" in fields(bad(spec(bp, sput)))


def test_an_exit_that_could_never_fire_is_refused():
    assert "legs[0].exit.pct" in fields(bad(spec(leg("sell", "call", {"pct_of_spot": 110}, exit_={"type": "take_profit_pct", "pct": 100}))))
    assert "legs[0].exit.pct" in fields(bad(spec(leg("buy", "put", {"pct_of_spot": 95}, exit_={"type": "stop_loss_pct", "pct": 100}))))
    assert sp.validate(spec(leg("sell", "call", {"pct_of_spot": 110}, exit_={"type": "take_profit_pct", "pct": 99})))
