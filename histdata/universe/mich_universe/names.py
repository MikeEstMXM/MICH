"""Company-name and security-type normalisation used to join sources that share no key.

Form 25 gives issuer name + CIK (no ticker); the Nasdaq symbol directory gives ticker + a long
"Security Name" (no CIK). We join on name, so this module is the most fragile piece: scores are
returned (not booleans) and callers keep the score as `confidence`.
"""
from __future__ import annotations

import re

_CORP_WORDS = {
    "inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "plc", "llc", "lp", "l", "p",
    "holdings", "holding", "group", "the", "sa", "nv", "ag", "se", "ab", "oyj", "de", "new", "and", "of",
    "intl", "international", "technologies", "technology", "tech", "systems", "svcs", "services",
}
_SECURITY_WORDS = {
    "common", "stock", "shares", "share", "ordinary", "class", "a", "b", "c", "d", "series",
    "american", "depositary", "depository", "ads", "adr", "receipts", "each", "representing", "par", "value",
    "no", "cl", "com", "sh", "ben", "int", "beneficial", "interest", "capital", "subordinate", "voting",
    "non", "nonvoting", "restricted", "trust", "units", "unit", "warrants", "warrant", "wts", "rights", "right",
    "preferred", "pfd", "cumulative", "convertible", "notes", "note", "due", "senior", "depository", "to", "in",
    "per", "u", "s",
}

SEC_TYPES = {
    "warrant": r"\bwarrants?\b|\bwts\b",
    "unit": r"\bunits?\b",
    "right": r"\brights?\b",
    "preferred": r"\bpreferred\b|\bpfd\b",
    "note": r"\bnotes?\b|\bdebentures?\b|\bsenior\b|\bsubordinated\b",
    "adr": r"\bamerican depos[ia]t[oa]ry\b|\bads\b|\badr\b|\bdepos[ia]t[oa]ry (?:shares|receipts)\b",
    "when_issued": r"when[ -]issued|ex-distribution|\bwi\b",
}


def _suffix(text: str) -> str:
    """Nasdaq security names read "<Company> - <class description>"; the class part decides the type."""
    t = (text or "").lower()
    return t.rsplit(" - ", 1)[-1] if " - " in t else t


def security_type(text: str | None) -> str:
    """Type of the security described by `text`; the earliest class keyword wins ("Units, each ... and one warrant" -> unit)."""
    t = _suffix(text or "")
    best, pos = "common", 10**9
    for k, pat in SEC_TYPES.items():
        m = re.search(pat, t)
        if m and m.start() < pos:
            best, pos = k, m.start()
    if best == "adr" and re.search(SEC_TYPES["preferred"], t):
        return "preferred"  # "Depositary Shares, each representing 1/1000th of a Series B Preferred Stock"
    return best


_PURCHASE = re.compile(r"(?:to purchase|exercisable (?:for|into)|to acquire|each (?:whole )?warrant|each unit|consisting of)[^,;&]*", re.I)
_COMMON = re.compile(r"common|ordinary|\bshares?\b|\bstock\b|\bads\b|depositary", re.I)


def security_types(text: str | None) -> list[str]:
    """All classes a Form 25 covers: "Class A Common Stock & Warrants" -> ["common", "warrant"]."""
    t = _PURCHASE.sub(" ", text or "")
    found = [k for k, pat in SEC_TYPES.items() if re.search(pat, t.lower())]
    if _COMMON.search(t) and not (found and not re.search(r"common|ordinary", t, re.I)):
        found.append("common")
    elif not found:
        found.append("common")
    if "adr" in found and "preferred" in found:
        found.remove("adr")  # depositary shares of a preferred are a preferred, not an ADR
    return list(dict.fromkeys(found))


def company_part(name: str) -> str:
    """Nasdaq names are "<Company> - <class description>": compare the company part only (keeps "II", "One", "Two")."""
    return name.rsplit(" - ", 1)[0] if " - " in (name or "") else (name or "")


def _tokens(name: str, drop: set[str]) -> list[str]:
    s = re.sub(r"/[a-z]{2,4}(?:/|\b)|\([^)]*\)", " ", company_part(name).lower())  # EDGAR "/DE/", "INC/TN" tags, "(Maryland)"
    s = s.replace("&", " and ")
    s = re.sub(r"[^a-z0-9 ]+", " ", s)
    return [t for t in s.split() if t not in drop]


def core_tokens(name: str) -> list[str]:
    """Distinctive tokens of a company name (suffixes and security-description words removed)."""
    toks = _tokens(name, _CORP_WORDS | _SECURITY_WORDS)
    return toks or _tokens(name, set())


def name_key(name: str) -> str:
    return " ".join(core_tokens(name))


def similarity(a: str, b: str) -> float:
    """0..1. 1.0 when the distinctive tokens are identical; prefix-style matches score lower."""
    ta, tb = core_tokens(a), core_tokens(b)
    if not ta or not tb:
        return 0.0
    if ta == tb:
        return 1.0
    if "".join(ta) == "".join(tb):
        return 0.95  # "PC TEL" vs "PCTEL"
    sa, sb = set(ta), set(tb)
    if sa == sb:
        return 0.7  # same words, different order ("First Security Group" vs "Security First"): not the same name
    jac = len(sa & sb) / len(sa | sb)
    # one name is a leading portion of the other ("ACTUATE" vs "ACTUATE SOFTWARE")
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    lead = 0.85 if long_[: len(short)] == short and len(short) >= 1 and len(short[0]) >= 4 else 0.0
    return max(jac, lead * (len(short) / len(long_)) ** 0.25 if lead else 0.0)


def distinctive(name: str) -> list[str]:
    """Like core_tokens but returns [] for generic text ("Common Stock") instead of falling back to the raw words."""
    return _tokens(name, _CORP_WORDS | _SECURITY_WORDS)


_STRICT_DROP = {"inc", "incorporated", "corp", "corporation", "co", "company", "ltd", "limited", "plc", "llc", "lp", "l", "p",
                "the", "and", "of", "sa", "nv", "ag", "se", "ab", "oyj", "de"} | _SECURITY_WORDS


def strict_tokens(name: str) -> list[str]:
    """Only legal suffixes and security-description words removed: 'Internet Capital Group' keeps all three words."""
    toks = _tokens(name, _STRICT_DROP)
    return toks or _tokens(name, set())


def strict_key(name: str) -> str:
    return " ".join(strict_tokens(name))


def strict_similarity(a: str, b: str) -> float:
    la, lb = strict_tokens(a), strict_tokens(b)
    ta, tb = set(la), set(lb)
    if not ta or not tb:
        return 0.0
    if ta == tb:
        return 1.0 if la == lb else 0.7
    return len(ta & tb) / len(ta | tb)


def compact_key(name: str) -> str:
    """strict_key with spaces removed, so EDGAR's "PC TEL INC" and Nasdaq's "PCTEL, Inc." coincide."""
    return "".join(strict_tokens(name))
