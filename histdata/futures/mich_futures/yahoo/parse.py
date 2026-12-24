"""Chart JSON -> clean daily bars. No network, no files.

A bar is a dict {date, open, high, low, close, volume, flag}. What is dropped and what is only flagged:

  dropped   today's unfinished bar (a bar dated today before the 17:00 New York close, or in the future), a bar with no close, a close of zero (Yahoo's placeholder), a second bar for a date already seen (the later one is
            dropped, the count is kept), a negative close on a contract that cannot go negative (the crude-oil family can: April 2020).
  flagged   `partial` (a past bar not stamped at the exchange's midnight: Yahoo stamps shortened sessions, such as the day after
            Thanksgiving or Christmas Eve, with 09:30 and a frozen morning snapshot, volume 0 or tiny), `ohlc` (high below low, or open/close outside the range), `zero_ohl` (open, high or low is zero/missing while the
            close is real), `vol_repeat` (the same volume above 1,000 as the bar before: Yahoo sometimes repeats the last bar's volume), `spike` (a close that jumps and jumps straight back).
Flagged bars stay in the file: the flag lets a reader drop them, and nothing is lost for good.

Yahoo sends prices that went through 32-bit floats (1120.1800537109375 for 1120.18): `clean_float32` restores the decimal it meant.
"""
from __future__ import annotations

import math
import struct
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

NY = ZoneInfo("America/New_York")
PARSE_ERRORS = (KeyError, IndexError, TypeError, AttributeError, ValueError, ZoneInfoNotFoundError, OverflowError, OSError)
SESSION_END = dtime(17, 0)                # CME's daily close, New York time; a bar dated today is final only after it
NEGATIVE_OK = {"CL", "MCL", "QM"}         # crude oil settled at -37.63 on 2020-04-20 (May 2020 contract): real, kept
REPEAT_MIN_VOLUME = 1000                  # volumes this small repeat by chance
SPIKE_MOVE = 0.20                         # a close moving more than 20 % ...
SPIKE_BACK = 0.50                         # ... and returning to within 50 % of that move next day is a spike (flag only)


@dataclass
class Parsed:
    meta: dict
    bars: list[dict]
    dropped: dict[str, int] = field(default_factory=dict)
    flags: dict[str, int] = field(default_factory=dict)


def _f32(v: float) -> float:
    return struct.unpack("f", struct.pack("f", v))[0]


def clean_float32(v: float) -> float:
    """1120.1800537109375 -> 1120.18. Only touches a value that is exactly a 32-bit float and not an exact multiple of 1/256 (Treasury
    ticks go to 1/256: 105.890625, 104.12890625 stay as they are); picks the shortest decimal that is the same 32-bit float."""
    try:
        if _f32(v) != v or (v * 256).is_integer():       # not a 32-bit float, or an exact 1/256 fraction (a bond tick): leave it
            return v
    except OverflowError:
        return v
    for digits in range(1, 10):
        s = float(f"{v:.{digits}g}")
        if _f32(s) == v:
            return s
    return v


def _num(x) -> float | None:
    if x is None:
        return None
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return clean_float32(v) if math.isfinite(v) else None


def meta_of(result: dict) -> dict:
    m = result.get("meta") or {}
    return {k: m.get(k) for k in ("symbol", "currency", "exchangeName", "exchangeTimezoneName", "instrumentType", "firstTradeDate",
                                  "longName", "shortName", "priceHint")}


def parse_chart(payload: dict, root: str, now: datetime) -> Parsed:
    """`root` is the contract's root (for the negative-price rule); `now` is timezone-aware."""
    result = payload["chart"]["result"][0]
    meta = meta_of(result)
    try:
        tz = ZoneInfo(meta.get("exchangeTimezoneName") or "America/New_York")
    except ZoneInfoNotFoundError:
        tz = NY
    now_local = now.astimezone(tz)
    q = ((result.get("indicators") or {}).get("quote") or [None])[0] or {}
    ts = result.get("timestamp") or []
    # a column shorter than the timestamps (or missing) is padded with None: those rows count as empty bars
    cols = {k: list(q.get(k) or []) + [None] * (len(ts) - len(q.get(k) or [])) for k in ("open", "high", "low", "close", "volume")}
    dropped: dict[str, int] = {}

    def drop(why: str) -> None:
        dropped[why] = dropped.get(why, 0) + 1

    seen: set[str] = set()
    bars: list[dict] = []
    for i, t in enumerate(ts):
        if not isinstance(t, (int, float)) or isinstance(t, bool):
            drop("empty")
            continue
        local = datetime.fromtimestamp(t, tz)
        d = local.date()
        close = _num(cols["close"][i])
        if d > now_local.date() or (d == now_local.date() and now_local.time() < SESSION_END):
            drop("unfinished")
            continue
        if close is None:
            drop("empty")
            continue
        if close == 0:
            drop("zero_close")
            continue
        if close < 0 and root not in NEGATIVE_OK:
            drop("negative_close")
            continue
        key = d.isoformat()
        if key in seen:
            drop("duplicate")
            continue
        seen.add(key)
        o, h, lo = (_num(cols[k][i]) for k in ("open", "high", "low"))
        vol = _num(cols["volume"][i])
        bars.append({"date": key, "open": o, "high": h, "low": lo, "close": close, "volume": vol,
                     "flag": "partial" if local.time() != dtime(0, 0) else ""})
    bars.sort(key=lambda b: b["date"])
    return Parsed(meta, bars, dropped, flag_bars(bars))


def flag_bars(bars: list[dict]) -> dict[str, int]:
    """Set bar['flag'] (comma-joined) and return the counts. Idempotent: every flag is recomputed from the prices except `partial`,
    which comes from how Yahoo stamped the bar and is kept."""
    counts: dict[str, int] = {}
    for b in bars:
        flags = ["partial"] if "partial" in (b.get("flag") or "").split(",") else []
        o, h, lo, c = b["open"], b["high"], b["low"], b["close"]
        if any(v is None or v == 0 for v in (o, h, lo)):
            flags.append("zero_ohl")
        else:
            tol = 1e-9 * max(abs(c), 1.0)
            if h < lo - tol or max(o, c) > h + tol or min(o, c) < lo - tol:
                flags.append("ohlc")
        b["flag"] = ",".join(flags)
    for i in range(1, len(bars)):
        v, pv = bars[i]["volume"], bars[i - 1]["volume"]
        if v is not None and v > REPEAT_MIN_VOLUME and v == pv:
            bars[i]["flag"] = ",".join(filter(None, [bars[i]["flag"], "vol_repeat"]))
    for i in range(1, len(bars) - 1):
        a, b, n = bars[i - 1]["close"], bars[i]["close"], bars[i + 1]["close"]
        if a <= 0 or b <= 0 or n <= 0:
            continue
        up, back = b / a - 1, n / b - 1
        if abs(up) > SPIKE_MOVE and abs(back) > SPIKE_BACK * abs(up) and up * back < 0:
            bars[i]["flag"] = ",".join(filter(None, [bars[i]["flag"], "spike"]))
    for b in bars:
        for f in filter(None, b["flag"].split(",")):
            counts[f] = counts.get(f, 0) + 1
    return counts
