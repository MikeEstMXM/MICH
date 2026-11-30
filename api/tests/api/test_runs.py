"""Runs through the real HTTP layer and real Parquet files (synthetic ones, see world.py)."""
from __future__ import annotations

import pytest

from . import world
from .conftest import run

S = world.S


def iso(i):
    return S[i].isoformat()


def test_single_symbol_hold_equals_adjusted_close_ratio(client):
    # adjusted close: 90 on session 0 (=(100+0)*0.9), 159 on session 59. 10,000 -> 10,000 * 159/90
    j = run(client, "AAA:100", b="QQQ").json()
    assert j["stats"]["portfolio"]["end_value"] == pytest.approx(10_000 * 159 / 90, abs=0.01)
    assert j["stats"]["portfolio"]["total_return"] == pytest.approx(159 / 90 - 1, abs=1e-5)
    assert j["stats"]["benchmark"]["end_value"] == pytest.approx(10_000 * 1.01 ** 59, abs=0.05)
    h = j["holdings"][0]
    assert "raw_start_price" not in h and "raw_end_price" not in h  # no unadjusted prices in responses
    assert j["series"]["dates"][0] == iso(0) and j["series"]["dates"][-1] == iso(59) and len(j["series"]["portfolio"]) == 60


def test_response_shape(client):
    j = run(client, "AAA:60,ZZZ:40").json()
    assert set(j) >= {"params", "range", "series", "stats", "holdings", "events", "benchmark_events", "assumptions", "meta", "costs"}
    assert j["range"] == {"from": iso(0), "to": iso(59), "sessions": 60}
    assert [h["weight"] for h in j["holdings"]] == [60, 40]
    assert sum(h["contribution_pp"] for h in j["holdings"]) == pytest.approx(
        (j["stats"]["portfolio"]["end_value"] / 10_000 - 1) * 100, abs=0.01)
    assert any("0%" in a and "Sharpe" in a for a in j["assumptions"])


def test_delisted_holding_is_liquidated_at_its_last_trade_not_after_the_flat_tail(client):
    # BBB: last real trade session 29 at 20 - 0.2*29 = 14.2; the zero-volume tail bars must be ignored
    j = run(client, "BBB:50,ZZZ:50", fill="close").json()
    ev = [e for e in j["events"] if e["kind"] == "delisting"]
    assert len(ev) == 1 and ev[0]["symbol"] == "BBB" and ev[0]["date"] == iso(29) and ev[0]["last_trade"] == iso(29)
    assert ev[0]["price"] == pytest.approx(14.2) and ev[0]["delist_date"] == "2024-02-20"
    b = next(h for h in j["holdings"] if h["symbol"] == "BBB")
    assert b["delisted"] and b["last_trade"] == iso(29) and b["end_value"] == 0
    assert b["pnl"] == pytest.approx(5_000 * (14.2 / 20.0 - 1), abs=0.01)  # 250 sh bought at 20, sold at 14.2: -1,450


def test_reused_ticker_needs_a_choice_unless_the_period_decides(client):
    r = run(client, "CCC:100")  # whole period covers both companies
    assert r.status_code == 422 and r.json()["error"]["code"] == "ambiguous_symbol"
    assert set(r.json()["error"]["options"]) == {"CCC@2024-01-02", "CCC@2024-02-27"}
    # a period that only touches the second company resolves by itself
    j = client.get("/api/backtest", params={"h": "CCC:100", "from": iso(45), "to": iso(59), "fill": "close", "slip": "0"}).json()
    assert j["params"]["holdings"][0]["id"] == "CCC@2024-02-27" and j["stats"]["portfolio"]["end_value"] == pytest.approx(
        10_000 * 119 / 105, abs=0.01)  # 100 + (59 - 40) over 100 + (45 - 40)
    # explicit ids always work, and the first company never sees the second one's prices
    j = run(client, "CCC@2024-01-02:100", **{"to": iso(30)}).json()
    assert j["events"][0]["kind"] == "delisting" and j["events"][0]["date"] == iso(19)
    assert j["stats"]["portfolio"]["end_value"] == pytest.approx(10_000 * 11.9 / 10.0, abs=0.01)


