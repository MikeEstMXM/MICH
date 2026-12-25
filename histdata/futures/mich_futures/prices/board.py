"""Resolved contract bars + the v1 document (names, groups, positioning) -> the price board and one detail document per market.

No I/O here; run.py writes the result. Two kinds of document, so a phone opens a small one and fetches the rest per market:

  board     every market with its most active contract: expiry, price, daily change, volume. About 40 KB for 130 markets.
  detail    one market: every live expiry (price, date, change, volume, open interest), the price history of the most active contract,
            the last HISTORY_SESSIONS sessions of every live expiry (to draw the curve and compare expiries), the CFTC positioning.
            `front`: first and last date of the market's front-month series file (prices/front/<SYM>.json, written by run.py), or null.

Definitions (each has a test):
  live          a contract is live if it has a bar on the market's newest session. One that missed the newest session but had the one before
                is still live when its contract month is two or more months after the newest session's month (it cannot have expired: crude
                oil, natural gas, heating oil, gasoline and Brent stop in the month BEFORE the one in their name), or one month after it while
                the newest session is thin (a market of THIN_MIN_CONTRACTS or more contracts, under THIN_SESSION of the day before's contracts
                have a bar: the vendor sent part of the day). Otherwise it has expired or been dropped (a contract never survives in its own month).
  most active   the live contract with the highest volume on its last bar, then open interest, then the nearest expiry. A preliminary
                last bar with no volume yet is ranked by the bar before it (the vendor fills the newest session in the next night). A market
                whose contracts all have zero volume (settlement-only index series) gets its nearest expiry.
  ended         a market whose newest session is more than ENDED_DAYS behind the newest session of any market is not published (SGX mini
                JGB stopped on 2026-02-06); it is listed in `Output.ended`.
  open interest None while the vendor has not published it (the newest session's bars come with 0 until the next night, Yahoo has none).
  change        last close minus the previous close of THE SAME contract (so a roll never shows as a move), and only when that previous bar is the
                market's session just before the bar's own (a contract with a hole in its bars shows none) and no more than 7 days older.
Prices are as traded, never adjusted. No flags or wording about quality go into these documents. `expiry` is the contract month, the month
the exchange puts in the name (the contract itself can stop earlier: see `live`).
"""
from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from decimal import Decimal

from .. import build as v1build
from ..definitions import HEADLINE, HEADLINE_SYMBOLS, market_for
from .resolve import Contract, Resolved
from .units import unit_for

SCHEMA = 1
HISTORY_SESSIONS = 260          # sessions of every live expiry in a detail document (about a year)
MAX_GAP_DAYS = 7                # a change is not computed across a longer gap
THIN_MIN_CONTRACTS = 5          # a market with fewer contracts than this has no "thin" sessions: one expiring contract would look like one
THIN_SESSION = 0.7              # share of the previous session's contracts a newest session must reach to count as complete
ENDED_DAYS = 10                 # a market whose newest session is this far behind the newest market's has stopped trading: not on the board


def _places(v: float) -> int:
    """Decimal places a number is written with (float noise past 10 significant digits ignored): 7441.5 -> 1, 0.0062195 -> 7, 58.0 -> 0."""
    return max(0, -Decimal(format(v, ".10g")).as_tuple().exponent)


def price_decimals(price: float, closes: list[float], expiry_prices: tuple[float, ...] | list[float] = ()) -> int:
    """How many decimals the page shows for this market: the most found in the price, the contract's last 20 closes and the prices of the other live expiries
    (a deferred SR3 trades at 95.9325 while the front one is 95.205), capped at 6 significant
    figures, but never below 2 for a price of 1 or more (28,142.25 keeps its quarter point; 105.890625 is shown as 105.891). For a price under 1
    the leading zeros do not count towards the 6 (0.0062195 keeps all seven). The page shows change, expiry prices, averages and readouts with the same."""
    raw = max(_places(v) for v in [*closes[-20:], price, *expiry_prices] if v is not None and math.isfinite(v))
    p = abs(price) or 1.0
    mag = math.floor(math.log10(p))
    cap = max(2, 6 - (mag + 1)) if p >= 1 else 6 + (-mag - 1)
    return min(raw, cap)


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


def _month_index(month: str) -> int:
    return int(month[:4]) * 12 + int(month[5:7])


def live_contracts(contracts: dict[str, Contract]) -> tuple[list[Contract], str, list[str]]:
    """(live contracts sorted by expiry, newest session, sessions of the market)."""
    sessions = sorted({d for c in contracts.values() for d in c.bars})
    if not sessions:
        return [], "", []
    newest = sessions[-1]
    prev = sessions[-2] if len(sessions) > 1 else None
    n_new = sum(1 for c in contracts.values() if newest in c.bars)
    n_prev = sum(1 for c in contracts.values() if prev and prev in c.bars)
    thin = prev is not None and n_prev >= THIN_MIN_CONTRACTS and n_new < THIN_SESSION * n_prev
    now = _month_index(newest[:7])
    live = []
    for month in sorted(contracts):
        c = contracts[month]
        if not c.bars:
            continue
        last = max(c.bars)
        if last == newest:
            live.append(c)
        elif prev is not None and last == prev and (_month_index(month) >= now + 2 or (thin and _month_index(month) >= now + 1)):
            live.append(c)
    return live, newest, sessions


