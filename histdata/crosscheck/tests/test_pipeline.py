"""End to end on synthetic cache entries: analyse -> results files -> RESULT.md. No network."""
import pandas as pd
import pytest

from mich_crosscheck import alpaca, cache, cli, pipeline, report, sample, tiingo
from conftest import FakeResp, FakeSession


def _alp_bars(rows):
    return [{"t": f"{d}T05:00:00Z", "o": o, "h": h, "l": l, "c": c, "v": v, "n": 1, "vw": c} for d, o, h, l, c, v in rows]


def _put_alpaca(sym, rows, adj_factor=1.0):
    for adj, f in (("raw", 1.0), ("all", adj_factor)):
        bars = _alp_bars([(d, o * f, h * f, l * f, c * f, v) for d, o, h, l, c, v in rows])
        key = alpaca._key(sym, pipeline.START, pipeline.END, adj, None)
        cache.write(alpaca.SOURCE, key, {"url": "x", "fetched_at": "t", "status": 200, "body": {"bars": bars}, "pages": 1})


def _put_tiingo(sym, rows, adj_factor=1.0):
    body = [{"date": f"{d}T00:00:00.000Z", "open": o, "high": h, "low": l, "close": c, "volume": v,
             "adjClose": c * adj_factor, "divCash": 0.0, "splitFactor": 1.0} for d, o, h, l, c, v in rows]
    cache.write(tiingo.SOURCE, tiingo._key(sym, pipeline.START, pipeline.END),
                {"url": "x", "fetched_at": "t", "status": 200, "body": body})


@pytest.fixture
def world(sandbox, monkeypatch):
    days = ["2020-01-02", "2020-01-03", "2020-01-06", "2020-01-07"]
    cache.write(alpaca.SOURCE, f"calendar_{pipeline.START}_{pipeline.END}",
                {"url": "x", "fetched_at": "t", "status": 200, "body": [{"date": d} for d in days]})
    # WFM-like merger: both agree on 3 days; Tiingo adds one trailing carry-forward bar on the delist date
    wfm = [(days[0], 10, 11, 9, 10.0, 1000), (days[1], 10, 11, 9, 10.5, 1100), (days[2], 10.5, 11, 10, 10.6, 1200)]
    _put_alpaca("WFM", wfm)
    _put_tiingo("WFM", wfm + [(days[3], 10.6, 10.6, 10.6, 10.6, 0)])
    # AAPL-like large cap, identical close, volume ratio 1.1
    aapl = [(d, 5, 6, 4, 5.0 + i, 1100) for i, d in enumerate(days)]
    _put_alpaca("AAPL", aapl)
    _put_tiingo("AAPL", [(d, o, h, l, c, 1000) for d, o, h, l, c, v in aapl])
    uni = pd.DataFrame([{"symbol": "WFM", "name": "Whole Foods", "security_type": "common", "list_date": "2011-10-10",
                         "delist_date": "2020-01-07", "terminal_delisting": True, "status": "delisted",
                         "delist_reason": "merger", "delist_date_basis": "form25_effective_date"},
                        {"symbol": "AAPL", "name": "Apple", "security_type": "common", "list_date": "1980-01-01",
                         "delist_date": None, "terminal_delisting": False, "status": "active", "delist_reason": None,
                         "delist_date_basis": None}])
    (sandbox / "universe").mkdir(parents=True)
    uni.to_parquet(sandbox / "universe" / "universe.parquet")
    monkeypatch.setattr(sample, "SAMPLE", [sample.Pick("WFM", "merger", 2020, "t"), sample.Pick("AAPL", "large_cap", None, "t")])
    return sandbox


def test_analyse_end_to_end(world):
    symbols, days = pipeline.analyse()
    s = symbols.set_index("symbol")
    w = s.loc["WFM"]
    assert w.days_compared == 3 and w.only_tiingo_days == 1 and w.only_alpaca_days == 0
    # 'missing' only counts sessions inside a source's own first..last range: Alpaca simply ends on day 3
    assert w.close_within_0p5pct == 1.0 and w.alpaca_missing_sessions == 0 and w.tiingo_missing_sessions == 0
    assert pd.Timestamp(w.alpaca_last_traded) == pd.Timestamp("2020-01-06")
    assert w.alpaca_last_traded_minus_delist_days == -1
    assert pd.Timestamp(w.tiingo_last) == pd.Timestamp("2020-01-07") and w.tiingo_flat_after_last_trade == 1
    a = s.loc["AAPL"]
    assert a.volume_ratio_median == pytest.approx(1.1) and a.disagreement_days == 0 and a["flags"] == ""
    last = days[(days.symbol == "WFM") & (days.date == "2020-01-07")].iloc[0]
    assert last.cause == "Tiingo-only, after Alpaca's last bar (flat-fill, no trades)"


def test_write_results_and_result_md(world, tmp_path):
    symbols, days = pipeline.analyse()
    paths = pipeline.write_results(symbols, days)
    out = world / "reports" / "crosscheck"
    assert {p.name for p in out.iterdir()} == {"symbols.csv", "days.parquet", "disagreements.csv", "sample.csv"}
    assert pd.read_csv(paths["symbols"]).shape[0] == 2
    assert pd.read_csv(paths["disagreements"]).empty  # nothing disagrees where both sources have a bar
    md = tmp_path / "RESULT.md"
    md.write_text("intro\n")
    report.update_result_md(symbols, days, path=md)
    txt = md.read_text()
    assert txt.startswith("intro") and "Tiingo-only, after Alpaca's last bar (flat-fill, no trades) | 1 | 1 |" in txt
    assert "volume" in txt.lower() and "| WFM | merger | 2020-01-07 (merger) |" in txt


def test_cli_fetch_stops_with_exit_code_2_on_tiingo_429(world, monkeypatch):
    monkeypatch.setattr(cli.pipeline, "fetch_alpaca", lambda syms: None)

    def boom(*a, **k):
        raise tiingo.RateLimited("hourly limit")

    monkeypatch.setattr(tiingo, "fetch_prices", boom)
    assert cli.main(["fetch", "--only", "tiingo", "--symbols", "WFM", "AAPL"]) == 2


def test_cli_analyse_runs(world, capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(report, "RESULT_MD", tmp_path / "R.md")
    assert cli.main(["analyse"]) == 0
    assert "symbols.csv" in capsys.readouterr().out
    assert (tmp_path / "R.md").exists()
