"""Merge all cached sources into universe.parquet + universe_source_rows.parquet.

Read README.md for the rules. In short: the symbol-directory snapshots give (symbol, name, listed-between-dates)
"eras"; Form 25 gives (CIK, delisting date, rule); Nasdaq status updates give exact deletion dates (2024+);
EDGAR current-ticker file gives CIK for active symbols. Sources are joined on symbol+date or name+date, and every
join keeps a confidence.
"""
from __future__ import annotations

import gzip
import json
import re
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta

import pandas as pd

from . import config, eras as eramod, form25_events, loaders, names
from .sources import edgar_submissions as subs_src, nasdaq_current as nc

EXCH_CODE = {"N": "NYSE", "A": "NYSE American", "P": "NYSE Arca", "Z": "Cboe BZX", "V": "IEX"}
NAME_MATCH_MIN = 0.85          # name similarity to accept a Form 25 issuer == symbol-directory name
EVENT_BEFORE_SLACK_DAYS = 20   # a snapshot may be this far *after* the Form 25 date and still be the same listing
EVENT_LOOKBACK_DAYS = 1500     # snapshots are sparse (gaps up to ~2 years in 2009-2014)
RENAME_MAX_GAP_DAYS = 400
RENAMED_EVENT_MAX_LAG_DAYS = 60
TRANSFER_MAX_GAP_DAYS = 400   # other-exchange sighting must follow the Nasdaq listing closely (else it is ticker reuse)
STATUS_MAX_LAG_DAYS = 700     # symbol can vanish from the directory (halt) long before Nasdaq's formal deletion


def D(s: str | None) -> date | None:
    return date.fromisoformat(s) if s else None


def norm_sym(s: str) -> str:
    return re.sub(r"[.\-/ $]", "", (s or "").upper())


@dataclass
class Sec:
    symbol: str | None
    name: str | None
    names_seen: list[str] = field(default_factory=list)
    sec_type: str = "common"
    etf: bool = False
    test_issue: bool = False
    first_seen: str | None = None      # first snapshot where listed
    last_seen: str | None = None       # last snapshot where listed
    prev_snap: str | None = None
    next_snap: str | None = None       # first snapshot where absent (None = still listed)
    censored_left: bool = False
    active: bool = False
    cik: str | None = None
    cik_basis: str | None = None
    event: dict | None = None
    extra_events: list[dict] = field(default_factory=list)
    status_delete: str | None = None   # exact Nasdaq "Issue Deletions" date
    status_rows: list[dict] = field(default_factory=list)
    successor: str | None = None
    prior: list[str] = field(default_factory=list)
    detail: list[str] = field(default_factory=list)
    sources: set[str] = field(default_factory=set)
    conf: float = 0.0
    ipo_year: str | None = None
    symbol_hint: str | None = None
    symbol_basis: str | None = None
    absorbed: bool = False
    match_strict: float | None = None
    reason: str = "unknown"
    reason_source: str = "none"
    id: str | None = None


# ---------------------------------------------------------------- eras -> Secs
def secs_from_eras(eras: list[eramod.Era]) -> list[Sec]:
    secs = []
    for e in eras:
        s = Sec(
            symbol=e.symbol, name=e.last_name, names_seen=list(e.names_seen), sec_type=e.sec_type, etf=e.etf, test_issue=e.test_issue,
            first_seen=e.first_snap, last_seen=e.last_snap, prev_snap=e.prev_snap, next_snap=e.next_snap,
            censored_left=e.censored_left, active=e.active,
        )
        s.sources.add("nasdaq_symdir")
        secs.append(s)
    return secs


