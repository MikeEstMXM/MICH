"""Ticker-reuse eras: re-pull the symbols that belong to >= 2 companies (distinct CIKs) with `asof` set inside each era.

Why (PROBE.md, "Ticker reuse"): with no `asof` Alpaca concatenates the eras of one ticker into a single series, bridged by flat zero-volume bars
and a huge jump, and `asof` separates the eras only sometimes. So the main dataset stays "as returned, no asof"; this module adds
  * bars_asof/  : the asof pulls (extra `asof` column), as returned
  * bars/reuse_eras.parquet : one row per universe row of a reused symbol, saying which asof was used, what came back, what falls inside
    the universe era [list_date, delist_date], whether asof changed anything vs the plain pull, and whether the era looks clean.
Eras are never cut out of the stored bars; consumers clip by (symbol, date range) using this table.
"""
from __future__ import annotations

import hashlib
from datetime import date, timedelta

import pandas as pd

from . import config
from .client import AlpacaClient
from .compact import compact, read_parts
from .pull import START, Puller, load_run, parts_dir
from .symbols import VALID_SHAPE, load_universe

ERA_SLACK_DAYS = 5  # the Form 25 date is a later bound on the last trade; bars a few days past it still belong to the era


def era_table(universe: pd.DataFrame, run: dict) -> pd.DataFrame:
    u = universe[universe.symbol.notna()].copy()
    u["symbol"] = u.symbol.str.strip().str.upper()
    n_ciks = u.groupby("symbol").cik.nunique()
    u = u[u.symbol.isin(n_ciks[n_ciks >= 2].index) & u.symbol.map(lambda s: bool(VALID_SHAPE.match(s))) & (u.security_type != "test")]
    start, end = date.fromisoformat(run["start"]), date.fromisoformat(run["end"])
    rows = []
    for r in u.itertuples():
        ld = date.fromisoformat(r.list_date) if isinstance(r.list_date, str) else None
        dd = date.fromisoformat(r.delist_date) if isinstance(r.delist_date, str) else None
        lo, hi = max(ld or start, start), min(dd or end, end)
        skip = ""
        if dd and dd < start:
            skip = "era_ends_before_2016"
        elif ld and ld > end:
            skip = "era_starts_after_end"
        elif lo > hi:
            skip = "empty_window"
        asof = (lo + (hi - lo) / 2).isoformat() if not skip else None
        rows.append({"security_id": r.security_id, "symbol": r.symbol, "cik": r.cik, "status": r.status, "terminal_delisting": bool(r.terminal_delisting),
                     "list_date": r.list_date if isinstance(r.list_date, str) else None, "delist_date": r.delist_date if isinstance(r.delist_date, str) else None,
                     "era_lo": lo.isoformat(), "era_hi": hi.isoformat(), "asof_date": asof, "skip_reason": skip})
    return pd.DataFrame(rows).sort_values(["symbol", "era_lo"]).reset_index(drop=True)


def era_units(eras: pd.DataFrame, chunk: int = 200) -> list[tuple]:
    """Symbols that share an asof date go into one call; both adjustments."""
    out = []
    for asof, sub in eras[eras["asof_date"].notna()].groupby("asof_date", sort=True):
        syms = sorted(set(sub.symbol))
        for i in range(0, len(syms), chunk):
            c = syms[i:i + chunk]
            uid = f"a{asof}-{hashlib.sha1(','.join(c).encode()).hexdigest()[:8]}"
            for adj in ("raw", "all"):
                out.append((uid, c, adj, asof, {"kind": "era"}))
    return out


def _plain_bars(symbols: set[str]) -> pd.DataFrame:
    import pyarrow.parquet as pq
    d = parts_dir("main") / "adjustment=raw"
    frames = [pq.read_table(f, filters=[("symbol", "in", sorted(symbols))]).to_pandas() for f in sorted(d.glob("*.parquet"))]
    frames = [f for f in frames if len(f)]
    return pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=["symbol", "date", "close", "volume"])


