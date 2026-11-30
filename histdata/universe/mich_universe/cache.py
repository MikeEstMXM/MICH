"""Rate-limited HTTP fetch with a gzip-JSON cache of every response.

Every response (including 404s) is stored under raw_api/<source>/<shard>/<key>.json.gz as
{url, fetched_at, status, body}. Re-runs read the cache, so they are free and auditable.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

from . import config

_lock = threading.Lock()
_last_call: dict[str, float] = {}
_session = requests.Session()
_session.headers["User-Agent"] = config.USER_AGENT


def _safe(key: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", key)
    if len(s) > 100:
        s = s[:80] + "_" + hashlib.sha1(key.encode()).hexdigest()[:12]
    return s


def cache_path(source: str, key: str) -> Path:
    safe = _safe(key)
    shard = hashlib.sha1(key.encode()).hexdigest()[:2]
    return config.raw_dir() / source / shard / f"{safe}.json.gz"


def read_cache(source: str, key: str) -> dict | None:
    p = cache_path(source, key)
    if not p.exists():
        return None
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return json.load(f)


def write_cache(source: str, key: str, entry: dict) -> None:
    p = cache_path(source, key)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump(entry, f)
    tmp.replace(p)


def _throttle(host: str, interval: float) -> None:
    with _lock:
        now = time.monotonic()
        wait = _last_call.get(host, 0.0) + interval - now
        if wait > 0:
            time.sleep(wait)
        _last_call[host] = time.monotonic()


def fetch(
    source: str,
    key: str,
    url: str,
    *,
    interval: float = config.DEFAULT_MIN_INTERVAL,
    headers: dict | None = None,
    refresh: bool = False,
    postprocess=None,
    retries: int = 5,
    timeout: int = 60,
) -> dict:
    """Return the cache entry for url, fetching (and caching) if needed.

    postprocess(response) -> str lets a caller turn bytes into text (e.g. gunzip + filter).
    Only 200 and 404 are cached; 429/5xx are retried with backoff, other statuses raise. (The key, not the URL, identifies an entry.)
    """
    if not refresh:
        hit = read_cache(source, key)
        if hit is not None:
            return hit
    host = url.split("/")[2]
    last_err = None
    for attempt in range(retries):
        _throttle(host, interval)
        try:
            r = _session.get(url, headers=headers, timeout=timeout)
        except requests.RequestException as e:
            last_err = str(e)
            time.sleep(2 ** attempt)
            continue
        if r.status_code in (429, 500, 502, 503, 504):
            last_err = f"HTTP {r.status_code}"
            time.sleep(min(60, 3 * 2 ** attempt))
            continue
        if r.status_code not in (200, 404):  # 403/400 etc. (rate-limit blocks, bad requests) must never be cached as answers
            raise RuntimeError(f"HTTP {r.status_code} for {url}")
        body = postprocess(r) if (postprocess and r.status_code == 200) else r.text
        entry = {
            "url": url,
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "status": r.status_code,
            "body": body,
        }
        write_cache(source, key, entry)
        return entry
    raise RuntimeError(f"fetch failed for {url}: {last_err}")
