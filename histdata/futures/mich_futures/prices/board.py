"""Resolved contract bars + the v1 document (names, groups, positioning) -> the price board and one detail document per market.

No I/O here; run.py writes the result. Two kinds of document, so a phone opens a small one and fetches the rest per market:

  board     every market with its most active contract: expiry, price, daily change, volume. About 40 KB for 130 markets.
  detail    one market: every live expiry (price, date, change, volume, open interest), the price history of the most active contract,
            the last HISTORY_SESSIONS sessions of every live expiry (to draw the curve and compare expiries), the CFTC positioning.

Definitions (each has a test):
  live          a contract is live if it has a bar on the market's newest session; one that missed the newest session is still live when
                it has the session before it, unless its expiry month is the current month (then it has expired or been dropped).
  most active   the live contract with a bar on the newest session and the highest volume that day, then open interest, then the nearest
                expiry. A market whose contracts all have zero volume (settlement-only index series) gets its nearest expiry.
  ended         a market whose newest session is more than ENDED_DAYS behind the newest session of any market is not published (SGX mini
                JGB stopped on 2026-02-06); it is listed in `Output.ended`.
  open interest None while the vendor has not published it (the newest session's bars come with 0 until the next night).
  change        last close minus the previous close of THE SAME contract (so a roll never shows as a move); None when the previous bar of
                that contract is more than 7 days older.
Prices are as traded, never adjusted. No flags or wording about quality go into these documents.
"""
from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass

from .. import build as v1build
from ..definitions import HEADLINE, HEADLINE_SYMBOLS, market_for
from .resolve import Contract, Resolved
from .units import unit_for

SCHEMA = 1
HISTORY_SESSIONS = 260          # sessions of every live expiry in a detail document (about a year)
MAX_GAP_DAYS = 7                # a change is not computed across a longer gap
ENDED_DAYS = 10                 # a market whose newest session is this far behind the newest market's has stopped trading: not on the board


def _clean(x: float) -> float:
    """Kill float noise from a subtraction (0.0064 - 0.0063) without touching real digits."""
    return float(f"{x:.10g}")


@dataclass
class Output:
    board: dict
    details: dict[str, dict]
    skipped: list[str]          # markets with bars but no live contract
    ended: list[str]            # markets that stopped trading (newest session far behind the others')


def _days(a: str, b: str) -> int:
    from datetime import date
    return (date.fromisoformat(a) - date.fromisoformat(b)).days


def live_contracts(contracts: dict[str, Contract]) -> tuple[list[Contract], str, list[str]]:
    """(live contracts sorted by expiry, newest session, sessions of the market)."""
    sessions = sorted({d for c in contracts.values() for d in c.bars})
    if not sessions:
        return [], "", []
    newest = sessions[-1]
    prev = sessions[-2] if len(sessions) > 1 else None
    live = []
    for month in sorted(contracts):
        c = contracts[month]
        if not c.bars:
            continue
        last = max(c.bars)
        if last == newest:
            live.append(c)
        elif prev is not None and last == prev and month > newest[:7]:
            live.append(c)
    return live, newest, sessions


def _row(c: Contract) -> dict:
    dates = sorted(c.bars)
    last = dates[-1]
    b = c.bars[last]
    change = pct = None
    if len(dates) > 1:
        pb = c.bars[dates[-2]]
        if _days(last, dates[-2]) <= MAX_GAP_DAYS and pb["close"]:
            change = _clean(b["close"] - pb["close"])
            pct = round(100.0 * (b["close"] - pb["close"]) / abs(pb["close"]), 3)
    # open interest of the newest session is published a day late: a preliminary bar with traded volume and no open interest has none yet
    oi = None if (b["status"] != "final" and not b["open_interest"] and b["volume"] > 0) else int(b["open_interest"])
    return {"contract": c.code, "expiry": c.expiry_month, "price": b["close"], "date": last, "change": change, "change_pct": pct,
            "volume": int(b["volume"]), "open_interest": oi, "source": b["source"], "final": b["status"] == "final"}


def most_active(live: list[Contract], newest: str) -> Contract | None:
    cands = [c for c in live if newest in c.bars]
    if not cands:
        return None
    return sorted(cands, key=lambda c: (-c.bars[newest]["volume"], -c.bars[newest]["open_interest"], c.expiry_month))[0]


def _positioning(doc: dict | None) -> dict | None:
    return doc if doc else None


def build_market(sym: str, contracts: dict[str, Contract], headline: bool, positioning: dict | None) -> tuple[dict, dict] | None:
    live, newest, sessions = live_contracts(contracts)
    top = most_active(live, newest)
    if top is None:
        return None
    d = market_for(sym)
    d.pop("cftc", None)
    currency, unit = unit_for(sym)
    ident = {"symbol": sym, "name": d["name"], "group": d["group"], "subgroup": d["subgroup"], "etf": d["etf"], "main": d["main"],
             "relation": d["relation"], "headline": headline, "currency": currency, "unit": unit}
    rows = [_row(c) for c in live]
    top_row = next(r for r in rows if r["contract"] == top.code)
    item = {**ident, **{k: top_row[k] for k in ("contract", "expiry", "price", "date", "change", "change_pct", "volume", "open_interest")},
            "expiries": len(rows)}
    tail = sessions[-HISTORY_SESSIONS:]
    hist_dates = sorted(top.bars)
    detail = {
        **ident, "as_of": newest, "most_active": top.code, "expiries": rows,
        "history": {"contract": top.code, "dates": hist_dates, "close": [top.bars[x]["close"] for x in hist_dates],
                    "volume": [int(top.bars[x]["volume"]) for x in hist_dates]},
        "curve": {"dates": tail, "contracts": {c.code: [c.bars[x]["close"] if x in c.bars else None for x in tail] for c in live}},
        "positioning": _positioning(positioning),
    }
    return item, detail


def build(res: Resolved, sentiment: dict | None) -> Output:
    pos = {m["symbol"]: m.get("positioning") for m in (sentiment or {}).get("markets", [])}
    items, details, skipped, ended = [], {}, [], []
    built_all: dict[str, tuple[dict, dict]] = {}
    for sym in sorted(res.contracts):
        built = build_market(sym, res.contracts[sym], sym in HEADLINE_SYMBOLS, pos.get(sym))
        if built is None:
            if any(c.bars for c in res.contracts[sym].values()):
                skipped.append(sym)
            continue
        built_all[sym] = built
    newest_any = max((v[0]["date"] for v in built_all.values()), default=None)
    for sym, (it, det) in built_all.items():
        if _days(newest_any, it["date"]) > ENDED_DAYS:
            ended.append(sym)
            continue
        items.append(it)
        details[sym] = det
    names = {m["symbol"]: m["name"] for m in items}
    items.sort(key=v1build._sorter(names))
    as_of = max((m["date"] for m in items), default=None)
    reports = [m["positioning"]["report_date"] for m in details.values() if m["positioning"]]
    board = {"schema": SCHEMA, "as_of": as_of, "positioning_as_of": max(reports) if reports else None,
             "headline": [{"symbol": s, "group": g} for s, g in HEADLINE], "groups": v1build.GROUPS, "markets": items}
    # the version covers everything served, so a changed detail file always changes the board
    body = json.dumps([board, details], sort_keys=True, separators=(",", ":"))
    version = hashlib.sha256(body.encode()).hexdigest()[:16]
    board["version"] = version
    for m in details.values():
        m["version"] = version
    return Output(board, details, sorted(skipped), sorted(ended))


def dumps(doc: dict) -> bytes:
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
