"""gzip-JSON cache of every API response (same layout as histdata/universe).

Stored as {url, fetched_at, status, body}. The url stored NEVER contains credentials: keys travel in headers,
and headers are not stored.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import re
from pathlib import Path

from . import config


def _safe(key: str) -> str:
    s = re.sub(r"[^A-Za-z0-9._-]+", "_", key)
    if len(s) > 100:
        s = s[:80] + "_" + hashlib.sha1(key.encode()).hexdigest()[:12]
    return s


def cache_path(source: str, key: str) -> Path:
    shard = hashlib.sha1(key.encode()).hexdigest()[:2]
    return config.raw_dir() / source / shard / f"{_safe(key)}.json.gz"


def read(source: str, key: str) -> dict | None:
    p = cache_path(source, key)
    if not p.exists():
        return None
    with gzip.open(p, "rt", encoding="utf-8") as f:
        return json.load(f)


def write(source: str, key: str, entry: dict) -> None:
    p = cache_path(source, key)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump(entry, f)
    tmp.replace(p)
