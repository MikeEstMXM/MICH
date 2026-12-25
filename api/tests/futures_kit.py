"""Synthetic futures folders in the shape histdata/futures writes: the price board, its detail documents, the front-month files and the
closes behind the Trend view (sentiment.json, with the job's flags and wording included so tests can see them dropped).

Nothing here is real: names are real markets', every number is made up (formulas of the day index, so they are the same on every run).
"""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

VERSION = "0123456789abcdef"
AS_OF = "2026-12-23"
GROUPS = ["Stocks", "Bonds", "Commodities", "Others"]


def sessions(n: int, end: date = date(2026, 12, 23)) -> list[str]:
    """The last `n` weekdays up to `end`, oldest first."""
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return out[::-1]


def _ident(symbol: str, name: str, group: str, subgroup: str, *, etf=None, main=None, relation=None, headline=False, currency="USD", unit="index points",
           decimals=2) -> dict:
    return {"symbol": symbol, "name": name, "group": group, "subgroup": subgroup, "etf": etf, "main": main, "relation": relation, "headline": headline,
            "currency": currency, "unit": unit, "decimals": decimals}


def _row(code: str, expiry: str, price: float, prev: float, volume: int, day: str = AS_OF, oi: int | None = None) -> dict:
    change = round(price - prev, 6)
    return {"contract": code, "expiry": expiry, "price": price, "date": day, "change": change, "change_pct": round(100 * change / prev, 3), "volume": volume,
            "open_interest": oi}


# market: (ident, [(code, expiry, price, previous close, volume)], has a front series, has positioning)
MARKETS = {
    "ES": (_ident("ES", "S&P 500", "Stocks", "US indexes", etf="SPY", headline=True), [("ESH27", "2027-03", 5000.25, 4980.0, 900_000), ("ESM27", "2027-06", 5030.5, 5010.25, 1_500),
                                                                                   ("ESU27", "2027-09", 5061.0, 5041.5, 90)], True, True),
    "MES": (_ident("MES", "Micro S&P 500", "Stocks", "US indexes", main="ES", relation="micro"), [("MESH27", "2027-03", 5000.25, 4980.0, 120_000)], False, False),
    "ZN": (_ident("ZN", "10-year Treasury", "Bonds", "US Treasuries", etf="IEF", headline=True, unit="percent of face value", decimals=3),
           [("ZNH27", "2027-03", 110.5, 110.25, 700_000), ("ZNM27", "2027-06", 110.75, 110.5, 4_000)], False, True),
    "GC": (_ident("GC", "Gold", "Commodities", "Metals", etf="GLD", headline=True, unit="US dollars per troy ounce", decimals=1),
           [("GCG27", "2027-02", 2100.5, 2110.0, 80_000), ("GCJ27", "2027-04", 2112.0, 2121.0, 9_000), ("GCM27", "2027-06", 2124.5, 2134.0, 800)], True, False),
}
HEADLINE = [("ES", "Stocks"), ("ZN", "Bonds"), ("GC", "Commodities")]
POSITIONING = {"side": "long", "net_pct": 48.02, "percentile": 77.2, "change_pts": 14.38, "report_date": "2026-12-21", "participant": "Asset Manager"}


def _closes(base: float, step: float, n: int) -> list[float]:
    return [round(base + step * i + 0.25 * (i % 3), 2) for i in range(n)]


