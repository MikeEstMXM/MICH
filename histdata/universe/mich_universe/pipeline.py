"""Orchestrates the build: cached raw data -> universe.parquet + universe_source_rows.parquet."""
from __future__ import annotations

import gzip
import json
from collections import defaultdict

import pandas as pd

from . import build as B
from . import cache, config, eras as eramod, form25_events, loaders
from .sources import edgar_submissions as subs_src, nasdaq_current as nc, sec_ftd as ftd


def load_submissions(ciks: set[str]) -> dict[str, dict]:
    out = {}
    for c in ciks:
        e = cache.read_cache(subs_src.SOURCE, str(int(c)).zfill(10))
        if not e or e["status"] != 200:
            continue
        rec = subs_src.parse(e["body"])
        for name in rec["extra_files"]:
            x = cache.read_cache(subs_src.SOURCE, name)
            if x and x["status"] == 200:
                rec["filings"] += subs_src.parse_extra(x["body"])
        out[rec["cik"]] = rec
    return out


def _latest_entry(source: str):
    files = sorted((config.raw_dir() / source).glob("*/*.json.gz"), key=lambda p: p.name)
    if not files:
        return None
    return json.load(gzip.open(files[-1], "rt", encoding="utf-8"))


def load_ftd_summary() -> dict[tuple[str, str], dict]:
    """(symbol, description) -> first/last settlement date seen in SEC fails-to-deliver files. Derived cache is a pickle."""
    import pickle

    d = config.raw_dir() / ftd.SOURCE
    files = sorted(d.glob("*/cnsfails*.json.gz"))
    if not files:
        return {}
    derived = config.data_dir() / "derived" / f"ftd_summary_{len(files)}.pkl"
    if derived.exists():
        return pickle.loads(derived.read_bytes())
    summary: dict[tuple[str, str], dict] = {}
    for p in files:
        e = json.load(gzip.open(p, "rt", encoding="utf-8"))
        if e["status"] != 200:
            continue
        for k, a in ftd.summarise(ftd.parse(e["body"])).items():
            cur = summary.get(k)
            if cur is None:
                summary[k] = a
            else:
                cur["first"], cur["last"], cur["n"] = min(cur["first"], a["first"]), max(cur["last"], a["last"]), cur["n"] + a["n"]
    derived.parent.mkdir(parents=True, exist_ok=True)
    derived.write_bytes(pickle.dumps(summary))
    return summary


def load_status_rows() -> list[dict]:
    rows = []
    for p in sorted((config.raw_dir() / "nasdaq_status_updates").glob("*/*.json.gz")):
        e = json.load(gzip.open(p, "rt", encoding="utf-8"))
        if e["status"] == 200:
            for r in nc.parse_status_page(e["body"]):
                r["fetched_at"] = e["fetched_at"]
                rows.append(r)
    return rows


def run(write: bool = True) -> tuple[pd.DataFrame, pd.DataFrame, dict]:
    snaps = loaders.load_symdir_snapshots()
    by_date: dict[str, dict[str, dict]] = defaultdict(dict)
    other_index: dict[str, list[tuple[str, str, str]]] = defaultdict(list)
    for s in snaps:
        for r in loaders.nasdaq_rows(s):
            by_date[s["date"]].setdefault(r["symbol"], r)
        for r in loaders.other_rows(s):
            other_index[r["symbol"]].append((s["date"], r["name"], r["listing_exchange_code"]))
    latest = max(by_date)
    eras = eramod.build_eras([(d, list(v.values())) for d, v in by_date.items()])
    secs = B.merge_adjacent_same_symbol(B.secs_from_eras(eras))

    cte_entry, scr_entry, chg_entry = (
        _latest_entry("edgar_company_tickers"), _latest_entry("nasdaq_screener"), _latest_entry("nasdaq_symbol_changes"),
    )
    cte_all = nc.parse_company_tickers(cte_entry["body"]) if cte_entry else []
    cte_rows = [r for r in cte_all if r.get("exchange") == "Nasdaq"]
    screener = nc.parse_screener(scr_entry["body"]) if scr_entry else []
    changes = nc.parse_symbol_changes(chg_entry["body"]) if chg_entry else []
    status_rows = load_status_rows()

    filings = form25_events.load_filings()
    events = form25_events.build_events(filings)
    sub_ciks = {e["cik"] for e in events} | {str(r["cik"]) for r in cte_rows}
    subs = load_submissions(sub_ciks)

    B.assign_active_ciks(secs, cte_rows, screener)
    B.attach_status_deletions(secs, status_rows)

    cik_names: dict[str, list[str]] = defaultdict(list)
    for ev in events:
        cik_names[ev["cik"]] += B.cik_names_for_event(ev, subs)
    for r in cte_rows:
        cik_names[str(r["cik"])].append(r["name"])
    for cik, sub in subs.items():  # formerNames: how renamed issuers (Facebook -> Meta) get their old symbol's era
        cik_names[cik] += [sub["name"]] + [f["name"] for f in sub["former_names"]]
    B.assign_name_ciks(secs, cik_names)
    secs = B.merge_adjacent_same_cik(secs)          # before events, so a late Form 25 lands on the merged (renamed) security
    B.link_renames(secs)                            # before events: a renamed-away row cannot be the one a later Form 25 delists
    unmatched = B.attach_events(secs, events, subs)
    B.assign_name_ciks(secs, cik_names)
    B.link_renames(secs)                            # again: rows whose CIK was only found via events
    B.flag_symbol_continues(secs)
    B.link_transfers(secs, other_index)
    unresolved = B.unresolved_from_events(unmatched, subs)
    B.attach_continuations(unresolved, secs)
    ftd_resolved = B.resolve_via_ftd(unresolved, B.build_ftd_index(load_ftd_summary()), subs, existing=secs)
    secs += [u for u in unresolved if not u.absorbed]
    for s in secs:
        B.refine_reason(s, subs)
    uni = B.finalize(secs, latest)
    src = build_source_rows(snaps, filings, status_rows, cte_rows, screener, changes, subs, secs)
    stats = {"latest_snapshot": latest, "n_events": len(events), "n_unmatched_events": len(unmatched), "n_subs": len(subs), "ftd_resolved": ftd_resolved}
    if write:
        out = config.universe_dir()
        uni.to_parquet(out / "universe.parquet", index=False)
        src.to_parquet(out / "universe_source_rows.parquet", index=False)
    return uni, src, stats


