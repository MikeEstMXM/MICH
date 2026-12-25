"""Which source supplies which market: Yahoo's group and FinzData's group, decided from the bars we hold (no I/O, no state file).

A market is in the **Yahoo group** while all of this holds (checked again on every run, so a market moves out the day the evidence stops
and back in when it is clean again):

  * its Yahoo mapping is `confirmed` (`yahoo/markets.json`, proven by price, never by name);
  * Yahoo carries the market's most active contract: it has a bar for it within CARRY_DAYS of Yahoo's newest bar;
  * the two sources have at least MIN_SHARED closes in common on at least MIN_SESSIONS sessions in the last EVIDENCE_DAYS (same contract,
    same day; Yahoo's `partial` and `spike` bars left out, as in the measurement of 2026-12-25), and **every one is identical**
    (to SAME, relative: Yahoo's prices are 32-bit floats restored to the decimal they meant).

Everything else is the **FinzData group**, with a reason (`reasons`): no Yahoo root, mapping not confirmed, most active contract not on Yahoo,
too few shared closes (never compared, or the evidence has aged out of the window), or a close that differs. A market that is in neither
source's evidence yet (ZS, ZT, ZW before their first FinzData call) is `no_evidence`: FinzData is asked, and the next run has the closes to decide.

Also here: which markets are "minis and duplicates" (asked after their full-size market) and the order of the calls FinzData is asked for.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta

from ..definitions import HEADLINE_SYMBOLS, market_for
from .store import Key

EVIDENCE_DAYS = 30           # shared closes older than this (before the newest session) are not evidence: FinzData's free window is as long
MIN_SHARED = 10              # shared contract-days needed ...
MIN_SESSIONS = 3             # ... on at least this many different sessions
CARRY_DAYS = 5               # Yahoo "carries" a contract when its newest bar is at most this many days behind Yahoo's newest bar anywhere
SAME = 1e-9                  # relative: closes closer than this are the same price
DOUBTFUL = ("partial", "spike")        # Yahoo's flags for a bar that is not used (a frozen morning snapshot of a shortened session; a jump that came straight back)

YAHOO = "yahoo"
FINZ = "finzdata"
# reasons a market is in the FinzData group
NO_ROOT, NOT_CONFIRMED, NO_ACTIVE, NOT_CARRIED, NO_EVIDENCE, DISAGREE = (
    "no_yahoo_root", "mapping_not_confirmed", "no_active_contract", "active_not_on_yahoo", "no_evidence", "disagree")


@dataclass(frozen=True)
class Verdict:
    group: str                  # YAHOO | FINZ
    reason: str                 # "agree" for the Yahoo group, else one of the reasons above
    shared: int = 0             # shared contract-days in the window
    sessions: int = 0           # different sessions among them
    differing: int = 0
    last_shared: str | None = None


@dataclass
class Groups:
    verdicts: dict[str, Verdict] = field(default_factory=dict)

    @property
    def yahoo(self) -> list[str]:
        return sorted(s for s, v in self.verdicts.items() if v.group == YAHOO)

    @property
    def finz(self) -> list[str]:
        return sorted(s for s, v in self.verdicts.items() if v.group == FINZ)

    def of(self, sym: str) -> str:
        """Unknown market = FinzData's (it is the source of record)."""
        v = self.verdicts.get(sym)
        return v.group if v else FINZ

    def disagreeing(self) -> frozenset[str]:
        return frozenset(s for s, v in self.verdicts.items() if v.reason == DISAGREE)

    def summary(self) -> dict:
        """For audit.json: every FinzData-group market with its reason and its evidence, and the Yahoo group's names."""
        return {"yahoo": self.yahoo,
                "finzdata": {s: {"reason": v.reason, "shared": v.shared, "sessions": v.sessions, "differing": v.differing}
                             for s, v in sorted(self.verdicts.items()) if v.group == FINZ}}


def _rel(a: float, b: float) -> float:
    return abs(a - b) / max(abs(a), abs(b), 1e-12)


def _doubtful(flag: str | None) -> bool:
    return bool(flag) and any(f in flag.split(",") for f in DOUBTFUL)


