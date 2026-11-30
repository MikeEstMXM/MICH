"""Read cached raw responses back into plain Python rows (no network)."""
from __future__ import annotations

import gzip
import json
from datetime import date

from . import cache, config
from .sources import wayback, nasdaq_current as nc

NASDAQ_CODES = {"Q", "G", "S"}


def load_symdir_snapshots() -> list[dict]:
    """Every cached symbol-directory snapshot (Wayback + today's live file) as
    {date, file, source, ref, fetched_at, rows}. rows carry listing_exchange_code."""
    out = []
    d = config.raw_dir() / wayback.SNAP_SOURCE
    for p in sorted(d.glob("*/*.json.gz")):
        e = json.load(gzip.open(p, "rt", encoding="utf-8"))
        if e["status"] != 200:
            continue
        stem = p.name.removesuffix(".json.gz")  # <ts>_<file>
        ts, file = stem.split("_", 1)
        rows = wayback.parse_symdir(e["body"], file)
        if rows:
            out.append({"date": wayback.snapshot_date(ts), "file": file, "source": "wayback_symdir", "ref": f"{ts}/{file}",
                        "fetched_at": e["fetched_at"], "rows": rows})
    live = config.raw_dir() / "nasdaqtrader_symdir"
    for p in sorted(live.glob("*/*.json.gz")):
        e = json.load(gzip.open(p, "rt", encoding="utf-8"))
        if e["status"] != 200:
            continue
        day, file = p.name.removesuffix(".json.gz").split("_", 1)
        rows = wayback.parse_symdir(e["body"], file)
        if rows:
            out.append({"date": day, "file": file, "source": "nasdaqtrader_symdir", "ref": f"{day}/{file}",
                        "fetched_at": e["fetched_at"], "rows": rows})
    return sorted(out, key=lambda s: (s["date"], s["file"]))


def nasdaq_rows(snap: dict) -> list[dict]:
    if snap["file"] == "nasdaqlisted.txt":
        return snap["rows"]
    if snap["file"] == "nasdaqtraded.txt":
        return [r for r in snap["rows"] if r["listing_exchange_code"] in NASDAQ_CODES]
    return []


def other_rows(snap: dict) -> list[dict]:
    if snap["file"] == "otherlisted.txt":
        return snap["rows"]
    if snap["file"] == "nasdaqtraded.txt":
        return [r for r in snap["rows"] if r["listing_exchange_code"] not in NASDAQ_CODES]
    return []
