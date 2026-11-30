"""Input validation, caps and the public-exposure surface."""
from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from mich_api.config import Settings
from mich_api.main import create_app
from . import world
from .conftest import run

S = world.S


def code(r):
    assert r.status_code == 422, (r.status_code, r.text)
    return r.json()["error"]["code"]


@pytest.mark.parametrize("h,expected", [
    ("", "missing_holdings"),
    ("AAA", "missing_weight"),
    ("AAA:abc", "invalid_number"),
    ("AAA:-5,ZZZ:105", "out_of_range"),
    ("AAA:0,ZZZ:100", "invalid_weight"),
    ("AAA:50,ZZZ:40", "weights_total"),
    ("AAA:101", "out_of_range"),
    ("AAA:50,AAA:50", "duplicate_holding"),
    ("aaa:50,aaa:50", "duplicate_holding"),
    ("A A:100", "invalid_symbol"),
    ("AAA';drop table:100", "invalid_symbol"),
    ("../../etc/passwd:100", "invalid_symbol"),
    ("1AAA:100", "invalid_symbol"),
    ("NOPE:100", "unknown_symbol"),
    ("AAA@2020-01-01:100", "unknown_symbol"),
    ("EEE:100", "bad_data"),  # negative adjusted prices
    ("BBB:100", None),  # fine: delisted during the period
])
def test_holdings_validation(client, h, expected):
    r = run(client, h)
    if expected is None:
        assert r.status_code == 200
    else:
        assert code(r) == expected


def test_too_many_holdings(client):
    ids = ",".join(f"S{i}:2" for i in range(51))
    r = run(client, ids)
    assert code(r) == "too_many_holdings" and r.json()["error"]["field"] == "h"
    # exactly 50 passes the cap check (and then fails on the unknown symbols, not on the count)
    assert code(run(client, ",".join(f"S{i}:2" for i in range(50)))) == "unknown_symbol"


@pytest.mark.parametrize("params,expected", [
    ({"a": "99"}, "out_of_range"), ({"a": "100000001"}, "out_of_range"), ({"a": "nan"}, "invalid_number"),
    ({"a": "1e5"}, "invalid_number"), ({"fee": "-1"}, "out_of_range"), ({"fee": "501"}, "out_of_range"),
    ({"slip": "abc"}, "invalid_number"), ({"fill": "midnight"}, "invalid_fill"), ({"s": "yolo"}, "invalid_strategy"),
    ({"s": "rebal", "freq": "W"}, "invalid_strategy_param"), ({"s": "hold", "freq": "Q"}, "unknown_parameter"),
    ({"nope": "1"}, "unknown_parameter"), ({"b": "NOPE"}, "unknown_symbol"), ({"b": "DDD"}, "benchmark_starts_late"),
    ({"p": "7Y"}, "invalid_period"),
])
def test_option_validation(client, params, expected):
    assert code(run(client, "AAA:100", **params)) == expected


@pytest.mark.parametrize("params,expected", [
    ({"from": "2024-13-01"}, "invalid_date"), ({"from": "yesterday"}, "invalid_date"), ({"from": "2015-12-31"}, "date_out_of_range"),
    ({"from": "2024-03-26"}, "date_out_of_range"), ({"to": "2030-01-01"}, "date_out_of_range"),
    ({"from": "2024-01-02", "to": "2024-01-02"}, "range_too_short"),
])
def test_date_validation(client, params, expected):
    base = {"h": "AAA:100", "from": "2024-01-02", "to": S[-1].isoformat()}
    assert code(client.get("/api/backtest", params={**base, **params})) == expected


def test_period_is_required_and_from_to_come_together(client):
    assert code(client.get("/api/backtest", params={"h": "AAA:100"})) == "missing_period"
    assert code(client.get("/api/backtest", params={"h": "AAA:100", "from": "2024-01-02"})) == "missing_period"


def test_holding_outside_the_period(client):
    # BBB stopped trading on session 29; a period that starts after that cannot hold it
    r = client.get("/api/backtest", params={"h": "BBB:100", "from": S[40].isoformat(), "to": S[59].isoformat()})
    assert code(r) == "holding_out_of_range"
    r = client.get("/api/backtest", params={"h": "DDD:100", "from": S[0].isoformat(), "to": S[10].isoformat()})  # not yet trading
    assert code(r) == "holding_out_of_range"


def test_duplicate_query_parameters_rejected(client):
    r = client.get("/api/backtest?h=AAA:100&h=ZZZ:100&p=Max")
    assert code(r) == "duplicate_parameter"


def test_error_shape_names_the_field(client):
    e = run(client, "AAA:100", a="5").json()["error"]
    assert e["field"] == "a" and e["code"] == "out_of_range" and isinstance(e["message"], str)


# -- exposure surface ---------------------------------------------------------------------------------------------

