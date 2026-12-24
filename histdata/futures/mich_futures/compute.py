"""The definitions, as pure functions (no I/O). Each one is pinned by a test.

Moves     close against 1, 5 and 21 sessions earlier, percent (sessions = that market's own bars).
Trend     up if close > 20-day average > 50-day average; down if close < 20-day < 50-day; otherwise flat (needs 50 bars).
Position  net = long - short as a share of open interest (futures-only CFTC reports); side; percentile of the latest net within
          the latest 156 reports (mid-rank: reports below + half of those equal, as a percent); change since the previous report.
Summary   trend scores up=1 flat=0 down=-1. Risk = mean(mean of the 4 stock scores, copper); Safety = mean(mean of the 2 Treasury
          scores, gold, dollar); Lean = risk - safety: >= 0.5 leaning to risk, <= -0.5 leaning to safety, else mixed. VIX not counted.
"""
from __future__ import annotations

from datetime import date

MOVE_SESSIONS = (1, 5, 21)
TREND_FAST, TREND_SLOW = 20, 50
LEAN_AT = 0.5
STALE_RUN = 3               # this many unchanged closes in a row at the end = stale
REPEAT_SHARE = 0.25         # this share of the last 60 changes being zero = "repeats"
REPEAT_WINDOW = 60
LOW_VOLUME = 100            # median daily volume below this, with repeats, = stale
ENDED_DAYS = 7              # last bar this many calendar days behind the newest market = ended


SPIKE = 1.5                 # a close this many times (or 1/this) away from BOTH neighbours, which agree with each other, is a bad bar
SPIKE_NEIGHBOURS = 1.25     # ... the neighbours being within this factor of each other


def bad_bars(closes: list[float]) -> list[int]:
    """Indexes of isolated one-bar spikes (the vendor's G on 2026-11-09 printed 1229.87 between 87.5 and 88.0).
    A real crash or squeeze moves the next bar too, so it is never matched: both neighbours must sit on the same side."""
    out = []
    for i in range(1, len(closes) - 1):
        a, b, c = closes[i - 1], closes[i], closes[i + 1]
        if not (a and c) or max(a, c) / min(a, c) > SPIKE_NEIGHBOURS:
            continue
        if (b / a > SPIKE and b / c > SPIKE) or (a / b > SPIKE and c / b > SPIKE):
            out.append(i)
    return out


def moves(closes: list[float]) -> dict[str, float | None]:
    out: dict[str, float | None] = {}
    for n in MOVE_SESSIONS:
        out[f"d{n}"] = round((closes[-1] / closes[-1 - n] - 1) * 100, 3) if len(closes) > n and closes[-1 - n] else None
    return out


def sma(closes: list[float], n: int) -> float | None:
    return sum(closes[-n:]) / n if len(closes) >= n else None


def trend(closes: list[float]) -> str | None:
    fast, slow = sma(closes, TREND_FAST), sma(closes, TREND_SLOW)
    if fast is None or slow is None:
        return None
    c = closes[-1]
    if c > fast > slow:
        return "up"
    if c < fast < slow:
        return "down"
    return "flat"


def quality(closes: list[float], volumes: list[float], last_date: str, newest_date: str) -> dict:
    """Flags that say a trend may not mean what it looks like."""
    changes = [b - a for a, b in zip(closes, closes[1:])][-REPEAT_WINDOW:]
    zero = sum(1 for x in changes if x == 0)
    run = 0
    for a, b in zip(reversed(closes[:-1]), reversed(closes[1:])):
        if a != b:
            break
        run += 1
    vol = sorted(volumes[-REPEAT_WINDOW:])
    med_vol = vol[len(vol) // 2] if vol else 0.0
    share = zero / len(changes) if changes else 0.0
    repeats = run >= STALE_RUN or share >= REPEAT_SHARE
    gap = (date.fromisoformat(newest_date) - date.fromisoformat(last_date)).days
    return {
        "repeats": repeats,
        "stale": run >= STALE_RUN or (share >= REPEAT_SHARE and med_vol < LOW_VOLUME),
        "no_volume": med_vol == 0,
        "ended": gap >= ENDED_DAYS,
        "unchanged_run": run,
        "unchanged_share_60": round(share, 3),
    }


def percentile_rank(values: list[float], x: float) -> float:
    """Mid-rank percentile of x among values (x should be one of them), 0-100."""
    below = sum(1 for v in values if v < x)
    equal = sum(1 for v in values if v == x)
    return (below + 0.5 * equal) / len(values) * 100


def positioning(reports: list[dict], window: int = 156) -> dict | None:
    """reports: dicts with date, oi, long, short, oldest first. None if there is no usable report."""
    nets = [(r["date"], (r["long"] - r["short"]) / r["oi"] * 100) for r in reports if r.get("oi")]
    if not nets:
        return None
    d, now = nets[-1]
    recent = [n for _, n in nets[-window:]]
    net = round(now, 2)
    return {
        "side": "long" if net > 0 else "short" if net < 0 else "flat",
        "net_pct": net,
        "percentile": round(percentile_rank(recent, now), 1) if len(recent) >= window else None,
        "change_pts": round(now - nets[-2][1], 2) if len(nets) > 1 else None,
        "report_date": d,
        "reports": len(recent),
    }


SCORE = {"up": 1, "flat": 0, "down": -1}
STOCKS, TREASURIES = ("ES", "NQ", "YM", "RTY"), ("ZN", "US")


def summary(trends: dict[str, str | None]) -> dict:
    """The summary line and its inputs. `trends` maps vendor symbol -> up/flat/down/None for the headline markets."""
    need = STOCKS + ("HG",) + TREASURIES + ("GC", "DX")
    missing = [s for s in need if trends.get(s) is None]
    inputs = {s: trends.get(s) for s in need}
    base = {"inputs": inputs, "vix_trend": trends.get("VX"), "thresholds": {"risk_at": LEAN_AT, "safety_at": -LEAN_AT}}
    if missing:
        return {**base, "state": "unavailable", "text": "Not enough data for a reading", "missing": missing,
                "risk": None, "safety": None, "lean": None}
    sc = {s: SCORE[trends[s]] for s in need}
    risk = (sum(sc[s] for s in STOCKS) / 4 + sc["HG"]) / 2
    safety = (sum(sc[s] for s in TREASURIES) / 2 + sc["GC"] + sc["DX"]) / 3
    lean = risk - safety
    state = "risk" if lean >= LEAN_AT else "safety" if lean <= -LEAN_AT else "mixed"
    text = {"risk": "Leaning to risk", "safety": "Leaning to safety", "mixed": "Mixed"}[state]
    return {**base, "state": state, "text": text, "missing": [], "scores": sc,
            "risk": round(risk, 3), "safety": round(safety, 3), "lean": round(lean, 3)}
