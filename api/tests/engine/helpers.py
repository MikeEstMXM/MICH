"""Tiny builders so the golden tests read like the arithmetic in their comments."""
from __future__ import annotations

from datetime import date, timedelta

from mich_engine import Bar, MarketData, SecurityData


def weekdays(start: date, n: int) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def security(sid: str, sessions: list[date], closes: list[float | None], opens: list[float | None] | None = None,
             first: int | None = None, last: int | None = None, delisted: bool = False, name: str | None = None) -> SecurityData:
    """closes[i] is the close on sessions[i]; None means no bar that session (a gap, or outside the life).
    first/last are session indexes of the first and last trade (default: first/last non-None close)."""
    opens = opens or closes
    bars = {}
    for d, o, c in zip(sessions, opens, closes):
        if c is not None:
            bars[d] = Bar(o if o is not None else c, max(o or c, c), min(o or c, c), c)
    idx = [i for i, c in enumerate(closes) if c is not None]
    f = idx[0] if first is None else first
    l = idx[-1] if last is None else last
    return SecurityData(id=sid, symbol=sid.split("@")[0], name=name, bars=bars, first_date=sessions[f],
                        last_date=sessions[l], delisted=delisted)


def market(sessions: list[date], *secs: SecurityData) -> MarketData:
    return MarketData(sessions=sessions, securities={s.id: s for s in secs})
