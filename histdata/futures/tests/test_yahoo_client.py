"""The Yahoo client: URL, 404 handling, back-off and the stop on repeated 429. No network (an opener is injected)."""
import json

import pytest

from mich_futures.yahoo import client as yc

OK = json.dumps({"chart": {"result": [{"meta": {}, "timestamp": [1]}], "error": None}}).encode()


class Fake:
    def __init__(self, *answers):
        self.answers, self.urls = list(answers), []

    def __call__(self, url):
        self.urls.append(url)
        return self.answers.pop(0)


def make(*answers, pause=0.0):
    sleeps = []
    c = yc.Client(pause=pause, opener=Fake(*answers), sleep=sleeps.append, clock=lambda: 0.0)
    return c, sleeps


def test_url_is_the_chart_endpoint_with_daily_interval():
    u = yc.url_for("ESH27.CME", 0, 1798000000)
    assert u == "https://query1.finance.yahoo.com/v8/finance/chart/ESH27.CME?period1=0&period2=1798000000&interval=1d"
    assert "ES%3DF" in yc.url_for("ES=F", 0, 1)


def test_ok_returns_the_parsed_json():
    c, _ = make((200, OK))
    assert c.chart("ES=F", 0, 1)["chart"]["result"][0]["timestamp"] == [1]
    assert c.calls == 1


def test_404_and_empty_results_are_none():
    c, _ = make((404, b'{"chart":{"result":null,"error":{"code":"Not Found"}}}'), (200, b'{"chart":{"result":null,"error":null}}'),
                (200, b'{"chart":{"result":null,"error":{"code":"Not Found","description":"x"}}}'))
    assert c.chart("A", 0, 1) is None and c.chart("B", 0, 1) is None and c.chart("C", 0, 1) is None


def test_other_error_codes_raise():
    c, _ = make((200, b'{"chart":{"result":null,"error":{"code":"Bad Request"}}}'))
    with pytest.raises(yc.YahooError):
        c.chart("A", 0, 1)
    c, _ = make((200, b"<html>"))
    with pytest.raises(yc.YahooError):
        c.chart("A", 0, 1)


def test_a_429_backs_off_then_succeeds():
    c, sleeps = make((429, b""), (200, OK))
    assert c.chart("A", 0, 1) is not None
    assert sleeps == [yc.BACKOFF[0]]


def test_repeated_429_stops_the_run():
    c, sleeps = make((429, b""), (429, b""), (429, b""))
    with pytest.raises(yc.RateLimited):
        c.chart("A", 0, 1)
    assert c.calls == 3 and sleeps == [yc.BACKOFF[0], yc.BACKOFF[1]]


def test_server_errors_are_retried_then_raise_yahoo_error():
    c, sleeps = make((503, b""), (503, b""), (503, b""), (503, b""))
    with pytest.raises(yc.YahooError):
        c.chart("A", 0, 1)
    assert c.calls == 4 and len(sleeps) == 3


def test_requests_are_spaced_by_the_pause():
    sleeps, t = [], [100.0]
    c = yc.Client(pause=2.0, opener=Fake((200, OK), (200, OK)), sleep=sleeps.append, clock=lambda: t[0])
    c._last = 99.0
    c.chart("A", 0, 1)
    assert 0.9 <= sleeps[0] <= 2.1          # 2 s pause (+ up to 1 s jitter) minus the 1 s already elapsed


def test_a_dropped_connection_is_retried_like_a_server_error():
    import http.client

    class Drops:
        def __init__(self):
            self.n = 0

        def __call__(self, url):
            self.n += 1
            if self.n == 1:
                raise http.client.IncompleteRead(b"")
            return 200, OK

    sleeps = []
    c = yc.Client(pause=0.0, opener=Drops(), sleep=sleeps.append, clock=lambda: 0.0)
    assert c.chart("A", 0, 1) is not None and sleeps == [yc.BACKOFF[0]]


def test_a_json_body_that_is_not_an_object_is_an_error_not_a_crash():
    c, _ = make((200, b"[1, 2]"))
    assert c.chart("A", 0, 1) is None
    c, _ = make((200, b'{"chart": {"result": null, "error": "boom"}}'))
    with pytest.raises(yc.YahooError):
        c.chart("A", 0, 1)
