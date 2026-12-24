"""MarketParquet daily futures files (free account: the last 365 days, one parquet file per trading day, every symbol in it).

The key is read from an env file inside this process and goes only into the Authorization header of the manifest call. The
presigned file URLs the manifest returns are fetched without it. Nothing here prints or logs the key.
"""
from __future__ import annotations

import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path

import pyarrow.parquet as pq

from . import config

BASE = "https://marketparquet.com/api/v1"
KEY_NAME = "MARKETPARQUET_API_KEY"


class VendorError(RuntimeError):
    pass


def read_key(path: Path | None = None) -> str:
    path = path or config.env_file()
    try:
        lines = path.read_text().splitlines()
    except OSError as e:
        raise VendorError(f"cannot read the key file {path}: {e.__class__.__name__}") from None
    for line in lines:
        line = line.strip()
        if line.startswith(KEY_NAME + "="):
            key = line.split("=", 1)[1].strip().strip("\"'")
            if key:
                return key
    raise VendorError(f"{KEY_NAME} not found in {path}")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """A redirect from the manifest call would carry the key to another host; refuse it instead of following."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if req.get_header("Authorization"):
            raise urllib.error.HTTPError(req.full_url, code, "redirect refused on a call that carries the key", headers, fp)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_OPENER = urllib.request.build_opener(_NoRedirect)


def _get(url: str, headers: dict | None = None, tries: int = 4, timeout: int = 60) -> bytes:
    last: Exception | None = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "mich-futures/0.1", **(headers or {})})
            with _OPENER.open(req, timeout=timeout) as r:
                return r.read()
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (301, 302, 303, 307, 308, 400, 401, 403, 404):          # not transient
                break
            wait = int(e.headers.get("Retry-After", 0) or 0) if e.code == 429 else 0
            time.sleep(max(wait, 2 ** i))
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last = e
            time.sleep(2 ** i)
    code = getattr(last, "code", None)
    raise VendorError(f"GET failed ({code or last.__class__.__name__}) for {urllib.parse.urlsplit(url).path}") from None


def parse_daily(raw: bytes, file_date: str) -> list[tuple]:
    """One daily file -> rows (symbol, date, open, high, low, close, volume). Older files name the date column `timestamp`."""
    t = pq.read_table(io.BytesIO(raw)).to_pydict()
    dcol = "date" if "date" in t else "timestamp"
    out = []
    for i, sym in enumerate(t["symbol"]):
        d = t[dcol][i]
        d = d.date().isoformat() if hasattr(d, "date") else d.isoformat()
        out.append((sym, d, t["open"][i], t["high"][i], t["low"][i], t["close"][i], t["volume"][i] or 0.0))
    return out


def fetch_window(today: date | None = None, key: str | None = None, workers: int = 6) -> list[tuple]:
    """Every daily file the free plan serves, as rows. Raises VendorError if anything is missing or looks partial."""
    today = today or date.today()
    key = key or read_key()
    q = urllib.parse.urlencode({"start": (today - timedelta(days=config.WINDOW_DAYS)).isoformat(), "end": today.isoformat()})
    m = json.loads(_get(f"{BASE}/manifest/futures_daily?{q}", {"Authorization": "Bearer " + key}))
    files = m.get("files") or []
    if not files:
        raise VendorError("the manifest lists no futures files")

    def one(f):
        return parse_daily(_get(f["download_url"]), f["date"])

    rows: list[tuple] = []
    with ThreadPoolExecutor(workers) as ex:
        for part in ex.map(one, files):
            rows.extend(part)
    return rows
