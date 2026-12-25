"""Two sources, one price per contract and date.

FinzData is the source (settlement prices, every contract of a market, nightly). Yahoo has the older days FinzData's free window cannot
reach, and its group of markets is updated from Yahoo each session (`split.py`). Rules, from the plan:

  * a bar is stored with its source; prices are as traded, never adjusted;
  * where both have a bar for the same contract and date, FinzData wins; a close that differs by more than AGREE_REL is a conflict
    (counted and listed, never blended);
  * Yahoo is used for a contract only if the two agree on the days they share: every shared day within AGREE_REL, except that one day in
    TOLERATE_EVERY may differ (21 shared days: two). Otherwise Yahoo's bars of that contract are left out (reported). With nothing shared
    there is nothing to compare, and the market's mapping check decides (below);
  * Yahoo's mapping check (yahoo/markets.json) decides what may be used without a price check: a market that is `mismatch` is never used;
    a contract with no shared day is used only if its market is `confirmed`;
  * Yahoo bars flagged `partial` (a frozen morning snapshot of a shortened session) or `spike` are never used: on the days both sources
    have such a bar, FinzData's settlement is the one that is right (measured 2026-12-24: 9,377 of 9,538 shared closes are identical; every
    difference above 0.1 % was a `partial` Yahoo bar);
  * the source split (`split.py`, `Hold`): a market with a doubtful Yahoo bar on its newest Yahoo session uses none of its Yahoo bars of that
    session (the market waits for FinzData: a board with half a session is worse than yesterday's); a market whose Yahoo bars disagree with
    FinzData's gets no Yahoo bar newer than FinzData's newest (Yahoo may fill behind FinzData, never lead it);
  * a Yahoo volume is used only where it can be trusted: Yahoo's newest bar of a contract can carry the day before's volume (measured: on
    the newest day 8 of 463 equalled FinzData's, on every earlier day all did) and a bar flagged `vol_repeat` is a repeat. Such a bar gets
    volume 0 and status `preliminary`, which is how the board already treats a vendor bar whose volume is not in yet (the most active contract
    is ranked by the bar before it).

Contracts are joined on (market, expiry month): the vendors' codes differ (euro: E6H27 / 6EH27).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .store import Key

AGREE_REL = 1e-3
TOLERATE_EVERY = 10          # shared days per tolerated disagreement
YAHOO_SKIP_FLAGS = ("partial", "spike")
SPIKE_MOVE = 0.20            # a newest Yahoo bar that moved more than this from the contract's bar before cannot be told from a spike yet (nothing after it)


@dataclass(frozen=True)
class Hold:
    """Yahoo bars that are not used although the bar itself looks usable (see the module docstring)."""
    withheld: frozenset = frozenset()      # {(market, date)}: no Yahoo bar of this market on this date
    no_lead: frozenset = frozenset()       # {market}: no Yahoo bar newer than FinzData's newest for it


@dataclass
class Contract:
    symbol: str
    code: str                  # the vendor's contract code (FinzData's when it has one)
    expiry_month: str          # '2027-03'
    bars: dict[str, dict] = field(default_factory=dict)       # date -> bar dict (with source, status)


@dataclass
class Resolved:
    contracts: dict[str, dict[str, Contract]]      # symbol -> expiry_month -> Contract
    conflicts: list[dict]                          # {symbol, contract, date, finzdata, yahoo}, capped
    conflict_count: int
    yahoo_rejected: list[dict]                     # {symbol, expiry_month, shared, agree}
    yahoo_markets_skipped: list[str]               # mapping not confirmed
    sources: dict[str, set[str]]                   # symbol -> sources that have at least one bar
    duplicate_months: list[dict]                   # {symbol, expiry_month, codes}: FinzData had several contracts for one month


def _rel(a: float, b: float) -> float:
    return abs(a - b) / max(abs(a), abs(b), 1e-12)


def _skip(flag: str | None) -> bool:
    return bool(flag) and any(f in flag.split(",") for f in YAHOO_SKIP_FLAGS)


def doubtful_newest(yahoo_rows: list[dict]) -> frozenset:
    """{(market, date)} for every market whose newest Yahoo session holds a bar not to be used: flagged `partial` or `spike`, or a close
    that moved more than SPIKE_MOVE from the same contract's bar before (the newest bar of a contract has no bar after it to show whether it
    came back). The whole market waits for FinzData for that session."""
    newest: dict[str, str] = {}
    last: dict[tuple[str, str], tuple[dict, dict | None]] = {}        # (market, contract month) -> (newest bar, the one before)
    for r in yahoo_rows:
        sym = r["our_symbol"]
        if r["date"] > newest.get(sym, ""):
            newest[sym] = r["date"]
        k = (sym, r.get("expiry_month") or r.get("contract"))
        cur = last.get(k)
        if cur is None or r["date"] > cur[0]["date"]:
            last[k] = (r, cur[0] if cur else None)
        elif cur[1] is None or r["date"] > cur[1]["date"]:
            if r["date"] != cur[0]["date"]:
                last[k] = (cur[0], r)
    out = set()
    for (sym, _), (bar, before) in last.items():
        if bar["date"] != newest[sym]:
            continue
        if _skip(bar.get("flag")):
            out.add((sym, bar["date"]))
        elif before is not None and not _skip(before.get("flag")) and before["close"] and abs(bar["close"] / before["close"] - 1) > SPIKE_MOVE:
            out.add((sym, bar["date"]))
    return frozenset(out)


def resolve(finz: dict[Key, dict], yahoo_rows: list[dict], yahoo_status: dict[str, str] | None, max_conflicts: int = 50,
            hold: Hold | None = None) -> Resolved:
    """`yahoo_status`: our symbol -> its Yahoo mapping check (confirmed|weak|unchecked|mismatch); None = trust every market (tests).
    `hold`: Yahoo bars to leave out (the source split, see the module docstring)."""
    hold = hold or Hold()
    contracts: dict[str, dict[str, Contract]] = {}
    sources: dict[str, set[str]] = {}
    # one contract per (market, month). If the vendor ever lists two codes for a month, the one with more bars is kept (ties: the code that
    # sorts first), the same one whatever order the bars arrive in; the others are reported, never mixed in.
    codes: dict[tuple[str, str], dict[str, int]] = {}
    for (sym, code, _), b in finz.items():
        n = codes.setdefault((sym, b["expiry_month"]), {})
        n[code] = n.get(code, 0) + 1
    chosen = {k: sorted(v, key=lambda c: (-v[c], c))[0] for k, v in codes.items()}
    dups = [{"symbol": k[0], "expiry_month": k[1], "codes": sorted(v)} for k, v in sorted(codes.items()) if len(v) > 1]
    for (sym, code, date), b in sorted(finz.items()):
        if chosen[(sym, b["expiry_month"])] != code:
            continue
        c = contracts.setdefault(sym, {}).get(b["expiry_month"])
        if c is None:
            c = contracts[sym][b["expiry_month"]] = Contract(sym, code, b["expiry_month"])
        c.bars[date] = b
        sources.setdefault(sym, set()).add("finzdata")

    ybars: dict[tuple[str, str], dict[str, dict]] = {}
    ycode: dict[tuple[str, str], str] = {}
    ynewest: dict[tuple[str, str], str] = {}               # a contract's newest Yahoo bar, of any flag: its volume is not trusted
    fnewest: dict[str, str] = {}
    for (sym, _, d) in finz:
        if d > fnewest.get(sym, ""):
            fnewest[sym] = d
    skipped: set[str] = set()
    for r in yahoo_rows:
        sym = r["our_symbol"]
        if yahoo_status is not None and yahoo_status.get(sym) in (None, "mismatch"):
            skipped.add(sym)
            continue
        if not r.get("expiry_month"):
            continue
        k = (sym, r["expiry_month"])
        if r["date"] > ynewest.get(k, ""):
            ynewest[k] = r["date"]
        if _skip(r.get("flag")) or (sym, r["date"]) in hold.withheld or (sym in hold.no_lead and r["date"] > fnewest.get(sym, "")):
            continue
        ybars.setdefault(k, {})[r["date"]] = r
        ycode[k] = r["contract"]

    conflicts: list[dict] = []
    n_conf = 0
    rejected: list[dict] = []
    for (sym, month), yb in sorted(ybars.items()):
        c = contracts.setdefault(sym, {}).get(month)
        shared = [d for d in yb if c and d in c.bars]
        if not shared:
            if yahoo_status is not None and yahoo_status.get(sym) != "confirmed":
                rejected.append({"symbol": sym, "expiry_month": month, "shared": 0, "agree": 0})
                continue
        else:
            agree = sum(1 for d in shared if _rel(c.bars[d]["close"], yb[d]["close"]) <= AGREE_REL)
            if len(shared) - agree > len(shared) // TOLERATE_EVERY:
                rejected.append({"symbol": sym, "expiry_month": month, "shared": len(shared), "agree": agree})
                continue
        if c is None:
            c = contracts[sym][month] = Contract(sym, ycode[(sym, month)], month)
        for d, r in yb.items():
            if d in c.bars:
                f = c.bars[d]
                if f["source"] == "finzdata" and _rel(f["close"], r["close"]) > AGREE_REL:
                    n_conf += 1
                    if len(conflicts) < max_conflicts:
                        conflicts.append({"symbol": sym, "contract": c.code, "date": d, "finzdata": f["close"], "yahoo": r["close"]})
                continue                      # FinzData wins
            sure = d != ynewest[(sym, month)] and "vol_repeat" not in (r.get("flag") or "").split(",")
            c.bars[d] = {"our_symbol": sym, "contract": r["contract"], "expiry_month": month, "date": d, "source": "yahoo",
                         "open": r["open"], "high": r["high"], "low": r["low"], "close": r["close"],
                         "volume": (r["volume"] or 0.0) if sure else 0.0, "open_interest": None, "status": "final" if sure else "preliminary"}
            sources.setdefault(sym, set()).add("yahoo")
    return Resolved(contracts, conflicts, n_conf, rejected, sorted(skipped), sources, dups)


def market_newest(res: Resolved) -> dict[str, str]:
    """Market -> the newest session any of its resolved contracts has a bar for, from either source: what the board will show."""
    return {sym: max(d for c in cs.values() for d in c.bars) for sym, cs in res.contracts.items() if any(c.bars for c in cs.values())}
