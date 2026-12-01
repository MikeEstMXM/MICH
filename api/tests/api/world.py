"""A tiny synthetic data folder with the same layout as ~/data/mich/nasdaq, built for the API tests.

Sessions: 60 weekdays from 2024-01-02 (index 0..59). The calendar file also lists 10 *future* sessions with no bars,
like the real one (it runs to 2026-12-31 while bars stop on 2026-11-27).

Symbols (adjusted close in brackets where it matters):
  AAA  full history, raw 100 + i, adjusted = raw * 0.9 until a "dividend" on session 30, then = raw
  QQQ  benchmark, full history, close 200 * 1.01**i
  BBB  trades sessions 0-29 then Alpaca-style flat zero-volume bars to the end; universe: delisted, terminal
  CCC  reused ticker: life 1 sessions 0-19 at ~10, dormant, life 2 sessions 40-59 at ~100
  DDD  starts trading on session 20; no bar on session 35 (a gap)
  EEE  adjusted prices negative from session 10
  ZZZ  trades the whole time, not in the universe (no name)
  FFF  renamed to GGG: row delisted but not terminal, successor GGG
"""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pandas as pd

N = 60
FUTURE = 10


def sessions() -> list[date]:
    out, d = [], date(2024, 1, 2)
    while len(out) < N + FUTURE:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


S = sessions()[:N]


def _bar(sym, i, raw_close, adj_factor=1.0, volume=1000, opn=None):
    o = opn if opn is not None else raw_close
    return {"symbol": sym, "date": S[i], "raw": dict(open=o, high=max(o, raw_close), low=min(o, raw_close), close=raw_close, volume=volume),
            "adj": dict(open=o * adj_factor, high=max(o, raw_close) * adj_factor, low=min(o, raw_close) * adj_factor,
                        close=raw_close * adj_factor, volume=volume)}


def all_bars() -> list[dict]:
    rows = []
    for i in range(N):
        rows.append(_bar("AAA", i, 100.0 + i, 0.9 if i < 30 else 1.0, opn=99.5 + i))
        rows.append(_bar("QQQ", i, 200 * 1.01 ** i))
        rows.append(_bar("ZZZ", i, 50.0 + (i % 5)))
        if i <= 29:
            rows.append(_bar("BBB", i, 20.0 - 0.2 * i))
        else:
            rows.append(_bar("BBB", i, 20.0 - 0.2 * 29, volume=0))  # flat zero-volume tail
        if i <= 19:
            rows.append(_bar("CCC", i, 10.0 + 0.1 * i))
        if i >= 40:
            rows.append(_bar("CCC", i, 100.0 + (i - 40)))
        if i >= 20 and i != 35:
            rows.append(_bar("DDD", i, 30.0 + (i - 20)))
        rows.append(_bar("EEE", i, 40.0, adj_factor=1.0 if i < 10 else -1.0))
        if i <= 39:
            rows.append(_bar("FFF", i, 70.0 + i))
        if i >= 40:
            pass
        rows.append(_bar("GGG", i, 70.0 + i)) if i >= 0 else None
    return rows


