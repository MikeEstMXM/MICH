"""Per-source measurements for the sources comparison (rows, date span, coverage). Prints JSON; no network."""
from __future__ import annotations

import gzip
import json
from collections import Counter, defaultdict
from datetime import date

from . import config, form25_events, loaders, pipeline
from .sources import edgar_index as ei, nasdaq_current as nc, sec_ftd as ftd


def symdir() -> dict:
    snaps = loaders.load_symdir_snapshots()
    out: dict = {"snapshots_by_file": Counter(s["file"] for s in snaps)}
    dates = sorted({s["date"] for s in snaps})
    out["distinct_snapshot_dates"] = len(dates)
    out["first"], out["last"] = dates[0], dates[-1]
    out["snapshots_per_year"] = dict(sorted(Counter(d[:4] for d in dates).items()))
    gaps = sorted(((date.fromisoformat(b) - date.fromisoformat(a)).days, a, b) for a, b in zip(dates, dates[1:]))[-5:]
    out["largest_gaps_days"] = gaps
    syms, rows = set(), 0
    for s in snaps:
        for r in loaders.nasdaq_rows(s):
            syms.add(r["symbol"])
            rows += 1
    out["distinct_nasdaq_symbols_all_snapshots"] = len(syms)
    out["nasdaq_rows_all_snapshots"] = rows
    live = [s for s in snaps if s["source"] == "nasdaqtrader_symdir"]
    out["live_today_rows"] = {s["file"]: len(s["rows"]) for s in live[-3:]}
    return out


def status_updates() -> dict:
    rows = pipeline.load_status_rows()
    ev = Counter(r["event"] for r in rows)
    return {"rows": len(rows), "first": min(r["effective"] for r in rows), "last": max(r["effective"] for r in rows), "events": dict(ev),
            "deletions_by_year": dict(sorted(Counter(r["effective"][:4] for r in rows if r["event"] == "Issue Deletions").items()))}


def edgar_forms() -> dict:
    rows = ei.all_rows(fetch=False)
    by_year: dict = defaultdict(Counter)
    for r in rows:
        by_year[r["date_filed"][:4]][r["form_type"]] += 1
    nasdaq = [r for r in rows if r["acc_prefix"] == "1354457" and r["company_name"] != "NASDAQ Stock Market LLC"]
    paper = [r for r in rows if r["acc_prefix"] == "9999999997"]
    filings = form25_events.load_filings()
    events = form25_events.build_events(filings)
    return {
        "index_rows_25_family": len(rows),
        "by_year": {y: dict(c) for y, c in sorted(by_year.items())},
        "nasdaq_filed_25nse_filings": len({r["accession"] for r in nasdaq}),
        "first_nasdaq_25nse": min(r["date_filed"] for r in nasdaq),
        "paper_placeholder_rows_2001_2005": len([r for r in paper if r["date_filed"] < "2006"]),
        "parsed_filings": len(filings),
        "nasdaq_filings_parsed": sum(form25_events.is_nasdaq(f) for f in filings),
        "issuer_filed_form25_nasdaq": sum(1 for f in filings if f["form_type"] == "25" and form25_events.is_nasdaq(f)),
        "events": len(events),
        "events_by_rule": dict(Counter(e["rule"] for e in events)),
        "events_by_type": dict(Counter(e["sec_type"] for e in events)),
        "events_by_year": dict(sorted(Counter(e["effective_date"][:4] for e in events).items())),
    }


def submissions() -> dict:
    d = config.raw_dir() / "edgar_submissions"
    n = with_t = with_fn = 0
    for p in d.glob("*/*.json.gz"):
        e = json.load(gzip.open(p, "rt", encoding="utf-8"))
        if e["status"] != 200 or not e["url"].endswith(".json") or "CIK" not in e["url"]:
            continue
        j = json.loads(e["body"])
        n += 1
        with_t += bool(j.get("tickers"))
        with_fn += bool(j.get("formerNames"))
    return {"cik_records": n, "with_tickers": with_t, "with_former_names": with_fn}


def ftd_stats() -> dict:
    d = config.raw_dir() / ftd.SOURCE
    files = sorted(d.glob("*/cnsfails*.json.gz"), key=lambda p: p.name)
    summ = pipeline.load_ftd_summary()
    return {"files": len(files), "first": files[0].name[8:14] if files else None, "last": files[-1].name[8:14] if files else None,  # yyyymm
            "distinct_symbol_description_pairs": len(summ), "distinct_symbols": len({k[0] for k in summ})}


def main() -> None:
    out = {"symdir": symdir(), "status_updates": status_updates(), "edgar_forms": edgar_forms(), "submissions": submissions(), "ftd": ftd_stats()}
    s = json.dumps(out, indent=1, default=str)
    print(s)
    (config.reports_dir() / "source_evaluation.json").write_text(s)
