"""What we keep of FinzData: every contract bar ever received, one parquet file (`finzdata/contract_bars.parquet`), and the market list.

The free plan serves only the last 30 days, so a bar is never deleted when the vendor's window moves on. A refresh merges into the
file per (contract, date):

  * a new bar is added;
  * a `preliminary` bar (the newest two sessions) is replaced by whatever the vendor sends now, preliminary or final;
  * a `final` bar is replaced only by another `final` bar whose close differs: the vendor corrected itself (counted as a revision);
  * a `preliminary` bar never replaces a `final` one (the vendor going backwards is ignored and counted);
  * bars the vendor no longer sends stay.

Columns: our_symbol, contract ('ESH27'), expiry_month ('2027-03'), date, source ('finzdata'), open, high, low, close, volume, open_interest,
status ('final'|'preliminary').
"""
from __future__ import annotations

import io
from dataclasses import dataclass, field
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

SCHEMA = pa.schema([
    ("our_symbol", pa.string()), ("contract", pa.string()), ("expiry_month", pa.string()), ("date", pa.string()), ("source", pa.string()),
    ("open", pa.float64()), ("high", pa.float64()), ("low", pa.float64()), ("close", pa.float64()),
    ("volume", pa.float64()), ("open_interest", pa.float64()), ("status", pa.string()),
])
NAMES = [f.name for f in SCHEMA]
Key = tuple[str, str, str]            # (our_symbol, contract, date)
SAME = 1e-9                           # relative: closes closer than this are the same price


@dataclass
class MergeStats:
    new: int = 0
    replaced: int = 0            # a preliminary bar replaced by a newer answer (changed content)
    finalised: int = 0           # a preliminary bar that is now final (same or changed)
    revised: int = 0             # a final bar whose close changed
    ignored: int = 0             # a preliminary answer for a bar we hold as final
    revisions: list[str] = field(default_factory=list)      # up to 20 examples, for the status file


def key_of(b: dict) -> Key:
    return (b["our_symbol"], b["contract"], b["date"])


def _same(a: float, b: float) -> bool:
    return abs(a - b) <= SAME * max(abs(a), abs(b), 1e-12)


def merge(stored: dict[Key, dict], fresh: list[dict]) -> tuple[dict[Key, dict], MergeStats]:
    """`stored` is not modified; returns the merged dict and what happened."""
    out = dict(stored)
    st = MergeStats()
    for b in fresh:
        k = key_of(b)
        old = out.get(k)
        if old is None:
            out[k] = b
            st.new += 1
            continue
        if old["status"] == "final" and b["status"] != "final":
            st.ignored += 1
            continue
        if old["status"] == "final":
            if not _same(old["close"], b["close"]):
                st.revised += 1
                if len(st.revisions) < 20:
                    st.revisions.append(f"{k[1]} {k[2]}: {old['close']} -> {b['close']}")
                out[k] = b
            elif any(old[c] != b[c] for c in ("open", "high", "low", "volume", "open_interest")):
                out[k] = b                       # the same close with other numbers around it (volume or open interest filled in): take the vendor's
            continue
        # stored is preliminary
        if b["status"] == "final":
            st.finalised += 1
        if any(old[c] != b[c] for c in ("open", "high", "low", "close", "volume", "open_interest")) or old["status"] != b["status"]:
            if not _same(old["close"], b["close"]) or old["volume"] != b["volume"]:
                st.replaced += 1
            out[k] = b
    return out, st


def to_bytes(bars: dict[Key, dict]) -> bytes:
    rows = [bars[k] for k in sorted(bars)]
    table = pa.table({n: [r[n] for r in rows] for n in NAMES}, schema=SCHEMA)
    sink = io.BytesIO()
    pq.write_table(table, sink, compression="zstd")
    return sink.getvalue()


def load(path: Path) -> dict[Key, dict]:
    try:
        rows = pq.read_table(path, schema=SCHEMA).to_pylist()
    except FileNotFoundError:
        return {}
    return {key_of(r): r for r in rows}
