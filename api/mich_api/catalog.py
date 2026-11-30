"""The security catalogue: what can be searched and simulated, built once from the Parquet files.

Why this exists. A ticker is not a company. Alpaca serves bars per *symbol*, so when a ticker was reused (JIVE, GPOR,
AACI ...) its series joins two companies with a dead stretch between them. Holdings are therefore keyed on a
*security*: one continuous trading life of one ticker.

How lives are found (all from the bars, not from the universe's dates, because the universe's ``list_date`` is only
"first snapshot that saw the symbol"):

  * A session counts as *traded* when its raw volume is > 0 (Alpaca flat-fills untraded sessions, including the whole
    tail after a delisting, with volume 0).
  * Between two consecutive traded sessions of a symbol there is a *break* (= a new life starts) when at least
    ``BREAK_GAP_SESSIONS`` sessions went by AND the adjusted close moved by more than 2x either way.
    A long silence alone is not enough: thin warrants and units go quiet for months and come back at the same price.
  * A life runs from its first to its last traded session. Flat bars after the last trade are not part of it.

A symbol with one life has the id ``SYMBOL``; a symbol with several has ``SYMBOL@<first trade date>`` for each.
Name, type and official delist date are attached from ``universe.parquet`` by date overlap with the life.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass, asdict
from datetime import date
from pathlib import Path

import duckdb

log = logging.getLogger("mich.catalog")

BREAK_GAP_SESSIONS = 20
BREAK_PRICE_RATIO = 2.0
ENDED_SLACK_SESSIONS = 3  # last trade at least this many sessions before the end of data = stopped trading
CACHE_VERSION = 3
HIDDEN_TYPES = {"test", "when_issued"}


@dataclass(slots=True)
class Security:
    id: str
    symbol: str
    name: str | None
    security_type: str | None
    first_trade: date
    last_trade: date
    delisted: bool  # trading stopped before the end of the data
    delist_date: date | None  # official (Form 25 etc.), may differ from last_trade; None if unknown
    delist_reason: str | None
    successor_symbol: str | None
    in_universe: bool
    missing_sessions: int  # sessions inside the life with no bar
    bad_prices: bool  # adjusted prices <= 0 somewhere: the adjusted series is unusable
    lives_for_symbol: int


@dataclass(slots=True)
class Catalog:
    sessions: list[date]  # NYSE sessions with data: first .. last bar in the dataset
    securities: dict[str, Security]
    by_symbol: dict[str, list[str]]  # symbol -> ids

    @property
    def first_session(self) -> date:
        return self.sessions[0]

    @property
    def last_session(self) -> date:
        return self.sessions[-1]


_SUFFIX = re.compile(r"^(?P<cls>Class [A-Z0-9]+ )?(Common Stock|Common Shares|Ordinary Shares?)$", re.I)


def clean_name(name: str | None) -> str | None:
    """'Apple Inc. - Common Stock' -> 'Apple Inc.'; 'Meta Platforms, Inc. - Class A Common Stock' -> '... Class A'.
    Other suffixes (ADS, units, warrants) say something useful and stay."""
    if not name:
        return None
    name = re.sub(r"\s+", " ", name).strip()
    head, sep, tail = name.rpartition(" - ")
    m = _SUFFIX.match(tail) if sep else None
    if m:
        return f"{head} {m.group('cls').strip()}" if m.group("cls") else head
    return name


def _d(x) -> date | None:
    if x is None or x != x or x == "":
        return None
    return x if isinstance(x, date) else date.fromisoformat(str(x)[:10])


def data_signature(data_dir: Path) -> str:
    """Changes whenever a data file is replaced; used to name the cache and to key result caches."""
    h = hashlib.sha256(str(CACHE_VERSION).encode())
    bars = data_dir / "bars"
    files = [bars / "calendar.parquet", data_dir / "universe" / "universe.parquet"]
    files += sorted((bars / "adjustment=all").glob("letter=*/*.parquet"))
    files += sorted((bars / "adjustment=raw").glob("letter=*/*.parquet"))
    for f in files:
        st = f.stat()
        h.update(f"{f.name}:{f.parent.name}:{st.st_size}:{int(st.st_mtime)}".encode())
    return h.hexdigest()[:16]


def _build_lives(con: duckdb.DuckDBPyConnection, data_dir: Path) -> tuple[list[date], list[tuple]]:
    bars = data_dir / "bars"
    con.execute("create temp table cal as select row_number() over (order by d)::int idx, d from "
                "(select cast(date as date) d from read_parquet(?))", [str(bars / "calendar.parquet")])
    lives: list[tuple] = []
    letters = sorted(p.name.split("=")[1] for p in (bars / "adjustment=raw").glob("letter=*"))
    for L in letters:
        raw = str(bars / "adjustment=raw" / f"letter={L}" / "*.parquet")
        adj = str(bars / "adjustment=all" / f"letter={L}" / "*.parquet")
        con.execute("""
            create or replace temp table b as
            select r.symbol, r.date, r.volume, a.open ao, a.low al, a.high ah, a.close ac, cal.idx
            from read_parquet(?) r join read_parquet(?) a using (symbol, date) join cal on cal.d = r.date""", [raw, adj])
        con.execute("""
            create or replace temp table lives as
            with t as (
              select symbol, date, idx, ac, lag(idx) over w pidx, lag(ac) over w pac
              from b where volume > 0 window w as (partition by symbol order by date)),
            k as (
              select symbol, date, idx,
                case when pidx is not null and idx - pidx >= ? and ac > 0 and pac > 0
                          and (ac / pac > ? or ac / pac < 1.0 / ?) then 1 else 0 end brk
              from t),
            s as (select symbol, date, idx, sum(brk) over (partition by symbol order by date) life from k)
            select symbol, life, min(date) first_trade, max(date) last_trade, min(idx) first_idx, max(idx) last_idx
            from s group by symbol, life""", [BREAK_GAP_SESSIONS, BREAK_PRICE_RATIO, BREAK_PRICE_RATIO])
        rows = con.execute("""
            select l.symbol, l.life, l.first_trade, l.last_trade,
                   l.last_idx - l.first_idx + 1 - count(b.date) missing,
                   not (coalesce(min(least(b.ao, b.ah, b.al, b.ac)), 0) > 0) bad
            from lives l join b on b.symbol = l.symbol and b.date between l.first_trade and l.last_trade
            group by l.symbol, l.life, l.first_trade, l.last_trade, l.first_idx, l.last_idx
            order by l.symbol, l.life""").fetchall()
        lives.extend(rows)
        log.info("catalogue letter %s: %d lives", L, len(rows))
    sessions_all = [r[0] for r in con.execute("select d from cal order by idx").fetchall()]
    return sessions_all, lives


def _universe(con: duckdb.DuckDBPyConnection, data_dir: Path) -> dict[str, list[dict]]:
    cur = con.execute("""select symbol, name, security_type, status, list_date, delist_date, delist_reason,
                                successor_symbol, terminal_delisting, last_seen_date
                         from read_parquet(?) where symbol is not null""",
                      [str(data_dir / "universe" / "universe.parquet")])
    cols = [c[0] for c in cur.description]
    out: dict[str, list[dict]] = {}
    for row in cur.fetchall():
        r = dict(zip(cols, row))
        r["list_date"], r["delist_date"] = _d(r["list_date"]), _d(r["delist_date"])
        # when the row ended: the official date, else (renames, transfers) the last snapshot that still listed it
        r["end"] = r["delist_date"] or (_d(r["last_seen_date"]) if r["status"] == "delisted" else None)
        out.setdefault(r["symbol"], []).append(r)
    return out


def _pick_row(rows: list[dict], first: date, last: date) -> dict | None:
    """The universe row that describes this life, or None.

    ``list_date`` is only "first snapshot that saw the symbol", so it is a weak lower bound; a row's *end* is
    reliable. A row matches when it ended no earlier than 60 days before the life began; of those the one that
    overlaps the life most wins.
    """
    best, best_overlap = None, None
    for r in rows:
        end = r["end"]
        if end is not None and (end - first).days < -60:
            continue  # ended before this life began: another company's row
        lo = r["list_date"] or date.min
        overlap = (min(end or date.max, last) - max(lo, first)).days
        if best_overlap is None or overlap > best_overlap:
            best, best_overlap = r, overlap
    return best


def _official_ok(u: dict, last_trade: date) -> bool:
    """An official delist date is only believed if it is not long before the life's last trade (a SPAC that re-lists
    under the same ticker has a row that ended while the bars carry on)."""
    return u["delist_date"] is not None and (u["delist_date"] - last_trade).days >= -30


def build_catalog(data_dir: Path, threads: int = 4, memory_limit: str = "1GB") -> Catalog:
    con = duckdb.connect()
    con.execute(f"set threads={int(threads)}")
    con.execute(f"set memory_limit='{memory_limit}'")
    sessions_all, lives = _build_lives(con, data_dir)
    universe = _universe(con, data_dir)
    con.close()

    last_bar = max(r[3] for r in lives)
    sessions = [d for d in sessions_all if d <= last_bar]
    idx = {d: i for i, d in enumerate(sessions)}
    end_i = len(sessions) - 1

    per_symbol: dict[str, list[tuple]] = {}
    for r in lives:
        per_symbol.setdefault(r[0], []).append(r)

    securities: dict[str, Security] = {}
    by_symbol: dict[str, list[str]] = {}
    for sym, rows in per_symbol.items():
        rows.sort(key=lambda r: r[2])
        for _, _life, first, last, missing, bad in rows:
            sid = sym if len(rows) == 1 else f"{sym}@{first.isoformat()}"
            u = _pick_row(universe.get(sym, []), first, last)
            delisted = (end_i - idx[last]) >= ENDED_SLACK_SESSIONS
            securities[sid] = Security(
                id=sid, symbol=sym, name=clean_name((u or {}).get("name")), security_type=(u or {}).get("security_type"),
                first_trade=first, last_trade=last, delisted=delisted,
                delist_date=u["delist_date"] if u and u.get("terminal_delisting") and _official_ok(u, last) else None,
                delist_reason=u.get("delist_reason") if u and u.get("terminal_delisting") and _official_ok(u, last) else None,
                successor_symbol=(u or {}).get("successor_symbol") or None, in_universe=u is not None,
                missing_sessions=int(missing), bad_prices=bool(bad), lives_for_symbol=len(rows))
            by_symbol.setdefault(sym, []).append(sid)
    return Catalog(sessions=sessions, securities=securities, by_symbol=by_symbol)


# -- cache ---------------------------------------------------------------------------------------------------------

def _to_json(c: Catalog) -> bytes:
    return json.dumps({
        "sessions": [d.isoformat() for d in c.sessions],
        "securities": [{**asdict(s), "first_trade": s.first_trade.isoformat(), "last_trade": s.last_trade.isoformat(),
                        "delist_date": s.delist_date.isoformat() if s.delist_date else None}
                       for s in c.securities.values()]}).encode()


def _from_json(raw: bytes) -> Catalog:
    j = json.loads(raw)
    secs, by_symbol = {}, {}
    for s in j["securities"]:
        s["first_trade"], s["last_trade"] = date.fromisoformat(s["first_trade"]), date.fromisoformat(s["last_trade"])
        s["delist_date"] = date.fromisoformat(s["delist_date"]) if s["delist_date"] else None
        sec = Security(**s)
        secs[sec.id] = sec
        by_symbol.setdefault(sec.symbol, []).append(sec.id)
    return Catalog([date.fromisoformat(d) for d in j["sessions"]], secs, by_symbol)


def load_catalog(data_dir: Path, cache_dir: Path | None, memory_limit: str = "1GB") -> tuple[Catalog, str]:
    """Return (catalogue, data signature). Uses the cache when the data files are unchanged."""
    sig = data_signature(data_dir)
    path = cache_dir / f"catalog-{sig}.json.gz" if cache_dir else None
    if path and path.exists():
        try:
            return _from_json(gzip.decompress(path.read_bytes())), sig
        except Exception:  # corrupt cache: rebuild
            log.warning("catalogue cache unreadable, rebuilding")
    cat = build_catalog(data_dir, memory_limit=memory_limit)
    if path:
        try:
            assert cache_dir is not None
            cache_dir.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_bytes(gzip.compress(_to_json(cat)))
            os.replace(tmp, path)
        except OSError:
            log.warning("could not write catalogue cache to %s", cache_dir)
    return cat, sig
