"""SEC submissions API: former names, tickers, exchanges and 8-K item codes per CIK."""
from __future__ import annotations

import json

from .. import cache, config

SOURCE = "edgar_submissions"


def fetch(cik: str) -> dict:
    c = str(int(cik)).zfill(10)
    return cache.fetch(SOURCE, c, f"https://data.sec.gov/submissions/CIK{c}.json", interval=config.SEC_MIN_INTERVAL)


def fetch_extra(name: str) -> dict:
    return cache.fetch(SOURCE, name, f"https://data.sec.gov/submissions/{name}", interval=config.SEC_MIN_INTERVAL)


def parse(body: str) -> dict:
    j = json.loads(body)
    rec = j.get("filings", {}).get("recent", {})
    forms = rec.get("form", [])
    filings = [
        {"form": forms[i], "date": rec["filingDate"][i], "items": rec.get("items", [""] * len(forms))[i]}
        for i in range(len(forms))
    ]
    return {
        "cik": str(int(j["cik"])),
        "name": j.get("name"),
        "tickers": j.get("tickers", []),
        "exchanges": j.get("exchanges", []),
        "sic": j.get("sic"),
        "former_names": [{"name": f["name"], "from": (f.get("from") or "")[:10], "to": (f.get("to") or "")[:10]} for f in j.get("formerNames", [])],
        "filings": filings,
        "extra_files": [f["name"] for f in j.get("filings", {}).get("files", [])],
    }


def parse_extra(body: str) -> list[dict]:
    rec = json.loads(body)
    forms = rec.get("form", [])
    return [{"form": forms[i], "date": rec["filingDate"][i], "items": rec.get("items", [""] * len(forms))[i]} for i in range(len(forms))]