def build_source_rows(snaps, filings, status_rows, cte_rows, screener, changes, subs, secs) -> pd.DataFrame:
    by_symbol: dict[str, list] = defaultdict(list)
    for s in secs:
        if s.symbol and s.first_seen:
            by_symbol[s.symbol].append(s)
    acc_to_id = {a: s.id for s in secs if s.event for a in s.event["accessions"]}
    status_to_id = {}
    for s in secs:
        for r in s.status_rows:
            status_to_id[(r["symbol"], r["effective"], r["event"])] = s.id
    active_by_sym = {s.symbol: s.id for s in secs if s.active}

    rows: list[dict] = []

    def add(source, ref, fetched_at, symbol, name, cik, event_date, raw, sid):
        rows.append({"source": source, "source_ref": ref, "fetched_at": fetched_at, "symbol": symbol, "name": name,
                     "cik": cik, "event_date": event_date, "raw": json.dumps(raw, default=str, sort_keys=True), "security_id": sid})

    for sn in snaps:
        for r in sn["rows"]:
            sid = None
            if sn["file"] == "nasdaqlisted.txt" or r.get("listing_exchange_code") in loaders.NASDAQ_CODES:
                for s in by_symbol.get(r["symbol"], []):
                    if s.first_seen <= sn["date"] <= s.last_seen:
                        sid = s.id
                        break
            add(sn["source"], sn["ref"], sn["fetched_at"], r["symbol"], r["name"], None, sn["date"], {**r, "file": sn["file"]}, sid)
    for f in filings:
        if form25_events.is_nasdaq(f):
            add("edgar_form25", f["accession"], f["fetched_at"], None, f["issuer_name"] or f["company_name"], f["cik"], f["filed_date"],
                {k: v for k, v in f.items() if k != "fetched_at"}, acc_to_id.get(f["accession"]))
    for r in status_rows:
        add("nasdaq_status_updates", r["effective"], r["fetched_at"], r["symbol"], r["name"], None, r["effective"], r,
            status_to_id.get((r["symbol"], r["effective"], r["event"])))
    for r in cte_rows:
        add("edgar_company_tickers", "company_tickers_exchange.json", None, r["ticker"], r["name"], str(r["cik"]), None, r, active_by_sym.get(r["ticker"]))
    for r in screener:
        add("nasdaq_screener", "api.nasdaq.com/screener", None, r["symbol"], r["name"], None, None, r, active_by_sym.get(r["symbol"]))
    for r in changes:
        add("nasdaq_symbol_changes", "api.nasdaq.com/symbolchangehistory", None, r["new_symbol"], r["name"], None, r["effective"], r, None)
    for cik, r in subs.items():
        add("edgar_submissions", cik, None, None, r["name"], cik, None,
            {"tickers": r["tickers"], "exchanges": r["exchanges"], "sic": r["sic"], "former_names": r["former_names"],
             "n_filings": len(r["filings"])}, None)
    df = pd.DataFrame(rows)
    df.insert(0, "source_row_id", range(len(df)))
    return df