def merge_adjacent_same_symbol(secs: list[Sec]) -> list[Sec]:
    """Same symbol listed in consecutive snapshots under a changed-but-related name is one security (in-place rename)."""
    by_sym: dict[str, list[Sec]] = defaultdict(list)
    for s in secs:
        by_sym[s.symbol].append(s)
    out: list[Sec] = []
    for sym, lst in by_sym.items():
        lst.sort(key=lambda s: s.first_seen)
        cur = lst[0]
        for nxt in lst[1:]:
            if cur.next_snap is not None and nxt.first_seen == cur.next_snap and names.similarity(cur.name, nxt.names_seen[0]) >= 0.3:
                cur.names_seen += [n for n in nxt.names_seen if n not in cur.names_seen]
                cur.name, cur.last_seen, cur.next_snap, cur.active = nxt.name, nxt.last_seen, nxt.next_snap, nxt.active
                cur.detail.append("merged_in_place_rename")
            else:
                out.append(cur)
                cur = nxt
        out.append(cur)
    return out


def merge_adjacent_same_cik(secs: list[Sec]) -> list[Sec]:
    """After CIKs are known: same symbol, same CIK, consecutive snapshots => one security (e.g. FB: Facebook -> Meta Platforms)."""
    by_sym: dict[str, list[Sec]] = defaultdict(list)
    rest: list[Sec] = []
    for s in secs:
        (by_sym[s.symbol] if s.symbol and s.first_seen and s.cik else rest).append(s)
    out = list(rest)
    for lst in by_sym.values():
        lst.sort(key=lambda s: s.first_seen)
        cur = lst[0]
        for nxt in lst[1:]:
            if cur.cik == nxt.cik and cur.next_snap is not None and nxt.first_seen == cur.next_snap and cur.event is None:
                cur.names_seen += [n for n in nxt.names_seen if n not in cur.names_seen]
                cur.name, cur.last_seen, cur.next_snap, cur.active = nxt.name, nxt.last_seen, nxt.next_snap, nxt.active
                cur.event, cur.status_delete = nxt.event, nxt.status_delete
                cur.status_rows += nxt.status_rows
                cur.sources |= nxt.sources
                cur.ipo_year = cur.ipo_year or nxt.ipo_year
                cur.detail.append("merged_in_place_rename_by_cik")
            else:
                out.append(cur)
                cur = nxt
        out.append(cur)
    return out


# ---------------------------------------------------------------- CIK / events
class NameIndex:
    """token -> list of Sec, for cheap candidate lookup by company name."""

    def __init__(self, secs: list[Sec]):
        self.idx: dict[str, list[Sec]] = defaultdict(list)
        for s in secs:
            toks = set()
            for n in s.names_seen:
                toks |= {t for t in names.core_tokens(n) if len(t) >= 3}
            for t in toks:
                self.idx[t].append(s)

    def candidates(self, nm: str) -> list[Sec]:
        seen, out = set(), []
        for t in names.core_tokens(nm):
            if len(t) < 3:
                continue
            for s in self.idx.get(t, []):
                if id(s) not in seen:
                    seen.add(id(s))
                    out.append(s)
        return out


def best_sim(cik_names: list[str], sec: Sec) -> float:
    return max((names.similarity(a, b) for a in cik_names for b in sec.names_seen), default=0.0)


def types_compatible(a: str, b: str) -> bool:
    common = {"common", "adr"}
    return a == b or (a in common and b in common)


def class_letter(text: str | None) -> str | None:
    m = re.search(r"\bclass\s+([a-z0-9])\b", (text or "").lower())
    return m.group(1) if m else None


def cik_names_for_event(ev: dict, subs: dict[str, dict]) -> list[str]:
    out = [ev["issuer_name"], ev["company_name"]] + list(ev["former_names"])
    sub = subs.get(ev["cik"])
    if sub:
        out += [sub["name"]] + [f["name"] for f in sub["former_names"]]
    cls = ev.get("security_class")
    if cls and len(names.distinctive(cls)) >= 2:  # ETF trusts: issuer is the trust, the class text is the fund name
        out.append(cls)
    return [n for n in dict.fromkeys(out) if n]


