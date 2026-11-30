"""Wayback Machine archives of the Nasdaq Trader symbol directory (nasdaqlisted/otherlisted/nasdaqtraded).

Each distinct snapshot (CDX collapse=digest) is a full listing as of its timestamp, so the union of
snapshots tells us who was listed when -- with gaps between snapshots.
"""
from __future__ import annotations

import json
from datetime import datetime

from .. import cache, config

CDX_SOURCE = "wayback_cdx"
SNAP_SOURCE = "wayback_symdir"
FILES = ("nasdaqlisted.txt", "otherlisted.txt", "nasdaqtraded.txt")
# CDX canonicalises scheme/www/port, but the host (ftp.) and path layout are separate keys.
PATHS = (
    "nasdaqtrader.com/dynamic/SymDir/{f}",
    "nasdaqtrader.com/dynamic/symdir/{f}",
    "ftp.nasdaqtrader.com/dynamic/SymDir/{f}",
    "ftp.nasdaqtrader.com/SymbolDirectory/{f}",
)


def cdx_snapshots(file: str) -> list[dict]:
    """All distinct-content 200 snapshots of `file` across URL variants."""
    seen: dict[tuple, dict] = {}
    for tmpl in PATHS:
        u = tmpl.format(f=file)
        url = (
            "https://web.archive.org/cdx/search/cdx?url=" + u
            + "&output=json&fl=timestamp,original,statuscode,digest&collapse=digest&filter=statuscode:200"
        )
        e = cache.fetch(CDX_SOURCE, u, url, interval=config.WAYBACK_MIN_INTERVAL, timeout=180)
        if e["status"] != 200 or not e["body"].strip():
            continue
        for ts, orig, _status, digest in json.loads(e["body"])[1:]:
            seen.setdefault((ts, file), {"ts": ts, "file": file, "original": orig, "digest": digest})
    return sorted(seen.values(), key=lambda r: r["ts"])


def fetch_snapshot(snap: dict) -> dict:
    url = f"https://web.archive.org/web/{snap['ts']}id_/{snap['original']}"
    return cache.fetch(SNAP_SOURCE, f"{snap['ts']}_{snap['file']}", url, interval=config.WAYBACK_MIN_INTERVAL, timeout=120)


def parse_symdir(text: str, file: str) -> list[dict]:
    """Parse a pipe-delimited symbol directory file into dicts keyed by normalised header names."""
    lines = [ln.rstrip("\r") for ln in text.splitlines() if ln.strip()]
    if not lines or "|" not in lines[0]:
        return []
    header = [h.strip().lower().replace(" ", "_") for h in lines[0].split("|")]
    rows = []
    for ln in lines[1:]:
        if ln.startswith("File Creation Time"):
            continue
        parts = ln.split("|")
        if len(parts) < 3:
            continue
        d = dict(zip(header, [p.strip() for p in parts]))
        if file == "nasdaqlisted.txt":
            sym, name, listing = d.get("symbol"), d.get("security_name"), "Nasdaq"
        elif file == "otherlisted.txt":
            sym, name, listing = d.get("act_symbol"), d.get("security_name"), d.get("exchange")
        else:  # nasdaqtraded.txt
            sym, name, listing = d.get("symbol"), d.get("security_name"), d.get("listing_exchange")
        if not sym or not name:
            continue
        rows.append(
            {
                "symbol": sym,
                "name": name,
                "listing_exchange_code": listing,
                "market_category": d.get("market_category", ""),
                "etf": d.get("etf", ""),
                "test_issue": d.get("test_issue", ""),
                "financial_status": d.get("financial_status", ""),
            }
        )
    return rows


def snapshot_date(ts: str) -> str:
    return datetime.strptime(ts[:8], "%Y%m%d").date().isoformat()
