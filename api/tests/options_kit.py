"""Builds a small options-results directory (the same files scripts/run_options.py publishes) from synthetic runs."""
from __future__ import annotations

import math
from datetime import date, timedelta
from pathlib import Path

from scripts import run_options as ro


def sessions(first: date, n: int) -> list[date]:
    out, d = [], first
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


def fake_run(name: str, days: list[date], drift: float, wobble: float = 0.01, start: float = 100_000.0) -> dict:
    """What HistoricalBacktestEngine.run_strategy returns, reduced to the fields the conversion reads."""
    nav, pts = start, []
    for i, d in enumerate(days):
        nav *= 1 + drift + wobble * math.sin(i / 3.0)
        pts.append({"date": d.isoformat(), "timestamp": d.isoformat() + "T21:00:00+00:00", "spot": 300 + i, "nav": nav, "cash": 1.0, "shares": 3, "positions_count": 0})
    return {"strategy": name, "initial_capital": start, "final_nav": nav, "equity_curve": pts}


PERIODS = [{"id": "2020", "label": "2020", "from": "2020-01-02", "to": "2021-01-04", "sessions": 0},
           {"id": "2010-2015", "label": "2010\u20132015", "from": "2010-01-04", "to": "2011-06-01", "sessions": 0}]


def strategy_entry(key: str, label: str = "Label") -> dict:
    return {"key": key, "label": label, "description": f"{key} description", "params": [{"key": "target_dte", "label": "Days to expiry", "value": "30"}]}


def build(out: Path, strategy_keys=("SPY_30D_95_110_COLLAR", "TREND_PUT_SPREAD"), commit: str = "c" * 40) -> dict:
    """Write a results dir for the given strategies x PERIODS; returns the manifest."""
    strategies = [strategy_entry(k, f"{k} label") for k in strategy_keys]
    periods, results = [], {}
    for per in PERIODS:
        first = date.fromisoformat(per["from"])
        days = sessions(first, 300)
        p = {**per, "to": days[-1].isoformat(), "sessions": len(days)}
        periods.append(p)
        bench = fake_run("SPY_BUY_HOLD", days, 0.0004)
        for i, st in enumerate(strategies):
            results[(st["key"], p["id"])] = ro.convert(st, p, fake_run(st["key"], days, 0.0002 + 0.0001 * i), bench)
    return ro.publish(out, strategies, periods, results, {"commit": commit, "branch": "main", "dirty": False}, 1.5)
