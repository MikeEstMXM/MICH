"""FinzData client and row parsing: no network (a fake opener answers)."""
import json
from datetime import date

import pytest

from mich_futures.prices import finz


def row(contract="ESH27", d="2026-12-23T00:00:00", close=7441.5, status="final", **kw):
    month = "FGHJKMNQUVXZ".index(contract[-3]) + 1
    base = {"root": "ES", "contract": contract, "month": month, "year": 2000 + int(contract[-2:]), "date": d, "open": close, "high": close,
            "low": close, "close": close, "volume": 10, "open_interest": 100, "status": status}
    base.update(kw)
    return base


# ---- parse_rows ----

def test_a_clean_row_becomes_a_bar_with_expiry_month_and_status():
    bars, notes = finz.parse_rows("ES", [row(), row("ESM27", status="preliminary")], date(2026, 12, 24))
    assert notes == []
    b = {x["contract"]: x for x in bars}
    assert b["ESH27"]["expiry_month"] == "2027-03" and b["ESH27"]["date"] == "2026-12-23" and b["ESH27"]["source"] == "finzdata"
    assert b["ESH27"]["status"] == "final" and b["ESM27"]["status"] == "preliminary" and b["ESM27"]["expiry_month"] == "2027-06"


def test_unknown_status_counts_as_preliminary():
    bars, _ = finz.parse_rows("ES", [row(status="whatever"), row("ESM27", status=None)], None)
    assert {b["status"] for b in bars} == {"preliminary"}


def test_rows_without_a_usable_close_or_date_are_dropped_and_counted():
    raw = [row(close=None), row("ESM27", close=0), row("ESU27", close=float("nan")), row("ESZ27", close="abc"), row("ESH28", close=-3.0),
           row("ESM28", d="not a date"), row("ESU28", d="2026-12-30T00:00:00"), {"root": "ES", "contract": "XX"}, row("ESZ28")]
    bars, notes = finz.parse_rows("ES", raw, date(2026, 12, 24))
    assert [b["contract"] for b in bars] == ["ESZ28"]
    text = " ".join(notes)
    for what in ("no close", "bad close", "bad date", "future", "bad contract"):
        assert what in text


def test_crude_oil_may_print_negative_but_nothing_else():
    cl = {"contract": "CLK20", "month": 5, "year": 2020, "date": "2020-04-20T00:00:00", "close": -37.63}
    assert finz.parse_rows("CL", [cl], None)[0][0]["close"] == -37.63
    assert finz.parse_rows("GC", [{**cl, "contract": "GCK20"}], None)[0] == []


def test_a_contract_of_another_root_is_not_ours():
    bars, notes = finz.parse_rows("ES", [row("NQH27")], None)
    assert bars == [] and "bad contract" in notes[0]


def test_duplicate_contract_date_keeps_the_later_row():
    bars, notes = finz.parse_rows("ES", [row(close=1.0), row(close=2.0)], None)
    assert len(bars) == 1 and bars[0]["close"] == 2.0 and "duplicate" in notes[0]


def test_missing_open_high_low_fall_back_to_the_close_missing_volume_is_zero_and_missing_open_interest_is_none():
    r = row(close=5.5)
    for k in ("open", "high", "low", "volume", "open_interest"):
        r[k] = None
    b = finz.parse_rows("ES", [r], None)[0][0]
    assert (b["open"], b["high"], b["low"], b["volume"], b["open_interest"]) == (5.5, 5.5, 5.5, 0.0, None)


# ---- key file ----

def test_key_is_read_from_the_env_file_and_a_missing_one_is_an_error_without_the_path_leaking_the_value(tmp_path):
    p = tmp_path / "f.env"
    p.write_text("# c\nOTHER=1\nFINZDATA_API_KEY='sekret-value'\n")
    assert finz.read_key(p) == "sekret-value"
    p.write_text("OTHER=1\n")
    with pytest.raises(finz.FinzError, match="not found"):
        finz.read_key(p)
    with pytest.raises(finz.FinzError, match="cannot read"):
        finz.read_key(tmp_path / "none.env")


# ---- client ----

class Fake:
    """Answers one scripted (status, headers, body) per call and remembers the urls."""

    def __init__(self, *answers):
        self.answers, self.urls = list(answers), []

    def __call__(self, url):
        self.urls.append(url)
        return self.answers.pop(0)


def ok(data, remaining="900"):
    return 200, {"X-RateLimit-Remaining": remaining}, json.dumps({"count": len(data), "data": data}).encode()


def client(*answers, **kw):
    f = Fake(*answers)
    sleeps = []
    c = finz.Client(key="K-SECRET", opener=f, sleep=sleeps.append, clock=lambda: 0.0, **kw)
    return c, f, sleeps


def test_daily_asks_for_one_market_and_the_key_never_goes_into_the_url():
    c, f, _ = client(ok([row()]))
    assert c.daily("ES") == [row()]
    assert f.urls == ["https://api.finzdata.com/v1/futures/daily?root=ES"] and "K-SECRET" not in f.urls[0]
    assert c.calls == 1 and c.remaining == 900


def test_calls_are_paced():
    c, _, sleeps = client(ok([]), ok([]))
    ticks = iter([0.0, 0.2, 0.2])
    c._clock = lambda: next(ticks)
    c.roots()
    c.roots()
    assert sleeps and sleeps[0] == pytest.approx(finz.PAUSE_S - 0.2)