def test_only_read_endpoints_exist(client):
    routes = {(m, r.path) for r in client.app.routes if hasattr(r, "methods") for m in r.methods if r.path.startswith(("/api", "/healthz"))}
    assert {m for m, _ in routes} <= {"GET"}, routes
    assert {p for _, p in routes} == {"/healthz", "/api/meta", "/api/range", "/api/symbols", "/api/securities", "/api/backtest"}


@pytest.mark.parametrize("method", ["post", "put", "patch", "delete"])
def test_write_methods_are_refused(client, method):
    r = client.request(method.upper(), "/api/backtest", json={"h": "AAA:100"})
    assert r.status_code == 405 and r.json()["error"]["code"] == "method_not_allowed"


def test_no_docs_openapi_or_raw_data_routes(client):
    for path in ("/docs", "/redoc", "/openapi.json", "/api/bars", "/api/export", "/api/raw", "/api/universe"):
        assert client.get(path).status_code == 404


def test_responses_never_contain_per_session_prices_of_a_security(client):
    j = run(client, "AAA:100").json()
    assert set(j["series"]) == {"dates", "portfolio", "benchmark", "drawdown", "benchmark_drawdown"}  # portfolio values only


def test_query_string_length_cap(client):
    r = client.get("/api/symbols?q=a&" + "x=1&" * 2000)
    assert r.status_code == 414


def test_security_headers(client):
    r = client.get("/healthz")
    assert r.headers["x-content-type-options"] == "nosniff"


def test_healthz_is_cheap_and_unlimited(settings):
    cfg = Settings(**{**settings.__dict__, "light_rate_burst": 1, "light_rate_per_min": 1, "run_rate_burst": 1, "run_rate_per_min": 1})
    with TestClient(create_app(cfg)) as c:
        assert all(c.get("/healthz").status_code == 200 for _ in range(20))


# -- rate limit and compute cap ---------------------------------------------------------------------------------------

def tight(settings, **kw):
    return Settings(**{**settings.__dict__, **kw})


def test_rate_limit_per_cloudflare_ip(settings):
    cfg = tight(settings, run_rate_burst=3, run_rate_per_min=6)
    with TestClient(create_app(cfg)) as c:
        h = {"CF-Connecting-IP": "203.0.113.7"}
        ok = [c.get("/api/backtest", params={"h": "AAA:100", "p": "Max"}, headers=h).status_code for _ in range(3)]
        assert ok == [200, 200, 200]
        r = c.get("/api/backtest", params={"h": "AAA:100", "p": "Max"}, headers=h)
        assert r.status_code == 429 and int(r.headers["retry-after"]) >= 1 and r.json()["error"]["code"] == "rate_limited"
        assert r.json()["error"]["retry_after"] == int(r.headers["retry-after"])
        # another visitor has their own bucket
        assert c.get("/api/backtest", params={"h": "AAA:100", "p": "Max"}, headers={"CF-Connecting-IP": "198.51.100.9"}).status_code == 200
        # a made-up header value cannot be used to dodge the limit: it falls back to the socket address, which is shared here
        spoof = [c.get("/api/backtest", params={"h": "AAA:100", "p": "Max"}, headers={"CF-Connecting-IP": f"not-an-ip-{i}"}).status_code
                 for i in range(5)]
        assert spoof.count(429) >= 1


def test_ipv6_clients_are_keyed_too(settings):
    cfg = tight(settings, run_rate_burst=1, run_rate_per_min=1)
    with TestClient(create_app(cfg)) as c:
        h = {"CF-Connecting-IP": "2001:db8::1"}
        assert c.get("/api/backtest", params={"h": "AAA:100", "p": "Max"}, headers=h).status_code == 200
        assert c.get("/api/backtest", params={"h": "AAA:100", "p": "Max"}, headers=h).status_code == 429


def test_compute_cap_returns_504_not_a_hang(settings):
    cfg = tight(settings, compute_timeout_s=0.0)
    with TestClient(create_app(cfg)) as c:
        r = c.get("/api/backtest", params={"h": "AAA:100", "p": "Max", "a": "7777"})
        assert r.status_code == 504 and r.json()["error"]["code"] == "timeout"


def test_busy_when_all_slots_taken(settings):
    cfg = tight(settings, max_concurrent_runs=1, busy_wait_s=0.05)
    with TestClient(create_app(cfg)) as c:
        c.app.state.runtime["slots"].acquire()  # another run is in flight
        r = c.get("/api/backtest", params={"h": "AAA:100", "p": "Max"})
        assert r.status_code == 503 and r.json()["error"]["code"] == "busy" and r.headers["retry-after"] == "5"
        c.app.state.runtime["slots"].release()
        assert c.get("/api/backtest", params={"h": "AAA:100", "p": "Max"}).status_code == 200


def test_token_bucket_refills_over_time():
    from mich_api.ratelimit import RateLimiter
    t = [0.0]
    rl = RateLimiter(2, 60, clock=lambda: t[0])
    assert [rl.check("a"), rl.check("a")] == [0, 0] and rl.check("a") == 1
    t[0] = 1.0
    assert rl.check("a") == 0  # one token per second
    assert rl.check("b") == 0  # separate bucket
