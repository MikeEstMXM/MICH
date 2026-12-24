"""Bars + CFTC reports -> the sentiment document (a plain dict; run.py writes it). No I/O here."""
from __future__ import annotations

import hashlib
import json
from datetime import date

from . import compute, config
from .bars import Raw as Bar
from .cftc import history
from .definitions import HEADLINE, HEADLINE_SYMBOLS, market_for

SCHEMA_VERSION = 1
POSITIONING_STALE_DAYS = 21     # a market whose last CFTC report is this far behind the newest one is flagged
GROUPS = ["Stocks", "Bonds", "Commodities", "Others"]


def _sig(x: float) -> float:
    """8 significant digits: keeps 0.00069 (KRW) and 47005.0 alike without float noise from re-basing."""
    return float(f"{x:.8g}")


def _market(sym: str, bars: dict[str, Bar], newest: str, pos_hist: dict) -> dict:
    d = market_for(sym)
    dates = sorted(bars)
    bad = compute.bad_bars([bars[x][3] for x in dates])
    bad_dates = [dates[i] for i in bad]
    dates = [x for x in dates if x not in set(bad_dates)]         # a vendor spike is left out of every number and the chart
    closes = [bars[x][3] for x in dates]
    vols = [bars[x][4] for x in dates]
    q = compute.quality(closes, vols, dates[-1], newest)
    q["bad_bars"] = bad_dates
    live = not (q["stale"] or q["ended"])
    cftc = d.pop("cftc")
    pos = None
    if cftc:
        (dataset, participant), code = cftc
        p = compute.positioning(pos_hist.get((dataset, participant, code), []), config.CFTC_WINDOW)
        if p:
            pos = {**p, "participant": participant, "dataset": dataset, "code": code}
    tail = dates[-config.CHART_MAX:]
    return {
        "symbol": sym,
        **d,
        "headline": sym in HEADLINE_SYMBOLS,
        "last_date": dates[-1],
        "last_close": _sig(closes[-1]),
        "bars": len(dates),
        "moves": compute.moves(closes) if not q["ended"] else {f"d{n}": None for n in compute.MOVE_SESSIONS},
        "trend": compute.trend(closes) if live else None,
        "flags": q,
        "chart": {"dates": tail, "close": [_sig(bars[x][3]) for x in tail]},
        "positioning": pos,
    }


def _sorter(names: dict[str, str]):
    """Headline markets first (plan order); then by group and subgroup, each main market followed by its smaller listings."""
    def key(m: dict) -> tuple:
        if m["headline"]:
            return (0, HEADLINE_SYMBOLS.index(m["symbol"]), "", "", 0, "")
        g = GROUPS.index(m["group"]) if m["group"] in GROUPS else len(GROUPS)
        main = m["main"]
        root = names.get(main, m["name"]) if main else m["name"]
        return (1, g, m["subgroup"], root, 1 if main else 0, m["name"])
    return key


def build(bars: dict[str, dict[str, Bar]], cftc_rows: list[tuple]) -> dict:
    live = {s: b for s, b in bars.items() if b}
    if not live:
        raise ValueError("no bars")
    newest = max(max(b) for b in live.values())
    pos_hist = history(cftc_rows)
    markets = [_market(s, b, newest, pos_hist) for s, b in live.items()]
    markets.sort(key=_sorter({m['symbol']: m['name'] for m in markets}))
    by = {m["symbol"]: m for m in markets}
    if report_dates_all := [m["positioning"]["report_date"] for m in markets if m["positioning"]]:
        newest_report = date.fromisoformat(max(report_dates_all))
        for m in markets:
            p = m["positioning"]
            if p:
                p["stale"] = (newest_report - date.fromisoformat(p["report_date"])).days > POSITIONING_STALE_DAYS
    sm = compute.summary({s: by[s]["trend"] if s in by else None for s in HEADLINE_SYMBOLS})
    report_dates = [m["positioning"]["report_date"] for m in markets if m["positioning"]]
    doc = {
        "schema": SCHEMA_VERSION,
        "as_of": newest,
        "positioning_as_of": max(report_dates) if report_dates else None,
        "headline": [{"symbol": s, "group": g} for s, g in HEADLINE],
        "groups": GROUPS,
        "summary": sm,
        "markets": markets,
    }
    body = json.dumps(doc, sort_keys=True, separators=(",", ":"))
    doc["version"] = hashlib.sha256(body.encode()).hexdigest()[:16]
    return doc


def dumps(doc: dict) -> bytes:
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