def attach_events(secs: list[Sec], events: list[dict], subs: dict[str, dict]) -> list[dict]:
    """Attach each Form 25 event to the best Sec *per security type it covers*; returns events (or leftover common-stock
    parts) that matched nothing."""
    index = NameIndex([s for s in secs if s.symbol])
    unmatched = []
    for ev in sorted(events, key=lambda e: e["effective_date"] or ""):
        eff = D(ev["effective_date"])
        cn = cik_names_for_event(ev, subs)
        cands = list({id(c): c for n in cn for c in index.candidates(n)}.values())
        types = ev.get("sec_types") or [ev["sec_type"]]
        matched = []
        for typ in types:
            best, best_score = None, 0.0
            for s in cands:
                if s.event is not None or (s.cik and s.cik != ev["cik"]) or s.active:
                    continue
                if not types_compatible(typ, s.sec_type):
                    continue
                if s.successor and s.successor != s.symbol and s.last_seen and (eff - D(s.last_seen)).days > RENAMED_EVENT_MAX_LAG_DAYS:
                    continue  # renamed-away row: a Form 25 years later belongs to the successor symbol
                sim = best_sim(cn, s)
                if sim < NAME_MATCH_MIN:
                    continue
                if s.last_seen:
                    lag = (eff - D(s.last_seen)).days
                    if lag < -EVENT_BEFORE_SLACK_DAYS or lag > EVENT_LOOKBACK_DAYS:
                        continue
                elif s.status_delete:
                    lag = (eff - D(s.status_delete)).days
                    if abs(lag) > 15:
                        continue
                else:
                    continue
                strict = max((names.strict_similarity(a, b) for a in cn for b in s.names_seen), default=0.0)
                score = sim + 0.5 * strict
                score += 0.3 if class_letter(ev["security_class"]) and class_letter(ev["security_class"]) == class_letter(s.name) else 0
                score += 0.2 * (1 - min(abs(lag), EVENT_LOOKBACK_DAYS) / EVENT_LOOKBACK_DAYS)
                if score > best_score:
                    best, best_score, best_strict = s, score, strict
            if best is not None:
                best.event, best.cik, best.cik_basis, best.match_strict = ev, ev["cik"], "form25_name_match", best_strict
                best.sources.add("edgar_form25")
                matched.append(typ)
        if not matched:
            if not ev.get("exchange_unknown"):  # exchange never named: only trust it when it joined to a Nasdaq listing
                unmatched.append(ev)
        elif "common" in types and "common" not in matched:
            unmatched.append({**ev, "sec_types": ["common"], "sec_type": "common"})
    return unmatched


def attach_status_deletions(secs: list[Sec], status_rows: list[dict]) -> None:
    """Nasdaq 'Issue Deletions' (2024+): exact deletion date. Attaches to the latest ended era of that symbol (same issuer name)
    that was last seen before the deletion; unmatched rows become status-only Secs (no snapshot ever saw them)."""
    by_sym: dict[str, list[Sec]] = defaultdict(list)
    for s in secs:
        if s.symbol:
            by_sym[s.symbol].append(s)
    new: list[Sec] = []
    for r in sorted(status_rows, key=lambda r: r["effective"]):
        if r["event"] != "Issue Deletions":
            continue
        eff = D(r["effective"])
        cands = [
            s for s in by_sym.get(r["symbol"], [])
            if not s.active and not s.status_delete and s.last_seen and D(s.last_seen) <= eff
            and (eff - D(s.last_seen)).days <= STATUS_MAX_LAG_DAYS and names.similarity(s.name, r["name"]) >= 0.5
        ]
        hit = max(cands, key=lambda s: s.last_seen) if cands else None
        if hit is None:
            hit = Sec(symbol=r["symbol"], name=r["name"], names_seen=[r["name"]], sec_type=names.security_type(r["name"]), active=False)
            new.append(hit)
            by_sym[r["symbol"]].append(hit)
        hit.status_delete = r["effective"]
        hit.status_rows.append(r)
        hit.sources.add("nasdaq_status_updates")
    secs.extend(new)


