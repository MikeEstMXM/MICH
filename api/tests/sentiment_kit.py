"""A small sentiment.json in the shape histdata/futures writes (flags, wording and job internals included, so tests can see them dropped)."""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

NINE = ("ES", "NQ", "YM", "RTY", "HG", "ZN", "US", "GC", "DX")


def _dates(n: int = 60, end: date = date(2026, 12, 23)) -> list[str]:
    out, d = [], end
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d -= timedelta(days=1)
    return out[::-1]


def market(symbol: str, *, group="Stocks", subgroup="US indexes", name=None, main=None, headline=False, trend="flat", etf=None, positioning=True, n=60) -> dict:
    dates = _dates(n)
    close = [round(100 + i * 0.5, 2) for i in range(n)]
    return {
        "symbol": symbol, "name": name or f"Market {symbol}", "group": group, "subgroup": subgroup, "identified": True, "identity_basis": "verified",
        "etf": etf, "main": main, "relation": "micro" if main else None, "headline": headline, "last_date": dates[-1], "last_close": close[-1], "bars": n,
        "moves": {"d1": 0.5, "d5": -1.25, "d21": 3.0}, "trend": trend,
        "flags": {"repeats": False, "stale": False, "no_volume": False, "ended": False, "unchanged_run": 0, "unchanged_share_60": 0.0, "bad_bars": []},
        "chart": {"dates": dates, "close": close},
        "positioning": {"side": "long", "net_pct": 12.5, "percentile": 70.0, "change_pts": 1.5, "report_date": "2026-12-21", "reports": 156,
                        "participant": "Asset Manager", "dataset": "gpe5-46if", "code": "13874A", "stale": False} if positioning else None,
    }


def doc(**over) -> dict:
    markets = [market(s, headline=True, etf="SPY" if s == "ES" else None) for s in NINE]
    markets += [market("MES", main="ES", name="Micro S&P 500"), market("ZW", group="Commodities", subgroup="Grains", name="Wheat", positioning=False),
                market("ABC", group="Others", subgroup="Unidentified", name="ABC", trend=None, positioning=False)]
    d = {
        "schema": 1, "as_of": "2026-12-23", "positioning_as_of": "2026-12-21",
        "headline": [{"symbol": s, "group": "Stocks"} for s in NINE], "groups": ["Stocks", "Bonds", "Commodities", "Others"],
        "summary": {"inputs": {s: "flat" for s in NINE}, "vix_trend": "flat", "thresholds": {"risk_at": 0.5, "safety_at": -0.5}, "state": "mixed",
                    "text": "Mixed", "missing": [], "scores": {s: 0 for s in NINE}, "risk": 0.0, "safety": 0.0, "lean": 0.0},
        "markets": markets, "version": "abc123",
    }
    d.update(over)
    return d


def build(directory: Path, document: dict | None = None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "sentiment.json"
    tmp = directory / "sentiment.json.tmp"
    tmp.write_text(json.dumps(document or doc()))
    tmp.replace(path)
    return path
