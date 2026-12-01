"""Index membership (S&P 500) through the real HTTP layer, on the synthetic world (see world.build_index)."""
from __future__ import annotations

import dataclasses

import pytest
from fastapi.testclient import TestClient

from mich_api.main import create_app
from . import world
from .conftest import run

S = world.S


def iso(i):
    return S[i].isoformat()


def events(j, kind):
    return [(e["date"], e["id"]) for e in j["events"] if e["kind"] == kind]


def test_meta_lists_the_loaded_indexes(client):
    m = client.get("/api/meta").json()
    assert m["indexes"] == [{"id": "sp500", "label": "S&P 500", "as_of": "2024-03-28", "through": iso(59)}]


def test_securities_carry_their_membership_ranges(client):
    j = client.get("/api/symbols", params={"q": "AAA"}).json()
    aaa = next(r for r in j["results"] if r["id"] == "AAA")
    assert aaa["indexes"] == {"sp500": [[iso(0), iso(44)]]}  # clipped to the life: bars start on session 0, not 1990
    d = client.get("/api/securities", params={"ids": "DDD,ZZZ,BBB"}).json()["results"]
    assert d[0]["matches"][0]["indexes"] == {"sp500": [[iso(25), None]]}  # still a member: open end
    assert d[1]["matches"][0]["indexes"] == {} and d[2]["matches"][0]["indexes"] == {}  # never; asof-only rows are ignored


def test_reused_ticker_is_only_a_member_in_the_life_that_was(client):
    first, second = (m for m in client.get("/api/securities", params={"ids": "CCC"}).json()["results"][0]["matches"])
    assert first["indexes"] == {} and second["indexes"] == {"sp500": [[iso(45), None]]}


def test_run_limited_to_members_buys_only_members_and_says_so(client):
    j = run(client, "AAA:50,ZZZ:50", u="sp500").json()
    h = {x["id"]: x for x in j["holdings"]}
    assert h["AAA"]["index_sessions"] == 45 and h["ZZZ"]["index_sessions"] == 0
    assert h["ZZZ"]["end_value"] == 0 and h["ZZZ"]["pnl"] == 0 and h["AAA"]["end_value"] > 0
    assert events(j, "order_rejected") == [(iso(0), "ZZZ")]
    assert j["params"]["universe"] == "sp500"
    assert any("Limited to S&P 500 members" in a for a in j["assumptions"])
    assert j["stats"]["benchmark"]["end_value"] == pytest.approx(10_000 * 1.01 ** 59, abs=0.05)  # benchmark is not limited
    free = run(client, "AAA:50,ZZZ:50").json()
    assert free["params"]["universe"] is None and "index_sessions" not in free["holdings"][0]
    assert free["stats"]["portfolio"]["end_value"] != j["stats"]["portfolio"]["end_value"]  # not served from the other's cache


def test_a_name_that_joins_later_is_bought_at_the_open_after_the_day_it_joins(client):
    # DDD trades from session 20 but joins the index on session 25: decided at that close, filled at the open of session 26
    before = run(client, "AAA:50,DDD:50", u="sp500", fill="open", to=iso(25)).json()
    after = run(client, "AAA:50,DDD:50", u="sp500", fill="open", to=iso(27)).json()
    assert {h["id"]: h["end_value"] for h in before["holdings"]}["DDD"] == 0
    assert {h["id"]: h["end_value"] for h in after["holdings"]}["DDD"] > 0
    full = run(client, "AAA:50,DDD:50", u="sp500", fill="open").json()
    assert {h["id"]: h for h in full["holdings"]}["DDD"]["index_sessions"] == 60 - 25


def test_unknown_or_malformed_universe_is_a_422_naming_u(client):
    for bad in ("nasdaq100", "SP500", "sp 500", "x" * 17, ""):
        r = run(client, "AAA:100", u=bad)
        assert r.status_code == 422 and r.json()["error"]["field"] == "u", bad
    assert "sp500" in run(client, "AAA:100", u="nasdaq100").json()["error"]["message"]


def test_without_an_index_file_the_feature_is_off_and_nothing_else_changes(settings, tmp_path):
    off = dataclasses.replace(settings, index_dir=tmp_path / "missing")
    with TestClient(create_app(off)) as c:
        assert c.get("/api/meta").json()["indexes"] == []
        r = run(c, "AAA:100", u="sp500")
        assert r.status_code == 422 and r.json()["error"]["field"] == "u" and "none loaded" in r.json()["error"]["message"]
        assert run(c, "AAA:100").status_code == 200
        assert c.get("/api/securities", params={"ids": "AAA"}).json()["results"][0]["matches"][0]["indexes"] == {}


def test_u_is_a_reserved_name_and_a_duplicate_is_rejected(client):
    r = client.get("/api/backtest", params=[("h", "AAA:100"), ("p", "Max"), ("u", "sp500"), ("u", "sp500")])
    assert r.status_code == 422 and r.json()["error"]["code"] == "duplicate_parameter"