def assign_active_ciks(secs: list[Sec], cte_rows: list[dict], screener: list[dict]) -> None:
    by_tk = {}
    for r in cte_rows:
        by_tk.setdefault(norm_sym(r["ticker"]), r)
    ipo = {norm_sym(r["symbol"]): r for r in screener}
    for s in secs:
        if s.symbol is None:
            continue
        k = norm_sym(s.symbol)
        if s.active and k in by_tk and names.similarity(by_tk[k]["name"], s.name) >= 0.5:
            s.cik, s.cik_basis = str(by_tk[k]["cik"]), "edgar_company_tickers"
            s.sources.add("edgar_company_tickers")
        if s.active and k in ipo:
            s.ipo_year = ipo[k]["ipo_year"]
            s.sources.add("nasdaq_screener")


def assign_name_ciks(secs: list[Sec], cik_name_index: dict[str, list[str]]) -> None:
    """Remaining CIK-less Secs: take the CIK iff exactly one known CIK carries that exact distinctive name."""
    key_to_ciks: dict[str, set[str]] = defaultdict(set)
    for cik, nms in cik_name_index.items():
        for n in nms:
            key_to_ciks[names.compact_key(n)].add(cik)
    for s in secs:
        if s.cik or not s.symbol:
            continue
        ciks = {c for n in s.names_seen for c in key_to_ciks.get(names.compact_key(n), ())}
        if len(ciks) == 1:
            s.cik, s.cik_basis = next(iter(ciks)), "unique_name_match"


def flag_symbol_continues(secs: list[Sec]) -> None:
    """A Form 25 for an old registrant while the same symbol keeps trading under a successor (e.g. ENDP: Endo Pharmaceuticals
    Holdings -> Endo International plc after an inversion). The row stays, but is flagged so bars are not cut at the Form 25 date."""
    by_sym: dict[str, list[Sec]] = defaultdict(list)
    for s in secs:
        if s.symbol and s.first_seen:
            by_sym[s.symbol].append(s)
    for s in secs:
        if s.event is None or not s.symbol or s.successor:
            continue
        eff = D(s.event["effective_date"])
        if any(o is not s and D(o.first_seen) <= eff + timedelta(days=EVENT_BEFORE_SLACK_DAYS) and D(o.first_seen) > D(s.first_seen or "1900-01-01")
               and (o.active or (o.last_seen and D(o.last_seen) > eff)) for o in by_sym[s.symbol]):
            s.detail.append("symbol_continued_after_delisting")
            s.successor = s.symbol


# ---------------------------------------------------------------- renames, transfers, reasons
def link_renames(secs: list[Sec]) -> None:
    """old (no delisting event, ended) -> new (other symbol, same issuer, starts after old ended)."""
    by_cik: dict[str, list[Sec]] = defaultdict(list)
    by_key: dict[str, list[Sec]] = defaultdict(list)
    for s in secs:
        if s.cik:
            by_cik[s.cik].append(s)
        for n in s.names_seen[:1] + s.names_seen[-1:]:
            by_key[names.strict_key(n)].append(s)
    for old in secs:
        if old.active or old.event is not None or not old.last_seen or old.successor:
            continue
        cands = by_cik.get(old.cik, []) if old.cik else []
        if not cands:
            cands = list(by_key.get(names.strict_key(old.name), []))
        best = None
        for new in cands:
            if new is old or new.symbol == old.symbol or not new.first_seen or not types_compatible(new.sec_type, old.sec_type):
                continue
            if old.cik and new.cik and old.cik != new.cik:
                continue
            gap = (D(new.first_seen) - D(old.last_seen)).days
            adjacent = old.next_snap is not None and new.first_seen == old.next_snap   # no snapshot in between saw neither
            if gap <= 0 or (gap > RENAME_MAX_GAP_DAYS and not (adjacent and old.cik and new.cik)):
                continue
            if old.cik is None and names.similarity(old.name, new.names_seen[0]) < 0.9:
                continue
            if best is None or gap < best[0]:
                best = (gap, new)
        if best:
            new = best[1]
            old.successor = new.symbol
            new.prior = old.prior + [old.symbol] if old.symbol not in new.prior else new.prior
            old.detail.append("symbol_change")