def board_and_details(*, version: str = VERSION) -> tuple[dict, dict[str, dict], dict[str, dict]]:
    """(board, details by symbol, front documents by symbol)."""
    days = sessions(8)
    items, details, fronts = [], {}, {}
    for sym, (ident, contracts, has_front, has_pos) in MARKETS.items():
        rows = [_row(*c) for c in contracts]
        top = rows[0]
        items.append({**ident, **top, "expiries": len(rows)})
        last = contracts[0][2]
        hist = _closes(last - 7 * 3.0, 3.0, 8)
        hist[-1] = last
        detail = {**ident, "as_of": AS_OF, "most_active": top["contract"], "expiries": rows,
                  "history": {"contract": top["contract"], "dates": days, "close": hist, "volume": [1000 * (i + 1) for i in range(8)]},
                  "curve": {"dates": days, "contracts": {c[0]: [None if (i == 0 and j) else round(c[2] - (7 - i) * 2.0, 2) for i in range(8)] for j, c in enumerate(contracts)}},
                  "positioning": dict(POSITIONING) if has_pos else None, "front": None, "version": version}
        if has_front:
            fd = sessions(12)
            fronts[sym] = {"schema": 1, "symbol": sym, "dates": fd, "close": _closes(last - 40.0, 3.5, 12)}
            detail["front"] = {"first": fd[0], "last": fd[-1]}
        details[sym] = detail
    board = {"schema": 1, "as_of": AS_OF, "positioning_as_of": "2026-12-21", "headline": [{"symbol": s, "group": g} for s, g in HEADLINE], "groups": GROUPS,
             "markets": items, "version": version}
    return board, details, fronts


def write_json(path: Path, doc) -> Path:
    """Atomically, like the job (a temp file renamed into place)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(doc))
    tmp.replace(path)
    return path


def build_prices(directory: Path, *, version: str = VERSION) -> dict:
    """prices/board.json, prices/<version>/<SYM>.json and prices/front/<SYM>.json; returns the documents written."""
    board, details, fronts = board_and_details(version=version)
    for sym, d in details.items():
        write_json(directory / "prices" / version / f"{sym}.json", d)
    for sym, f in fronts.items():
        write_json(directory / "prices" / "front" / f"{sym}.json", f)
    write_json(directory / "prices" / "board.json", board)     # last, like the job
    return {"board": board, "details": details, "fronts": fronts}


# -- sentiment.json: what the Trend view's closes come from -------------------------------------------------------------
def market(symbol: str, *, n: int = 30, trend="flat") -> dict:
    dates = sessions(n)
    close = [round(100 + i * 0.5, 2) for i in range(n)]
    return {
        "symbol": symbol, "name": f"Market {symbol}", "group": "Stocks", "subgroup": "US indexes", "identified": True, "identity_basis": "verified",
        "etf": None, "main": None, "relation": None, "headline": False, "last_date": dates[-1], "last_close": close[-1], "bars": n,
        "moves": {"d1": 0.5, "d5": -1.25, "d21": 3.0}, "trend": trend,
        "flags": {"repeats": False, "stale": False, "no_volume": False, "ended": False, "unchanged_run": 0, "unchanged_share_60": 0.0, "bad_bars": []},
        "chart": {"dates": dates, "close": close},
        "positioning": {"side": "long", "net_pct": 12.5, "percentile": 70.0, "change_pts": 1.5, "report_date": "2026-12-21", "reports": 156,
                        "participant": "Asset Manager", "dataset": "gpe5-46if", "code": "13874A", "stale": False},
    }


def closes_doc(**over) -> dict:
    """A sentiment.json as the job writes it (its flags, wording and summary included): the API keeps `as_of` and each chart."""
    d = {
        "schema": 1, "as_of": AS_OF, "positioning_as_of": "2026-12-21",
        "headline": [{"symbol": s, "group": g} for s, g in HEADLINE], "groups": GROUPS,
        "summary": {"inputs": {"ES": "flat"}, "vix_trend": "flat", "thresholds": {"risk_at": 0.5, "safety_at": -0.5}, "state": "mixed", "text": "Mixed",
                    "missing": [], "scores": {"ES": 0}, "risk": 0.0, "safety": 0.0, "lean": 0.0},
        "markets": [market(s) for s in MARKETS], "version": "abc123",
    }
    d.update(over)
    return d


def build_closes(directory: Path, document: dict | None = None) -> Path:
    return write_json(directory / "sentiment.json", document or closes_doc())


def build(directory: Path) -> Path:
    """The whole folder; returns it."""
    build_prices(directory)
    build_closes(directory)
    return directory
