"""Fetch and parse Form 25 / 25-NSE filings (notification of removal from listing).

25-NSE is filed by the exchange (Nasdaq since its exchange registration on 2006-07-31; filer CIK 1354457
-> accession prefix 0001354457). Plain "25" is filed by the issuer (voluntary delisting, Rule 12d2-2(c)).
Before mid-2006 Nasdaq was not a registered exchange, so no Form 25 exists for Nasdaq-only delistings,
and 2001-2005 "25" filings on EDGAR are empty paper placeholders (no exchange named).
"""
from __future__ import annotations

import html
import re
from datetime import date, timedelta

from .. import cache, config

SOURCE = "edgar_form25"

EXCHANGE_PATTERNS = [  # (label, regex); checked against exchange XML name or HTML text
    ("nasdaq", r"nasdaq"),
    ("nyse_arca", r"nyse\s+arca|archipelago|pacific\s+exchange"),
    ("nyse_american", r"nyse\s+(american|mkt|amex)|american\s+stock\s+exchange|nyse\s+alternext"),
    ("nyse", r"new\s+york\s+stock\s+exchange|nyse"),
    ("cboe", r"cboe|bats|chicago\s+board"),
    ("other", r"boston\s+stock|philadelphia|chicago\s+stock|national\s+stock\s+exchange|iex|texas"),
]


def fetch_filing(path: str, accession: str) -> dict:
    return cache.fetch(
        SOURCE, accession, "https://www.sec.gov/Archives/" + path, interval=config.SEC_MIN_INTERVAL
    )


def _header_blocks(text: str) -> dict[str, str]:
    head = text.split("</SEC-HEADER>", 1)[0]
    blocks: dict[str, str] = {}
    for name in ("SUBJECT COMPANY:", "FILED BY:", "FILER:"):
        i = head.find(name)
        if i >= 0:
            nxt = [head.find(n, i + 1) for n in ("SUBJECT COMPANY:", "FILED BY:", "FILER:")]
            nxt = [n for n in nxt if n > 0]
            blocks[name[:-1]] = head[i : (min(nxt) if nxt else len(head))]
    blocks["_head"] = head
    return blocks


def _field(block: str, label: str) -> str | None:
    m = re.search(rf"{re.escape(label)}:\s*(.+)", block)
    return m.group(1).strip() if m else None


def _tag(xml: str, tag: str, within: str | None = None) -> str | None:
    if within:
        m = re.search(rf"<{within}>(.*?)</{within}>", xml, re.S)
        xml = m.group(1) if m else ""
    m = re.search(rf"<{tag}>(.*?)</{tag}>", xml, re.S)
    return html.unescape(m.group(1).strip()) if m else None


def classify_exchange(text: str | None) -> str | None:
    if not text:
        return None
    t = text.lower()
    for label, pat in EXCHANGE_PATTERNS:
        if re.search(pat, t):
            return label
    return None


def _strip_html(s: str) -> str:
    s = re.sub(r"(?is)<(script|style).*?</\1>", " ", s)
    s = re.sub(r"(?s)<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", html.unescape(s)).strip()


def parse_filing(text: str) -> dict:
    blocks = _header_blocks(text)
    head = blocks["_head"]
    subject = blocks.get("SUBJECT COMPANY") or blocks.get("FILER") or ""
    out: dict = {
        "accession": _field(head, "ACCESSION NUMBER"),
        "form_type": _field(head, "CONFORMED SUBMISSION TYPE"),
        "filed_date": None,
        "cik": (_field(subject, "CENTRAL INDEX KEY") or "").lstrip("0") or None,
        "company_name": _field(subject, "COMPANY CONFORMED NAME"),
        "sic": _field(subject, "STANDARD INDUSTRIAL CLASSIFICATION"),
        "file_number": _field(subject, "SEC FILE NUMBER"),
        "former_names": re.findall(r"FORMER CONFORMED NAME:\s*(.+)", subject),
        "is_paper": "<PAPER>" in head,
        "filer_cik": None,
        "filer_name": None,
        "exchange_name": None,
        "exchange": None,
        "issuer_name": None,
        "security_class": None,
        "rule_provision": None,
        "signature_date": None,
    }
    fd = _field(head, "FILED AS OF DATE")
    if fd and len(fd) == 8:
        out["filed_date"] = f"{fd[:4]}-{fd[4:6]}-{fd[6:]}"
    if "FILED BY" in blocks:
        out["filer_cik"] = (_field(blocks["FILED BY"], "CENTRAL INDEX KEY") or "").lstrip("0") or None
        out["filer_name"] = _field(blocks["FILED BY"], "COMPANY CONFORMED NAME")

    if "<notificationOfRemoval>" in text:  # structured 25-NSE
        out["exchange_name"] = _tag(text, "entityName", "exchange")
        out["issuer_name"] = _tag(text, "entityName", "issuer")
        out["security_class"] = _tag(text, "descriptionClassSecurity")
        out["rule_provision"] = _tag(text, "ruleProvision")
        out["signature_date"] = _tag(text, "signatureDate")
        out["exchange"] = classify_exchange(out["exchange_name"])
    elif not out["is_paper"]:  # free-form issuer-filed Form 25 (HTML/text)
        plain = _strip_html(text.split("</SEC-HEADER>", 1)[-1])
        out["issuer_name"] = out["company_name"]
        out.update(parse_form25_text(plain))
    return out