def link_transfers(secs: list[Sec], other_index: dict[str, list[tuple[str, str, str]]]) -> None:
    """Ended Nasdaq listing whose symbol shows up in otherlisted/nasdaqtraded (non-Nasdaq) afterwards."""
    for s in secs:
        if s.active or not s.last_seen or s.successor or s.event is not None and s.event["reason"] == "merger":
            continue
        for d, nm, code in other_index.get(s.symbol or "", []):
            if d >= s.last_seen and (D(d) - D(s.last_seen)).days <= TRANSFER_MAX_GAP_DAYS and names.similarity(nm, s.name) >= 0.6:
                s.detail.append(f"transferred_to_{EXCH_CODE.get(code, code)}")
                s.successor = s.symbol
                break


def refine_reason(s: Sec, subs: dict[str, dict]) -> None:
    ev = s.event
    if ev is None:
        s.reason, s.reason_source = "unknown", "none"
        return
    s.reason, s.reason_source = ev["reason"], "form25_rule"
    sub = subs.get(s.cik or "")
    eff = D(ev["effective_date"])
    if sub and eff:
        items = lambda lo, hi: [  # noqa: E731
            f for f in sub["filings"] if f["form"].startswith("8-K") and lo <= D(f["date"]) <= hi
        ]
        def has(item: str, lo: int, hi: int) -> bool:
            return any(item in (f["items"] or "").split(",") for f in items(eff - timedelta(days=lo), eff + timedelta(days=hi)))
        if has("1.03", 120 if s.reason == "merger" else 550, 30):  # a merger long after a bankruptcy is still a merger
            s.reason, s.reason_source = "bankruptcy", "8k_item_1.03"
        elif s.reason == "noncompliance":
            earliest = min((D(f["date"]) for f in sub["filings"]), default=None)
            covered = earliest is not None and earliest <= eff
            continued = covered and any(
                f["form"] in ("10-K", "10-Q", "10-KSB", "20-F", "40-F", "6-K") and D(f["date"]) >= eff + timedelta(days=180) for f in sub["filings"]
            )
            if continued:
                s.reason, s.reason_source = "moved_otc", "continued_reporting_after_form25(b)"
            elif has("3.01", 400, 30):
                s.reason_source = "form25_rule+8k_item_3.01"


