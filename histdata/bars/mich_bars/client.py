"""Alpaca market-data client: key loading, rate limiter, retry, pagination, gzip response cache.

Rules this module enforces:
* Keys are read from the env file into memory and only ever sent as request headers. They are never put in
  URLs, cache entries, exceptions or logs (every message goes through `redact`).
* Every 200 (and, for the probe, deterministic 4xx) response is cached under raw_api/<source>/<xx>/<key>.json.gz as
  {request, fetched_at, status, headers (rate-limit headers only), elapsed_s, body}. Re-runs are free and auditable.
  429 / 5xx are never cached.
* Calls are throttled by a sliding-window limiter (default 150/min, under the free plan's 200/min) and
  Retry-After on a 429 pauses every thread.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import math
import os
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from . import config

NY = ZoneInfo("America/New_York")
DEFAULT_CALLS_PER_MIN = 150
CACHEABLE_ERRORS = {400, 403, 404, 422}  # deterministic client errors, kept as evidence when cache_errors=True
MAX_RETRY_AFTER = 120.0
KEPT_HEADERS = ("x-ratelimit-limit", "x-ratelimit-remaining", "x-ratelimit-reset", "retry-after", "content-type", "date")


class AlpacaError(RuntimeError):
    def __init__(self, status: int | None, message: str):
        super().__init__(message)
        self.status = status


def redact(text: str, secrets: list[str]) -> str:
    for s in secrets:
        if s:
            text = text.replace(s, "***")
    return text


class RateLimiter:
    """Sliding window: at most `max_calls` per `period` seconds, plus a pause that can be imposed from outside."""

    def __init__(self, max_calls: int = DEFAULT_CALLS_PER_MIN, period: float = 60.0, clock=time.monotonic, sleep=time.sleep):
        self.max_calls, self.period, self._clock, self._sleep = max_calls, period, clock, sleep
        self._stamps: deque[float] = deque()
        self._blocked_until = 0.0
        self._lock = threading.Lock()

    def acquire(self) -> float:
        """Block until a call may be made; returns seconds slept."""
        slept = 0.0
        while True:
            with self._lock:
                now = self._clock()
                while self._stamps and now - self._stamps[0] >= self.period:
                    self._stamps.popleft()
                wait = max(self._blocked_until - now, 0.0)
                if not wait and len(self._stamps) >= self.max_calls:
                    wait = self._stamps[0] + self.period - now
                if wait <= 0:
                    self._stamps.append(now)
                    return slept
            self._sleep(wait)
            slept += wait

    def pause(self, seconds: float) -> None:
        with self._lock:
            self._blocked_until = max(self._blocked_until, self._clock() + seconds)


def request_key(method: str, path: str, params: dict | None) -> str:
    canon = json.dumps({"m": method, "p": path, "q": sorted((params or {}).items())}, sort_keys=True, default=str)
    return hashlib.sha1(canon.encode()).hexdigest()


class ResponseCache:
    def __init__(self, root: Path | None = None):
        self.root = root or config.raw_dir()

    def path(self, source: str, key: str) -> Path:
        return self.root / source / key[:2] / f"{key}.json.gz"

    def read(self, source: str, key: str) -> dict | None:
        p = self.path(source, key)
        if not p.exists():
            return None
        with gzip.open(p, "rt", encoding="utf-8") as f:
            return json.load(f)

    def write(self, source: str, key: str, entry: dict) -> None:
        p = self.path(source, key)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.tmp")  # unique per writer: threads can race on one key
        with gzip.open(tmp, "wt", encoding="utf-8") as f:
            json.dump(entry, f)
        tmp.replace(p)


@dataclass
class Response:
    status: int
    body: object
    headers: dict
    from_cache: bool
    elapsed_s: float
    request: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status == 200


class AlpacaClient:
    def __init__(self, env: dict[str, str] | None = None, *, source: str = "alpaca", cache: ResponseCache | None = None,
                 limiter: RateLimiter | None = None, retries: int = 6, timeout: float = 60.0, session=None,
                 sleep=time.sleep, cache_errors: bool = False):
        env = env or config.load_alpaca_env()
        self._headers = {"APCA-API-KEY-ID": env["ALPACA_API_KEY_ID"], "APCA-API-SECRET-KEY": env["ALPACA_API_SECRET"]}
        self._secrets = [env["ALPACA_API_KEY_ID"], env["ALPACA_API_SECRET"]]
        self.bases = {"data": env["ALPACA_DATA_URL"].rstrip("/"), "trading": env["ALPACA_BASE_URL"].rstrip("/")}
        self.source, self.cache = source, cache or ResponseCache()
        self.limiter = limiter or RateLimiter()
        self.retries, self.timeout, self.cache_errors = retries, timeout, cache_errors
        self._session = session or requests.Session()
        self._sleep = sleep
        self.stats = {"network_calls": 0, "cache_hits": 0, "retries": 0, "429": 0}
        self._stats_lock = threading.Lock()

    def _bump(self, name: str) -> None:
        with self._stats_lock:
            self.stats[name] += 1

    def __repr__(self) -> str:  # never show credentials
        return f"AlpacaClient(source={self.source!r})"

    # -- core request -------------------------------------------------------------------------------------------
    def get(self, path: str, params: dict | None = None, *, api: str = "data", source: str | None = None,
            refresh: bool = False, cache_errors: bool | None = None) -> Response:
        """GET with cache, throttle and retry. `api` is 'data' (market data) or 'trading' (assets/calendar: read-only)."""
        if api not in self.bases:
            raise ValueError(f"api must be one of {sorted(self.bases)}")
        params = {k: v for k, v in (params or {}).items() if v is not None}
        source = source or self.source
        key = request_key("GET", f"{api}:{path}", params)
        keep_errors = self.cache_errors if cache_errors is None else cache_errors
        if not refresh:
            hit = self.cache.read(source, key)
            if hit is not None:
                self._bump("cache_hits")
                return Response(hit["status"], hit["body"], hit.get("headers", {}), True, hit.get("elapsed_s", 0.0), hit["request"])
        url = self.bases[api] + path
        req = {"method": "GET", "api": api, "path": path, "params": params}
        last = None
        for attempt in range(self.retries):
            self.limiter.acquire()
            t0 = time.monotonic()
            try:
                r = self._session.get(url, params=params, headers=self._headers, timeout=self.timeout)
            except requests.RequestException as e:
                last = redact(f"{type(e).__name__}: {e}", self._secrets)
                self._bump("retries")
                self._sleep(min(60, 2 ** attempt))
                continue
            self._bump("network_calls")
            elapsed = time.monotonic() - t0
            if r.status_code == 429 or r.status_code >= 500:
                last = f"HTTP {r.status_code}"
                self._bump("retries")
                if r.status_code == 429:
                    self._bump("429")
                try:
                    wait = float(r.headers.get("Retry-After", ""))
                    if math.isnan(wait) or wait < 0:
                        raise ValueError
                    wait = min(wait, MAX_RETRY_AFTER)
                except ValueError:
                    wait = min(30, 2.0 ** attempt)  # Alpaca's 429 carries no Retry-After; its bucket refills ~3.3 tokens/s
                self.limiter.pause(wait)
                continue
            hdrs = {k.lower(): v for k, v in r.headers.items() if k.lower() in KEPT_HEADERS}
            try:
                body, is_json = r.json(), True
            except ValueError:
                body, is_json = r.text, False
            if any(sec in json.dumps(body) for sec in self._secrets if sec):  # a server echoing our key must not reach the cache
                body, is_json = "[body withheld: contained credentials]", False
            resp = Response(r.status_code, body, hdrs, False, round(elapsed, 3), req)
            if is_json and (r.status_code == 200 or (keep_errors and r.status_code in CACHEABLE_ERRORS)):
                self.cache.write(source, key, {"request": req, "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                               "status": r.status_code, "headers": hdrs, "elapsed_s": resp.elapsed_s, "body": body})
            return resp
        raise AlpacaError(None, redact(f"GET {path} failed after {self.retries} attempts: {last}", self._secrets))

    def get_ok(self, path: str, params: dict | None = None, **kw) -> Response:
        r = self.get(path, params, **kw)
        if not r.ok:
            raise AlpacaError(r.status, redact(f"GET {path} -> HTTP {r.status}: {str(r.body)[:300]}", self._secrets))
        return r

    # -- bars -----------------------------------------------------------------------------------------------------
    def get_bars(self, symbols: list[str], start: str, end: str | None = None, *, timeframe: str = "1Day", feed: str = "sip",
                 adjustment: str = "raw", asof: str | None = None, limit: int = 10000, max_pages: int = 10_000,
                 **kw) -> "BarsResult":
        """All pages of /v2/stocks/bars merged by symbol. Raises AlpacaError on a non-200 page."""
        params = {"symbols": ",".join(symbols), "timeframe": timeframe, "start": start, "end": end, "feed": feed,
                  "adjustment": adjustment, "asof": asof, "limit": limit}
        pages: list[dict] = []
        token = None
        calls = cached = 0
        elapsed = 0.0
        for _ in range(max_pages):
            r = self.get_ok("/v2/stocks/bars", {**params, "page_token": token}, **kw)
            pages.append(r.body)
            calls += 1
            cached += r.from_cache
            elapsed += r.elapsed_s
            token = r.body.get("next_page_token")
            if not token:
                break
        else:
            raise AlpacaError(None, "too many pages")
        return BarsResult(merge_pages(pages), len(pages), cached, elapsed, [len(p.get("bars") or {}) for p in pages])


@dataclass
class BarsResult:
    bars: dict[str, list[dict]]
    pages: int
    cached_pages: int
    elapsed_s: float
    symbols_per_page: list[int]

    @property
    def n_bars(self) -> int:
        return sum(len(v) for v in self.bars.values())


def merge_pages(pages: list[dict]) -> dict[str, list[dict]]:
    """Concatenate per-symbol bar lists across pages (a symbol DOES span pages: pages are cut at 10,000 bars, not at symbol
    boundaries), keeping order and dropping any repeated timestamp for the same symbol (first copy wins)."""
    out: dict[str, list[dict]] = {}
    seen: dict[str, set[str]] = {}
    for p in pages:
        for sym, bars in (p.get("bars") or {}).items():
            lst, s = out.setdefault(sym, []), seen.setdefault(sym, set())
            for b in bars or []:
                if b["t"] in s:
                    continue
                s.add(b["t"])
                lst.append(b)
    return out


def session_date(t: str) -> date:
    """Daily bar timestamp (e.g. 2016-01-04T05:00:00Z or ...T04:00:00Z in summer) -> New York session date."""
    return datetime.fromisoformat(t.replace("Z", "+00:00")).astimezone(NY).date()