def build(root: Path) -> Path:
    bars = root / "bars"
    rows = all_bars()
    for adj, key in (("raw", "raw"), ("all", "adj")):
        by_letter: dict[str, list[dict]] = {}
        for r in rows:
            by_letter.setdefault(r["symbol"][0], []).append(
                {"symbol": r["symbol"], "date": r["date"], **{k: v for k, v in r[key].items()},
                 "trade_count": 10, "vwap": r[key]["close"], "letter": r["symbol"][0]})
        for L, rs in by_letter.items():
            p = bars / f"adjustment={adj}" / f"letter={L}"
            p.mkdir(parents=True, exist_ok=True)
            df = pd.DataFrame(rs).sort_values(["symbol", "date"])
            df["date"] = pd.to_datetime(df["date"]).dt.date
            df.to_parquet(p / "part-0.parquet", index=False)
    cal = pd.DataFrame({"date": [d.isoformat() for d in sessions()], "open": "09:30", "close": "16:00",
                        "settlement_date": [d.isoformat() for d in sessions()], "early_close": False})
    cal.to_parquet(bars / "calendar.parquet", index=False)
    uni = pd.DataFrame([
        dict(symbol="AAA", name="Alpha Apple Inc. - Common Stock", security_type="common", status="active", list_date="1990-01-01",
             delist_date=None, delist_reason=None, successor_symbol=None, terminal_delisting=False, last_seen_date="2026-11-30"),
        dict(symbol="QQQ", name="Invesco QQQ Trust, Series 1", security_type="etf", status="active", list_date="2011-10-10",
             delist_date=None, delist_reason=None, successor_symbol=None, terminal_delisting=False, last_seen_date="2026-11-30"),
        dict(symbol="BBB", name="Bravo Bankrupt Corp. - Common Stock", security_type="common", status="delisted", list_date="2010-01-01",
             delist_date=date(2024, 2, 20).isoformat(), delist_reason="bankruptcy", successor_symbol=None, terminal_delisting=True,
             last_seen_date="2024-02-01"),
        dict(symbol="CCC", name="Charlie Old Co - Common Stock", security_type="common", status="delisted", list_date="2010-01-01",
             delist_date=date(2024, 1, 30).isoformat(), delist_reason="merger", successor_symbol=None, terminal_delisting=True,
             last_seen_date="2024-01-30"),
        dict(symbol="CCC", name="Charlie New Holdings - Common Stock", security_type="common", status="active", list_date="2024-02-20",
             delist_date=None, delist_reason=None, successor_symbol=None, terminal_delisting=False, last_seen_date="2026-11-30"),
        dict(symbol="DDD", name="Delta Debut Inc. - Common Stock", security_type="common", status="active", list_date="2024-02-01",
             delist_date=None, delist_reason=None, successor_symbol=None, terminal_delisting=False, last_seen_date="2026-11-30"),
        dict(symbol="EEE", name="Echo Broken Data - Common Stock", security_type="common", status="active", list_date="2000-01-01",
             delist_date=None, delist_reason=None, successor_symbol=None, terminal_delisting=False, last_seen_date="2026-11-30"),
        dict(symbol="FFF", name="Foxtrot Old Name - Common Stock", security_type="common", status="delisted", list_date="2000-01-01",
             delist_date=None, delist_reason=None, successor_symbol="GGG", terminal_delisting=False, last_seen_date="2024-02-27"),
        dict(symbol="GGG", name="Golf New Name - Common Stock", security_type="common", status="active", list_date="2024-02-27",
             delist_date=None, delist_reason=None, successor_symbol=None, terminal_delisting=False, last_seen_date="2026-11-30"),
        dict(symbol="WWWW", name="Warrant Only Warrants", security_type="warrant", status="active", list_date="2024-01-01",
             delist_date=None, delist_reason=None, successor_symbol=None, terminal_delisting=False, last_seen_date="2026-11-30"),
        dict(symbol=None, name="No symbol", security_type="common", status="delisted", list_date=None, delist_date=None, delist_reason=None,
             successor_symbol=None, terminal_delisting=False, last_seen_date=None),
    ])
    (root / "universe").mkdir(parents=True, exist_ok=True)
    uni.to_parquet(root / "universe" / "universe.parquet", index=False)
    return root


def build_index(root: Path) -> Path:
    """A synthetic index-membership folder (what histdata/sp500 writes): spans only, basis 'bars' rows count.
      AAA  member sessions 0..44, then out
      DDD  member from session 25 (it started trading on 20) onwards
      CCC  member from session 45 on: only its second life (sessions 40-59) is ever a member
      BBB  an 'asof' row only (no bars matched): must be ignored
    """
    import json

    rows = [
        dict(index_id="sp500", spell_id="SP1", symbol="AAA", symbol_basis="bars", from_date=date(1990, 1, 2), to_date=S[44]),
        dict(index_id="sp500", spell_id="SP2", symbol="DDD", symbol_basis="bars", from_date=S[25], to_date=None),
        dict(index_id="sp500", spell_id="SP3", symbol="CCC", symbol_basis="bars", from_date=S[45], to_date=None),
        dict(index_id="sp500", spell_id="SP4", symbol="BBB", symbol_basis="asof", from_date=S[0], to_date=None),
    ]
    root.mkdir(parents=True, exist_ok=True)
    pd.DataFrame(rows).to_parquet(root / "index_membership_spans.parquet", index=False)
    (root / "BUILD.json").write_text(json.dumps({"index_id": "sp500", "as_of": "2024-03-28", "bars_last_session": S[-1].isoformat()}))
    return root