# ---------------------------------------------------------------- finalise
def finalize(secs: list[Sec], latest_snap: str) -> pd.DataFrame:
    rows = []
    used_ids: dict[str, int] = {}
    for s in secs:
        ev = s.event
        # list date
        list_date, basis = None, "unknown"
        if s.first_seen:
            if s.censored_left and s.ipo_year and s.ipo_year.isdigit() and int(s.ipo_year) < int(s.first_seen[:4]):
                list_date, basis = f"{s.ipo_year}-01-01", "ipo_year_start"
            elif s.censored_left:
                list_date, basis = s.first_seen, "on_or_before_first_snapshot"
            else:
                list_date, basis = s.first_seen, "first_snapshot_seen"
        # delist date
        delist_date, dbasis = None, None
        if not s.active:
            if ev:  # Form 25 date wherever it exists, so the basis is the same for every year
                delist_date, dbasis = ev["effective_date"], "form25_effective_date"
            elif s.status_delete:
                delist_date, dbasis = s.status_delete, "nasdaq_status_updates"
        status = "active" if s.active else "delisted"
        year = (list_date or delist_date or (ev or {}).get("filed_date") or latest_snap)[:4]
        sid = f"{s.symbol or 'UNRESOLVED'}:{s.cik or 'nocik'}:{year}"
        n = used_ids.get(sid, 0)
        used_ids[sid] = n + 1
        if n:
            sid += f"#{n + 1}"
        s.id = sid
        # confidence (heuristic, see README)
        conf = 0.5 if s.symbol else 0.25
        if s.active:
            conf = 0.9 if s.cik else 0.8
        else:
            if ev and s.last_seen:
                conf = 0.85 if (s.match_strict is None or s.match_strict >= 0.85) else 0.7
            if s.status_delete:
                conf += 0.1
            if not ev and not s.status_delete:
                conf = 0.5
            if not s.symbol:
                conf = 0.3
        sources = sorted(s.sources)
        rows.append(
            {
                "security_id": sid, "symbol": s.symbol, "name": s.name, "cik": s.cik, "exchange": "Nasdaq", "status": status,
                "list_date": list_date, "delist_date": delist_date,
                "delist_reason": None if s.active else s.reason, "successor_symbol": s.successor,
                "prior_symbols": s.prior, "sources": sources, "confidence": round(min(conf, 1.0), 2),
                # extras (not in the plan schema)
                "security_type": "test" if s.test_issue else ("etf" if s.etf else s.sec_type), "list_date_basis": basis, "delist_date_basis": dbasis,
                "delist_detail": ";".join(s.detail) or None, "status_deletion_date": s.status_delete,
                "terminal_delisting": (not s.active) and not any(d.startswith(("symbol_change", "transferred_to", "symbol_continued")) for d in s.detail), "delist_reason_source": None if s.active else s.reason_source,
                "first_seen_date": s.first_seen, "last_seen_date": s.last_seen, "first_absent_date": s.next_snap,
                "form25_filed_date": ev["filed_date"] if ev else None, "form25_effective_date": ev["effective_date"] if ev else None,
                "form25_rule": ev["rule"] if ev else None, "form25_class": ev["security_class"] if ev else None,
                "form25_accessions": ev["accessions"] if ev else [], "cik_basis": s.cik_basis, "ipo_year": s.ipo_year,
                "symbol_hint": s.symbol_hint, "symbol_basis": s.symbol_basis or (("nasdaq_symdir" if s.first_seen else "nasdaq_status_updates") if s.symbol else None), "name_match_strict": s.match_strict, "all_names": s.names_seen,
            }
        )
    return pd.DataFrame(rows)


def unresolved_from_events(events: list[dict], subs: dict[str, dict]) -> list[Sec]:
    out = []
    for ev in events:
        s = Sec(symbol=None, name=ev["issuer_name"], names_seen=[ev["issuer_name"]], sec_type=ev["sec_type"], active=False)
        s.cik, s.cik_basis, s.event = ev["cik"], "form25", ev
        s.sources.add("edgar_form25")
        sub = subs.get(ev["cik"])
        if sub and sub["tickers"]:
            s.symbol_hint = ",".join(sub["tickers"])
        out.append(s)
    return out


def attach_continuations(unresolved: list[Sec], secs: list[Sec]) -> int:
    """A Form 25 that joined no listing, for a CIK that still has a listing of the same type at (or after) the filing date, is the
    old registrant of a reorganisation (Hansen Natural -> Monster Beverage Corp): the symbol kept trading. Give the row that symbol,
    flag it, and make it non-terminal instead of presenting it as a delisting of an unknown ticker."""
    by_cik: dict[str, list[Sec]] = defaultdict(list)
    for s in secs:
        if s.cik and s.symbol:
            by_cik[s.cik].append(s)
    n = 0
    for u in unresolved:
        if u.symbol or not u.event:
            continue
        eff = D(u.event["effective_date"])
        live = [
            s for s in by_cik.get(u.cik or "", [])
            if types_compatible(u.sec_type, s.sec_type) and (s.active or (s.last_seen and D(s.last_seen) > eff - timedelta(days=EVENT_BEFORE_SLACK_DAYS)))
        ]
        if not live:
            continue
        pick = max(live, key=lambda s: names.similarity(s.name, u.name))
        u.symbol, u.symbol_basis, u.successor = pick.symbol, "same_cik_listing_continues", pick.symbol
        u.detail.append("symbol_continued_after_delisting")
        n += 1
    return n


# ---------------------------------------------------------------- FTD fallback for ticker resolution
FTD_WINDOW_BEFORE_DAYS = 240   # symbol must have shown up in fails data this long before the delisting...
FTD_WINDOW_AFTER_DAYS = 30     # ...up to this long after (settlement lag)


