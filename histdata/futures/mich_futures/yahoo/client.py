"""Yahoo's unofficial chart endpoint, used gently: one request at a time, a pause between requests, back off on 429.

    https://query1.finance.yahoo.com/v8/finance/chart/<symbol>?period1=..&period2=..&interval=1d

No account and no key. Nothing here retries forever: after `MAX_RATE_LIMITED` rate-limit answers in a row the client raises
`RateLimited` and the run stops cleanly (everything saved so far stays; the next run carries on).
"""
from __future__ import annotations

import http.client
import json
import random
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://query1.finance.yahoo.com/v8/finance/chart/"
UA = "mich-futures/0.1 (personal research)"      # Yahoo answers 429 to python-urllib and to long browser strings; this one is served
PAUSE = 1.2                 # seconds between requests (plus up to 0.5 s of jitter)
BACKOFF = (30, 90, 240)     # seconds waited after a 429 / 5xx, one entry per retry
MAX_RATE_LIMITED = 3
TIMEOUT = 30


class RateLimited(RuntimeError):
    pass


class YahooError(RuntimeError):
    pass


def url_for(symbol: str, period1: int, period2: int) -> str:
    return f"{BASE}{urllib.parse.quote(symbol, safe='')}?period1={period1}&period2={period2}&interval=1d"


class Client:
    def __init__(self, pause: float = PAUSE, opener=None, sleep=time.sleep, clock=time.monotonic, backoff: tuple[int, ...] = BACKOFF):
        self.pause, self.backoff = pause, backoff
        self._open = opener or self._urlopen
        self._sleep, self._clock = sleep, clock
        self._last = 0.0
        self.calls = 0

    @staticmethod
    def _urlopen(url: str) -> tuple[int, bytes]:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=TIMEOUT) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            return e.code, e.read() or b""

    def _wait(self) -> None:
        gap = self.pause + random.uniform(0, 0.5 * self.pause) - (self._clock() - self._last)
        if gap > 0:
            self._sleep(gap)

    def chart(self, symbol: str, period1: int, period2: int) -> dict | None:
        """The parsed JSON of one chart call, or None when Yahoo has no such symbol (404 or an empty `result`)."""
        url = url_for(symbol, period1, period2)
        limited = 0
        for attempt in range(len(self.backoff) + 1):
            self._wait()
            try:
                status, body = self._open(url)
            except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
                status, body = 599, str(e.__class__.__name__).encode()
            self._last = self._clock()
            self.calls += 1
            if status == 404:
                return None
            if status == 200:
                try:
                    d = json.loads(body)
                except ValueError:
                    raise YahooError(f"{symbol}: answer is not JSON") from None
                chart = d.get("chart") if isinstance(d, dict) else None
                chart = chart if isinstance(chart, dict) else {}
                if chart.get("error"):
                    err = chart["error"]
                    code = err.get("code", "") if isinstance(err, dict) else str(err)
                    if code == "Not Found":
                        return None
                    raise YahooError(f"{symbol}: {code}")
                if not chart.get("result"):
                    return None
                return d
            if status == 429 or status >= 500:
                limited += 1 if status == 429 else 0
                if limited >= MAX_RATE_LIMITED:
                    raise RateLimited(f"{symbol}: Yahoo answered 429 {limited} times; stopping the run")
                if attempt < len(self.backoff):
                    self._sleep(self.backoff[attempt])
                    continue
            raise YahooError(f"{symbol}: HTTP {status}")
        raise YahooError(f"{symbol}: gave up")
