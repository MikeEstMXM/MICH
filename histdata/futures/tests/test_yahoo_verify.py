"""Mapping checks by price: correlation, level ratio, exact matches, twins."""
import math
import random

from mich_futures.yahoo import verify as v


def walk(n=120, seed=1, start=100.0):
    rng = random.Random(seed)
    out, p = {}, start
    for i in range(n):
        p *= math.exp(rng.gauss(0, 0.01))
        out[f"2026-{1 + i // 28:02d}-{1 + i % 28:02d}"] = p
    return out


def ours_of(series, g=1.0):
    return {d: (c, g) for d, c in series.items()}


def test_same_series_is_confirmed():
    s = walk()
    a = v.assess("ES", s, {"ESH27.CME": s}, {"ES": ours_of(s)})
    assert a["status"] == "confirmed" and a["corr"] > 0.999 and abs(a["ratio"] - 1) < 1e-9 and a["exact"] == 1.0


def test_a_unit_problem_shows_in_the_ratio():
    s = walk()
    a = v.assess("ZC", {d: c * 100 for d, c in s.items()}, {}, {"ZC": ours_of(s)})
    assert abs(a["ratio"] - 100) < 1e-6 and a["corr"] > 0.999
    assert a["status"] == "mismatch"


def test_an_unrelated_series_is_a_mismatch():
    a = v.assess("ES", walk(seed=2, start=900.0), {}, {"ES": ours_of(walk(seed=3))})
    assert a["status"] == "mismatch"


def test_a_clearly_better_twin_is_a_mismatch():
    s, other = walk(seed=4), walk(seed=5)
    ours = {"ES": ours_of(other), "NQ": ours_of(s)}
    a = v.assess("ES", s, {}, ours)                       # Yahoo's series is NQ's, not ES's
    assert a["better"] == "NQ" and a["status"] == "mismatch"


def test_identical_twins_do_not_count_as_better():
    s = walk()
    a = v.assess("ES", s, {}, {"ES": ours_of(s), "MES": ours_of(s)})
    assert a["better"] is None and a["status"] == "confirmed"


def test_the_vendors_factor_g_is_applied_to_returns_and_level_but_not_to_exact_matches():
    s = walk()
    ours = {d: (c / 1.01, 1.01) for d, c in s.items()}     # raw = Yahoo / 1.01, adjusted = Yahoo
    a = v.assess("ES", s, {"ESH27.CME": s}, {"ES": ours})
    assert abs(a["ratio"] - 1) < 1e-9 and a["exact"] == 0.0     # raw closes differ, so no exact match, but the adjusted series agrees
    assert a["status"] == "confirmed"


def test_no_front_series_is_judged_on_exact_matches():
    s = walk()
    assert v.assess("DX", None, {"DXH27.NYB": s}, {"DX": ours_of(s)})["status"] == "confirmed"
    assert v.assess("DX", None, {"DXH27.NYB": walk(seed=9, start=150.0)}, {"DX": ours_of(s)})["status"] == "mismatch"
    assert v.assess("DX", None, {}, {"DX": ours_of(s)})["status"] == "unchecked"


def test_a_flat_market_with_the_right_level_is_weak_not_a_mismatch():
    s = {f"2026-01-{d:02d}": 95.0 + (0.005 if d % 2 else 0) for d in range(1, 29)}
    s.update({f"2026-02-{d:02d}": 95.0 for d in range(1, 29)})
    s.update({f"2026-03-{d:02d}": 95.0 for d in range(1, 29)})
    o = {d: c + (0.001 if i % 7 == 0 else 0) for i, (d, c) in enumerate(s.items())}
    a = v.assess("ZQ", s, {}, {"ZQ": ours_of(o)})
    assert a["status"] in ("weak", "confirmed") and abs(a["ratio"] - 1) < 0.01


def test_correlation_ignores_the_roll_days():
    a, b = walk(seed=7), walk(seed=7)
    ra, rb = v.log_returns(a), v.log_returns(b)
    k = sorted(rb)[40]
    rb[k] += 0.05                                        # one day the two series roll differently
    c, n = v.correlation(ra, rb)
    assert c > 0.9999 and n == len(ra)


def test_a_contract_that_expired_last_week_does_not_count_against_the_mapping():
    s = walk()
    dates = sorted(s)
    only_recent = {d: s[d] for d in dates[-6:]}                      # Yahoo still serves only the newest days of the contract we follow
    a = v.assess("DX", None, {"DXH27.NYB": only_recent}, {"DX": ours_of(s)})
    assert a["exact"] == 1.0 and a["exact_recent"] == 1.0 and a["status"] == "confirmed"
    # a contract that matches only in the older part is not enough when the recent days disagree
    older = {d: s[d] for d in dates[-30:-26]}
    b = v.assess("DX", None, {"DXH27.NYB": {**older, **{d: s[d] * 1.2 for d in dates[-6:]}}}, {"DX": ours_of(s)})
    assert b["exact_recent"] == 0.0 and b["status"] != "confirmed"


def test_sparse_markets_are_unchecked_unless_the_level_fits():
    s = walk()
    d = sorted(s)[-1]
    assert v.assess("NOK", None, {"NOKH27.CME": {d: s[d] * 1.001}}, {"NOK": ours_of(s)})["status"] == "weak"
    assert v.assess("NOK", None, {"NOKH27.CME": {d: s[d] * 1.1}}, {"NOK": ours_of(s)})["status"] == "unchecked"
    assert v.assess("NOK", None, {}, {"NOK": ours_of(s)})["status"] == "unchecked"


def test_one_coincidental_matching_close_is_not_proof():
    s = walk(seed=3)
    d = max(s)
    a = v.assess("ES", walk(seed=2, start=900.0), {"ESH27.CME": {d: s[d]}}, {"ES": ours_of(s)})
    assert a["exact"] == 1.0 and a["status"] != "confirmed"