def build_ftd_index(summary: dict[tuple[str, str], dict]) -> dict[str, list[dict]]:
    idx: dict[str, list[dict]] = defaultdict(list)
    for (sym, desc), a in summary.items():
        toks = names.core_tokens(desc)
        if not toks:
            continue
        idx[toks[0]].append({"symbol": sym, "desc": desc, "toks": toks, "first": a["first"], "last": a["last"], "n": a["n"]})
    return idx


_TRUSTLIKE = re.compile(r"\b(trust|funds?|etf|etn|series|index|shares)\b", re.I)
_TICKER_SHAPE = re.compile(r"^[A-Z]{1,5}$")


def resolve_via_ftd(unresolved: list[Sec], idx: dict[str, list[dict]], subs: dict[str, dict], existing: list[Sec] | None = None) -> int:
    """Give a symbol to Form-25-only Secs when an FTD description matches the issuer name near the delisting date.

    Guards (from the independent review): never for multi-fund trusts (one Form 25 names many funds); never a symbol that is
    listed today (same-ticker reorganisations); if the symbol already has an ended row of the same company without a Form 25,
    the event is attached to that row instead of creating a duplicate; any other collision leaves the symbol unresolved."""
    existing = existing or []
    by_sym: dict[str, list[Sec]] = defaultdict(list)
    for e in existing:
        if e.symbol:
            by_sym[e.symbol].append(e)
    resolved = 0
    for s in unresolved:
        if s.symbol or not s.event:
            continue
        ev = s.event
        if _TRUSTLIKE.search(ev["issuer_name"] or "") or _TRUSTLIKE.search(ev.get("security_class") or "") and len(names.distinctive(ev["issuer_name"] or "")) < 3:
            continue
        eff = D(ev["effective_date"])
        cands = []
        for nm in cik_names_for_event(ev, subs):
            toks = names.core_tokens(nm)
            if not toks:
                continue
            need = toks[: 2 if len(toks) > 1 else 1]
            for ent in idx.get(toks[0], []):
                if ent["toks"][: len(need)] != need:
                    continue
                if len(toks) == 1 and len(ent["toks"]) > 1:
                    continue  # single-token issuer name must not swallow longer names ("Capstone" vs "Capstone Bank")
                t = names.security_type(ent["desc"])
                if not types_compatible(t, ev["sec_type"]):
                    continue
                lo, hi = D(ent["first"]), D(ent["last"])
                if lo is None or hi is None:
                    continue
                if not (eff - timedelta(days=FTD_WINDOW_BEFORE_DAYS) <= hi <= eff + timedelta(days=FTD_WINDOW_AFTER_DAYS)):
                    continue
                cands.append((abs((eff - hi).days) - min(ent["n"], 40) * 2, ent))
        if not cands:
            continue
        cands.sort(key=lambda c: c[0])
        cl = class_letter(ev["security_class"])
        pick = next((e for _, e in cands if cl and re.search(rf"\bCL(?:ASS)?\s*{cl.upper()}\b", e["desc"].upper())), cands[0][1])
        sym = pick["symbol"]
        if not _TICKER_SHAPE.match(sym):
            continue  # FTD carries CUSIP prefixes and retired-ticker placeholders (AZPNXXXX, 37950E)
        others = by_sym.get(sym, [])
        if any(o.active for o in others):
            continue
        twin = next((o for o in others if o.event is None and o.last_seen and D(o.last_seen) <= eff and names.similarity(o.name, s.name) >= 0.6), None)
        if twin is not None:
            twin.event, twin.cik, twin.cik_basis = ev, ev["cik"], "form25_via_ftd_symbol"
            twin.sources |= {"edgar_form25", "sec_ftd"}
            s.event = None  # absorbed: drop the placeholder row
            s.absorbed = True
            resolved += 1
            continue
        if others:
            continue
        s.symbol, s.symbol_basis = sym, "sec_ftd_name_date"
        s.sources.add("sec_ftd")
        s.detail.append("symbol_from_ftd")
        by_sym[sym].append(s)
        resolved += 1
    return resolved
