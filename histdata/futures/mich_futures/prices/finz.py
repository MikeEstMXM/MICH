"""FinzData futures client (free plan: the last 30 days of daily bars for every contract of a market, 1,000 calls a day, 60 a minute).

    GET /v1/futures/roots            every market: root, name, exchange, asset class, currency, contracts, first/last date
    GET /v1/futures/daily?root=ES    every contract of the market, last 30 days, one row per (contract, date)

The key is read from an env file inside this process and goes only into the `X-API-Key` header. It is never put in a URL, a log, an
error message or a status file. A redirect is refused (urllib would forward the header to the other host).

Measured 2026-12-24: one call per market returns all its contracts (ES: 270 rows); the newest two sessions come as
`status: preliminary` and become `final` after about two days, so the job asks again every night and replaces them.
Five 429s in a row on /roots and /daily showed two kinds of answer: `rate limit: ... 60 requests a minute` (retry in ~25 s) and
`Limit reached` with a long Retry-After (about 12 minutes). Both are honoured; the second stops the run if the wait is too long.
"""
from __future__ import annotations

import http.client
import json
import math
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date
from pathlib import Path

from .. import config

BASE = "https://api.finzdata.com"
KEY_NAME = "FINZDATA_API_KEY"
USER_AGENT = "mich-futures/0.1 (personal research)"
PAUSE_S = 1.6                 # between calls: 37 a minute, under the 60 a minute limit with room for retries
MAX_WAIT_S = 120              # a Retry-After longer than this stops the run instead of sleeping (the 60-a-minute limit asks for ~25 s)
RETRY_STATUS = frozenset({408, 425})                  # besides 5xx and network errors
CONTRACT = re.compile(r"^[A-Z0-9]{1,8}[FGHJKMNQUVXZ]\d{2}$")      # root + month letter + two-digit year: what goes onto the board as a name
NEGATIVE_OK = frozenset({"CL", "MCL", "B", "BZ"})     # crude oil printed below zero once (2020-04-20); nothing else may


class FinzError(RuntimeError):
    pass


