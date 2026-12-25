"""Read-only access to the futures documents the nightly job writes into MICH_FUTURES_DIR (`histdata/futures`).

  prices/board.json                every market with its most active contract (names the version of the detail files)
  prices/<version>/<SYM>.json      one market: every live expiry, the contract's price history, the curve, fund positioning
  prices/front/<SYM>.json          the market's front-month series (long history, loaded only when asked for)
  sentiment.json                   the closes behind the Trend view (only `as_of` and each market's chart are served)

The job writes every file atomically and the board last, so a read never sees half of a file or a board whose detail files are not there.
Each document is checked here and cut to the fields the page uses; anything that does not check out is 503, never a half answer, so the
page can rely on every field it reads. Files are re-read when they change (the job runs every night and every hour, no API restart).

A market named in a request is matched against the board's own list, and the file read is built from that listed name and the board's
version, so nothing in a request reaches a path. No quality flags or wording are served: the page owns its words and shows no warnings.
"""
from __future__ import annotations

import json
import math
import os
import re
import stat
import threading
from collections import OrderedDict
from datetime import date
from pathlib import Path

from .errors import ApiError, bad

SCHEMA = 1
MAX_BOARD_BYTES = 2_000_000
MAX_DETAIL_BYTES = 4_000_000
MAX_FRONT_BYTES = 6_000_000
MAX_CLOSES_BYTES = 12_000_000
MAX_MARKETS = 1000
MAX_EXPIRIES = 200
MAX_HISTORY = 20_000          # closes of one contract's life, or of a front-month series (back to 2000 is about 6,600)
MAX_CURVE = 400               # sessions in the curve
MAX_CLOSES = 1500             # closes of one market in the Trend document (the newest are kept)
MAX_NUMBER = 1e15
CACHED_DOCUMENTS = 40         # detail and front documents kept in memory (a phone opens a handful)
DATE_RE = re.compile(r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$")
MONTH_RE = re.compile(r"^[0-9]{4}-[0-9]{2}$")
VERSION_RE = re.compile(r"^[0-9a-f]{16}$")
SYMBOL_RE = re.compile(r"^[A-Z0-9]{1,12}$")


def _unavailable() -> ApiError:
    return ApiError(503, "futures_unavailable", "The futures data is not available right now.", headers={"Retry-After": "30"})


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


def _opt_date(v) -> str | None:
    return None if v is None else _date(v)


def _month(v) -> str:
    if not isinstance(v, str) or not MONTH_RE.fullmatch(v) or not 1 <= int(v[5:]) <= 12:
        raise ValueError("month")
    return v


def _num(v) -> float | int:
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or abs(v) > MAX_NUMBER:   # (isfinite raises OverflowError for a 400-digit integer: caught by the callers)
        raise ValueError("number")
    return v


def _opt_num(v):
    return None if v is None else _num(v)


def _count(v) -> int:
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= MAX_NUMBER:
        raise ValueError("count")
    return v


def _opt_count(v):
    return None if v is None else _count(v)


def _decimals(v) -> int:
    """How many decimals the page shows this market's prices with (the job decides)."""
    if isinstance(v, bool) or not isinstance(v, int) or not 0 <= v <= 10:
        raise ValueError("decimals")
    return v


def _list(v, *, limit: int) -> list:
    if not isinstance(v, list) or len(v) > limit:
        raise ValueError("list")
    return v


def _series(dates, close, *, limit: int) -> tuple[list[str], list]:
    dates, close = _list(dates, limit=limit), _list(close, limit=limit)
    if len(dates) != len(close):
        raise ValueError("series lengths")
    return [_date(d) for d in dates], [_num(c) for c in close]


def _positioning(p) -> dict | None:
    if p is None:
        return None
    if not isinstance(p, dict):
        raise ValueError("positioning")
    return {"side": _str(p["side"], max_len=12), "net_pct": _num(p["net_pct"]), "percentile": _opt_num(p.get("percentile")),
            "change_pts": _opt_num(p.get("change_pts")), "report_date": _date(p["report_date"]), "participant": _str(p["participant"])}


def _ident(m) -> dict:
    """The fields a board item and a detail document share."""
    if not isinstance(m, dict):
        raise ValueError("market")
    sym = _str(m["symbol"], max_len=12)
    if not SYMBOL_RE.fullmatch(sym):
        raise ValueError("symbol")
    return {"symbol": sym, "name": _str(m["name"]), "group": _str(m["group"]), "subgroup": _str(m["subgroup"]), "etf": _opt_str(m.get("etf")),
            "main": _opt_str(m.get("main")), "relation": _opt_str(m.get("relation")), "headline": m.get("headline") is True,
            "currency": _opt_str(m.get("currency")), "unit": _opt_str(m.get("unit")), "decimals": _decimals(m["decimals"])}


def _quote(r) -> dict:
    """A contract's last price: the fields of a board item (its most active contract) and of an expiry row."""
    if not isinstance(r, dict):
        raise ValueError("quote")
    return {"contract": _str(r["contract"], max_len=24), "expiry": _month(r["expiry"]), "price": _num(r["price"]), "date": _date(r["date"]),
            "change": _opt_num(r.get("change")), "change_pct": _opt_num(r.get("change_pct")), "volume": _count(r["volume"]),
            "open_interest": _opt_count(r.get("open_interest"))}


# -- the documents ------------------------------------------------------------------------------------------------------
def shape_board(doc) -> dict:
    """The served board, from the job's. Raises ValueError (or KeyError, TypeError) for anything off."""
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise ValueError("schema")
    groups = doc["groups"]
    if not isinstance(groups, list) or not groups or not all(isinstance(g, str) and g for g in groups) or len(set(groups)) != len(groups):
        raise ValueError("groups")
    raw = _list(doc["markets"], limit=MAX_MARKETS)
    if not raw:
        raise ValueError("markets")
    markets = [{**_ident(m), **_quote(m), "expiries": _count(m["expiries"])} for m in raw]
    symbols = [m["symbol"] for m in markets]
    if len(set(symbols)) != len(symbols):
        raise ValueError("duplicate symbol")
    head = doc["headline"]
    if not isinstance(head, list) or not all(isinstance(h, dict) and h.get("symbol") in symbols for h in head):
        raise ValueError("headline")
    seen: set[str] = set()
    head = [h for h in head if not (h["symbol"] in seen or seen.add(h["symbol"]))]   # a symbol listed twice keeps its first place
    version = doc["version"]
    if not isinstance(version, str) or not VERSION_RE.fullmatch(version):
        raise ValueError("version")
    return {"schema": SCHEMA, "as_of": _date(doc["as_of"]), "positioning_as_of": _opt_date(doc.get("positioning_as_of")), "version": version,
            "groups": groups, "headline": [{"symbol": h["symbol"], "group": _str(h.get("group", ""))} for h in head], "markets": markets}


def shape_detail(doc, symbol: str, version: str) -> dict:
    if not isinstance(doc, dict) or doc.get("schema", SCHEMA) != SCHEMA or doc.get("version") != version:
        raise ValueError("version")
    ident = _ident(doc)
    if ident["symbol"] != symbol:
        raise ValueError("symbol")
    rows = [_quote(r) for r in _list(doc["expiries"], limit=MAX_EXPIRIES)]
    if not rows or len({r["contract"] for r in rows}) != len(rows):
        raise ValueError("expiries")
    top = _str(doc["most_active"], max_len=24)
    if top not in {r["contract"] for r in rows}:
        raise ValueError("most_active")
    h = doc["history"]
    hd, hc = _series(h["dates"], h["close"], limit=MAX_HISTORY)
    c = doc["curve"]
    cd = [_date(d) for d in _list(c["dates"], limit=MAX_CURVE)]
    contracts = c["contracts"]
    if not isinstance(contracts, dict) or len(contracts) > MAX_EXPIRIES:
        raise ValueError("curve")
    cc = {}
    for code, values in contracts.items():
        values = _list(values, limit=MAX_CURVE)
        if len(values) != len(cd):
            raise ValueError("curve lengths")
        cc[_str(code, max_len=24)] = [_opt_num(v) for v in values]
    front = doc.get("front")
    if front is not None:
        if not isinstance(front, dict):
            raise ValueError("front")
        front = {"first": _date(front["first"]), "last": _date(front["last"])}
    return {**ident, "as_of": _date(doc["as_of"]), "most_active": top, "expiries": rows,
            "history": {"contract": _str(h["contract"], max_len=24), "dates": hd, "close": hc}, "curve": {"dates": cd, "contracts": cc},
            "positioning": _positioning(doc.get("positioning")), "front": front, "version": version}


def shape_front(doc, symbol: str) -> dict:
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA or doc.get("symbol") != symbol:
        raise ValueError("front")
    dates, close = _series(doc["dates"], doc["close"], limit=MAX_HISTORY)
    if not dates:
        raise ValueError("empty")
    return {"schema": SCHEMA, "symbol": symbol, "dates": dates, "close": close}


def shape_closes(doc) -> dict:
    """The Trend view's closes: sentiment.json cut to `as_of` and each market's chart (the job's summary, flags, moves and trend stay out)."""
    if not isinstance(doc, dict) or doc.get("schema") != SCHEMA:
        raise ValueError("schema")
    raw = _list(doc["markets"], limit=MAX_MARKETS)
    if not raw:
        raise ValueError("markets")
    markets = []
    for m in raw:
        if not isinstance(m, dict):
            raise ValueError("market")
        sym = _str(m["symbol"], max_len=12)
        if not SYMBOL_RE.fullmatch(sym):
            raise ValueError("symbol")
        dates, close = _series(m["chart"]["dates"], m["chart"]["close"], limit=MAX_CLOSES * 4)
        markets.append({"symbol": sym, "dates": dates[-MAX_CLOSES:], "close": close[-MAX_CLOSES:]})
    if len({m["symbol"] for m in markets}) != len(markets):
        raise ValueError("duplicate symbol")
    return {"schema": SCHEMA, "as_of": _date(doc["as_of"]), "markets": markets}


def _dump(doc: dict) -> bytes:
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":"), allow_nan=False).encode()


