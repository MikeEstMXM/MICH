"""Load cached Form 25 filings into delisting *events* (Nasdaq only), deduped across amendments."""
from __future__ import annotations

import gzip
import json
from datetime import date

from . import config, names
from .sources import edgar_form25 as f25


def load_filings() -> list[dict]:
    out = []
    for p in sorted((config.raw_dir() / f25.SOURCE).glob("*/*.json.gz")):
        e = json.load(gzip.open(p, "rt", encoding="utf-8"))
        if e["status"] != 200:
            continue
        r = f25.parse_filing(e["body"])
        r["fetched_at"] = e["fetched_at"]
        r["url"] = e["url"]
        out.append(r)
    return out


def is_nasdaq(r: dict) -> bool:
    """Nasdaq-filed 25-NSE, or an issuer-filed Form 25 naming Nasdaq. Issuer-filed forms that name no exchange at all
    (about a tenth) are kept as *maybe* (see exchange_unknown) and only used if they join to a Nasdaq symbol-directory listing."""
    if r["form_type"].startswith("25-NSE"):
        return (r["filer_cik"] in config.NASDAQ_EXCHANGE_CIKS) or r["exchange"] == "nasdaq"
    return (r["exchange"] in ("nasdaq", None)) and not r["is_paper"]


def build_events(filings: list[dict]) -> list[dict]:
    """One event per (cik, security class, effective date window). Amendments fold into the original."""
    nas = [r for r in filings if is_nasdaq(r) and r["cik"] and r["filed_date"]]
    nas.sort(key=lambda r: (r["filed_date"], r["accession"]))
    events: list[dict] = []
    for r in nas:
        types = names.security_types(r["security_class"])
        sec_type = "common" if "common" in types else types[0]
        rule = r["rule_provision"]
        ev = None
        for e in reversed(events):
            if e["cik"] != r["cik"] or e["sec_type"] != sec_type:
                continue
            if abs((date.fromisoformat(r["filed_date"]) - date.fromisoformat(e["filed_date"])).days) > 60:
                continue
            # amendment, same class text, or one side names no class (issuer 25 + exchange 25-NSE for the same event)
            if r["form_type"].endswith("/A") or not r["security_class"] or not e["security_class"] or _norm(e["security_class"]) == _norm(r["security_class"]):
                ev = e
                break
        if ev is not None:
            ev["accessions"].append(r["accession"])
            ev["form_types"].append(r["form_type"])
            if r["form_type"].startswith("25-NSE") and not any(t.startswith("25-NSE") for t in ev["form_types"][:-1]) and rule:
                # the exchange's filing is authoritative for the rule and date
                ev.update(exchange_unknown=False, rule=rule, filed_date=r["filed_date"], effective_date=f25.effective_date(r["filed_date"], rule, r["form_type"]),
                          reason=f25.rule_to_reason(rule, r["form_type"]), security_class=r["security_class"] or ev["security_class"])
            continue
        events.append(
            {
                "cik": r["cik"], "issuer_name": r["issuer_name"] or r["company_name"], "company_name": r["company_name"],
                "former_names": r["former_names"], "security_class": r["security_class"], "sec_type": sec_type, "sec_types": types,
                "exchange_unknown": r["exchange"] is None and not r["form_type"].startswith("25-NSE"), "form_types": [r["form_type"]], "accessions": [r["accession"]], "filed_date": r["filed_date"],
                "rule": rule, "effective_date": f25.effective_date(r["filed_date"], rule, r["form_type"]),
                "reason": f25.rule_to_reason(rule, r["form_type"]), "sic": r["sic"], "urls": [r["url"]],
            }
        )
    return events


def _norm(s: str | None) -> str:
    return " ".join((s or "").lower().split())
