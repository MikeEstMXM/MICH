"""A tiny synthetic data folder with known answers, shared by the tests (no real data, no network, no keys)."""
from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

HOLIDAYS = {"2016-01-18", "2016-02-15", "2016-03-25", "2016-05-30"}
SESSIONS = [d for d in pd.bdate_range("2016-01-04", "2016-12-30") if d.strftime("%Y-%m-%d") not in HOLIDAYS]


def _bars(symbol: str, sessions, base=10.0, vol=1000, flat_from=None, closes=None):
    """One row per session; from `flat_from` on the bar is a flat zero-volume forward fill of the previous close."""
    rows, c = [], base
    for i, d in enumerate(sessions):
        if flat_from is not None and d >= pd.Timestamp(flat_from):
            o = h = l = cl = c
            v = 0
        else:
            cl = closes[i] if closes is not None else round(base + 0.01 * i, 4)
            o, h, l, v = cl, cl + 0.05, cl - 0.05, vol
            c = cl
        rows.append((symbol, d.date(), o, h, l, cl, v, 10 if v else 0, cl if v else 0.0))
    return rows


def _sess(a, b):
    return [d for d in SESSIONS if pd.Timestamp(a) <= d <= pd.Timestamp(b)]


def _write_bars(root, adj, rows, asof=None):
    df = pd.DataFrame(rows, columns=["symbol", "date", "open", "high", "low", "close", "volume", "trade_count", "vwap"])
    if asof is not None:
        df["asof"] = asof
    df["letter"] = df["symbol"].str[0]
    for letter, g in df.groupby("letter"):
        d = root / f"adjustment={adj}" / f"letter={letter}"
        d.mkdir(parents=True, exist_ok=True)
        t = pa.Table.from_pandas(g.drop(columns="letter"), preserve_index=False)
        t = t.set_column(t.schema.get_field_index("date"), "date", t.column("date").cast(pa.date32()))
        pq.write_table(t, d / "part-0.parquet")


UNIVERSE_COLS = ["security_id", "symbol", "name", "cik", "exchange", "status", "list_date", "delist_date", "delist_reason", "successor_symbol", "prior_symbols",
                 "security_type", "delist_date_basis", "terminal_delisting", "first_absent_date", "last_seen_date"]


def _u(sid, sym, status, list_date, delist=None, reason=None, terminal=False, cik="1", typ="common", basis=None, succ=None, prior=()):
    return dict(security_id=sid, symbol=sym, name=sid, cik=cik, exchange="Nasdaq", status=status, list_date=list_date, delist_date=delist, delist_reason=reason,
                successor_symbol=succ, prior_symbols=list(prior), security_type=typ, delist_date_basis=basis, terminal_delisting=terminal,
                first_absent_date=None, last_seen_date="2016-12-30")


