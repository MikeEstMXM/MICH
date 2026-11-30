"""Checks against the real Parquet files in ~/data/mich/nasdaq (skipped when they are not there).

These are the tests that answer "is the data what we think it is": dividends in the adjusted series, ticker reuse, and
a single-symbol buy-and-hold matching its adjusted close ratio on real prices. Perf budgets live here too.
"""
from __future__ import annotations

import os
import random
import time
from datetime import date
from pathlib import Path

import duckdb
import pytest
from fastapi.testclient import TestClient

from mich_api.config import Settings
from mich_api.main import create_app

DATA = Path(os.environ.get("MICH_REAL_DATA", Path.home() / "data/mich/nasdaq"))
pytestmark = pytest.mark.skipif(not (DATA / "bars" / "calendar.parquet").exists(), reason="real data not available")
BARS = DATA / "bars"


@pytest.fixture(scope="module")
def real(tmp_path_factory):
    cfg = Settings(data_dir=DATA, cache_dir=tmp_path_factory.mktemp("realcache"), run_rate_burst=1000, run_rate_per_min=100000,
                   light_rate_burst=1000, light_rate_per_min=100000)
    with TestClient(create_app(cfg)) as c:
        yield c


def adj_closes(symbol, d0, d1):
    L = symbol[0]
    return dict(duckdb.sql(f"select date, close from '{BARS}/adjustment=all/letter={L}/*.parquet' "
                           f"where symbol='{symbol}' and date between '{d0}' and '{d1}'").fetchall())


@pytest.mark.parametrize("symbol", ["AAPL", "KO", "QQQ", "NVDA"])
def test_single_symbol_hold_matches_adjusted_close_ratio_on_real_data(real, symbol):
    r = real.get("/api/backtest", params={"h": f"{symbol}:100", "from": "2019-03-01", "to": "2025-06-30", "fill": "close",
                                          "slip": "0", "fee": "0", "b": "QQQ"})
    assert r.status_code == 200, r.text
    j = r.json()
    px = adj_closes(symbol, j["range"]["from"], j["range"]["to"])
    ds = sorted(px)
    assert ds[0].isoformat() == j["range"]["from"] and ds[-1].isoformat() == j["range"]["to"]
    assert j["stats"]["portfolio"]["end_value"] == pytest.approx(10_000 * px[ds[-1]] / px[ds[0]], rel=1e-6)
    # and every day of the curve, not just the end
    for d, e in zip(j["series"]["dates"], j["series"]["portfolio"]):
        assert e == pytest.approx(10_000 * px[date.fromisoformat(d)] / px[ds[0]], abs=0.01)


def test_adjusted_series_includes_dividends():
    """KO pays a quarterly dividend (~0.8% of price). adjustment=all / raw steps up on every ex-date and ends at 1.0."""
    q = f"""with a as (select date, close ac from '{BARS}/adjustment=all/letter=K/*.parquet' where symbol='KO'),
            r as (select date, close rc from '{BARS}/adjustment=raw/letter=K/*.parquet' where symbol='KO'),
            x as (select date, ac/rc ratio from a join r using (date)),
            y as (select date, ratio, ratio / lag(ratio) over (order by date) - 1 step from x)
            select (select ratio from y order by date limit 1), (select ratio from y order by date desc limit 1),
                   count(*) filter (where step between 0.004 and 0.012), count(*) filter (where abs(step) > 0.012)
            from y"""
    first, last, quarterly_steps, other_steps = duckdb.sql(q).fetchall()[0]
    assert 0.6 < first < 0.85 and last == pytest.approx(1.0)
    assert 38 <= quarterly_steps <= 44  # ~4 a year over 10.9 years
    assert other_steps == 0  # KO had no split in the window, so nothing else moves the ratio


def test_reused_tickers_are_separate_securities(real):
    cat = real.app.state.runtime["service"].cat
    assert sorted(cat.securities[i].last_trade.isoformat() for i in cat.by_symbol["JIVE"]) == ["2017-06-09", "2026-11-27"]
    assert len(cat.by_symbol["GPOR"]) == 2 and len(cat.by_symbol["AAPL"]) == 1
    # a run over JIVE's whole history must ask which company
    r = real.get("/api/backtest", params={"h": "JIVE:100", "p": "Max"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "ambiguous_symbol"
    # the first company's prices contain no 9x jump (the bridge to the ETF is cut)
    j = real.get("/api/backtest", params={"h": "JIVE@2016-01-04:100", "from": "2016-01-04", "to": "2017-06-30", "b": "QQQ"}).json()
    assert [e["kind"] for e in j["events"]] == ["delisting"] and j["events"][0]["date"] == "2017-06-09"
    assert max(abs(a / b - 1) for a, b in zip(j["series"]["portfolio"][1:], j["series"]["portfolio"])) < 0.5


def test_real_delisting_sivb(real):
    j = real.get("/api/backtest", params={"h": "SIVB:100", "from": "2022-01-03", "to": "2023-12-29"}).json()
    ev = j["events"][0]
    assert ev["kind"] == "delisting" and ev["last_trade"] == "2023-03-09" and ev["delist_date"] == "2023-05-12"
    assert j["holdings"][0]["end_value"] == 0 and j["holdings"][0]["pnl"] < 0


def test_default_benchmark_exists_and_dates_are_bounded(real):
    m = real.get("/api/meta").json()
    assert m["last_session"] == "2026-11-27" and m["first_session"] == "2016-01-04"  # not the calendar's 2026-12-31
    assert real.get("/api/symbols", params={"q": "QQQ"}).json()["results"][0]["id"] == "QQQ"


def _sample(real, n, dead=0, seed=1):
    cat = real.app.state.runtime["service"].cat
    rng = random.Random(seed)
    full = [s.id for s in cat.securities.values() if s.security_type == "common" and s.first_trade.year == 2016 and not s.delisted
            and not s.bad_prices and s.last_trade.year == 2026]
    gone = [s.id for s in cat.securities.values() if s.security_type == "common" and s.first_trade.year == 2016 and s.delisted
            and s.last_trade.year >= 2020 and not s.bad_prices and s.lives_for_symbol == 1]
    ids = rng.sample(full, n - dead) + rng.sample(gone, dead)
    w = [round(100 / len(ids), 2)] * len(ids)
    w[0] = round(100 - sum(w[1:]), 2)
    return ",".join(f"{i}:{x}" for i, x in zip(ids, w))


def timed(real, **params):
    t = time.perf_counter()
    r = real.get("/api/backtest", params=params)
    return r, time.perf_counter() - t


def test_perf_5y_20_stocks_well_under_2s(real):
    for strat in ({}, {"s": "rebal", "freq": "M"}):
        r, dt = timed(real, h=_sample(real, 20), p="5Y", a="10001", **strat)
        assert r.status_code == 200 and dt < 1.0, (dt, strat)


def test_perf_worst_case_50_holdings_max_range_monthly_rebalance(real):
    for fill in ("open", "close"):
        r, dt = timed(real, h=_sample(real, 50, dead=10, seed=2), p="Max", s="rebal", freq="M", fill=fill, a="10002")
        assert r.status_code == 200 and dt < 3.0, dt
        assert len(r.json()["series"]["dates"]) == 2742
