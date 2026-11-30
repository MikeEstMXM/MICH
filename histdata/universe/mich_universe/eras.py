"""Turn Nasdaq Trader symbol-directory snapshots into "eras": one continuous listing of one symbol by one issuer.

A symbol that disappears from a snapshot and later returns (re-listing, or ticker reuse by another issuer) starts a new era.
Snapshots are sparse (see README), so era edges are only known to within the gap between snapshots.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from . import names

NAME_CONT_THRESHOLD = 0.6  # name similarity needed to treat consecutive sightings as the same issuer


@dataclass
class Era:
    symbol: str
    first_snap: str            # first snapshot date where seen listed on Nasdaq
    last_snap: str             # last snapshot date where seen listed on Nasdaq
    first_name: str
    last_name: str
    prev_snap: str | None      # snapshot date just before first_snap (None => left-censored)
    next_snap: str | None      # first snapshot date after last_snap (None => still listed at newest snapshot)
    n_snaps: int = 1
    sec_type: str = "common"
    etf: bool = False
    test_issue: bool = False
    names_seen: list[str] = field(default_factory=list)
    files: set[str] = field(default_factory=set)

    @property
    def censored_left(self) -> bool:
        return self.prev_snap is None

    @property
    def active(self) -> bool:
        return self.next_snap is None


def build_eras(snapshots: list[tuple[str, list[dict]]]) -> list[Era]:
    """snapshots: [(snapshot_date, nasdaq_listed_rows)] -- rows must be Nasdaq-listed only.

    Each row needs symbol, name (+ optional etf/test_issue). Dates ISO strings, any order.
    """
    snaps = sorted(snapshots, key=lambda s: s[0])
    dates = [d for d, _ in snaps]
    by_symbol: dict[str, list[tuple[int, dict]]] = {}
    for i, (_, rows) in enumerate(snaps):
        for r in rows:
            by_symbol.setdefault(r["symbol"], []).append((i, r))

    eras: list[Era] = []
    for sym, sightings in by_symbol.items():
        cur: Era | None = None
        cur_last_idx = -1
        for idx, row in sightings:
            # a symbol missing from a (complete) snapshot between two sightings was not listed then: that ends the era
            if cur is not None and idx == cur_last_idx + 1 and names.similarity(cur.last_name, row["name"]) >= NAME_CONT_THRESHOLD:
                cur.last_snap, cur.last_name, cur.n_snaps = dates[idx], row["name"], cur.n_snaps + 1
                cur_last_idx = idx
                if row["name"] not in cur.names_seen:
                    cur.names_seen.append(row["name"])
                continue
            if cur is not None:
                cur.next_snap = dates[cur_last_idx + 1] if cur_last_idx + 1 < len(dates) else None
                eras.append(cur)
            cur = Era(
                symbol=sym, first_snap=dates[idx], last_snap=dates[idx], first_name=row["name"], last_name=row["name"],
                prev_snap=dates[idx - 1] if idx > 0 else None, next_snap=None,
                sec_type=names.security_type(row["name"]), etf=str(row.get("etf", "")).upper() == "Y",
                test_issue=str(row.get("test_issue", "")).upper() == "Y", names_seen=[row["name"]],
            )
            cur_last_idx = idx
        if cur is not None:
            cur.next_snap = dates[cur_last_idx + 1] if cur_last_idx + 1 < len(dates) else None
            eras.append(cur)
    return sorted(eras, key=lambda e: (e.symbol, e.first_snap))


def chain_renames(eras: list[Era], max_gap_days: int = 400) -> list[tuple[Era, Era]]:
    """Pairs (old, new) where `old` ended and a same-issuer, same-type `new` era with another symbol started right after.

    Name-based (no CIK): requires near-identical distinctive tokens, same security type and no overlap in time.
    """
    from datetime import date

    def d(s: str) -> date:
        return date.fromisoformat(s)

    pairs: list[tuple[Era, Era]] = []
    ended = [e for e in eras if not e.active]
    by_key: dict[str, list[Era]] = {}
    for e in eras:
        by_key.setdefault(names.name_key(e.first_name), []).append(e)
    for old in ended:
        for new in by_key.get(names.name_key(old.last_name), []) + by_key.get(names.name_key(old.first_name), []):
            if new is old or new.symbol == old.symbol or new.sec_type != old.sec_type:
                continue
            if d(new.first_snap) <= d(old.last_snap):
                continue  # concurrent listing (share classes), not a rename
            if (d(new.first_snap) - d(old.last_snap)).days > max_gap_days:
                continue
            if (old, new) not in pairs:
                pairs.append((old, new))
    return pairs