def test_gap_and_late_start_are_flagged(client):
    j = run(client, "DDD:50,AAA:50").json()
    kinds = {e["kind"]: e for e in j["events"]}
    assert kinds["late_start"]["date"] == iso(20)
    assert kinds["data_gap"]["date"] == iso(35) and kinds["data_gap"]["sessions"] == 1
    d = next(h for h in j["holdings"] if h["symbol"] == "DDD")
    assert d["starts_later"] is True and d["first_trade"] == iso(20)


@pytest.mark.parametrize("params", [{"s": "hold"}, {"s": "rebal", "freq": "Q"}, {"s": "rebal", "freq": "M", "fill": "open"}])
def test_strategies_run(client, params):
    assert run(client, "AAA:50,ZZZ:50", **params).status_code == 200


def test_period_presets_resolve_against_the_last_session_with_data_not_the_calendar(client):
    r = client.get("/api/range", params={"p": "Max"}).json()
    assert r == {"from": iso(0), "to": iso(59), "sessions": 60}  # the calendar's 10 future sessions are not offered
    assert client.get("/api/range", params={"p": "1M"}).json()["to"] == iso(59)
    assert client.get("/api/range", params={"p": "YTD"}).json()["from"] == iso(0)
    j = client.get("/api/backtest", params={"h": "AAA:100", "p": "1M"}).json()
    assert j["params"]["period"] == "1M" and j["range"]["to"] == iso(59) and j["range"]["from"] > iso(0)


def test_dates_snap_to_sessions(client):
    r = client.get("/api/range", params={"from": "2024-01-06", "to": "2024-01-14"}).json()  # Sat .. Sun
    assert r == {"from": "2024-01-08", "to": "2024-01-12", "sessions": 5}


def test_meta_and_strategies_are_described_for_the_ui(client):
    m = client.get("/api/meta").json()
    assert m["first_session"] == iso(0) and m["last_session"] == iso(59) and m["limits"]["max_holdings"] == 50
    keys = {s["key"]: s for s in m["strategies"]}
    assert keys["rebal"]["params"][0]["choices"][1] == {"value": "Q", "label": "Quarterly"}


def test_identical_requests_are_served_from_cache(client):
    a, b = run(client, "AAA:100", a="12345"), run(client, "AAA:100", a="12345")
    assert a.json() == b.json()


def test_cache_hits_echo_the_current_request_not_the_cached_one(client):
    a = client.get("/api/backtest", params={"h": "AAA:50,ZZZ:50", "p": "Max", "a": "4321", "slip": "0"}).json()
    b = client.get("/api/backtest", params={"h": "ZZZ:50,AAA:50", "from": iso(0), "to": iso(59), "a": "4321", "slip": "0"}).json()
    assert a["params"]["period"] == "Max" and b["params"]["period"] is None
    assert [h["symbol"] for h in a["params"]["holdings"]] == ["AAA", "ZZZ"]
    assert [h["symbol"] for h in b["params"]["holdings"]] == ["ZZZ", "AAA"]
    assert a["series"] == b["series"]  # same numbers


def test_close_fill_refused_for_strategies_that_react_to_prices(client):
    from mich_engine import Strategy, register
    from mich_engine.strategy import REGISTRY

    @register
    class Reactive(Strategy):
        key, label = "test_reactive", "Reactive"

        def on_day(self, ctx):
            return []

    try:
        r = run(client, "AAA:100", s="test_reactive", fill="close")
        assert r.status_code == 422 and r.json()["error"]["code"] == "fill_not_allowed"
        assert client.get("/api/backtest", params={"h": "AAA:100", "p": "Max", "s": "test_reactive", "fill": "open"}).status_code == 200
    finally:
        REGISTRY.pop("test_reactive")