class FinzLimit(FinzError):
    """The key is rate limited and the wait is longer than we are willing to sleep (or retries ran out). `retry_after` = seconds, if known."""

    def __init__(self, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.retry_after = retry_after


def read_key(path: Path | None = None) -> str:
    path = path or config.finz_env_file()
    try:
        lines = path.read_text().splitlines()
    except OSError as e:
        raise FinzError(f"cannot read the key file {path}: {e.__class__.__name__}") from None
    for line in lines:
        line = line.strip()
        if line.startswith(KEY_NAME + "="):
            key = line.split("=", 1)[1].strip().strip("\"'")
            if key:
                return key
    raise FinzError(f"{KEY_NAME} not found in {path}")


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Any redirect is refused: urllib would copy the `X-API-Key` header to the other host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused on a call that carries the key", headers, fp)


_OPENER = urllib.request.build_opener(_NoRedirect)


class Client:
    def __init__(self, key: str | None = None, pause: float = PAUSE_S, opener=None, sleep=time.sleep, clock=time.monotonic,
                 max_wait: float = MAX_WAIT_S, tries: int = 4):
        self._key = key if key is not None else read_key()
        self.pause, self.max_wait, self.tries = pause, max_wait, tries
        self._open = opener or self._urlopen
        self._sleep, self._clock = sleep, clock
        self._last = None
        self.calls = 0
        self.remaining: int | None = None        # x-ratelimit-remaining of the last answer that carried it

    def _urlopen(self, url: str) -> tuple[int, dict, bytes]:
        req = urllib.request.Request(url, headers={"X-API-Key": self._key, "User-Agent": USER_AGENT, "Accept": "application/json"})
        try:
            with _OPENER.open(req, timeout=60) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()

    def _pace(self) -> None:
        if self._last is not None:
            wait = self.pause - (self._clock() - self._last)
            if wait > 0:
                self._sleep(wait)
        self._last = self._clock()

    def get_json(self, path: str, params: dict | None = None) -> dict:
        url = BASE + path + (("?" + urllib.parse.urlencode(params)) if params else "")
        last, last_wait = "no answer", None
        for attempt in range(self.tries):
            self._pace()
            self.calls += 1
            try:
                status, headers, body = self._open(url)
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
                last = e.__class__.__name__
                self._sleep(2 ** attempt * 2)
                continue
            h = {k.lower(): v for k, v in headers.items()}
            if h.get("x-ratelimit-remaining", "").isdigit():
                self.remaining = int(h["x-ratelimit-remaining"])
            if status == 200:
                try:
                    d = json.loads(body)
                except ValueError:
                    raise FinzError(f"{path}: the answer is not JSON") from None
                if not isinstance(d, dict) or not isinstance(d.get("data"), list):
                    raise FinzError(f"{path}: unexpected answer shape")
                return d
            if status == 429:
                wait = int(h.get("retry-after", "0") or 0) if h.get("retry-after", "0").isdigit() else 0
                if wait > self.max_wait:
                    raise FinzLimit(f"{path}: rate limited, retry after {wait}s (more than the {int(self.max_wait)}s we wait)", wait)
                last, last_wait = "429", wait or None
                if attempt + 1 < self.tries:             # with tries=1 (the hourly top-up) a 429 is never waited out or asked again
                    self._sleep(max(wait, 2 ** attempt * 5) + 1)
                continue
            if status in (401, 403):
                raise FinzError(f"{path}: the key was refused (HTTP {status})")
            if status not in RETRY_STATUS and status < 500:
                raise FinzError(f"{path}: answered HTTP {status}")          # 3xx, 400, 404, 422...: asking again will not change it (and calls are scarce)
            last = f"HTTP {status}"
            self._sleep(2 ** attempt * 3)
        if last == "429":
            raise FinzLimit(f"{path}: still rate limited after {self.tries} tries", last_wait)
        raise FinzError(f"{path}: failed ({last})")

    def roots(self) -> list[dict]:
        return self.get_json("/v1/futures/roots")["data"]

    def daily(self, root: str, start: str | None = None) -> list[dict]:
        """Every contract of the market; with `start` (YYYY-MM-DD) only the bars from that date on (a much smaller answer)."""
        return self.get_json("/v1/futures/daily", {"root": root, **({"start": start} if start else {})})["data"]


# ---- rows ----

COLUMNS = ("open", "high", "low", "close", "volume", "open_interest")


def parse_rows(root: str, raw: list[dict], today: date | None = None) -> tuple[list[dict], list[str]]:
    """The vendor's rows of one market -> clean bars, plus what was left out. A bar is a dict:

        our_symbol, contract, expiry_month ('2027-03'), date, source ('finzdata'), open, high, low, close, volume, open_interest,
        status ('final' | 'preliminary')

    Dropped: no close, a close that is not a number, zero or (except crude oil) negative, a date that is not a date or lies after today, a second row for the same contract and date (the later one wins). A missing volume is 0, a missing open interest stays None.
    """
    bars: dict[tuple[str, str], dict] = {}
    notes: list[str] = []
    dropped = dict.fromkeys(("no_close", "bad_close", "bad_date", "future", "bad_contract", "duplicate"), 0)
    for r in raw:
        try:
            contract = str(r["contract"])
            year, month = int(r["year"]), int(r["month"])
            if not (contract.startswith(root) and CONTRACT.match(contract) and 1 <= month <= 12 and 2000 <= year <= 2099):
                raise ValueError
        except (KeyError, TypeError, ValueError):
            dropped["bad_contract"] += 1
            continue
        try:
            d = date.fromisoformat(str(r["date"])[:10])
        except (KeyError, ValueError):
            dropped["bad_date"] += 1
            continue
        if today is not None and d > today:
            dropped["future"] += 1
            continue
        close = r.get("close")
        if close is None:
            dropped["no_close"] += 1
            continue
        try:
            close = float(close)
        except (TypeError, ValueError):
            dropped["bad_close"] += 1
            continue
        if not math.isfinite(close) or close == 0 or (close < 0 and root not in NEGATIVE_OK):
            dropped["bad_close"] += 1
            continue
        bar = {"our_symbol": root, "contract": contract, "expiry_month": f"{year:04d}-{month:02d}", "date": d.isoformat(),
               "source": "finzdata", "status": "final" if r.get("status") == "final" else "preliminary"}
        for c in ("open", "high", "low"):
            v = _num(r.get(c))
            bar[c] = v if v is not None else close
        bar["close"] = close
        bar["volume"] = _num(r.get("volume")) or 0.0
        bar["open_interest"] = _num(r.get("open_interest"))        # None = the vendor sent none (0 is a real value)
        key = (contract, bar["date"])
        if key in bars:
            dropped["duplicate"] += 1
        bars[key] = bar
    for k, n in dropped.items():
        if n:
            notes.append(f"{root}: {n} rows dropped ({k.replace('_', ' ')})")
    return sorted(bars.values(), key=lambda b: (b["contract"], b["date"])), notes


def _num(x) -> float | None:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None
