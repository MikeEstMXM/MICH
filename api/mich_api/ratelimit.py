"""Per-IP token buckets, in memory. The IP comes from CF-Connecting-IP (set by Cloudflare; the API is only reachable
through the tunnel). Without that header (local use, tests) the socket address is used."""
from __future__ import annotations

import ipaddress
import math
import threading
import time


def client_ip(headers, peer: str | None) -> str:
    raw = headers.get("cf-connecting-ip")
    if raw:
        try:
            return str(ipaddress.ip_address(raw.strip()))
        except ValueError:
            pass  # not an IP: ignore the header rather than letting callers choose their own bucket key
    return peer or "unknown"


class RateLimiter:
    """``burst`` requests at once, refilled at ``per_min`` per minute. ``check`` returns 0 if allowed, else the
    number of seconds to wait."""

    MAX_KEYS = 50_000

    def __init__(self, burst: int, per_min: int, clock=time.monotonic):
        self.burst, self.rate, self.clock = float(burst), per_min / 60.0, clock
        self._b: dict[str, tuple[float, float]] = {}  # key -> (tokens, last time)
        self._lock = threading.Lock()

    def check(self, key: str) -> int:
        now = self.clock()
        with self._lock:
            tokens, last = self._b.get(key, (self.burst, now))
            tokens = min(self.burst, tokens + (now - last) * self.rate)
            if tokens >= 1.0:
                self._b[key] = (tokens - 1.0, now)
                allowed = 0
            else:
                self._b[key] = (tokens, now)
                allowed = max(1, math.ceil((1.0 - tokens) / self.rate)) if self.rate > 0 else 3600
            if len(self._b) > self.MAX_KEYS:  # drop buckets that have refilled completely
                full = [k for k, (t, ts) in self._b.items() if t + (now - ts) * self.rate >= self.burst]
                for k in full:
                    del self._b[k]
                if len(self._b) > self.MAX_KEYS:  # still too many: a flood of distinct keys, forget the oldest half
                    for k in sorted(self._b, key=lambda k: self._b[k][1])[: self.MAX_KEYS // 2]:
                        del self._b[k]
            return allowed
