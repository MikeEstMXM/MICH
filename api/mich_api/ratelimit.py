"""Per-IP token buckets, in memory. The IP comes from CF-Connecting-IP (set by Cloudflare; the API is only reachable
through the tunnel). Without that header (local use, tests) the socket address is used."""
from __future__ import annotations

import ipaddress
import math
import threading
import time


def _key(ip) -> str:
    """One bucket per visitor, not per spelling: IPv4-mapped IPv6 is the IPv4 address, and an IPv6 visitor is a whole /64
    (they can rotate the low 64 bits at will)."""
    if ip.version == 6:
        if ip.ipv4_mapped:
            return str(ip.ipv4_mapped)
        return str(ipaddress.ip_network((ip, 64), strict=False))
    return str(ip)


def client_ip(headers, peer: str | None) -> str:
    raw = headers.get("cf-connecting-ip")
    if raw:
        try:
            return _key(ipaddress.ip_address(raw.strip().split("%")[0]))  # scope ids (%eth0) are not part of the address
        except ValueError:
            pass  # not an IP: ignore the header rather than letting callers choose their own bucket key
    return peer or "unknown"


class InFlight:
    """At most ``limit`` runs computing per visitor at once."""

    def __init__(self, limit: int = 1):
        self.limit, self._n, self._lock = limit, {}, threading.Lock()

    def enter(self, key: str) -> bool:
        with self._lock:
            if self._n.get(key, 0) >= self.limit:
                return False
            self._n[key] = self._n.get(key, 0) + 1
            return True

    def leave(self, key: str) -> None:
        with self._lock:
            n = self._n.get(key, 0) - 1
            if n <= 0:
                self._n.pop(key, None)
            else:
                self._n[key] = n


class RateLimiter:
    """``burst`` requests at once, refilled at ``per_min`` per minute. ``check`` returns 0 if allowed, else the
    number of seconds to wait."""

    MAX_KEYS = 50_000

    def __init__(self, burst: int, per_min: int, clock=time.monotonic):
        self.burst, self.rate, self.clock = float(burst), per_min / 60.0, clock
        self._b: dict[str, tuple[float, float]] = {}  # key -> (tokens, last time)
        self._lock = threading.Lock()

    OVERFLOW = "__overflow__"

    def check(self, key: str) -> int:
        now = self.clock()
        with self._lock:
            if key not in self._b and len(self._b) >= self.MAX_KEYS:
                # Table full: forget buckets that have refilled completely (they carry no information). If it is still
                # full, newcomers share one bucket instead of evicting clients who are currently limited.
                full = [k for k, (t, ts) in self._b.items() if t + (now - ts) * self.rate >= self.burst]
                for k in full:
                    del self._b[k]
                if len(self._b) >= self.MAX_KEYS:
                    key = self.OVERFLOW
            tokens, last = self._b.get(key, (self.burst, now))
            tokens = min(self.burst, tokens + (now - last) * self.rate)
            if tokens >= 1.0:
                self._b[key] = (tokens - 1.0, now)
                return 0
            self._b[key] = (tokens, now)
            return max(1, math.ceil((1.0 - tokens) / self.rate)) if self.rate > 0 else 3600
