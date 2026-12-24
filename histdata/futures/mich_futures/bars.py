"""The accumulated daily bars and how a refresh is merged into them.

The vendor serves a rolling 365-day window of ratio-adjusted continuous contracts. At a roll it multiplies the bars of the last
~30 days by the roll ratio and leaves older bars alone, so older bars sit on the old contract's level (measured on ES on
2026-12-24: a +0.9 % false step at the edge of the rewritten block). We keep bars as the window moves on, so we store per date:

    raw     the vendor's last value (open, high, low, close, volume)
    g       our factor, so the bar we use is raw x g (price columns only; g = 1 until a roll rewrites newer bars)

and merge each refresh per symbol, comparing the new window with the raw we stored (never with our adjusted values):

  * a date the vendor changed on its own (fewer than MIN_BLOCK in a row) is a correction: raw is replaced, g kept;
  * a run of at least MIN_BLOCK consecutive dates all changed by one constant factor R is a roll rewrite: every OLDER bar
    (in the window or already out of it) gets g x R, so the series stays continuous across the roll;
  * two or more such runs (the vendor re-based the whole history): the vendor window is right by itself, so its g resets to 1
    and bars older than the window take the factor seen at the oldest date of the window.

Rows are (symbol, date 'YYYY-MM-DD', open, high, low, close, volume); a raw bar is (open, high, low, close, volume).
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import median

import pyarrow as pa
import pyarrow.parquet as pq

MIN_BLOCK = 3            # consecutive rewritten dates that make a roll re-base rather than a correction
FACTOR_AGREE = 2e-3      # rewritten dates agree on R within this (relative; the vendor rounds prices)
REL_TOL = 2e-4           # a close moved by less than this (relative) is not "rewritten"
MIN_TICKS = 5            # a re-base must move the price by more than this many rounding steps

Raw = tuple[float, float, float, float, float]
Stored = dict[str, tuple[Raw, float]]            # date -> (raw bar, g)


@dataclass(frozen=True)
class Rebase:
    symbol: str
    factor: float
    block_from: str      # first and last date of the rewritten block
    block_to: str
    bars_scaled: int     # older bars whose g changed
    kind: str = "roll"   # roll | whole-history


def _step(values: list[float]) -> float:
    """Smallest decimal step the vendor rounds to (0.01 for 7506.09, 0.00001 for 0.00069)."""
    for k in range(0, 9):
        if all(abs(round(v, k) - v) < 1e-9 for v in values):
            return 10.0 ** -k
    return 1e-8


def _runs(overlap: list[str], ratio: dict[str, float]) -> list[list[str]]:
    """Runs of >= MIN_BLOCK consecutive overlapping dates that were all changed by about the same factor (each within
    FACTOR_AGREE of the run's FIRST ratio, so a slow drift does not chain), oldest first."""
    runs, cur = [], []
    for d in overlap:
        if d in ratio and (not cur or abs(ratio[d] / ratio[cur[0]] - 1) < FACTOR_AGREE):
            cur.append(d)
        else:
            if len(cur) >= MIN_BLOCK:
                runs.append(cur)
            cur = [d] if d in ratio else []
    if len(cur) >= MIN_BLOCK:
        runs.append(cur)
    return runs


def merge_symbol(symbol: str, stored: Stored, fresh: dict[str, Raw]) -> tuple[Stored, Rebase | None]:
    overlap = sorted(set(stored) & set(fresh))
    new: Stored = dict(stored)
    for d, bar in fresh.items():
        new[d] = (bar, new[d][1] if d in new else 1.0)        # vendor value wins; our factor stays with the date
    if not overlap:
        return new, None
    step = _step([fresh[d][3] for d in overlap] + [stored[d][0][3] for d in overlap])
    ratio = {d: fresh[d][3] / stored[d][0][3] for d in overlap
             if stored[d][0][3] and abs(fresh[d][3] - stored[d][0][3]) > max(REL_TOL * abs(stored[d][0][3]), 1.5 * step)}
    # a roll moves prices by far more than a few ticks; smaller revisions that happen to line up are corrections
    runs = [r for r in _runs(overlap, ratio)
            if abs(median(ratio[d] for d in r) - 1) * abs(stored[r[0]][0][3]) > MIN_TICKS * step]
    if not runs:
        return new, None
    oldest = overlap[0]
    if len(runs) >= 2 and runs[0][0] == oldest:
        # the vendor re-based the whole window in pieces: its window is internally right. Older bars join it at the oldest
        # date: they take (how much that date moved) / (the factor we had given it).
        factor = ratio.get(oldest, 1.0) / new[oldest][1]
        older = [d for d in new if d < oldest]
        for d in overlap:
            new[d] = (new[d][0], 1.0)
        for d in older:
            bar, g = new[d]
            new[d] = (bar, g * factor)
        return new, Rebase(symbol, factor, overlap[0], overlap[-1], len(older), "whole-history")
    block = runs[-1]                                                    # the newest run is the roll; any other run is a correction
    factor, first = median(ratio[d] for d in block), min(block)
    older = [d for d in new if d < first]
    for d in older:
        bar, g = new[d]
        new[d] = (bar, g * factor)
    return new, Rebase(symbol, factor, first, max(block), len(older))


def merge(stored: dict[str, Stored], fresh: dict[str, dict[str, Raw]]) -> tuple[dict[str, Stored], list[Rebase]]:
    """Merge a refresh into the stored bars, per symbol. Symbols only in `stored` stay as they are; new symbols are added."""
    out: dict[str, Stored] = {}
    events: list[Rebase] = []
    for sym in sorted(set(stored) | set(fresh)):
        merged, ev = merge_symbol(sym, stored.get(sym, {}), fresh.get(sym, {}))
        out[sym] = merged
        if ev:
            events.append(ev)
    return out, events


def adjusted(stored: dict[str, Stored]) -> dict[str, dict[str, Raw]]:
    """The series we compute on: raw x g on the four price columns."""
    out = {}
    for sym, by in stored.items():
        out[sym] = {d: (b[0] * g, b[1] * g, b[2] * g, b[3] * g, b[4]) for d, (b, g) in by.items()}
    return out


def _ok(x) -> bool:
    return x is not None and x == x and x not in (float("inf"), float("-inf")) and x > 0


def rows_to_bars(rows) -> dict[str, dict[str, Raw]]:
    out: dict[str, dict[str, Raw]] = {}
    for sym, d, o, h, l, c, v in rows:
        if not _ok(c):
            continue                       # the vendor drops zero or negative prices itself; NaN, inf and None are refused here
        o, h, l = (x if _ok(x) else c for x in (o, h, l))
        out.setdefault(sym, {})[d] = (o, h, l, c, v if _ok(v) else 0.0)
    return out


SCHEMA = pa.schema([("symbol", pa.string()), ("date", pa.string()), ("open", pa.float64()), ("high", pa.float64()),
                    ("low", pa.float64()), ("close", pa.float64()), ("volume", pa.float64()), ("g", pa.float64())])


def to_parquet_bytes(stored: dict[str, Stored]) -> bytes:
    cols = {k: [] for k in SCHEMA.names}
    for sym in sorted(stored):
        for d in sorted(stored[sym]):
            (o, h, l, c, v), g = stored[sym][d]
            for k, val in zip(SCHEMA.names, (sym, d, o, h, l, c, v, g)):
                cols[k].append(val)
    sink = pa.BufferOutputStream()
    pq.write_table(pa.table(cols, schema=SCHEMA), sink, compression="zstd")
    return sink.getvalue().to_pybytes()


def from_parquet(path) -> dict[str, Stored]:
    try:
        t = pq.read_table(path).to_pydict()
    except FileNotFoundError:
        return {}
    out: dict[str, Stored] = {}
    for i, sym in enumerate(t["symbol"]):
        out.setdefault(sym, {})[t["date"][i]] = ((t["open"][i], t["high"][i], t["low"][i], t["close"][i], t["volume"][i]), t["g"][i])
    return out