def decide(symbols: list[str], finz: dict[Key, dict], yahoo_rows: list[dict], yahoo_status: dict[str, str] | None,
           active: dict[str, str], carried_roots: set[str]) -> Groups:
    """`symbols`: the live markets. `active`: market -> the contract month (`2027-03`) of its most active contract now.
    `carried_roots`: our symbols that have a Yahoo root at all (`yahoo.markets.YAHOO`). `yahoo_status`: our symbol -> mapping check."""
    yahoo_status = yahoo_status or {}
    fclose: dict[tuple[str, str], dict[str, float]] = {}
    newest = ""
    for (sym, _, d), b in finz.items():
        fclose.setdefault((sym, b["expiry_month"]), {})[d] = b["close"]
        newest = max(newest, d)
    ybars: dict[tuple[str, str], dict[str, float]] = {}      # (market, month) -> date -> close, without the doubtful ones
    ynewest: dict[tuple[str, str], str] = {}                 # (market, month) -> newest Yahoo bar of any flag
    y_top = ""
    for r in yahoo_rows:
        k = (r["our_symbol"], r["expiry_month"])
        if not r.get("expiry_month"):
            continue
        d = r["date"]
        if d > ynewest.get(k, ""):
            ynewest[k] = d
        y_top = max(y_top, d)
        if not _doubtful(r.get("flag")):
            ybars.setdefault(k, {})[d] = r["close"]
    ref = max(newest, y_top)
    since = (date.fromisoformat(ref) - timedelta(days=EVIDENCE_DAYS)).isoformat() if ref else ""
    by_market: dict[str, list[str]] = {}
    for (sym, month) in ybars:
        by_market.setdefault(sym, []).append(month)
    carry_from = (date.fromisoformat(y_top) - timedelta(days=CARRY_DAYS)).isoformat() if y_top else ""
    out = Groups()
    for sym in symbols:
        if sym not in carried_roots:
            out.verdicts[sym] = Verdict(FINZ, NO_ROOT)
            continue
        if yahoo_status.get(sym) != "confirmed":
            out.verdicts[sym] = Verdict(FINZ, NOT_CONFIRMED)
            continue
        month = active.get(sym)
        if not month:
            out.verdicts[sym] = Verdict(FINZ, NO_ACTIVE)
            continue
        if not y_top or ynewest.get((sym, month), "") < carry_from:
            out.verdicts[sym] = Verdict(FINZ, NOT_CARRIED)
            continue
        shared = differing = 0
        days: set[str] = set()
        last = None
        for m in by_market.get(sym, ()):
            fb = fclose.get((sym, m))
            if not fb:
                continue
            for d, c in ybars[(sym, m)].items():
                if d < since or d not in fb:
                    continue
                shared += 1
                days.add(d)
                last = max(last or "", d)
                if _rel(fb[d], c) > SAME:
                    differing += 1
        if differing:
            reason = DISAGREE
        elif shared < MIN_SHARED or len(days) < MIN_SESSIONS:
            reason = NO_EVIDENCE
        else:
            reason = "agree"
        out.verdicts[sym] = Verdict(YAHOO if reason == "agree" else FINZ, reason, shared, len(days), differing, last)
    return out


# ---- the order of the FinzData calls

def is_minor(sym: str) -> bool:
    """A mini, micro, duplicate or alternative quote of another market: asked after the full-size ones."""
    return bool(market_for(sym).get("relation"))


def call_order(symbols: list[str], groups: Groups, newest: dict[str, str] | None = None, tried: dict[str, dict] | None = None,
               skip_day: str | None = None) -> list[str]:
    """Where the scarce FinzData calls go, for markets that are NOT current (the queue):

      1 the FinzData group, 2 Yahoo-group markets that did not get the session from Yahoo (a doubtful bar, Yahoo down);
      inside each: full-size markets before minis and duplicates; then the ones that failed last time go back (a market that keeps failing
      must not eat every night's budget), the stalest newest bar first, the one asked longest ago, headline markets, name.
    With `skip_day` (the hourly top-up) a market already asked that day goes behind the ones not yet asked, inside its tier."""
    newest, tried = newest or {}, tried or {}
    head = {s: i for i, s in enumerate(HEADLINE_SYMBOLS)}

    def key(s: str):
        t = tried.get(s, {})
        return (groups.of(s) == YAHOO, bool(skip_day and t.get("date") == skip_day), is_minor(s), bool(t.get("failed")),
                newest.get(s, ""), t.get("date", ""), head.get(s, len(head)), s)
    return sorted(symbols, key=key)


def rotation(symbols: list[str], newest: dict[str, str] | None = None, tried: dict[str, dict] | None = None) -> list[str]:
    """Yahoo-group markets that are current, in the order they are re-checked with the calls left over: the one asked longest ago first
    (never asked = first), then the stalest FinzData bar, full-size before minis, headline markets, name."""
    newest, tried = newest or {}, tried or {}
    head = {s: i for i, s in enumerate(HEADLINE_SYMBOLS)}
    return sorted(symbols, key=lambda s: (bool(tried.get(s, {}).get("failed")), tried.get(s, {}).get("date", ""), newest.get(s, ""),
                                          is_minor(s), head.get(s, len(head)), s))
