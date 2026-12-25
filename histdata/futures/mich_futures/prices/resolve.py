"""Two sources, one price per contract and date.

FinzData is the source (settlement prices, every contract of a market, nightly). Yahoo has the older days FinzData's free window cannot
reach (and is the backup for a night FinzData misses). Rules, from the plan:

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
    difference above 0.1 % was a `partial` Yahoo bar).

Contracts are joined on (market, expiry month): the vendors' codes differ (euro: E6H27 / 6EH27).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from .store import Key

AGREE_REL = 1e-3
TOLERATE_EVERY = 10          # shared days per tolerated disagreement
YAHOO_SKIP_FLAGS = ("partial", "spike")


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


def resolve(finz: dict[Key, dict], yahoo_rows: list[dict], yahoo_status: dict[str, str] | None, max_conflicts: int = 50) -> Resolved:
    """`yahoo_status`: our symbol -> its Yahoo mapping check (confirmed|weak|unchecked|mismatch); None = trust every market (tests)."""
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
    skipped: set[str] = set()
    for r in yahoo_rows:
        sym = r["our_symbol"]
        if yahoo_status is not None and yahoo_status.get(sym) in (None, "mismatch"):
            skipped.add(sym)
            continue
        if _skip(r.get("flag")) or not r.get("expiry_month"):
            continue
        ybars.setdefault((sym, r["expiry_month"]), {})[r["date"]] = r
        ycode[(sym, r["expiry_month"])] = r["contract"]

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
            c.bars[d] = {"our_symbol": sym, "contract": r["contract"], "expiry_month": month, "date": d, "source": "yahoo",
                         "open": r["open"], "high": r["high"], "low": r["low"], "close": r["close"], "volume": r["volume"] or 0.0,
                         "open_interest": None, "status": "final"}
            sources.setdefault(sym, set()).add("yahoo")
    return Resolved(contracts, conflicts, n_conf, rejected, sorted(skipped), sources, dups)
