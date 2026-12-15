"""Spec version 2: the `underlying`, the generic field names, version 1 read as SPY, per-symbol date windows, and the words and previews per symbol."""
from __future__ import annotations

import copy
import json

import pytest

from mich_composer import preview as pv
from mich_composer import spec as sp
from mich_composer.describe import code_line, describe, params
from mich_composer.shape import benchmark_of
from mich_composer.templates import templates

from .kit import fields, leg, spec

V1 = {"version": 1, "name": "Old", "core": {"spy_pct": 60}, "dte": 45,
      "legs": [leg("buy", "put", {"pct_of_spot": 95, "snap": "down"}), leg("sell", "call", {"pct_of_spot": 110, "snap": "up"}, {"per_100_shares": 0.6})],
      "when": {"spy_vs_sma": {"side": "above", "days": 50}, "iv": {"side": "below", "pct": 25}}, "execution": {"slippage": 0.05, "no_quote": "skip"}}


def bad(s):
    with pytest.raises(sp.SpecError) as e:
        sp.validate(s)
    return e.value


# ---- the underlying -------------------------------------------------------------------------------------------------------------
def test_the_underlying_defaults_to_spy_and_accepts_qqq():
    assert sp.validate(spec())["underlying"] == "SPY"
    assert sp.validate(spec(underlying="QQQ"))["underlying"] == "QQQ"
    assert sp.UNDERLYINGS == ("SPY", "QQQ")


@pytest.mark.parametrize("value", ["IWM", "qqq", "", None, 5, ["QQQ"], "QQQ "])
def test_any_other_underlying_is_refused_with_the_field_named(value):
    assert fields(bad(spec(underlying=value))) == ["underlying"]


def test_the_underlying_is_part_of_what_a_strategy_is_so_it_changes_the_hash_but_a_name_does_not():
    a, b = spec(leg()), spec(leg(), underlying="QQQ")
    assert sp.spec_hash(a) != sp.spec_hash(b)
    assert sp.spec_hash(b) == sp.spec_hash({**b, "name": "something else"})


def test_a_leg_is_on_the_strategys_underlying_unless_it_says_otherwise():
    s = sp.validate(spec(leg(), underlying="QQQ"))
    assert sp.leg_underlying(s, s["legs"][0]) == "QQQ"
    assert sp.leg_underlying(s, {**s["legs"][0], "underlying": "SPY"}) == "SPY"   # the seam for a later per-leg symbol: nothing validates it yet


def test_an_error_names_the_underlying_in_its_words():
    e = bad(spec(leg(strike={"pct_of_spot": 10}), underlying="QQQ"))
    assert "today's QQQ price" in e.errors[0]["message"]
    assert "hold some QQQ" in bad(spec(core=0, underlying="QQQ")).errors[0]["message"]


def test_a_leg_with_its_own_underlying_is_not_built_yet_so_it_is_an_unknown_field():
    s = spec(leg(), underlying="QQQ")
    s["legs"][0]["underlying"] = "SPY"
    assert fields(bad(s)) == ["legs[0].underlying"]


# ---- version 1 ------------------------------------------------------------------------------------------------------------------
def test_a_version_1_spec_loads_as_spy_in_version_2_words():
    out = sp.validate(V1)
    assert out["version"] == 2 and out["underlying"] == "SPY" and out["core"] == {"pct": 60}
    assert out["when"] == {"vs_sma": {"side": "above", "days": 50}, "iv": {"side": "below", "pct": 25}}
    assert "spy_pct" not in json.dumps(out) and "spy_vs_sma" not in json.dumps(out)


def test_version_1_and_the_same_spec_in_version_2_are_one_strategy():
    v2 = {"version": 2, "name": "Old", "underlying": "SPY", "core": {"pct": 60}, "dte": 45, "legs": V1["legs"],
          "when": {"vs_sma": {"side": "above", "days": 50}, "iv": {"side": "below", "pct": 25}}, "execution": V1["execution"]}
    assert sp.validate(V1) == sp.validate(v2) and sp.spec_hash(V1) == sp.spec_hash(v2)


def test_reading_version_1_changes_nothing_in_what_was_read():
    before = copy.deepcopy(V1)
    sp.validate(V1)
    assert V1 == before


def test_version_1_does_not_know_version_2_s_words():
    assert fields(bad({**V1, "underlying": "SPY"})) == ["underlying"]
    assert fields(bad({**V1, "core": {"pct": 60}})) == ["core.pct", "core.spy_pct"]            # unknown, and the one it needs is missing
    assert fields(bad({**V1, "when": {"vs_sma": {"side": "above", "days": 50}}})) == ["when.vs_sma"]


def test_a_broken_version_1_spec_is_reported_in_its_own_field_names():
    assert fields(bad({**V1, "core": {"spy_pct": 101}})) == ["core.spy_pct"]
    assert fields(bad({**V1, "when": {"spy_vs_sma": {"side": "sideways", "days": 50}}})) == ["when.spy_vs_sma.side"]
    assert fields(bad({"version": 1, "core": {"spy_pct": 0}})) == ["core.spy_pct"]    # nothing to run


def test_a_version_1_specs_messages_use_its_own_words():
    msgs = {e["field"]: e["message"] for e in bad({**V1, "core": {"spy_pct": 100, "x": 1}}).errors}
    assert msgs["core.x"] == "unknown field (allowed: spy_pct)"
    assert bad({**V1, "core": 5}).errors[0]["message"] == 'must be an object like {"spy_pct": 100}'
    assert "allowed: iv, spy_vs_sma" in bad({**V1, "when": {"zzz": 1}}).errors[0]["message"]


