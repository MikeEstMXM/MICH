"""bars + CFTC -> the document: every symbol in, flags, ordering, deterministic output."""
import json

import pytest

from mich_futures import build, definitions as d


def make_bars(n=80, start=100.0, step=0.5, vol=1000.0, last="2026-12-22"):
    """n sessions ending on `last` (one per day, weekends ignored - only the order matters here)."""
    from datetime import date, timedelta
    end = date.fromisoformat(last)
    ds = [(end - timedelta(days=n - 1 - i)).isoformat() for i in range(n)]
    return {x: (start + i * step, start + i * step + 1, start + i * step - 1, start + i * step, vol) for i, x in enumerate(ds)}


def bars_for(symbols, **kw):
    return {s: make_bars(**kw) for s in symbols}


def test_every_symbol_in_the_bars_is_in_the_document_even_unknown_ones():
    doc = build.build(bars_for(["ES", "MES", "NEWCODE"]), [])
    by = {m["symbol"]: m for m in doc["markets"]}
    assert set(by) == {"ES", "MES", "NEWCODE"}
    assert by["NEWCODE"]["name"] == "NEWCODE" and by["NEWCODE"]["identified"] is False and by["NEWCODE"]["positioning"] is None
    assert by["MES"]["main"] == "ES" and by["MES"]["relation"] == "micro" and by["ES"]["headline"] and not by["MES"]["headline"]


def test_market_fields():
    m = build.build(bars_for(["ES"]), [])["markets"][0]
    assert {"symbol", "name", "group", "subgroup", "etf", "headline", "main", "relation", "identified", "identity_basis", "last_date",
            "last_close", "bars", "moves", "trend", "flags", "chart", "positioning"} <= set(m)
    assert m["name"] == "S&P 500" and m["etf"] == "SPY" and m["last_date"] == "2026-12-22" and m["trend"] == "up"
    assert m["chart"]["dates"][-1] == "2026-12-22" and len(m["chart"]["dates"]) == len(m["chart"]["close"]) == 80


def test_chart_holds_at_most_a_year():
    m = build.build(bars_for(["ES"], n=400), [])["markets"][0]
    assert len(m["chart"]["close"]) == 252 and m["bars"] == 400


def test_stale_market_has_no_trend():
    b = bars_for(["ES"])
    ds = sorted(b["ES"])
    flat = b["ES"][ds[-4]]
    for x in ds[-3:]:
        b["ES"][x] = flat
    m = build.build(b, [])["markets"][0]
    assert m["flags"]["stale"] and m["trend"] is None and m["moves"]["d1"] == 0.0


def test_ended_market_has_no_trend_and_no_moves():
    b = bars_for(["ES"])
    b["JB"] = make_bars(n=31, last="2026-02-06")
    by = {m["symbol"]: m for m in build.build(b, [])["markets"]}
    assert by["JB"]["flags"]["ended"] and by["JB"]["trend"] is None and by["JB"]["moves"] == {"d1": None, "d5": None, "d21": None}
    assert by["JB"]["last_date"] == "2026-02-06"


def test_headline_first_in_plan_order_then_groups_with_variants_after_their_main():
    syms = ["MES", "ZC", "XC", "BTC", "ES", "CL", "NQ", "FDAX", "FDXM", "ZZNEW"]
    order = [m["symbol"] for m in build.build(bars_for(syms), [])["markets"]]
    assert order[:4] == ["ES", "NQ", "CL", "BTC"]                      # headline, plan order
    assert order.index("ZC") + 1 == order.index("XC")
    assert order.index("FDAX") + 1 == order.index("FDXM")
    assert order[-1] == "ZZNEW"                                         # unidentified sorts last


def test_positioning_attached_by_code_and_participant():
    from datetime import date, timedelta
    rows = []
    for i in range(160):
        rows.append((d.TFF, "Asset Manager", "13874A", (date(2023, 1, 3) + timedelta(weeks=i)).isoformat(), 1000.0, 600.0 + i, 300.0))
    rows.append((d.TFF, "Asset Manager", "209742", "2026-12-15", 100.0, 10.0, 50.0))        # NQ, only one report
    doc = build.build(bars_for(["ES", "NQ", "RTY"]), rows)
    by = {m["symbol"]: m for m in doc["markets"]}
    p = by["ES"]["positioning"]
    assert p["code"] == "13874A" and p["participant"] == "Asset Manager" and p["dataset"] == d.TFF and p["side"] == "long"
    assert by["NQ"]["positioning"]["net_pct"] == -40.0 and by["NQ"]["positioning"]["percentile"] is None
    assert by["RTY"]["positioning"] is None                                                   # no rows for its code
    assert doc["positioning_as_of"] is not None


def test_summary_is_unavailable_until_all_inputs_have_a_trend():
    doc = build.build(bars_for(["ES", "NQ"]), [])
    assert doc["summary"]["state"] == "unavailable" and "YM" in doc["summary"]["missing"]
    full = build.build(bars_for(["ES", "NQ", "YM", "RTY", "HG", "ZN", "US", "GC", "DX", "VX"]), [])
    assert full["summary"]["state"] in {"risk", "safety", "mixed"} and full["summary"]["inputs"]["HG"] == "up"


def test_document_is_deterministic_and_json_safe():
    a = build.build(bars_for(["ES", "NQ"]), [])
    b = build.build(bars_for(["NQ", "ES"]), [])
    assert build.dumps(a) == build.dumps(b) and a["version"] == b["version"]
    json.loads(build.dumps(a))
    assert a["as_of"] == "2026-12-22" and [h["symbol"] for h in a["headline"]][:2] == ["ES", "NQ"]


def test_no_bars_raises():
    with pytest.raises(ValueError):
        build.build({}, [])


def test_a_vendor_spike_bar_is_left_out_of_every_number():
    b = bars_for(["ES"])
    ds = sorted(b["ES"])
    spike = ds[-30]
    o, h, l, c, v = b["ES"][spike]
    b["ES"][spike] = (o * 14, h * 14, l * 14, c * 14, v)
    m = build.build(b, [])["markets"][0]
    assert m["flags"]["bad_bars"] == [spike] and spike not in m["chart"]["dates"] and m["bars"] == 79
    assert m["trend"] == "up" and max(m["chart"]["close"]) < 200


def test_positioning_that_stopped_reporting_is_flagged():
    from datetime import date, timedelta
    rows = [(d.TFF, "Asset Manager", "13874A", (date(2026, 12, 21) - timedelta(weeks=i)).isoformat(), 1000.0, 600.0, 300.0) for i in range(5)]
    rows += [(d.TFF, "Asset Manager", "209742", "2026-11-10", 1000.0, 600.0, 300.0)]        # NQ last reported 41 days earlier
    by = {m["symbol"]: m for m in build.build(bars_for(["ES", "NQ"]), rows)["markets"]}
    assert by["ES"]["positioning"]["stale"] is False and by["NQ"]["positioning"]["stale"] is True


def test_small_prices_keep_their_precision():
    b = {"KRW": {k: tuple(x * 0.00069 / 100 for x in v[:4]) + (v[4],) for k, v in make_bars().items()}}
    m = build.build(b, [])["markets"][0]
    assert m["chart"]["close"][0] == pytest.approx(0.00069, rel=1e-6) and len(set(m["chart"]["close"])) > 50
