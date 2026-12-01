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
INDEX = Path(os.environ.get("MICH_REAL_INDEX", Path.home() / "data/mich/sp500"))  # built by histdata/sp500


@pytest.fixture(scope="module")
def real(tmp_path_factory):
    cfg = Settings(data_dir=DATA, index_dir=INDEX, cache_dir=tmp_path_factory.mktemp("realcache"), run_rate_burst=1000, run_rate_per_min=100000,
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


def _last_bar_date() -> str:
    return str(duckdb.sql(f"select max(date) from '{BARS}/adjustment=raw/letter=Q/*.parquet' where symbol='QQQ'").fetchall()[0][0])


def _sessions_since_2016() -> int:
    return duckdb.sql(f"select count(*) from '{BARS}/adjustment=raw/letter=Q/*.parquet' where symbol='QQQ'").fetchall()[0][0]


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
    assert 0.6 < first < 0.85 and 0.98 < last <= 1.0 + 1e-6  # < 1 for the few days after a dividend is announced and before it goes ex (Alpaca adjusts early)
    assert 38 <= quarterly_steps <= 44  # ~4 a year over 10.9 years
    assert other_steps == 0  # KO had no split in the window, so nothing else moves the ratio


def test_reused_tickers_are_separate_securities(real):
    cat = real.app.state.runtime["service"].cat
    assert sorted(cat.securities[i].last_trade.isoformat() for i in cat.by_symbol["JIVE"]) == ["2017-06-09", _last_bar_date()]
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
    assert m["last_session"] == _last_bar_date() and m["first_session"] == "2016-01-04"  # the last bar, not the calendar's 2026-12-31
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
        assert len(r.json()["series"]["dates"]) == _sessions_since_2016()


# -- S&P 500 membership tag (needs ~/data/mich/sp500 built by histdata/sp500) ----------------------------------------------
needs_index = pytest.mark.skipif(not (INDEX / "index_membership_spans.parquet").exists(), reason="S&P 500 tables not built")


@needs_index
def test_meta_lists_sp500(real):
    ix = real.get("/api/meta").json()["indexes"]
    assert [i["id"] for i in ix] == ["sp500"] and ix[0]["label"] == "S&P 500" and ix[0]["as_of"]


@needs_index
def test_membership_ranges_follow_the_company_not_the_ticker(real):
    res = {r["query"]: r["matches"] for r in real.get("/api/securities", params={"ids": "GOOG,GOOGL,META,IR,TSLA"}).json()["results"]}
    for dual in ("GOOG", "GOOGL"):  # both classes are separate members from the start of the data
        assert res[dual][0]["indexes"]["sp500"][0] == ["2016-01-04", None]
    assert res["META"][0]["indexes"]["sp500"] == [["2016-01-04", None]]  # FB history is stitched under META in the bars
    assert res["TSLA"][0]["indexes"]["sp500"] == [["2020-12-21", None]]
    # IR bars before 2020-03-03 are Gardner Denver (a different company from the Ingersoll-Rand plc that was a member as IR's
    # predecessor ticker, now TT): the tag on IR starts on 2020-03-03, and TT carries the older membership
    assert [m["indexes"] for m in res["IR"]] == [{"sp500": [["2020-03-03", None]]}]


@needs_index
def test_run_limited_to_sp500_waits_for_tesla_to_join_and_keeps_a_delisted_member(real):
    q = {"h": "AAPL:40,TSLA:30,SIVB:30", "from": "2019-01-02", "to": "2022-12-30", "fill": "open", "slip": "0", "b": "QQQ"}
    free = real.get("/api/backtest", params=q).json()
    lim = real.get("/api/backtest", params={**q, "u": "sp500"}).json()
    f = {h["id"]: h for h in free["holdings"]}
    h = {x["id"]: x for x in lim["holdings"]}
    assert all(x["end_value"] > 0 for x in lim["holdings"] if x["id"] != "SIVB")
    # TSLA entered on 2020-12-21: 2 years of the 4-year window, so the limited run earns less than a run that held it from 2019
    assert 400 < h["TSLA"]["index_sessions"] < 520
    assert h["TSLA"]["return"] < f["TSLA"]["return"]
    assert h["AAPL"]["index_sessions"] == lim["range"]["sessions"]
    assert h["SIVB"]["index_sessions"] == lim["range"]["sessions"] and h["SIVB"]["delisted"] is False  # still alive at the end of 2022
    rej = [e for e in lim["events"] if e["kind"] == "order_rejected"]
    assert [e["symbol"] for e in rej] == ["TSLA"] and rej[0]["date"] == "2019-01-02"