_TICK = re.compile(r"(?:x|X|\u00fe|\u00fd|\u2612|\u2327|\u2713|\u2714|\u221a)\s*\]?\s*$")
_RULE = re.compile(r"17 CFR 240\.12d2-2\(\s*([a-d])\s*\)(?:\(\s*(\d)\s*\))?")


def parse_form25_text(plain: str) -> dict:
    """Pull exchange, class of securities and the *ticked* rule provision out of issuer-filed Form 25 text."""
    out: dict = {"exchange_name": None, "exchange": None, "security_class": None, "rule_provision": None}
    m = re.search(r"\(\s*Exact name of Issuer", plain, re.I)
    if m:
        seg = plain[max(0, m.start() - 160) : m.start()]
        out["exchange_name"] = seg.strip()
        out["exchange"] = classify_exchange(seg)
    else:
        out["exchange"] = classify_exchange(plain[:2500])
    if out["exchange"] is None:  # exchange not named next to the issuer: look anywhere in the first part of the text
        out["exchange"] = classify_exchange(plain[:6000])
    m = re.search(r"\(\s*Description of class of securities", plain, re.I)
    if m:
        seg = plain[max(0, m.start() - 200) : m.start()]
        seg = seg.rsplit(")", 1)[-1].strip()  # text after the issuer address parenthetical
        out["security_class"] = seg or None
    for rm in _RULE.finditer(plain):
        prefix = plain[max(0, rm.start() - 16) : rm.start()].replace("Pursuant to", "").rstrip()
        if _TICK.search(prefix):
            out["rule_provision"] = "17 CFR 240.12d2-2(%s)%s" % (rm.group(1), f"({rm.group(2)})" if rm.group(2) else "")
            break
    return out


def effective_date(filed: str | None, rule: str | None, form_type: str | None = None) -> str | None:
    """Legal delisting date: filing date for 12d2-2(a) removals, +10 days for (b)/(c) (Rule 12d2-2(d)(1)).
    An issuer-filed Form 25 whose ticked box could not be read is treated as (c): +10 days."""
    if not filed:
        return None
    d = date.fromisoformat(filed)
    if (rule and re.search(r"12d2-2\(\s*[bc]\s*\)", rule)) or (not rule and form_type == "25"):
        d += timedelta(days=10)
    return d.isoformat()


def rule_to_reason(rule: str | None, form_type: str | None) -> str:
    """Map the Rule 12d2-2 provision to the plan's delist_reason enum (coarse; see README)."""
    r = rule or ""
    if re.search(r"12d2-2\(\s*c\s*\)", r):
        return "voluntary"
    if re.search(r"12d2-2\(\s*a\s*\)\(\s*[124]\s*\)", r):
        return "unknown"  # (a)(1) called for redemption, (a)(2) redeemed/matured, (a)(4) other: mostly non-equity
    if re.search(r"12d2-2\(\s*a\s*\)\(\s*3\s*\)", r):
        return "merger"  # instruments converted to other securities / cash by operation of law
    if re.search(r"12d2-2\(\s*b\s*\)", r):
        return "noncompliance"  # exchange-initiated (may also be bankruptcy; refined via 8-K items)
    if form_type == "25":
        return "voluntary"
    return "unknown"
