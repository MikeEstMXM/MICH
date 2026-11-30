import gzip
import json
from pathlib import Path

import pytest

from mich_crosscheck import alpaca, cache, tiingo
from conftest import FakeResp, FakeSession

TII_ROWS = [
    {"date": "2017-08-25T00:00:00.000Z", "close": 41.99, "high": 42.0, "low": 41.9, "open": 41.9, "volume": 100,
     "adjClose": 41.0, "adjHigh": 1, "adjLow": 1, "adjOpen": 1, "adjVolume": 1, "divCash": 0.0, "splitFactor": 1.0},
    {"date": "2017-08-24T00:00:00.000Z", "close": 41.98, "high": 42.0, "low": 41.9, "open": 41.9, "volume": 200,
     "adjClose": 40.9, "adjHigh": 1, "adjLow": 1, "adjOpen": 1, "adjVolume": 1, "divCash": 0.0, "splitFactor": 1.0},
]


def _all_cache_text(root: Path) -> str:
    out = ""
    for p in root.rglob("*.json.gz"):
        with gzip.open(p, "rt") as f:
            out += f.read()
    return out


def test_tiingo_token_in_header_never_in_url_or_cache(sandbox):
    s = FakeSession([FakeResp(200, TII_ROWS)])
    e = tiingo.fetch_prices("WFM", "2016-01-01", "2017-12-31", session=s)
    call = s.calls[0]
    assert call["headers"]["Authorization"] == "Token FAKE-TIINGO-TOKEN"
    assert "FAKE-TIINGO-TOKEN" not in call["url"] and "token" not in call["params"]
    assert "FAKE-TIINGO-TOKEN" not in _all_cache_text(sandbox)
    assert e["status"] == 200


def test_tiingo_second_call_is_served_from_cache(sandbox):
    s = FakeSession([FakeResp(200, TII_ROWS)])
    tiingo.fetch_prices("WFM", "2016-01-01", "2017-12-31", session=s)
    tiingo.fetch_prices("WFM", "2016-01-01", "2017-12-31", session=FakeSession([]))  # would IndexError on a live call
    with pytest.raises(LookupError):
        tiingo.fetch_prices("XXX", "2016-01-01", "2017-12-31", live=False)


def test_tiingo_429_stops_and_is_not_cached(sandbox):
    s = FakeSession([FakeResp(429, {"detail": "hourly limit"})])
    with pytest.raises(tiingo.RateLimited):
        tiingo.fetch_prices("WFM", "2016-01-01", "2017-12-31", session=s)
    assert len(s.calls) == 1  # no retry
    assert cache.read("tiingo", tiingo._key("WFM", "2016-01-01", "2017-12-31")) is None


def test_tiingo_404_is_cached_as_empty(sandbox):
    s = FakeSession([FakeResp(404, {"detail": "Not found."})])
    e = tiingo.fetch_prices("ZZZZ", "2016-01-01", "2017-12-31", session=s)
    assert e["status"] == 404 and tiingo.to_frame(e).empty
    assert cache.read("tiingo", tiingo._key("ZZZZ", "2016-01-01", "2017-12-31")) is not None


def test_tiingo_to_frame_sorts_and_names(sandbox):
    df = tiingo.to_frame({"status": 200, "body": TII_ROWS})
    assert list(df.date.dt.strftime("%Y-%m-%d")) == ["2017-08-24", "2017-08-25"]
    assert {"adj_close", "div_cash", "split_factor", "volume"} <= set(df.columns)


def _bars(n, start=1):
    return [{"t": f"2020-01-{start + i:02d}T05:00:00Z", "o": 1, "h": 2, "l": 1, "c": 1.5, "v": 10, "n": 3, "vw": 1.4}
            for i in range(n)]


def test_alpaca_follows_pages_and_keys_stay_out_of_cache(sandbox):
    s = FakeSession([
        FakeResp(200, {"bars": {"WFM": _bars(2)}, "next_page_token": "TOK1"}),
        FakeResp(200, {"bars": {"WFM": _bars(1, 5)}, "next_page_token": None}),
    ])
    e = alpaca.fetch_bars("WFM", "2020-01-01", "2020-02-01", "raw", session=s)
    assert len(e["body"]["bars"]) == 3 and e["pages"] == 2
    assert s.calls[1]["params"]["page_token"] == "TOK1"
    assert s.calls[0]["params"]["feed"] == "sip" and s.calls[0]["params"]["adjustment"] == "raw"
    assert s.calls[0]["headers"]["APCA-API-KEY-ID"] == "FAKE-ID"
    txt = _all_cache_text(sandbox)
    assert "FAKE-ID" not in txt and "FAKE-SECRET" not in txt and "TOK1" not in txt


