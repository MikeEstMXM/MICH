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
    "common", "stock", "shares", "share", "ordinary", "class", "a", "b", "c", "d", "i", "ii", "series",
    "american", "depositary", "depository", "ads", "adr", "receipts", "each", "representing", "par", "value",
    "no", "cl", "com", "sh", "ben", "int", "beneficial", "interest", "capital", "subordinate", "voting",
    "non", "nonvoting", "restricted", "trust", "units", "unit", "warrants", "warrant", "wts", "rights", "right",
    "preferred", "pfd", "cumulative", "convertible", "notes", "note", "due", "senior", "depository", "to", "in",
    "one", "two", "three", "four", "five", "ten", "per", "u", "s",
}

SEC_TYPES = {
    "warrant": r"\bwarrants?\b|\bwts\b",
    "unit": r"\bunits?\b",
    "right": r"\brights?\b",
    "preferred": r"\bpreferred\b|\bpfd\b|\bdep(?:ositary)? sh",
    "note": r"\bnotes?\b|\bdebentures?\b|\bsenior\b|\bsubordinated\b",
    "adr": r"\bamerican depositary\b|\bads\b|\badr\b|\bdepositary shares\b",
}


def security_type(text: str | None) -> str:
    t = (text or "").lower()
    for k, pat in SEC_TYPES.items():
        if re.search(pat, t):
            return k
    return "common"


def _tokens(name: str, drop: set[str]) -> list[str]:
    s = (name or "").lower().replace("&", " and ")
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
    sa, sb = set(ta), set(tb)
    jac = len(sa & sb) / len(sa | sb)
    # one name is a leading portion of the other ("ACTUATE" vs "ACTUATE SOFTWARE")
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    lead = 0.85 if long_[: len(short)] == short and len(short) >= 1 and len(short[0]) >= 4 else 0.0
    return max(jac, lead * (len(short) / len(long_)) ** 0.25 if lead else 0.0)


def distinctive(name: str) -> list[str]:
    """Like core_tokens but returns [] for generic text ("Common Stock") instead of falling back to the raw words."""
    return _tokens(name, _CORP_WORDS | _SECURITY_WORDS)
