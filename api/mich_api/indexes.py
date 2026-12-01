"""Index membership (S&P 500 ...) for the API: which securities were members of an index on which days.

Read once at start-up from ``index_membership_spans.parquet`` (built by histdata/sp500, see its README) and kept in
memory: a few hundred rows. The file lives outside the bars folder (``MICH_INDEX_DIR``, mounted read-only); when it is
missing the feature is simply off (no indexes listed, ``u=`` answers 422).

Membership is attached to a *symbol* for the dates the builder matched to our bars, then clipped to one security's
trading life, so a reused ticker (IR before 2020-03 was another company) is only tagged for the life that was the member.
"""
from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import duckdb

from mich_engine.model import DateRanges

from .catalog import Security

log = logging.getLogger("mich.indexes")

SPANS_FILE = "index_membership_spans.parquet"
BUILD_FILE = "BUILD.json"
LABELS = {"sp500": "S&P 500"}
OPEN = date.max  # "still a member"


@dataclass
class IndexData:
    ranges: dict[str, dict[str, list[tuple[date, date]]]] = field(default_factory=dict)  # index -> symbol -> ranges
    info: dict[str, dict] = field(default_factory=dict)  # index -> {"as_of", "through"}
    signature: str = ""
    _cache: dict[tuple[str, str], tuple[tuple[date, date], ...]] = field(default_factory=dict, repr=False)

    @property
    def ids(self) -> list[str]:
        return sorted(self.ranges)

    def label(self, index_id: str) -> str:
        return LABELS.get(index_id, index_id)

    def for_security(self, index_id: str, sec: Security) -> DateRanges:
        """Inclusive member-day ranges inside this security's life (empty = never a member of that life)."""
        key = (index_id, sec.id)
        hit = self._cache.get(key)
        if hit is None:
            out = []
            for lo, hi in self.ranges.get(index_id, {}).get(sec.symbol, ()):
                # an open-ended membership of a security that still trades stays open (it is a member *now*)
                lo, hi = max(lo, sec.first_trade), (hi if hi == OPEN and not sec.delisted else min(hi, sec.last_trade))
                if lo <= hi:
                    out.append((lo, hi))
            hit = self._cache[key] = tuple(out)
        return hit

    def tags(self, sec: Security) -> dict[str, list[list[str | None]]]:
        """{index id: [[from, to or None], ...]} for the indexes this security was ever a member of (as ISO strings)."""
        out = {}
        for ix in self.ids:
            r = self.for_security(ix, sec)
            if r:
                out[ix] = [[lo.isoformat(), None if hi == OPEN else hi.isoformat()] for lo, hi in r]
        return out

    @classmethod
    def load(cls, index_dir: Path) -> "IndexData":
        path = index_dir / SPANS_FILE
        if not path.exists():
            log.info("no index membership file at %s: indexes are off", path)
            return cls()
        con = duckdb.connect()
        try:
            rows = con.execute("""select index_id, symbol, from_date, coalesce(to_date, date '9999-12-31')
                                  from read_parquet(?) where symbol_basis = 'bars' order by 1, 2, 3, 4""", [str(path)]).fetchall()
        finally:
            con.close()
        ranges: dict[str, dict[str, list[tuple[date, date]]]] = {}
        for ix, sym, lo, hi in rows:
            lst = ranges.setdefault(ix, {}).setdefault(sym, [])
            if lst and (lst[-1][1] == OPEN or lo <= lst[-1][1] + timedelta(days=1)):  # touching or overlapping: merge
                lst[-1] = (lst[-1][0], max(lst[-1][1], hi))
            else:
                lst.append((lo, hi))
        info: dict[str, dict] = {}
        try:
            b = json.loads((index_dir / BUILD_FILE).read_text())
            info = {b["index_id"]: {"as_of": b.get("as_of"), "through": b.get("bars_last_session")}}
        except (OSError, ValueError, KeyError):
            pass
        st = path.stat()
        sig = hashlib.sha256(f"{path.name}:{st.st_size}:{int(st.st_mtime)}".encode()).hexdigest()[:8]
        log.info("index membership loaded: %s", {k: sum(len(v) for v in d.values()) for k, d in ranges.items()})
        return cls(ranges=ranges, info=info, signature=sig)
