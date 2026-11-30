"""Minimal Tiingo daily-prices fetch with cache and strict pacing.

Free tier is ~50 requests/hour, 1000/day, 500 unique symbols/month. We make one request per symbol, space live calls
out, and STOP (raise RateLimited) on the first 429 instead of retrying. The token goes in the Authorization header,
never the URL, so it can't land in the cache.
"""
from __future__ import annotations

import time
from datetime import datetime, timezone
from urllib.parse import quote

import pandas as pd
import requests

from . import cache, config

SOURCE = "tiingo"
MIN_INTERVAL = 4.0  # seconds between live calls; the real protection is the call count (30) and the stop on 429
_last_call = 0.0


class RateLimited(RuntimeError):
    """Tiingo answered 429 (or a quota message). Stop and report; do not hammer."""


def _key(symbol: str, start: str, end: str) -> str:
    return f"prices_{symbol}_{start}_{end}"


def fetch_prices(symbol: str, start: str, end: str, *, session: requests.Session | None = None,
                 live: bool = True) -> dict:
    """Return the cache entry {url, fetched_at, status, body}. Live call only if not cached."""
    global _last_call
    key = _key(symbol, start, end)
    hit = cache.read(SOURCE, key)
    if hit is not None:
        return hit
    if not live:
        raise LookupError(f"not cached: {key}")
    token = config.load_env("tiingo")["TIINGO_API_KEY"]
    url = f"{config.TIINGO_BASE}/tiingo/daily/{quote(symbol)}/prices"
    params = {"startDate": start, "endDate": end, "format": "json"}
    wait = _last_call + MIN_INTERVAL - time.monotonic()
    if wait > 0:
        time.sleep(wait)
    s = session or requests.Session()
    r = s.get(url, params=params, timeout=60,
              headers={"Authorization": f"Token {token}", "Content-Type": "application/json",
                       "User-Agent": config.USER_AGENT})
    _last_call = time.monotonic()
    if r.status_code == 429:
        raise RateLimited(f"Tiingo 429 for {symbol}: {r.text[:300]}")
    try:
        body = r.json()
    except ValueError:
        body = {"_text": r.text[:500]}
    if r.status_code not in (200, 404):  # 400/401/403/5xx: a bad token must never be cached as "no data"
        raise RuntimeError(f"Tiingo {r.status_code} for {symbol}: {str(body)[:300]}")
    entry = {"url": r.url, "fetched_at": datetime.now(timezone.utc).isoformat(), "status": r.status_code, "body": body}
    if token in entry["url"]:
        raise RuntimeError("token found in request URL; refusing to cache")
    cache.write(SOURCE, key, entry)
    return entry


def to_frame(entry: dict) -> pd.DataFrame:
    """Tiingo rows -> DataFrame[date, open, high, low, close, volume, adj_close, div_cash, split_factor]."""
    body = entry.get("body")
    cols = ["date", "open", "high", "low", "close", "volume", "adj_close", "div_cash", "split_factor"]
    if entry.get("status") != 200 or not isinstance(body, list) or not body:
        return pd.DataFrame(columns=cols)
    df = pd.DataFrame(body)
    out = pd.DataFrame({
        "date": pd.to_datetime(df["date"].str[:10]),
        "open": df["open"], "high": df["high"], "low": df["low"], "close": df["close"],
        "volume": df["volume"], "adj_close": df["adjClose"],
        "div_cash": df.get("divCash", 0.0), "split_factor": df.get("splitFactor", 1.0),
    })
    return out.sort_values("date").reset_index(drop=True)