class FuturesStore:
    def __init__(self, directory: Path | None):
        self.dir = Path(directory) if directory else None
        self._lock = threading.Lock()
        self._cache: OrderedDict[Path, tuple[tuple, bytes, object]] = OrderedDict()   # path -> (signature, served bytes, what the board keeps)

    # -- one cached file -------------------------------------------------------------------------------------------
    def _read(self, path: Path, max_bytes: int, shape, *, keep=None) -> tuple[bytes, object]:
        """(bytes to serve, `keep(doc)`) for a file; re-read when its signature changes. Missing, oversized, malformed or off-shape = 503."""
        if self.dir is None:
            raise _unavailable()
        try:
            if path.is_symlink():
                raise OSError("symlink")
            Path(os.path.realpath(path)).relative_to(self.dir.resolve())      # ValueError when it leaves the folder
            st = path.stat()
            if not stat.S_ISREG(st.st_mode):                                  # a pipe or a device would block the read
                raise OSError("not a regular file")
        except (OSError, ValueError):
            self._forget(path)
            raise _unavailable() from None
        sig = (st.st_mtime_ns, st.st_ctime_ns, st.st_size, st.st_ino)
        with self._lock:
            hit = self._cache.get(path)
            if hit and hit[0] == sig:
                self._cache.move_to_end(path)
                return hit[1], hit[2]
            try:
                if st.st_size > max_bytes:
                    raise ValueError("too large")
                doc = shape(json.loads(path.read_bytes()))
                body = _dump(doc)
            except (OSError, ValueError, KeyError, TypeError, AttributeError, RecursionError, ArithmeticError):
                self._cache.pop(path, None)       # never keep serving an older file once the current one is bad
                raise _unavailable() from None
            self._cache[path] = (sig, body, keep(doc) if keep else None)
            self._cache.move_to_end(path)
            while len(self._cache) > CACHED_DOCUMENTS + 2:
                oldest = next(p for p in self._cache if p not in (self._board_path(), self._closes_path()))
                self._cache.pop(oldest)
            return body, self._cache[path][2]

    def _forget(self, path: Path) -> None:
        with self._lock:
            self._cache.pop(path, None)

    def _board_path(self) -> Path:
        return self.dir / "prices" / "board.json"

    def _closes_path(self) -> Path:
        return self.dir / "sentiment.json"

    # -- what the routes use ---------------------------------------------------------------------------------------
    def _board(self) -> tuple[bytes, tuple[str, frozenset]]:
        if self.dir is None:
            raise _unavailable()
        return self._read(self._board_path(), MAX_BOARD_BYTES, shape_board, keep=lambda d: (d["version"], frozenset(m["symbol"] for m in d["markets"])))

    def board(self) -> bytes:
        return self._board()[0]

    def _market(self, symbol: str) -> str:
        """The board's version, after checking `symbol` against the board's own list (422 for anything else)."""
        _, (version, symbols) = self._board()
        if not SYMBOL_RE.fullmatch(symbol or "") or symbol not in symbols:
            raise bad("unknown_market", "no such market", "symbol")
        return version

    def detail(self, symbol: str) -> bytes:
        version = self._market(symbol)
        return self._read(self.dir / "prices" / version / f"{symbol}.json", MAX_DETAIL_BYTES, lambda d: shape_detail(d, symbol, version))[0]

    def front(self, symbol: str) -> bytes:
        """The market's front-month series. 404 when the market has none; 503 when the detail document says it has one and it is not there."""
        self._market(symbol)
        detail = json.loads(self.detail(symbol))
        if not detail["front"]:
            raise ApiError(404, "no_front_series", "This market has no front-month series.")
        return self._read(self.dir / "prices" / "front" / f"{symbol}.json", MAX_FRONT_BYTES, lambda d: shape_front(d, symbol))[0]

    def closes(self) -> bytes:
        return self._read(self._closes_path(), MAX_CLOSES_BYTES, shape_closes)[0]
