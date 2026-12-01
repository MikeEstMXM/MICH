"""Checks on the new daily bars: what could corrupt or mislead the data, flagged for the status file.

Pure functions on DataFrames (no I/O), so tests run on tiny frames. The bars themselves are always stored as Alpaca returns
them (raw is as traded); these checks decide what gets *flagged* and which symbols need their `adjustment=all` history
re-pulled.

Kinds of flag (kind -> meaning):
  unexplained_jump   close moved >= 2x vs the previous bar, both days traded, no split/spin-off announced for that day (+-1 day)
  revived_symbol     the symbol was flat/untraded for >= 5 sessions and trades again (ticker reuse is possible); `big` when the price
                     ratio is outside 1/3..3
  new_symbol         first bars we have for this symbol
  stopped_trading    last stored bar traded, but the new window has only zero-volume (flat-fill) bars or none
  bad_row            non-positive price, high < low or NaN in a new bar
  all_revised        the adjusted close of the last stored session is not what Alpaca returns now: adjusted history was revised
                     (a dividend / split went ex, announced or not) -> that symbol's `all` history is re-pulled
"""
from __future__ import annotations

from datetime import date, timedelta

import numpy as np
import pandas as pd

JUMP = 2.0              # one-day move that is flagged (x or 1/x)
REVIVE_RUN = 5          # untraded bars in a row before a symbol counts as dormant
REVIVE_BIG = 3.0
REVISE_TOL = 1e-6       # relative difference in a stored adjusted close that counts as a revision (same source, same rounding)


def prior_state(recent: pd.DataFrame, last_ever: pd.DataFrame | None = None) -> pd.DataFrame:
    """Per symbol: last stored bar before the window (date, close, volume) and how many untraded (volume 0) bars end it.
    `recent` = stored rows of the last weeks; `last_ever` = last bar of symbols that have none in `recent` (run length
    unknown, treated as dormant)."""
    cols = ["last_date", "last_close", "last_volume", "zero_run"]
    if recent.empty and (last_ever is None or last_ever.empty):
        return pd.DataFrame(columns=cols, index=pd.Index([], name="symbol"))
    parts = []
    if not recent.empty:
        r = recent.sort_values(["symbol", "date"]).reset_index(drop=True)
        z = r["volume"].eq(0)
        block = (~z).groupby(r["symbol"]).cumsum()
        run = z.groupby([r["symbol"], block]).cumsum().where(z, 0)
        last = r.groupby("symbol").tail(1)
        parts.append(pd.DataFrame({"symbol": last["symbol"], "last_date": last["date"], "last_close": last["close"],
                                   "last_volume": last["volume"], "zero_run": run.loc[last.index].astype(int)}))
    if last_ever is not None and not last_ever.empty:
        parts.append(pd.DataFrame({"symbol": last_ever["symbol"], "last_date": last_ever["date"], "last_close": last_ever["close"],
                                   "last_volume": last_ever["volume"], "zero_run": 10_000}))
    out = pd.concat(parts, ignore_index=True).drop_duplicates("symbol", keep="first").set_index("symbol")
    return out[cols]


def _near(day: date, days: set[date]) -> bool:
    return any(day + timedelta(days=k) in days for k in (-1, 0, 1))