@pytest.fixture()
def world(tmp_path, monkeypatch):
    data = tmp_path / "nasdaq"
    (data / "universe").mkdir(parents=True)
    (data / "bars" / "_state").mkdir(parents=True)
    (data / "reports" / "crosscheck").mkdir(parents=True)
    monkeypatch.setenv("MICH_DATA_DIR", str(data))
    all_s = SESSIONS
    raw = []
    raw += _bars("AAA", all_s)                                              # clean, active
    raw += _bars("BBB", _sess("2016-01-04", "2016-03-09"))                  # merger: last bar the day before the Form 25 date
    raw += _bars("CCC", _sess("2016-01-04", "2016-04-29"), flat_from="2016-02-11")  # real until 02-10, then flat tail to 04-29
    ddd = [d for d in all_s if not (pd.Timestamp("2016-06-01") <= d <= pd.Timestamp("2016-06-03"))]
    raw += _bars("DDD", ddd)                                                # short hole of 3 sessions
    raw += _bars("EEE", all_s)                                              # reused: old row ended 2015, new row active
    raw += _bars("HHH", _sess("2016-01-04", "2016-01-15") + _sess("2016-07-01", "2016-12-30"))  # dormant gap > 60 sessions
    raw += _bars("OLDX", _sess("2016-01-04", "2016-06-30"), base=20)        # renamed: same history under both tickers
    raw += _bars("NEWX", all_s, base=20)
    raw += _bars("NOUN", _sess("2016-03-01", "2016-12-30"), base=5)        # only in Alpaca (not in the universe)
    _write_bars(data / "bars", "raw", raw)
    _write_bars(data / "bars", "all", raw)
    asof_rows = _bars("EEE", _sess("2016-01-04", "2016-12-30"))
    _write_bars(data / "bars" / "bars_asof", "raw", asof_rows, asof="2016-06-01")
    _write_bars(data / "bars" / "bars_asof", "all", asof_rows, asof="2016-06-01")

    uni = [
        _u("AAA:1:2010", "AAA", "active", "2010-01-01", cik="10"),
        _u("BBB:2:2010", "BBB", "delisted", "2010-01-01", "2016-03-10", "merger", True, "20", basis="form25_effective_date"),
        _u("CCC:3:2010", "CCC", "delisted", "2010-01-01", "2016-03-24", "noncompliance", True, "30", basis="form25_effective_date"),
        _u("DDD:4:2010", "DDD", "active", "2010-01-01", cik="40"),
        _u("EEE:5:2005", "EEE", "delisted", "2005-01-01", "2015-06-01", "merger", True, "50", basis="form25_effective_date"),
        _u("EEE:6:2016", "EEE", "active", "2016-01-01", cik="60"),
        _u("UNRESOLVED:7:2015", None, "delisted", None, "2015-03-03", "unknown", True, "70", basis="form25_effective_date"),
        _u("GGG:8:2010", "GGG", "active", "2010-01-01", cik="80"),
        _u("ZXYZ:9:2010", "ZXYZ", "active", "2010-01-01", cik="90", typ="test"),
        _u("OLDX:11:2010", "OLDX", "delisted", "2010-01-01", "2016-06-30", "unknown", False, "110", basis=None, succ="NEWX"),
        _u("NEWX:11:2016", "NEWX", "active", "2016-06-30", cik="110", prior=["OLDX"]),
        _u("HHH:12:2010", "HHH", "active", "2010-01-01", cik="120"),
        _u("DEAD:13:2010", "DEAD", "delisted", "2010-01-01", "2016-02-10", "bankruptcy", True, "130", basis="nasdaq_status_updates"),  # no bars at all
    ]
    pd.DataFrame(uni)[UNIVERSE_COLS].to_parquet(data / "universe" / "universe.parquet", index=False)

    cal = pd.DataFrame({"date": [d.strftime("%Y-%m-%d") for d in SESSIONS], "open": "09:30", "close": "16:00", "settlement_date": "", "early_close": False})
    cal.to_parquet(data / "bars" / "calendar.parquet", index=False)
    (data / "bars" / "_state" / "run.json").write_text(json.dumps({"start": "2016-01-04", "end": "2016-12-30", "feed": "sip"}))

    man = pd.DataFrame([dict(symbol=s, pull=(s != "ZXYZ"), in_universe=(s != "NOUN"), reused_ticker=(s == "EEE"), valid_shape=True, in_alpaca_active=True,
                            in_alpaca_inactive=False, alpaca_exchanges="NYSE" if s == "NOUN" else "NASDAQ", origin="universe")
                        for s in ["AAA", "BBB", "CCC", "DDD", "EEE", "GGG", "ZXYZ", "OLDX", "NEWX", "HHH", "DEAD", "NOUN"]])
    man.to_parquet(data / "bars" / "symbol_manifest.parquet", index=False)

    eras = pd.DataFrame([
        dict(security_id="EEE:5:2005", symbol="EEE", asof_date=None, skip_reason="era_ends_before_2016", era_ok=False, asof_changes_era=None),
        dict(security_id="EEE:6:2016", symbol="EEE", asof_date="2016-06-01", skip_reason="", era_ok=True, asof_changes_era=False)])
    eras.to_parquet(data / "bars" / "reuse_eras.parquet", index=False)

    sym = pd.DataFrame([dict(symbol=s, kind="large_cap" if s == "AAA" else "merger", u_delist_date="2016-03-10", u_delist_reason="merger", alpaca_first="2016-01-04",
                             alpaca_last="2016-03-09", tiingo_first="2016-01-04", tiingo_last="2016-03-10", days_compared=n, close_within_0p5pct=1.0, volume_ratio_median=1.05,
                             alpaca_missing_sessions=0, tiingo_traded_after_delist=ta, alpaca_traded_after_delist=0, alpaca_longest_flat_run=fl, flags=None)
                        for s, n, ta, fl in [("AAA", 4, 0, 0), ("BBB", 3, 2, 31), ("PTRA", 0, 0, 0)]])
    sym.to_csv(data / "reports" / "crosscheck" / "symbols.csv", index=False)
    days = pd.DataFrame({"symbol": ["AAA"] * 4 + ["BBB"] * 3 + ["BBB"], "date": pd.to_datetime(["2016-01-04", "2016-01-05", "2016-01-06", "2016-01-07", "2016-01-04", "2016-01-05", "2016-01-06", "2016-01-07"]),
                         "in_alpaca": [True] * 8, "in_tiingo": [True] * 7 + [False], "close_rel_diff": [0.0, 0.001, 0.0, 0.02, 0.0, 0.0, 0.0, np.nan],
                         "a_volume": [100.0] * 8, "t_volume": [95.0] * 8, "volume_ratio": [1.05] * 8, "cause": ["", "", "", "closing print differs", "", "", "", "Alpaca-only"]})
    days.to_parquet(data / "reports" / "crosscheck" / "days.parquet", index=False)
    return data
