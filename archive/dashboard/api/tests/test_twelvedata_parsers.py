from datetime import date

from app.marketdata.twelvedata import parse_fx_rate, parse_quote_metadata, parse_time_series


def test_parse_time_series_sorts_and_coerces():
    payload = {
        "values": [
            {"datetime": "2026-02-01", "close": "220.5"},
            {"datetime": "2026-01-01", "close": "200.0"},
        ]
    }
    points = parse_time_series(payload)
    assert [p.date for p in points] == [date(2026, 1, 1), date(2026, 2, 1)]
    assert points[0].close == 200.0


def test_parse_time_series_error_returns_empty():
    assert parse_time_series({"status": "error", "message": "no data"}) == []
    assert parse_time_series({}) == []


def test_parse_time_series_skips_bad_rows():
    payload = {"values": [{"datetime": "bad"}, {"datetime": "2026-01-01", "close": "1"}]}
    assert len(parse_time_series(payload)) == 1


def test_parse_fx_rate():
    assert parse_fx_rate({"rate": "1.2734"}) == 1.2734
    assert parse_fx_rate({"status": "error"}) is None


def test_parse_quote_metadata_partial_safe():
    meta = parse_quote_metadata({"name": "Apple", "type": "Common Stock"})
    assert meta["name"] == "Apple"
    assert meta["exchange"] is None  # missing field tolerated