def analyse(new_raw: pd.DataFrame, prior: pd.DataFrame, jump_exempt: dict[str, set[date]]) -> dict:
    """Flags for the new raw bars. `jump_exempt`: symbol -> dates of announced splits / spin-offs (a jump there is expected)."""
    flags: list[dict] = []
    if new_raw.empty:
        stopped = prior[prior["last_volume"] > 0].index
        return {"flags": [{"kind": "stopped_trading", "symbol": s, "date": None, "detail": "no bars in window"} for s in stopped],
                "counts": {"stopped_trading": int(len(stopped))}, "jump_symbols": set(), "new_symbols": set()}
    d = new_raw.sort_values(["symbol", "date"]).reset_index(drop=True)
    d["prev_close"] = d.groupby("symbol")["close"].shift(1)
    first = ~d["symbol"].duplicated()
    d.loc[first, "prev_close"] = d.loc[first, "symbol"].map(prior["last_close"])
    with np.errstate(divide="ignore", invalid="ignore"):
        ratio = d["close"] / d["prev_close"]
    d["ratio"] = ratio
    d["jump"] = np.maximum(ratio, 1 / ratio)

    # bad rows
    px = d[["open", "high", "low", "close"]]
    bad = (px.min(axis=1) <= 0) | (d["high"] < d["low"]) | d[["open", "high", "low", "close", "volume"]].isna().any(axis=1)
    for r in d[bad].itertuples():
        flags.append({"kind": "bad_row", "symbol": r.symbol, "date": r.date, "detail": f"o={r.open} h={r.high} l={r.low} c={r.close}"})

    # price jumps
    cand = d[(d["volume"] > 0) & (d["prev_close"] > 0) & (d["jump"] >= JUMP)]
    jump_syms: set[str] = set()
    for r in cand.itertuples():
        if _near(r.date, jump_exempt.get(r.symbol, set())):
            continue
        jump_syms.add(r.symbol)
        flags.append({"kind": "unexplained_jump", "symbol": r.symbol, "date": r.date, "detail": f"close x{r.ratio:.3g} ({r.prev_close:g} -> {r.close:g})"})

    # revived (dormant then trading)
    traded = d[d["volume"] > 0].groupby("symbol").head(1).set_index("symbol")
    for s, r in traded.iterrows():
        if s not in prior.index:
            continue
        p = prior.loc[s]
        if p["zero_run"] >= REVIVE_RUN:
            ratio = r["close"] / p["last_close"] if p["last_close"] else float("nan")
            big = bool(ratio > REVIVE_BIG or ratio < 1 / REVIVE_BIG)
            flags.append({"kind": "revived_symbol", "symbol": s, "date": r["date"],
                          "detail": f"{'big ' if big else ''}ratio x{ratio:.3g} after {'10000+' if p['zero_run'] >= 10_000 else int(p['zero_run'])} untraded bars"})

    # new symbols
    new_syms = set(d["symbol"]) - set(prior.index)
    for s in sorted(new_syms):
        flags.append({"kind": "new_symbol", "symbol": s, "date": d.loc[d["symbol"] == s, "date"].min(), "detail": ""})

    # stopped: last stored bar traded, nothing traded in the window
    traded_syms = set(d.loc[d["volume"] > 0, "symbol"])
    stopped = [s for s in prior.index[prior["last_volume"] > 0] if s not in traded_syms]
    for s in stopped:
        flags.append({"kind": "stopped_trading", "symbol": s, "date": None, "detail": "no traded bar in window"})

    counts = pd.Series([f["kind"] for f in flags], dtype=object).value_counts().to_dict() if flags else {}
    big_revived = sum(1 for f in flags if f["kind"] == "revived_symbol" and f["detail"].startswith("big"))
    counts["revived_symbol_big"] = big_revived
    return {"flags": flags, "counts": {k: int(v) for k, v in counts.items()}, "jump_symbols": jump_syms, "new_symbols": new_syms}


def revised_all(fresh: pd.DataFrame, stored: pd.DataFrame, skip: set[str]) -> tuple[set[str], list[dict]]:
    """Symbols whose adjusted close for the last stored session differs between what we stored and what Alpaca returns now:
    their adjusted history was revised since (a dividend or split went ex that we were not told about, or that the
    corporate-actions list missed). `fresh` = the overlap session of the new `all` pull, `stored` = the same session as
    stored. `skip` = symbols already due for a re-pull."""
    if fresh.empty or stored.empty:
        return set(), []
    m = fresh[["symbol", "date", "close"]].merge(stored[["symbol", "date", "close"]], on=["symbol", "date"], suffixes=("_new", "_old"))
    m = m[~m["symbol"].isin(skip)]
    hit = m[(m["close_old"] > 0) & ((m["close_new"] - m["close_old"]).abs() > REVISE_TOL * m["close_old"])]
    flags = [{"kind": "all_revised", "symbol": r.symbol, "date": r.date, "detail": f"adjusted close {r.close_old:g} -> {r.close_new:g}"} for r in hit.itertuples()]
    return set(hit["symbol"]), flags


def all_raw_mismatch(new_raw: pd.DataFrame, new_all: pd.DataFrame) -> dict:
    """(symbol, date) present in one adjustment's new rows and not the other: the app joins the two, so a row in only one is lost."""
    a = set(zip(new_raw["symbol"], new_raw["date"]))
    b = set(zip(new_all["symbol"], new_all["date"]))
    return {"only_raw": len(a - b), "only_all": len(b - a), "examples": sorted(a ^ b)[:5]}


def session_count_gate(counts: dict[date, int], previous_count: int | None, min_fraction: float = 0.8) -> list[str]:
    """Problems with the number of bars per new session compared with the last stored session. A day with far fewer bars
    than the one before is a truncated or failed pull, not a quiet market (bars exist for every symbol every session)."""
    problems, prev = [], previous_count
    for d in sorted(counts):
        n = counts[d]
        if prev and n < min_fraction * prev:
            problems.append(f"{d}: {n} bars vs {prev} the session before (< {int(min_fraction * 100)}%)")
        prev = n
    return problems
