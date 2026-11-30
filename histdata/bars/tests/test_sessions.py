from mich_bars import config, sessions
from test_client import ENV, FakeResp, make


def test_calendar_frame_and_save(tmp_path, monkeypatch):
    monkeypatch.setenv("MICH_DATA_DIR", str(tmp_path / "data"))
    rows = [{"date": "2016-11-25", "open": "09:30", "close": "13:00", "settlement_date": "2016-11-30", "session_open": "0400", "session_close": "1700"},
            {"date": "2016-11-28", "open": "09:30", "close": "16:00", "settlement_date": "2016-11-30", "session_open": "0400", "session_close": "2000"}]
    cl, _ = make(tmp_path / "cache", [FakeResp(200, rows)])
    df = sessions.get_calendar(cl)
    assert list(df.early_close) == [True, False] and cl._session.calls[0]["url"].startswith(ENV["ALPACA_BASE_URL"])  # trading host
    assert (config.bars_dir() / "calendar.parquet").exists()