def _era_stats(bars: pd.DataFrame, lo: date, hi: date) -> dict:
    """Bars of one symbol inside [lo, hi + slack]: counts, first/last, last traded, flat-bridge jump present."""
    s = bars[(bars["date"] >= lo) & (bars["date"] <= hi + timedelta(days=ERA_SLACK_DAYS))].sort_values("date")
    if s.empty:
        return {"rows": 0, "first": None, "last": None, "last_traded": None, "bridge_jump": False, "sig": None}
    prev = s["close"].shift(1)
    flat = (s.open == s.high) & (s.high == s.low) & (s.low == s.close) & (s.close == prev) & (s.volume == 0)
    run = flat.groupby((~flat).cumsum()).cumsum().where(flat, 0).shift(1).fillna(0)
    ratio = s["close"] / prev
    jump = ((run >= 5) & (pd.concat([ratio, 1 / ratio], axis=1).max(axis=1) > 10)).any()
    traded = s[s.volume > 0]
    return {"rows": int(len(s)), "first": s["date"].min(), "last": s["date"].max(),
            "last_traded": traded["date"].max() if len(traded) else None, "bridge_jump": bool(jump),
            "sig": hashlib.sha1(s[["date", "close", "volume"]].to_csv(index=False).encode()).hexdigest()}  # same rows AND same values?


def enrich(eras: pd.DataFrame) -> pd.DataFrame:
    """Add what came back for each era. Needs the asof parts (raw) and the plain parts (raw)."""
    syms = set(eras.symbol)
    asof_all = read_parts("asof", "raw").to_pandas()
    plain = _plain_bars(syms)
    plain_by = {s: g for s, g in plain.groupby("symbol")}
    asof_by = {k: g for k, g in asof_all.groupby(["symbol", "asof"])}
    recs = []
    for r in eras.itertuples():
        out = {"asof_rows": 0, "asof_first": None, "asof_last": None, "era_rows": 0, "era_first": None, "era_last": None, "era_last_traded": None,
               "era_bridge_jump": False, "plain_era_rows": 0, "asof_changes_era": None, "era_ok": None}
        if r.asof_date:
            a = asof_by.get((r.symbol, r.asof_date))
            lo, hi = date.fromisoformat(r.era_lo), date.fromisoformat(r.era_hi)
            if a is not None and len(a):
                out.update(asof_rows=int(len(a)), asof_first=a["date"].min(), asof_last=a["date"].max())
                st = _era_stats(a, lo, hi)
                out.update(era_rows=st["rows"], era_first=st["first"], era_last=st["last"], era_last_traded=st["last_traded"], era_bridge_jump=st["bridge_jump"])
                out["_sig"] = st["sig"]
            pl = plain_by.get(r.symbol)
            pst = _era_stats(pl, lo, hi) if pl is not None else {"rows": 0, "sig": None}
            out["plain_era_rows"] = pst["rows"]
            # changed = other rows in the era OR the same rows with other close/volume (asof can re-base prices without changing the count)
            out["asof_changes_era"] = bool(out["era_rows"] != pst["rows"] or out.get("_sig") != pst["sig"]) if (out["era_rows"] or pst["rows"]) else False
            out["era_ok"] = bool(out["era_rows"] > 0 and not out["era_bridge_jump"])
        recs.append(out)
    return pd.concat([eras.reset_index(drop=True), pd.DataFrame(recs).drop(columns=["_sig"], errors="ignore")], axis=1)


def run_eras(workers: int = 3, limit: int = 0) -> dict:
    run = load_run()
    eras = era_table(load_universe(), run)
    units = era_units(eras)
    if limit:
        units = units[:limit]
    cl = AlpacaClient(source="alpaca_bars")
    p = Puller(cl, run, dataset="asof", workers=workers, logfile=config.data_dir() / "logs" / "bars_eras.log")
    res = p.run_all(units)
    from .cli import write_manifests
    write_manifests(p.journal, suffix="_asof")
    if res.get("fatal"):
        return res
    compact("asof")
    full = enrich(eras)
    full.to_parquet(config.bars_dir() / "reuse_eras.parquet", index=False)
    pulled = full[full["asof_date"].notna()]
    return {**res, "era_rows": int(len(full)), "eras_skipped": full[full["asof_date"].isna()].skip_reason.value_counts().to_dict(),
            "eras_pulled": int(len(pulled)), "eras_with_bars": int((pulled.asof_rows > 0).sum()), "eras_with_bars_in_window": int((pulled.era_rows > 0).sum()),
            "asof_changed_era_rows": int(pulled.asof_changes_era.fillna(False).sum()), "era_ok": int(pulled.era_ok.fillna(False).sum()),
            "era_bridge_jump": int(pulled.era_bridge_jump.sum())}
