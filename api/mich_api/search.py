"""Symbol and name search over the catalogue (in memory, ~21k securities)."""
from __future__ import annotations

import re
from functools import lru_cache

from .catalog import Catalog, HIDDEN_TYPES, Security
from .errors import bad

Q_RE = re.compile(r"^[A-Za-z0-9 .,&'\-@]{1,40}$")
_TYPE_RANK = {"common": 0, "etf": 0, "adr": 0, "preferred": 1, "unit": 2, "note": 2, "right": 3, "warrant": 3}


class SearchIndex:
    def __init__(self, cat: Catalog):
        self.cat = cat
        self._rows: list[tuple[Security, str]] = [
            (s, (s.name or "").lower()) for s in cat.securities.values() if (s.security_type or "") not in HIDDEN_TYPES]

    def search(self, q: str, limit: int) -> tuple[int, list[Security]]:
        q = q.strip()
        if not Q_RE.fullmatch(q) or not q.isascii():
            raise bad("invalid_query", "q must be 1-40 letters, digits or . , & ' -", "q")
        return self._search(q.upper(), q.lower(), limit)

    @lru_cache(maxsize=2048)
    def _search(self, up: str, low: str, limit: int) -> tuple[int, list[Security]]:
        hits: list[tuple[tuple, Security]] = []
        for s, name in self._rows:
            sym = s.symbol
            if sym == up or s.id == up:
                tier = 0
            elif sym.startswith(up):
                tier = 1
            elif name and (name.startswith(low) or f" {low}" in name):
                tier = 2
            elif name and low in name:
                tier = 3
            elif up in sym:
                tier = 4
            else:
                continue
            # best first: match quality, ordinary stocks/ETFs before warrants and units, still-trading before gone, newest first
            hits.append(((tier, _TYPE_RANK.get(s.security_type or "", 2), s.delisted, -s.last_trade.toordinal(), s.id), s))
        hits.sort(key=lambda h: h[0])
        return len(hits), [s for _, s in hits[:limit]]
