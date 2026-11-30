import gzip
import json
import logging

import pytest
import requests

from mich_bars import client as C
from mich_bars import config

KEY, SECRET = "PKTESTKEYID123456", "s3cr3t-value-abcdef0123456789"
ENV = {"ALPACA_API_KEY_ID": KEY, "ALPACA_API_SECRET": SECRET, "ALPACA_BASE_URL": "https://paper.example", "ALPACA_DATA_URL": "https://data.example"}


class FakeResp:
    def __init__(self, status=200, body=None, headers=None):
        self.status_code, self._body, self.headers = status, body if body is not None else {}, headers or {}
        self.text = json.dumps(self._body)

    def json(self):
        return self._body


class FakeSession:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def get(self, url, params=None, headers=None, timeout=None):
        self.calls.append({"url": url, "params": dict(params or {}), "headers": dict(headers or {})})
        r = self.responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class Clock:
    def __init__(self):
        self.t = 0.0
        self.slept = []

    def now(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


def make(tmp_path, responses, **kw):
    clk = Clock()
    lim = C.RateLimiter(kw.pop("max_calls", 150), 60.0, clock=clk.now, sleep=clk.sleep)
    cl = C.AlpacaClient(ENV, source="t", cache=C.ResponseCache(tmp_path), limiter=lim, session=FakeSession(responses), sleep=clk.sleep, **kw)
    return cl, clk


# ---- rate limiter ---------------------------------------------------------------------------------------------
def test_limiter_allows_burst_then_waits_for_window():
    clk = Clock()
    lim = C.RateLimiter(3, 60.0, clock=clk.now, sleep=clk.sleep)
    for _ in range(3):
        assert lim.acquire() == 0
    assert clk.slept == []
    lim.acquire()  # 4th must wait for the first stamp to age out
    assert clk.slept == [60.0]


def test_limiter_never_exceeds_max_in_any_window():
    clk = Clock()
    lim = C.RateLimiter(5, 10.0, clock=clk.now, sleep=clk.sleep)
    stamps = []
    for _ in range(23):
        lim.acquire()
        stamps.append(clk.t)
    for i, s in enumerate(stamps):
        assert sum(1 for x in stamps if s <= x < s + 10.0) <= 5


def test_limiter_pause_blocks_next_call():
    clk = Clock()
    lim = C.RateLimiter(100, 60.0, clock=clk.now, sleep=clk.sleep)
    lim.pause(7)
    lim.acquire()
    assert clk.slept == [7]


# ---- retry / cache --------------------------------------------------------------------------------------------
def test_429_honours_retry_after_then_succeeds(tmp_path):
    cl, clk = make(tmp_path, [FakeResp(429, {}, {"Retry-After": "12"}), FakeResp(200, {"ok": 1})])
    r = cl.get("/v2/x")
    assert r.status == 200 and 12 in clk.slept and cl.stats["429"] == 1


def test_5xx_and_connection_errors_retry_and_give_up(tmp_path):
    cl, _ = make(tmp_path, [FakeResp(503), requests.ConnectionError("boom"), FakeResp(200, {"a": 1})])
    assert cl.get("/v2/x").body == {"a": 1}
    cl2, _ = make(tmp_path / "b", [FakeResp(500)] * 3, retries=3)
    with pytest.raises(C.AlpacaError):
        cl2.get("/v2/x")


def test_cache_hit_skips_network_and_429_is_not_cached(tmp_path):
    cl, _ = make(tmp_path, [FakeResp(429, {}, {"Retry-After": "1"}), FakeResp(200, {"v": 1})])
    cl.get("/v2/x", {"a": 1})
    sess2 = FakeSession([])
    cl._session = sess2
    r = cl.get("/v2/x", {"a": 1})
    assert r.from_cache and r.body == {"v": 1} and sess2.calls == []
    assert cl.stats["cache_hits"] == 1


def test_errors_only_cached_when_asked(tmp_path):
    cl, _ = make(tmp_path, [FakeResp(403, {"message": "nope"})])
    assert cl.get("/v2/x").status == 403
    assert cl.cache.read("t", C.request_key("GET", "data:/v2/x", {})) is None
    cl, _ = make(tmp_path, [FakeResp(403, {"message": "nope"})], cache_errors=True)
    cl.get("/v2/x")
    assert cl.cache.read("t", C.request_key("GET", "data:/v2/x", {}))["status"] == 403


def test_key_order_and_none_params_do_not_change_cache_key(tmp_path):
    cl, _ = make(tmp_path, [FakeResp(200, {"v": 1})])
    cl.get("/v2/x", {"a": 1, "b": 2, "asof": None})
    cl._session = FakeSession([])
    assert cl.get("/v2/x", {"b": 2, "a": 1}).from_cache


# ---- secrets never leak ---------------------------------------------------------------------------------------
def test_keys_only_in_headers_never_in_url_cache_repr_or_errors(tmp_path, caplog):
    caplog.set_level(logging.DEBUG)
    cl, _ = make(tmp_path, [FakeResp(200, {"bars": {}}), requests.ConnectionError(f"failed {KEY} {SECRET}")] + [requests.ConnectionError(f"failed {KEY} {SECRET}")] * 5, retries=2)
    cl.get("/v2/stocks/bars", {"symbols": "AAPL"})
    call = cl._session.calls[0]
    assert call["headers"]["APCA-API-KEY-ID"] == KEY
    assert KEY not in call["url"] and all(KEY not in str(v) and SECRET not in str(v) for v in call["params"].values())
    with pytest.raises(C.AlpacaError) as ei:
        cl.get("/v2/other")
    assert KEY not in str(ei.value) and SECRET not in str(ei.value)
    assert KEY not in repr(cl) and SECRET not in repr(cl) and KEY not in caplog.text
    for f in tmp_path.rglob("*.json.gz"):
        raw = gzip.open(f, "rt").read()
        assert KEY not in raw and SECRET not in raw


def test_redact():
    assert C.redact(f"a {KEY} b {SECRET}", [KEY, SECRET]) == "a *** b ***"


def test_env_loader_reports_missing_names_not_values(tmp_path):
    p = tmp_path / "alpaca.env"
    p.write_text(f"ALPACA_API_KEY_ID={KEY}\nALPACA_API_SECRET='{SECRET}'\n# c\nexport ALPACA_BASE_URL=https://b\n")
    with pytest.raises(KeyError) as ei:
        config.load_alpaca_env(p)
    assert "ALPACA_DATA_URL" in str(ei.value) and KEY not in str(ei.value) and SECRET not in str(ei.value)
    p.write_text(p.read_text() + "ALPACA_DATA_URL=https://d\n")
    env = config.load_alpaca_env(p)
    assert env["ALPACA_API_SECRET"] == SECRET and env["ALPACA_BASE_URL"] == "https://b"


# ---- pagination merge -----------------------------------------------------------------------------------------
def bar(t, c=1.0):
    return {"t": t, "o": c, "h": c, "l": c, "c": c, "v": 10, "n": 1, "vw": c}


def test_pagination_follows_token_and_merges_symbol_split_across_pages(tmp_path):
    p1 = {"bars": {"A": [bar("2020-01-02T05:00:00Z"), bar("2020-01-03T05:00:00Z")], "B": [bar("2020-01-02T05:00:00Z")]}, "next_page_token": "tok1"}
    p2 = {"bars": {"B": [bar("2020-01-03T05:00:00Z"), bar("2020-01-03T05:00:00Z")], "C": [bar("2020-01-02T05:00:00Z")]}, "next_page_token": None}
    cl, _ = make(tmp_path, [FakeResp(200, p1), FakeResp(200, p2)])
    res = cl.get_bars(["A", "B", "C"], "2020-01-01", "2020-02-01")
    assert res.pages == 2 and res.symbols_per_page == [2, 2]
    assert {s: len(v) for s, v in res.bars.items()} == {"A": 2, "B": 2, "C": 1}  # exact repeat dropped
    assert cl._session.calls[1]["params"]["page_token"] == "tok1" and "page_token" not in cl._session.calls[0]["params"]
    assert cl._session.calls[0]["params"]["symbols"] == "A,B,C" and cl._session.calls[0]["params"]["feed"] == "sip"
    cl._session = FakeSession([])
    assert cl.get_bars(["A", "B", "C"], "2020-01-01", "2020-02-01").cached_pages == 2  # second run is free


def test_non_200_page_raises_without_leaking(tmp_path):
    cl, _ = make(tmp_path, [FakeResp(422, {"message": "bad"})])
    with pytest.raises(C.AlpacaError) as ei:
        cl.get_bars(["A"], "2020-01-01")
    assert ei.value.status == 422


# ---- timestamps -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("t,d", [("2016-01-04T05:00:00Z", "2016-01-04"), ("2016-07-01T04:00:00Z", "2016-07-01"), ("2024-06-10T04:00:00Z", "2024-06-10")])
def test_session_date_for_winter_and_summer_bars(t, d):
    assert str(C.session_date(t)) == d


def test_429_without_retry_after_backs_off_exponentially(tmp_path):
    cl, clk = make(tmp_path, [FakeResp(429), FakeResp(429), FakeResp(200, {"ok": 1})])
    assert cl.get("/v2/x").status == 200
    assert clk.slept == [1.0, 2.0] and cl.stats["429"] == 2


def test_limiter_never_exceeds_max_per_window_under_threads():
    """Real clock, 4 threads: no window of `period` seconds may contain more than `max_calls` acquisitions."""
    import threading
    import time
    lim = C.RateLimiter(10, 0.3)
    lock, stamps = threading.Lock(), []

    def work():
        for _ in range(10):
            lim.acquire()
            with lock:
                stamps.append(time.monotonic())

    ts = [threading.Thread(target=work) for _ in range(4)]
    [x.start() for x in ts]
    [x.join() for x in ts]
    stamps.sort()
    assert len(stamps) == 40
    for i, s0 in enumerate(stamps):
        assert sum(1 for x in stamps[i:] if x < s0 + 0.3 - 0.005) <= 10  # 5 ms tolerance for clock granularity


def test_retry_after_is_capped_and_garbage_falls_back(tmp_path):
    cl, clk = make(tmp_path, [FakeResp(429, {}, {"Retry-After": "99999"}), FakeResp(429, {}, {"Retry-After": "nan"}), FakeResp(200, {"ok": 1})])
    assert cl.get("/v2/x").status == 200
    assert clk.slept[0] == C.MAX_RETRY_AFTER and clk.slept[1] == 2.0


def test_429_and_5xx_leave_the_cache_empty(tmp_path):
    cl, _ = make(tmp_path / "a", [FakeResp(429)] * 3, retries=3)
    with pytest.raises(C.AlpacaError):
        cl.get("/v2/x")
    cl2, _ = make(tmp_path / "b", [FakeResp(503)] * 3, retries=3, cache_errors=True)
    with pytest.raises(C.AlpacaError):
        cl2.get("/v2/x")
    assert list(tmp_path.rglob("*.json.gz")) == [] and list(tmp_path.rglob("*.tmp")) == []


def test_non_json_200_is_not_cached(tmp_path):
    class Html(FakeResp):
        def json(self):
            raise ValueError("not json")
    cl, _ = make(tmp_path, [Html(200)])
    cl.get("/v2/x")
    assert list(tmp_path.rglob("*.json.gz")) == []


def test_body_echoing_the_key_is_withheld_from_cache_and_response(tmp_path):
    cl, _ = make(tmp_path, [FakeResp(400, {"message": f"bad credentials {KEY} {SECRET}"})], cache_errors=True)
    r = cl.get("/v2/x")
    assert KEY not in str(r.body) and SECRET not in str(r.body) and list(tmp_path.rglob("*.json.gz")) == []


def test_concurrent_writers_to_one_cache_key_do_not_collide(tmp_path):
    import threading
    cache = C.ResponseCache(tmp_path)
    errs = []

    def w(i):
        try:
            for _ in range(50):
                cache.write("s", "ab" + "0" * 38, {"i": i})
        except Exception as e:  # noqa: BLE001
            errs.append(e)

    ts = [threading.Thread(target=w, args=(i,)) for i in range(6)]
    [x.start() for x in ts]
    [x.join() for x in ts]
    assert errs == [] and cache.read("s", "ab" + "0" * 38)["i"] in range(6)


def test_real_http_roundtrip_never_leaks_key_into_logs_or_cache(tmp_path, caplog):
    """End-to-end with a real `requests` session against a local server, urllib3 DEBUG logging on."""
    import http.server
    import threading
    seen = {}

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            seen["path"], seen["key_header"] = self.path, self.headers.get("APCA-API-KEY-ID")
            body = json.dumps({"bars": {}, "next_page_token": None}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("X-RateLimit-Remaining", "199")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        env = {**ENV, "ALPACA_DATA_URL": f"http://127.0.0.1:{srv.server_port}"}
        caplog.set_level(logging.DEBUG)
        cl = C.AlpacaClient(env, source="t", cache=C.ResponseCache(tmp_path))
        res = cl.get_bars(["AAPL"], "2020-01-01", "2020-02-01")
    finally:
        srv.shutdown()
    assert seen["key_header"] == KEY and KEY not in seen["path"] and SECRET not in seen["path"]  # key travelled as a header only
    assert res.pages == 1 and caplog.text  # urllib3 really logged
    assert KEY not in caplog.text and SECRET not in caplog.text
    for f in tmp_path.rglob("*.json.gz"):
        raw = gzip.open(f, "rt").read()
        assert KEY not in raw and SECRET not in raw and "x-ratelimit-remaining" in raw
