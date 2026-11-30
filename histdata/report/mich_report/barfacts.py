"""Per-symbol facts from the bars: gaps against the exchange calendar, flat bars, last traded day, bridges.

Definitions (shared brief, identical to mich_bars.validate so the numbers can be cross-checked):
  has bars      >= 1 bar returned
  missing day   exchange session between a symbol's first and last bar with no bar
  flat bar      O = H = L = C = previous bar's close and volume 0 (the first bar of a symbol is never flat)
  last traded   last bar with volume > 0 (not the Form 25 date)
  bridge        flat run of >= 5 bars followed by a close that moves more than 10x: two companies joined under one ticker
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from .load import Bars

BRIDGE_MIN_FLAT = 5
BRIDGE_JUMP = 10.0


@dataclass
class BarFacts:
    per_symbol: pd.DataFrame   # one row per symbol with bars (day columns are epoch days)
    gap_runs: pd.DataFrame     # one row per run of consecutive missing sessions
    flat_runs: pd.DataFrame    # one row per run of consecutive flat bars
    flat: np.ndarray           # bool per bar
    start: np.ndarray          # first bar index per symbol code
    end: np.ndarray            # one past the last bar index per symbol code
    last_traded_day: np.ndarray  # per symbol code, -1 if never traded
    session_days: np.ndarray


def compute_facts(b: Bars, session_days: np.ndarray) -> BarFacts:
    n = len(b)
    sd = np.asarray(session_days, dtype="int32")
    ordn = np.searchsorted(sd, b.day).astype("int64")
    not_session = int((ordn >= len(sd)).sum() + (sd[np.minimum(ordn, len(sd) - 1)] != b.day).sum())
    if not_session:
        raise ValueError(f"{not_session} bars fall on a day that is not in the calendar")
    new_sym = np.r_[True, b.sym[1:] != b.sym[:-1]]
    start = np.flatnonzero(new_sym)
    codes = b.sym[start]
    end = np.r_[start[1:], n]
    prev_c = np.r_[np.nan, b.c[:-1]]
    prev_c[new_sym] = np.nan
    flat = (b.v == 0) & (b.o == b.h) & (b.h == b.l) & (b.l == b.c) & (b.c == prev_c)

    # ---- gaps: sessions between consecutive bars of one symbol
    step = np.r_[0, np.diff(ordn)]
    step[new_sym] = 0
    gi = np.flatnonzero(step > 1)
    gap_runs = pd.DataFrame({
        "symbol": b.names[b.sym[gi]],
        "prev_day": b.day[gi - 1], "next_day": b.day[gi],
        "first_missing_day": sd[ordn[gi - 1] + 1], "last_missing_day": sd[ordn[gi] - 1],
        "sessions": (step[gi] - 1).astype("int64"),
        "prev_close": b.c[gi - 1], "next_close": b.c[gi], "prev_volume": b.v[gi - 1], "next_volume": b.v[gi],
    })

    # ---- last traded day per symbol
    traded_day = np.where(b.v > 0, b.day, -1)
    last_traded = np.maximum.reduceat(traded_day, start)
    lt_per_bar = np.repeat(last_traded, end - start)
    after_last = b.day > lt_per_bar

    # ---- flat runs (consecutive bars)
    prev_flat = np.r_[False, flat[:-1]]
    next_flat = np.r_[flat[1:], False]
    rs, re = np.flatnonzero(flat & ~prev_flat), np.flatnonzero(flat & ~next_flat)
    has_next = (re + 1 < n)
    nxt = np.minimum(re + 1, n - 1)
    same = has_next & (b.sym[nxt] == b.sym[re])
    ratio = np.where(same, b.c[nxt] / b.c[re], np.nan)
    jump = np.fmax(ratio, 1 / ratio)
    length = (re - rs + 1).astype("int64")
    flat_runs = pd.DataFrame({
        "symbol": b.names[b.sym[rs]], "start_day": b.day[rs], "end_day": b.day[re], "length": length,
        "close": b.c[re], "is_tail": ~same,
        "after_last_trade": b.day[rs] > lt_per_bar[rs],
        "jump_after": jump, "bridge": (length >= BRIDGE_MIN_FLAT) & (jump > BRIDGE_JUMP),
    })

    # ---- per symbol
    sym_of = np.repeat(np.arange(len(start)), end - start)
    zero = np.add.reduceat((b.v == 0).astype("int64"), start)
    flat_n = np.add.reduceat(flat.astype("int64"), start)
    after_n = np.add.reduceat(after_last.astype("int64"), start)
    flat_after_n = np.add.reduceat((flat & after_last).astype("int64"), start)
    total_v = np.add.reduceat(b.v, start)
    vt = pd.Series(np.where(b.v > 0, b.v, np.nan))
    med_v = vt.groupby(sym_of).median().reindex(range(len(start))).to_numpy()
    first_ord, last_ord = ordn[start], ordn[end - 1]
    ps = pd.DataFrame({
        "symbol": b.names[codes], "rows": end - start, "first_day": b.day[start], "last_day": b.day[end - 1],
        "last_traded_day": np.where(last_traded >= 0, last_traded, -1),
        "zero_volume_rows": zero, "flat_rows": flat_n, "rows_after_last_trade": after_n, "flat_after_last_trade": flat_after_n,
        "expected_sessions": last_ord - first_ord + 1, "total_volume": total_v, "median_traded_volume": med_v,
        "last_close": b.c[end - 1], "first_close": b.c[start],
    })
    ps["missing_sessions"] = ps["expected_sessions"] - ps["rows"]
    g = gap_runs.groupby("symbol")["sessions"].agg(gap_runs="size", longest_gap="max")
    ps = ps.merge(g, left_on="symbol", right_index=True, how="left")
    ps[["gap_runs", "longest_gap"]] = ps[["gap_runs", "longest_gap"]].fillna(0).astype("int64")
    br = flat_runs[flat_runs.bridge].groupby("symbol").size().rename("bridge_jumps")
    ps = ps.merge(br, left_on="symbol", right_index=True, how="left")
    ps["bridge_jumps"] = ps["bridge_jumps"].fillna(0).astype("int64")
    ps = ps.reset_index(drop=True)
    lt_full = np.full(len(b.names), -1, dtype="int64")
    lt_full[codes] = last_traded
    return BarFacts(per_symbol=ps, gap_runs=gap_runs, flat_runs=flat_runs, flat=flat, start=_full(start, codes, len(b.names)),
                    end=_full(end, codes, len(b.names)), last_traded_day=lt_full, session_days=sd)


def _full(arr, codes, size):
    out = np.zeros(size, dtype="int64")
    out[codes] = arr
    return out
