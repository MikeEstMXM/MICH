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
    # the only writers are the private paper-trading commands and the composer's (Access JWT + owner email on every call,
    # see test_paper_api.py and test_composer_api.py)
    assert {(m, p) for m, p in routes if m != "GET"} == {("POST", "/api/options/paper/start"), ("POST", "/api/options/paper/stop"),
                                                          ("POST", "/api/options/paper/reinit"), ("POST", "/api/options/preview"),
                                                          ("POST", "/api/options/run"), ("POST", "/api/options/strategies"),
                                                          ("DELETE", "/api/options/strategies/{sid}")}, routes
    assert {p for _, p in routes} == {"/healthz", "/api/meta", "/api/range", "/api/symbols", "/api/securities", "/api/backtest",
                                           "/api/options/meta", "/api/options/result", "/api/options/futures", "/api/options/futures/closes", "/api/options/futures/{symbol}", "/api/options/futures/{symbol}/front",
                                           "/api/options/paper",
                                           "/api/options/paper/start", "/api/options/paper/stop", "/api/options/paper/reinit",
                                           "/api/options/templates", "/api/options/preview", "/api/options/run", "/api/options/run/{job_id}",
                                           "/api/options/strategies", "/api/options/strategies/{sid}"}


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


@pytest.mark.parametrize("params,expected", [
    ({"a": "\u0661\u0660\u0660\u0660\u0660"}, "invalid_number"),  # Arabic-Indic digits
    ({"fee": "0\n"}, "invalid_number"),
    ({"b": "\u0131BM"}, "invalid_symbol"),  # dotless i would upper-case into IBM
])
def test_non_ascii_and_trailing_junk_rejected(client, params, expected):
    assert code(run(client, "AAA:100", **params)) == expected


def test_weight_with_plus_sign_or_unicode_rejected(client):
    assert code(run(client, "AAA:+100")) == "invalid_number"
    assert code(run(client, "AAA:\u0661\u0660\u0660")) == "invalid_number"


@pytest.mark.parametrize("url", ["/api/symbols?q=A&q=B", "/api/range?p=1Y&p=3M", "/api/securities?ids=AAA&ids=ZZZ"])
def test_repeated_parameters_rejected_everywhere(client, url):
    r = client.get(url)
    assert r.status_code == 422 and r.json()["error"]["code"] == "duplicate_parameter"


def test_no_trailing_slash_redirects(client):
    r = client.get("/api/meta/", follow_redirects=False, headers={"Host": "evil.example"})
    assert r.status_code == 404


def test_one_run_computing_per_visitor(settings):
    cfg = tight(settings)
    with TestClient(create_app(cfg)) as c:
        c.app.state.runtime["service"]  # started
        from mich_api import main as m  # noqa: F401
        # take the visitor's single in-flight slot by calling the guard through a slow request would race; assert on the unit instead
    from mich_api.ratelimit import InFlight
    f = InFlight(1)
    assert f.enter("a") and not f.enter("a") and f.enter("b")
    f.leave("a")
    assert f.enter("a")


def test_global_run_limit_protects_the_whole_site(settings):
    cfg = tight(settings, global_run_burst=2, global_run_per_min=60)
    with TestClient(create_app(cfg)) as c:
        codes = [c.get("/api/backtest", params={"h": "AAA:100", "p": "Max", "a": str(1000 + i)},
                       headers={"CF-Connecting-IP": f"198.51.100.{i + 1}"}).status_code for i in range(4)]
        assert codes[:2] == [200, 200] and codes[2] == 503
        r = c.get("/api/backtest", params={"h": "AAA:100", "p": "Max", "a": "999"}, headers={"CF-Connecting-IP": "198.51.100.77"})
        assert r.status_code == 503 and int(r.headers["retry-after"]) >= 1
        # a repeat of an already computed run is served from the cache and does not need a fresh computation
        assert c.get("/api/backtest", params={"h": "AAA:100", "p": "Max", "a": "1000"}, headers={"CF-Connecting-IP": "198.51.100.90"}).status_code == 200


def test_cached_runs_do_not_wait_for_a_compute_slot(settings):
    cfg = tight(settings, max_concurrent_runs=1, busy_wait_s=0.05)
    with TestClient(create_app(cfg)) as c:
        assert c.get("/api/backtest", params={"h": "AAA:100", "p": "Max", "a": "5000"}).status_code == 200
        c.app.state.runtime["slots"].acquire()
        try:
            assert c.get("/api/backtest", params={"h": "AAA:100", "p": "Max", "a": "5000"}).status_code == 200  # cache hit
            assert c.get("/api/backtest", params={"h": "AAA:100", "p": "Max", "a": "5001"}).status_code == 503  # needs a slot
        finally:
            c.app.state.runtime["slots"].release()


def test_equivalent_ip_spellings_share_one_bucket():
    from mich_api.ratelimit import client_ip
    same = ["198.51.100.5", " 198.51.100.5 ", "::ffff:198.51.100.5"]
    assert len({client_ip({"cf-connecting-ip": v}, "x") for v in same}) == 1
    v6 = ["2001:db8:1:2::1", "2001:DB8:1:2:ffff:ffff:ffff:ffff", "2001:db8:1:2::9%eth0", "2001:0db8:0001:0002:0:0:0:5"]
    assert len({client_ip({"cf-connecting-ip": v}, "x") for v in v6}) == 1  # one /64 = one visitor
    assert client_ip({"cf-connecting-ip": "2001:db8:1:3::1"}, "x") != client_ip({"cf-connecting-ip": "2001:db8:1:2::1"}, "x")
    assert client_ip({"cf-connecting-ip": "not-an-ip"}, "10.0.0.1") == "10.0.0.1"


def test_a_flood_of_new_visitors_cannot_reset_limited_ones():
    from mich_api.ratelimit import RateLimiter
    t = [0.0]
    rl = RateLimiter(1, 1, clock=lambda: t[0])
    rl.MAX_KEYS = 100
    assert rl.check("victim") == 0 and rl.check("victim") > 0  # limited
    for i in range(500):
        rl.check(f"flood-{i}")
    assert rl.check("victim") > 0  # still limited
    assert len(rl._b) <= 101


def test_search_results_are_cached_and_stable(client):
    a = client.get("/api/symbols", params={"q": "AAA"}).json()
    b = client.get("/api/symbols", params={"q": "aaa"}).json()
    assert a == b