def test_alpaca_retries_429_with_retry_after(sandbox, monkeypatch):
    slept = []
    monkeypatch.setattr(alpaca.time, "sleep", lambda x: slept.append(x))
    s = FakeSession([FakeResp(429, {}, headers={"Retry-After": "7"}), FakeResp(200, {"bars": {"A": _bars(1)}})])
    e = alpaca.fetch_bars("A", "2020-01-01", "2020-02-01", "all", session=s)
    assert e["status"] == 200 and 7.0 in slept


def test_alpaca_to_frame_uses_new_york_session_date():
    # 04:00Z in summer and 05:00Z in winter are both midnight New York: same-day sessions
    e = {"status": 200, "body": {"bars": [
        {"t": "2020-07-01T04:00:00Z", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1, "n": 1, "vw": 1},
        {"t": "2020-01-02T05:00:00Z", "o": 1, "h": 1, "l": 1, "c": 1, "v": 1, "n": 1, "vw": 1}]}}
    df = alpaca.to_frame(e)
    assert list(df.date.dt.strftime("%Y-%m-%d")) == ["2020-01-02", "2020-07-01"]


def test_alpaca_empty_and_error_give_empty_frame():
    assert alpaca.to_frame({"status": 200, "body": {"bars": []}}).empty
    assert alpaca.to_frame({"status": 403, "body": {"_text": "no"}}).empty


def test_calendar_dates():
    e = {"status": 200, "body": [{"date": "2020-01-03"}, {"date": "2020-01-02"}]}
    assert list(alpaca.calendar_dates(e).strftime("%Y-%m-%d")) == ["2020-01-02", "2020-01-03"]


def test_tiingo_auth_failure_raises_and_is_not_cached(sandbox):
    s = FakeSession([FakeResp(401, {"detail": "Invalid token."})])
    with pytest.raises(RuntimeError, match="401"):
        tiingo.fetch_prices("WFM", "2016-01-01", "2017-12-31", session=s)
    assert cache.read("tiingo", tiingo._key("WFM", "2016-01-01", "2017-12-31")) is None


def test_alpaca_client_error_raises_and_is_not_cached(sandbox):
    s = FakeSession([FakeResp(403, {"message": "forbidden"})])
    with pytest.raises(RuntimeError, match="403"):
        alpaca.fetch_bars("A", "2020-01-01", "2020-02-01", "raw", session=s)
    assert cache.read(alpaca.SOURCE, alpaca._key("A", "2020-01-01", "2020-02-01", "raw", None)) is None


def test_alpaca_gives_up_after_repeated_429(sandbox, monkeypatch):
    monkeypatch.setattr(alpaca.time, "sleep", lambda x: None)
    s = FakeSession([FakeResp(429, {}, headers={"Retry-After": "1"}) for _ in range(alpaca.MAX_RETRIES)])
    with pytest.raises(RuntimeError, match="kept failing"):
        alpaca.fetch_bars("A", "2020-01-01", "2020-02-01", "raw", session=s)


def test_calendar_fetch_is_cached_and_errors_are_not(sandbox):
    s = FakeSession([FakeResp(200, [{"date": "2020-01-02"}, {"date": "2020-01-03"}])])
    e = alpaca.fetch_calendar("2020-01-01", "2020-01-31", session=s)
    assert s.calls[0]["url"].endswith("/v2/calendar") and s.calls[0]["url"].startswith("https://paper.example.test")
    assert len(alpaca.calendar_dates(e)) == 2
    alpaca.fetch_calendar("2020-01-01", "2020-01-31", session=FakeSession([]))  # cached: no call
    with pytest.raises(RuntimeError, match="calendar 500"):
        alpaca.fetch_calendar("2021-01-01", "2021-01-31", session=FakeSession([FakeResp(500, {})]))