def _row(c: Contract, session_pos: dict[str, int]) -> dict:
    dates = sorted(c.bars)
    last = dates[-1]
    b = c.bars[last]
    change = pct = None
    if len(dates) > 1:
        pd = dates[-2]
        pb = c.bars[pd]
        if session_pos.get(pd, -9) == session_pos.get(last, -1) - 1 and _days(last, pd) <= MAX_GAP_DAYS and pb["close"]:
            change = _clean(b["close"] - pb["close"])
            pct = round(100.0 * (b["close"] - pb["close"]) / abs(pb["close"]), 3)
    return {"contract": c.code, "expiry": c.expiry_month, "price": b["close"], "date": last, "change": change, "change_pct": pct,
            "volume": int(b["volume"]), "open_interest": _open_interest(b)}


def _open_interest(b: dict) -> int | None:
    """None when nobody has published it: Yahoo has none, and the vendor's newest session carries 0 until the next night."""
    oi = b["open_interest"]
    if oi is None or (b["status"] != "final" and not oi):
        return None
    return int(oi)


def _activity(c: Contract) -> tuple[float, float]:
    """(volume, open interest) to rank a contract by: its last bar's, or the bar before it while the last one is still unfilled."""
    dates = sorted(c.bars)
    b = c.bars[dates[-1]]
    vol, oi = b["volume"], b["open_interest"] or 0
    if len(dates) > 1:
        before = c.bars[dates[-2]]
        if b["status"] != "final" and not vol:
            vol = before["volume"]
        if not oi:
            oi = before["open_interest"] or 0
    return vol, oi


def most_active(live: list[Contract], newest: str) -> Contract | None:
    if not live:
        return None
    return sorted(live, key=lambda c: (-_activity(c)[0], -_activity(c)[1], c.expiry_month))[0]


def headlines(res: Resolved) -> dict[str, tuple[str | None, str]]:
    """Market -> (expiry month of its most active live contract, the date of that contract's last bar): what the board row of the market shows.
    A market with no live contract: (None, its newest bar of any contract). The job measures "current" on this date, so a market whose most active
    contract missed the session is not current even when a thinner contract of it has the bar."""
    out: dict[str, tuple[str | None, str]] = {}
    for sym, cs in res.contracts.items():
        live, newest, _ = live_contracts(cs)
        top = most_active(live, newest)
        if top is not None:
            out[sym] = (top.expiry_month, max(top.bars))
        elif any(c.bars for c in cs.values()):
            out[sym] = (None, max(d for c in cs.values() for d in c.bars))
    return out


POSITIONING_FIELDS = ("side", "net_pct", "percentile", "change_pts", "report_date", "participant")      # what the API serves (api/mich_api/futures.py)


def _positioning(doc: dict | None) -> dict | None:
    """The CFTC block, cut to the fields the API serves (the job's own `stale` flag, dataset and code stay out)."""
    return {k: doc.get(k) for k in POSITIONING_FIELDS} if doc else None


def build_market(sym: str, contracts: dict[str, Contract], headline: bool, positioning: dict | None,
                 front: dict | None = None) -> tuple[dict, dict] | None:
    live, newest, sessions = live_contracts(contracts)
    top = most_active(live, newest)
    if top is None:
        return None
    d = market_for(sym)
    d.pop("cftc", None)
    currency, unit = unit_for(sym)
    pos = {d: i for i, d in enumerate(sessions)}
    rows = [_row(c, pos) for c in live]
    top_row = next(r for r in rows if r["contract"] == top.code)
    hist_dates = sorted(top.bars)
    ident = {"symbol": sym, "name": d["name"], "group": d["group"], "subgroup": d["subgroup"], "etf": d["etf"], "main": d["main"],
             "relation": d["relation"], "headline": headline, "currency": currency, "unit": unit,
             "decimals": price_decimals(top_row["price"], [top.bars[x]["close"] for x in hist_dates], [r["price"] for r in rows])}
    item = {**ident, **{k: top_row[k] for k in ("contract", "expiry", "price", "date", "change", "change_pct", "volume", "open_interest")},
            "expiries": len(rows)}
    tail = sessions[-HISTORY_SESSIONS:]
    detail = {
        **ident, "as_of": newest, "most_active": top.code, "expiries": rows,
        "history": {"contract": top.code, "dates": hist_dates, "close": [top.bars[x]["close"] for x in hist_dates],
                    "volume": [int(top.bars[x]["volume"]) for x in hist_dates]},
        "curve": {"dates": tail, "contracts": {c.code: [c.bars[x]["close"] if x in c.bars else None for x in tail] for c in live}},
        "positioning": _positioning(positioning),
        "front": front,                                  # {first, last} of prices/front/<SYM>.json, or null: the shape is the same for every market
    }
    return item, detail


def build(res: Resolved, sentiment: dict | None, front: dict[str, dict] | None = None) -> Output:
    """`front`: symbol -> {first, last} of the market's front-month series (a detail document carries it, so it is part of the version)."""
    pos = {m["symbol"]: m.get("positioning") for m in (sentiment or {}).get("markets", [])}
    front = front or {}
    items, details, skipped, ended = [], {}, [], []
    built_all: dict[str, tuple[dict, dict]] = {}
    for sym in sorted(res.contracts):
        built = build_market(sym, res.contracts[sym], sym in HEADLINE_SYMBOLS, pos.get(sym), front.get(sym))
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
             "headline": [{"symbol": s, "group": g} for s, g in HEADLINE if s in details], "groups": v1build.GROUPS, "markets": items}
    # the version covers everything served, so a changed detail file always changes the board
    body = json.dumps([board, details], sort_keys=True, separators=(",", ":"))
    version = hashlib.sha256(body.encode()).hexdigest()[:16]
    board["version"] = version
    for m in details.values():
        m["version"] = version
    return Output(board, details, sorted(skipped), sorted(ended))


def dumps(doc: dict) -> bytes:
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
