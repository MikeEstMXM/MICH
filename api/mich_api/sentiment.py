"""Read-only access to the futures sentiment document (written by histdata/futures into MICH_FUTURES_DIR as sentiment.json).

The job writes the file atomically and last, so a read never sees half of it. This module reads it, checks its shape, keeps
only the fields the page uses, and serves the result as bytes. Anything that does not check out is 503, never a half answer:
the page can then rely on every field it reads. The file is re-read when it changes (the job runs daily, no API restart).

What is dropped on purpose: the job's quality flags, how a name was identified, the CFTC dataset and code, the last close, the
bar count and the summary's wording. The page owns its words and shows no warnings.
"""
from __future__ import annotations

import json
import math
import re
import threading
from datetime import date
from pathlib import Path

from .errors import ApiError

SCHEMA = 1
MAX_BYTES = 12_000_000
MAX_MARKETS = 1000
MAX_BARS = 400
MAX_NUMBER = 1e15
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
STATES = frozenset({"risk", "safety", "mixed", "unavailable"})
TRENDS = frozenset({"up", "flat", "down"})


def _unavailable() -> ApiError:
    return ApiError(503, "sentiment_unavailable", "The sentiment data is not available right now.", headers={"Retry-After": "30"})


# -- small checks: each returns the value or raises ValueError -----------------------------------------------------------
def _str(v, *, max_len: int = 80) -> str:
    if not isinstance(v, str) or not v or len(v) > max_len:
        raise ValueError("string")
    return v


def _opt_str(v) -> str | None:
    return None if v is None else _str(v)


def _date(v) -> str:
    if not isinstance(v, str) or not DATE_RE.fullmatch(v):
        raise ValueError("date")
    date.fromisoformat(v)   # a real calendar day (not 2026-13-45)
    return v


def _num(v) -> float | int:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > MAX_NUMBER:   # (isfinite raises OverflowError for a 400-digit integer: caught below too)
        raise ValueError("number")
    return v


def _opt_num(v):
    return None if v is None else _num(v)


def _trend(v) -> str | None:
    if v is not None and v not in TRENDS:
        raise ValueError("trend")
    return v


def _positioning(p) -> dict | None:
    if p is None:
        return None
    if not isinstance(p, dict):
        raise ValueError("positioning")
    return {"side": _str(p["side"], max_len=12), "net_pct": _num(p["net_pct"]), "percentile": _opt_num(p.get("percentile")),
            "change_pts": _opt_num(p.get("change_pts")), "report_date": _date(p["report_date"]), "participant": _str(p["participant"])}


def _market(m) -> dict:
    if not isinstance(m, dict):
        raise ValueError("market")
    moves = m["moves"]
    if not isinstance(moves, dict):
        raise ValueError("moves")
    chart = m["chart"]
    dates, close = chart["dates"], chart["close"]
    if not isinstance(dates, list) or not isinstance(close, list) or len(dates) != len(close) or len(dates) > MAX_BARS:
        raise ValueError("chart")
    return {
        "symbol": _str(m["symbol"], max_len=24), "name": _str(m["name"]), "group": _str(m["group"]), "subgroup": _str(m["subgroup"]),
        "etf": _opt_str(m.get("etf")), "main": _opt_str(m.get("main")), "headline": m.get("headline") is True,
        "last_date": _date(m["last_date"]),
        "moves": {k: _opt_num(moves.get(k)) for k in ("d1", "d5", "d21")},
        "trend": _trend(m.get("trend")), "positioning": _positioning(m.get("positioning")),
        "chart": {"dates": [_date(d) for d in dates], "close": [_num(c) for c in close]},
    }


def shape(doc) -> dict:
    """The served document, from the job's. Raises ValueError (or KeyError, TypeError) for anything off."""
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise ValueError("schema")
    groups = doc["groups"]
    if not isinstance(groups, list) or not groups or not all(isinstance(g, str) and g for g in groups) or len(set(groups)) != len(groups):
        raise ValueError("groups")
    raw = doc["markets"]
    if not isinstance(raw, list) or not raw or len(raw) > MAX_MARKETS:
        raise ValueError("markets")
    markets = [_market(m) for m in raw]
    symbols = [m["symbol"] for m in markets]
    if len(set(symbols)) != len(symbols):
        raise ValueError("duplicate symbol")
    headline = doc["headline"]
    if not isinstance(headline, list) or not all(isinstance(h, dict) and h.get("symbol") in symbols for h in headline):
        raise ValueError("headline")
    seen: set[str] = set()
    headline = [h for h in headline if not (h["symbol"] in seen or seen.add(h["symbol"]))]   # a symbol listed twice keeps its first place
    sm = doc["summary"]
    if not isinstance(sm, dict) or sm.get("state") not in STATES or not isinstance(sm.get("inputs"), dict):
        raise ValueError("summary")
    lean = _opt_num(sm.get("lean"))
    if lean is None and sm["state"] != "unavailable":
        raise ValueError("summary without a lean")
    return {
        "as_of": _date(doc["as_of"]), "positioning_as_of": None if doc.get("positioning_as_of") is None else _date(doc["positioning_as_of"]),
        "version": _str(doc.get("version", "-"), max_len=40),
        "groups": groups, "headline": [{"symbol": h["symbol"], "group": _str(h.get("group", ""))} for h in headline],
        "summary": {"state": sm["state"], "lean": lean, "inputs": {_str(k, max_len=24): _trend(v) for k, v in sm["inputs"].items()}},
        "markets": markets,
    }


class SentimentStore:
    def __init__(self, directory: Path | None):
        self.dir = Path(directory) if directory else None
        self._lock = threading.Lock()
        self._sig: tuple[int, int, int, int] | None = None
        self._body: bytes | None = None

    def payload(self) -> bytes:
        """The JSON to serve. Re-read when the file changes; a missing, oversized or malformed file is 503."""
        if self.dir is None:
            raise _unavailable()
        path = self.dir / "sentiment.json"
        try:
            st = path.stat()
        except OSError:
            raise _unavailable() from None
        sig = (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
        with self._lock:
            if sig == self._sig and self._body is not None:
                return self._body
            try:
                if st.st_size > MAX_BYTES:
                    raise ValueError("too large")
                body = json.dumps(shape(json.loads(path.read_bytes())), ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()
            except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, ArithmeticError):
                self._sig = self._body = None   # never keep serving an older file once the current one is bad
                raise _unavailable() from None
            self._sig, self._body = sig, body
            return body