def test_a_short_rate_limit_is_waited_out_and_retried():
    c, _, sleeps = client((429, {"Retry-After": "24"}, b'{"detail":"rate limit"}'), ok([row()]))
    assert c.daily("ES") == [row()]
    assert c.calls == 2 and any(s >= 24 for s in sleeps)


def test_a_long_rate_limit_stops_instead_of_sleeping_for_an_hour():
    c, _, sleeps = client((429, {"Retry-After": "3591"}, b'{"detail":"Limit reached"}'))
    with pytest.raises(finz.FinzLimit, match="3591"):
        c.daily("ES")
    assert not any(s > 900 for s in sleeps)


def test_rate_limit_that_never_clears_raises_the_limit_error():
    c, _, _ = client(*[(429, {"Retry-After": "1"}, b"")] * 4)
    with pytest.raises(finz.FinzLimit):
        c.daily("ES")


def test_server_errors_are_retried_then_raised_and_a_refused_key_is_not_retried():
    c, _, _ = client((503, {}, b""), ok([row()]))
    assert c.daily("ES")
    c, f, _ = client((401, {}, b'{"detail":"bad key"}'))
    with pytest.raises(finz.FinzError, match="refused"):
        c.daily("ES")
    assert len(f.urls) == 1
    c, _, _ = client(*[(500, {}, b"")] * 4)
    with pytest.raises(finz.FinzError, match="failed"):
        c.daily("ES")


def test_an_answer_that_is_not_the_expected_shape_is_an_error():
    for body in (b"<html>", b'{"count": 1}', b'["x"]', b'{"data": {"a": 1}}'):
        c, _, _ = client((200, {}, body))
        with pytest.raises(finz.FinzError):
            c.daily("ES")


def test_error_messages_never_contain_the_key():
    c, _, _ = client((500, {}, b"K-SECRET"), (500, {}, b"K-SECRET"), (500, {}, b"K-SECRET"), (500, {}, b"K-SECRET"))
    with pytest.raises(finz.FinzError) as e:
        c.daily("ES")
    assert "K-SECRET" not in str(e.value)


def test_a_redirect_is_refused_and_the_key_is_not_sent_to_the_other_host():
    import http.server
    import threading
    got = []

    class Target(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            got.append(self.headers.get("X-API-Key"))
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *a):
            pass

    target = http.server.HTTPServer(("127.0.0.1", 0), Target)

    class Redirector(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", f"http://127.0.0.1:{target.server_port}/stolen")
            self.end_headers()

        def log_message(self, *a):
            pass

    redirector = http.server.HTTPServer(("127.0.0.1", 0), Redirector)
    threads = [threading.Thread(target=x.serve_forever, daemon=True) for x in (target, redirector)]
    for t in threads:
        t.start()
    try:
        c = finz.Client(key="K-SECRET", sleep=lambda s: None, clock=lambda: 0.0)
        status, headers, body = c._urlopen(f"http://127.0.0.1:{redirector.server_port}/v1/futures/roots")
        assert status == 302 and got == []                     # the 302 comes back as an answer; the other server was never asked
    finally:
        for x in (target, redirector):
            x.shutdown()
            x.server_close()


def test_a_connection_that_breaks_mid_answer_is_retried_like_any_network_error():
    import http.client
    calls = []

    def opener(url):
        calls.append(url)
        if len(calls) == 1:
            raise http.client.IncompleteRead(b"x")
        return ok([row()])
    c = finz.Client(key="K", opener=opener, sleep=lambda s: None, clock=lambda: 0.0)
    assert c.daily("ES") == [row()] and len(calls) == 2


@pytest.mark.parametrize("status", [302, 400, 404, 422, 418])
def test_an_answer_that_asking_again_cannot_change_is_not_asked_again(status):
    c, f, _ = client((status, {}, b""))
    with pytest.raises(finz.FinzError, match=str(status)):
        c.daily("ES")
    assert len(f.urls) == 1


def test_a_contract_code_must_look_like_a_contract_code():
    bad = [dict(row(), contract="ESH27 (preliminary)"), dict(row(), contract="ESH27!"), dict(row(), contract="ES"), dict(row(), contract="esh27")]
    assert finz.parse_rows("ES", bad, None)[0] == []


def test_a_bar_dated_after_today_is_not_kept():
    bars, notes = finz.parse_rows("ES", [row(d="2026-12-25T00:00:00"), row("ESM27", d="2026-12-24T00:00:00")], date(2026, 12, 24))
    assert [b["contract"] for b in bars] == ["ESM27"] and "future" in notes[0]


def test_a_missing_open_interest_stays_none():
    r = row()
    r["open_interest"] = None
    assert finz.parse_rows("ES", [r], None)[0][0]["open_interest"] is None


def test_daily_with_a_start_date_asks_for_less_and_a_limit_error_says_how_long():
    c, f, _ = client(ok([row()]))
    c.daily("ES", "2026-12-16")
    assert f.urls == ["https://api.finzdata.com/v1/futures/daily?root=ES&start=2026-12-16"]
    c, _, _ = client((429, {"Retry-After": "3591"}, b""))
    with pytest.raises(finz.FinzLimit) as e:
        c.daily("ES")
    assert e.value.retry_after == 3591
