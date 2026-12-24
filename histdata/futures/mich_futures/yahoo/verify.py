"""Is the Yahoo root really our market? Compare prices, never names.

For one of our symbols we hold ~250 sessions of vendor closes (`bars.parquet`, raw x g). Against Yahoo's front-month series:

  corr    correlation of daily log returns on the common dates (the 3 % of dates where the two differ most are left out: the vendor
          and Yahoo do not roll on the same day)
  ratio   median Yahoo close / our close over the last 10 common dates (1.0 = same unit and level; 100 or 0.01 = a unit problem)
  exact   share of our last 30 raw closes that equal some Yahoo contract's close on that date (the vendor's newest bars are real
          contract prices; a match to the tick is strong proof, and the only test that works for flat series and the dollar index);
          exact_recent is the same over the last 5 dates only (a contract that expired a week ago is no longer on Yahoo)
  level   median over the dates where Yahoo has any contract bar of the smallest |Yahoo / ours - 1| (a level and unit check for
          sparse markets that have a few bars only)
  better  another of our symbols whose returns follow this Yahoo series clearly better (mini/micro twins tie and do not count)

status: confirmed  corr >= 0.95 with the level within 3 %, or exact >= 0.5, or exact_recent >= 0.6 (on at least 3 dates)
        weak       the level fits (within 3 %) but returns do not follow well: flat, illiquid or sparse markets; read the numbers
        mismatch   level or returns disagree
        unchecked  nothing to compare (no Yahoo bar in our window, or only a few stale prints of far contracts)
"""
from __future__ import annotations

import math
from statistics import median

CORR_OK = 0.95
RATIO_TOL = 0.03
EXACT_OK = 0.5
RECENT_OK = 0.6
LEVEL_TOL = 0.03
MIN_EXACT_DATES = 3         # a tick-for-tick match on fewer dates than this is a coincidence, not proof
SPARSE_DATES = 10          # fewer overlapping dates than this and there is no series to compare


def log_returns(series: dict[str, float]) -> dict[str, float]:
    dates = sorted(series)
    out = {}
    for a, b in zip(dates, dates[1:]):
        if series[a] > 0 and series[b] > 0:
            out[b] = math.log(series[b] / series[a])
    return out


def correlation(a: dict[str, float], b: dict[str, float], trim: float = 0.03, min_n: int = 30) -> tuple[float | None, int]:
    keys = [k for k in a if k in b]
    if len(keys) < min_n:
        return None, len(keys)
    keep = sorted(keys, key=lambda k: abs(a[k] - b[k]))[: max(min_n, int(len(keys) * (1 - trim)))]
    xs, ys = [a[k] for k in keep], [b[k] for k in keep]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if sx == 0 or sy == 0:
        return None, len(keys)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy), len(keys)


def level_ratio(yahoo: dict[str, float], ours: dict[str, float], n: int = 10) -> float | None:
    common = sorted(set(yahoo) & set(ours))[-n:]
    ratios = [yahoo[d] / ours[d] for d in common if ours[d]]
    return median(ratios) if ratios else None


def exact_share(ours_raw: dict[str, float], contracts: dict[str, dict[str, float]], n: int = 30) -> tuple[float | None, int]:
    """Share of our last `n` raw closes that match some Yahoo contract's close on the same date (relative 1e-6 or a tick of 1e-9)."""
    dates = sorted(ours_raw)[-n:]
    by_date: dict[str, list[float]] = {}
    for series in contracts.values():
        for d, c in series.items():
            by_date.setdefault(d, []).append(c)
    scored = [d for d in dates if d in by_date]
    if not scored:
        return None, 0
    hits = sum(1 for d in scored if any(abs(c - ours_raw[d]) <= 1e-6 * max(abs(ours_raw[d]), 1.0) + 1e-9 for c in by_date[d]))
    return hits / len(scored), len(scored)


def level_gap(ours_raw: dict[str, float], contracts: dict[str, dict[str, float]], n: int = 30) -> tuple[float | None, int]:
    by_date: dict[str, list[float]] = {}
    for series in contracts.values():
        for d, c in series.items():
            by_date.setdefault(d, []).append(c)
    gaps = [min(abs(c / ours_raw[d] - 1) for c in by_date[d]) for d in sorted(ours_raw)[-n:] if d in by_date and ours_raw[d]]
    return (median(gaps) if gaps else None), len(gaps)


def assess(symbol: str, front: dict[str, float] | None, contracts: dict[str, dict[str, float]],
           ours: dict[str, dict[str, tuple[float, float]]]) -> dict:
    """`ours`: symbol -> date -> (raw close, g). Returns the numbers and the status for one of our symbols."""
    mine = ours.get(symbol, {})
    adj = {d: c * g for d, (c, g) in mine.items()}
    raw = {d: c for d, (c, g) in mine.items()}
    out: dict = {"corr": None, "common": 0, "ratio": None, "exact": None, "exact_n": 0, "exact_recent": None, "level": None,
                 "level_n": 0, "better": None, "better_corr": None}
    out["exact"], out["exact_n"] = exact_share(raw, contracts)
    out["exact_recent"], recent_n = exact_share(raw, contracts, n=5)
    if recent_n < 3:
        out["exact_recent"] = None
    series_all = dict(contracts)
    if front:
        series_all["front"] = front
    out["level"], out["level_n"] = level_gap(raw, series_all)
    if front:
        ry = log_returns(front)
        out["corr"], out["common"] = correlation(ry, log_returns(adj))
        out["ratio"] = level_ratio(front, adj)
        if out["corr"] is not None:
            best = None
            for other, series in ours.items():
                if other == symbol:
                    continue
                c, _ = correlation(ry, log_returns({d: v[0] * v[1] for d, v in series.items()}))
                if c is not None and (best is None or c > best[0]):
                    best = (c, other)
            if best and best[0] > out["corr"] + 0.02:
                out["better"], out["better_corr"] = best[1], best[0]
    out["status"] = _status(out)
    return out


def _status(o: dict) -> str:
    ratio_ok = o["ratio"] is not None and abs(o["ratio"] - 1) <= RATIO_TOL
    level_ok = o["level"] is not None and o["level"] <= LEVEL_TOL
    if ((o["exact"] or 0) >= EXACT_OK and o["exact_n"] >= MIN_EXACT_DATES) or (o["exact_recent"] or 0) >= RECENT_OK:
        return "confirmed"
    if o["better"]:
        return "mismatch"
    if o["corr"] is not None and o["corr"] >= CORR_OK and ratio_ok:
        return "confirmed"
    if o["corr"] is None and (o["level_n"] or 0) < SPARSE_DATES:
        # Yahoo holds a few stale prints of far contracts and not the one our vendor follows: nothing to hold the mapping against
        return "weak" if level_ok else "unchecked"
    if level_ok or (ratio_ok and o["corr"] is not None):
        return "weak"
    return "mismatch"