def test_a_version_2_spec_with_a_version_1_name_is_an_unknown_field():
    assert fields(bad({**spec(), "core": {"spy_pct": 100}})) == ["core.spy_pct", "core.pct"]
    assert "when.spy_vs_sma" in fields(bad({**spec(), "when": {"spy_vs_sma": {"side": "above", "days": 5}}}))


def test_the_templates_are_version_2_spy():
    for t in templates():
        assert t["spec"]["version"] == 2 and t["spec"]["underlying"] == "SPY"


# ---- date windows ---------------------------------------------------------------------------------------------------------------
QQQ_BOUNDS = {"SPY": ("2010-01-04", "2023-12-29"), "QQQ": ("2012-05-01", "2023-12-29")}


def test_spy_dates_are_checked_against_its_fixed_window_with_or_without_the_workers_word():
    assert sp.check_dates("2010-01-04", "2023-12-29") == ("2010-01-04", "2023-12-29")
    assert sp.check_dates("2010-01-04", "2023-12-29", "SPY", QQQ_BOUNDS) == ("2010-01-04", "2023-12-29")
    assert fields(bad_dates("2009-12-31", "2012-01-01")) == ["from"]


def bad_dates(*a, **k):
    with pytest.raises(sp.SpecError) as e:
        sp.check_dates(*a, **k)
    return e.value


def test_qqq_dates_are_checked_against_what_the_data_holds():
    assert sp.check_dates("2012-05-01", "2023-12-29", "QQQ", QQQ_BOUNDS) == ("2012-05-01", "2023-12-29")
    e = bad_dates("2012-04-30", "2013-01-01", "QQQ", QQQ_BOUNDS)
    assert fields(e) == ["from"] and "2012-05-01" in e.errors[0]["message"] and "QQQ" in e.errors[0]["message"]
    assert fields(bad_dates("2013-01-01", "2024-01-02", "QQQ", QQQ_BOUNDS)) == ["to"]


def test_the_last_day_is_never_later_than_the_shared_end_of_the_real_data():
    assert sp.data_bounds("QQQ", {"QQQ": ("2012-05-01", "2024-03-01")}) == ("2012-05-01", "2023-12-29")


def test_a_symbol_with_no_data_has_no_window():
    assert sp.data_bounds("QQQ") is None and sp.data_bounds("QQQ", {"SPY": ("2010-01-04", "2023-12-29")}) is None
    assert fields(bad_dates("2013-01-01", "2014-01-01", "QQQ")) == ["underlying"]
    assert sp.data_bounds("SPY") == ("2010-01-04", "2023-12-29")


# ---- words, preview, benchmark ----------------------------------------------------------------------------------------------------
Q = spec(leg("buy", "put", {"pct_of_spot": 95, "snap": "down"}), leg("sell", "call", {"pct_of_spot": 110, "snap": "up"}),
         when={"vs_sma": {"side": "above", "days": 50}}, underlying="QQQ")


def test_the_sentence_the_code_line_and_the_settings_follow_the_symbol():
    assert describe(Q) == "Hold QQQ. Every 30 days, buy a put 5% below and sell a call 10% above, only when QQQ is above its 50-day average."
    assert code_line(Q) == "QQQ \u00b7 +P95 \u2212C110 \u00b7 30d \u00b7 if 1" and code_line(spec(underlying="QQQ")) == "QQQ" and code_line(spec(core=60, underlying="QQQ")) == "QQQ \u00b7 60%"
    assert describe(spec(core=50, underlying="QQQ")) == "Hold 50% QQQ, the rest in cash."
    p = {x["key"]: x for x in params(Q)}
    assert p["core"] == {"key": "core", "label": "QQQ held", "value": "100%"} and p["when"]["value"] == "QQQ is above its 50-day average"


def test_spy_wording_is_exactly_what_it_was():
    assert describe(spec(leg("buy", "put", {"pct_of_spot": 95, "snap": "down"}))) == "Hold SPY. Every 30 days, buy a put 5% below."
    assert params(spec())[0] == {"key": "core", "label": "SPY held", "value": "100%"}


def test_the_benchmark_is_buy_and_hold_of_the_same_symbol():
    assert benchmark_of("SPY") == {"key": "SPY_BUY_HOLD", "label": "SPY buy and hold"}
    assert benchmark_of("QQQ") == {"key": "QQQ_BUY_HOLD", "label": "QQQ buy and hold"}


def test_the_preview_uses_the_symbols_own_assumptions_and_wording():
    assert pv.assumptions("SPY")["volatility"] == 0.20 and pv.assumptions("QQQ")["volatility"] == 0.25 and "25%" in pv.assumptions("QQQ")["note"]
    spy, qqq = pv.legs_today(spec(leg("buy", "put", {"pct_of_spot": 95}), underlying="SPY"), 100.0), pv.legs_today(spec(leg("buy", "put", {"pct_of_spot": 95}), underlying="QQQ"), 100.0)
    assert qqq[0]["premium"] > spy[0]["premium"] and qqq[0]["strike"] == spy[0]["strike"] == 95.0   # the same strike, dearer in the more volatile symbol
    mc = pv.min_capital(spec(leg("sell", "call"), underlying="QQQ"), 631.8)
    assert mc["amount"] == 66_500.0 and mc["shares"] == 100 and "QQQ up to 3% higher" in mc["basis"]   # one block of QQQ, 3% drift, 2% cushion


def test_spy_previews_do_not_move():
    s = spec(leg("buy", "put", {"pct_of_spot": 95, "snap": "down"}), leg("sell", "call", {"pct_of_spot": 110, "snap": "up"}))
    assert pv.assumptions("SPY") is pv.ASSUMPTIONS
    mc = pv.min_capital(s, 707.1)
    assert mc["amount"] == 74_400.0 and mc["basis"] == "whole 100-share blocks, SPY up to 3% higher, 2% cash cushion; an estimate"
