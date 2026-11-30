"""Minimal Alpaca daily-bars fetch for the cross-check sample (feed=sip, adjustment raw|all).

Independent of the bulk client on branch histdata/bars. Keys come from ~/data/mich/secrets/alpaca.env and go in
headers only; headers are never cached or printed. Free plan: 200 calls/min; we pace to ~100/min and honour Retry-After.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone

import pandas as pd
import requests

from . import cache, config

SOURCE = "alpaca_crosscheck"
MIN_INTERVAL = 0.6
MAX_RETRIES = 5
_last_call = 0.0


def _key(symbol: str, start: str, end: str, adjustment: str, asof: str | None) -> str:
    return f"bars_{symbol}_{start}_{end}_{adjustment}_sip" + (f"_asof{asof}" if asof else "")


def fetch_bars(symbol: str, start: str, end: str, adjustment: str, *, asof: str | None = None,
               session: requests.Session | None = None, live: bool = True) -> dict:
    """All 1Day bars of one symbol (pages merged). Returns {url, fetched_at, status, body:{bars:[...]}, pages:n}."""
    global _last_call
    key = _key(symbol, start, end, adjustment, asof)
    hit = cache.read(SOURCE, key)
    if hit is not None:
        return hit
    if not live:
        raise LookupError(f"not cached: {key}")
    env = config.load_env("alpaca")
    base = env.get("ALPACA_DATA_URL", config.ALPACA_DEFAULT_DATA_URL).rstrip("/")
    headers = {"APCA-API-KEY-ID": env["ALPACA_API_KEY_ID"], "APCA-API-SECRET-KEY": env["ALPACA_API_SECRET"],
               "Accept": "application/json"}
    s = session or requests.Session()
    params = {"symbols": symbol, "timeframe": "1Day", "start": start, "end": end, "feed": "sip",
              "adjustment": adjustment, "limit": 10000}
    if asof:
        params["asof"] = asof
    bars: list[dict] = []
    pages, status, url = 0, 200, ""
    token = None
    while True:
        if token:
            params["page_token"] = token
        for attempt in range(MAX_RETRIES):
            wait = _last_call + MIN_INTERVAL - time.monotonic()
            if wait > 0:
                time.sleep(wait)
            r = s.get(f"{base}/v2/stocks/bars", params=params, headers=headers, timeout=60)
            _last_call = time.monotonic()
            if r.status_code == 429 or r.status_code >= 500:
                time.sleep(float(r.headers.get("Retry-After", 2 ** attempt * 2)))
                continue
            break
        else:
            raise RuntimeError(f"Alpaca kept failing for {symbol} ({r.status_code})")
        url = r.url.split("&page_token=")[0]
        status = r.status_code
        if status != 200:  # 400/401/403/422: never cache a failure as "no bars"
            raise RuntimeError(f"Alpaca {status} for {symbol} {adjustment}: {r.text[:300]}")
        j = r.json()
        pages += 1
        bars += (j.get("bars") or {}).get(symbol, [])
        token = j.get("next_page_token")
        if not token:
            body = {"bars": bars}
            break
    entry = {"url": url, "fetched_at": datetime.now(timezone.utc).isoformat(), "status": status, "body": body,
             "pages": pages}
    cache.write(SOURCE, key, entry)
    return entry


def to_frame(entry: dict) -> pd.DataFrame:
    cols = ["date", "open", "high", "low", "close", "volume", "trade_count", "vwap"]
    bars = (entry.get("body") or {}).get("bars") if entry.get("status") == 200 else None
    if not bars:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(bars).rename(columns={"o": "open", "h": "high", "l": "low", "c": "close", "v": "volume",
                                             "n": "trade_count", "vw": "vwap"})
    # Alpaca daily bar timestamps are session-open times (05:00/04:00Z i.e. midnight New York): take the NY date.
    df["date"] = pd.to_datetime(df["t"], utc=True).dt.tz_convert("America/New_York").dt.strftime("%Y-%m-%d")
    df["date"] = pd.to_datetime(df["date"])
    return df[cols].sort_values("date").reset_index(drop=True)


def fetch_calendar(start: str, end: str, *, session: requests.Session | None = None, live: bool = True) -> dict:
    """Exchange sessions via GET /v2/calendar (read-only market metadata). Cached like the bars."""
    global _last_call
    key = f"calendar_{start}_{end}"
    hit = cache.read(SOURCE, key)
    if hit is not None:
        return hit
    if not live:
        raise LookupError(f"not cached: {key}")
    env = config.load_env("alpaca")
    base = env.get("ALPACA_BASE_URL", "https://paper-api.alpaca.markets").rstrip("/")
    headers = {"APCA-API-KEY-ID": env["ALPACA_API_KEY_ID"], "APCA-API-SECRET-KEY": env["ALPACA_API_SECRET"]}
    wait = _last_call + MIN_INTERVAL - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    r = (session or requests.Session()).get(f"{base}/v2/calendar", params={"start": start, "end": end},
                                            headers=headers, timeout=60)
    _last_call = time.monotonic()
    if r.status_code != 200:
        raise RuntimeError(f"Alpaca calendar {r.status_code}: {r.text[:300]}")
    entry = {"url": r.url, "fetched_at": datetime.now(timezone.utc).isoformat(), "status": 200, "body": r.json()}
    cache.write(SOURCE, key, entry)
    return entry


def calendar_dates(entry: dict) -> pd.DatetimeIndex:
    if entry.get("status") != 200:
        return pd.DatetimeIndex([])
    return pd.DatetimeIndex(sorted(pd.to_datetime([d["date"] for d in entry["body"]])))
