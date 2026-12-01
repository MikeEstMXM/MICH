"""A tiny world: 12 weekday sessions from 2024-01-02, bars for a few symbols, and membership spells to match."""
from __future__ import annotations

from datetime import date, timedelta
from pathlib import Path

import pandas as pd
import pytest

N = 12


def sessions() -> list[date]:
    out, d = [], date(2024, 1, 2)
    while len(out) < N:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


S = sessions()  # Tue 2 Jan .. Wed 17 Jan (the 15th, a holiday, is not modelled: plain weekdays)


def write_bars(root: Path, series: dict[str, list[date]]) -> Path:
    """series: symbol -> dates that have a raw bar."""
    for sym, days in series.items():
        p = root / "bars" / "adjustment=raw" / f"letter={sym[0]}"
        p.mkdir(parents=True, exist_ok=True)
        f = p / "part-0.parquet"
        new = pd.DataFrame({"symbol": sym, "date": days, "close": 1.0})
        old = pd.read_parquet(f) if f.exists() else new.iloc[:0]
        pd.concat([old, new]).to_parquet(f, index=False)
    cal = pd.DataFrame({"date": [d.isoformat() for d in S + [S[-1] + timedelta(days=i) for i in range(1, 4)]]})  # + future sessions
    cal.to_parquet(root / "bars" / "calendar.parquet", index=False)
    return root


def spell(spell_id, ticker, added, removed=None, start=None, end=None, cik="0000000001", name=None):
    return dict(spell_id=spell_id, issuer_cik=cik, company_name=name or ticker, ticker_current=ticker, ticker_at_start=start or ticker,
                ticker_at_end=end or ticker, added_date=pd.Timestamp(added), removed_date=pd.Timestamp(removed) if removed else pd.NaT,
                still_member=removed is None, flags="")


def seg(spell_id, symbol, f, t):
    return dict(spell_id=spell_id, ticker_current=symbol, symbol=symbol, from_date=pd.Timestamp(f), to_date=pd.Timestamp(t), days=0)


@pytest.fixture()
def world(tmp_path):
    nas, out = tmp_path / "nasdaq", tmp_path / "sp500"
    src = out / "source"
    src.mkdir(parents=True)
    write_bars(nas, {
        "AAA": S,                       # member the whole time
        "BBB": S[:6],                   # member until the 8th (removed), bars stop
        "NEW": S[3:],                   # rename OLD -> NEW on S[3]
        "OLD": S[:3],
        "ZZZ": S[:2] + S[8:],           # a later, different company reuses ZZZ: must never be tagged
        "CCC": S,                       # joins on S[5], leaves on S[9]
    })
    members = pd.DataFrame([
        spell("SP0001", "AAA", "2000-01-03"),
        spell("SP0002", "BBB", "2000-01-03", removed=S[6]),
        spell("SP0003", "NEW", "2000-01-03", start="OLD", end="NEW"),
        spell("SP0004", "ZZZ", "2000-01-03", removed="2024-01-05"),      # no bars for it in the map: asof only
        spell("SP0005", "CCC", S[5], removed=S[9]),
    ])
    bars_map = pd.DataFrame([
        seg("SP0001", "AAA", S[0], S[-1]),
        seg("SP0002", "BBB", S[0], S[5]),
        seg("SP0003", "OLD", S[0], S[2]), seg("SP0003", "NEW", S[3], S[-1]),
        seg("SP0005", "CCC", S[5], S[8]),
    ])
    members.to_parquet(src / "membership.parquet", index=False)
    bars_map.to_parquet(src / "membership_bars_symbol_map.parquet", index=False)
    return dict(nasdaq=nas, out=out, source=src, members=members, bars_map=bars_map)
