"""CFTC weekly positions (Socrata, publicreporting.cftc.gov, no key). Matched on the contract market code, never on the name."""
from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import date, timedelta

import pyarrow as pa
import pyarrow.parquet as pq

from . import config
from .definitions import PARTICIPANTS, cftc_codes

HOST = "https://publicreporting.cftc.gov/resource"
SCHEMA = pa.schema([("dataset", pa.string()), ("participant", pa.string()), ("code", pa.string()), ("date", pa.string()),
                    ("oi", pa.float64()), ("long", pa.float64()), ("short", pa.float64())])


class CftcError(RuntimeError):
    pass


def _get_json(url: str, tries: int = 4):
    last = None
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "mich-futures/0.1", "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=120) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            last = e
            if 400 <= e.code < 500 and e.code != 429:
                break
            time.sleep(2 ** i)
        except (urllib.error.URLError, TimeoutError, OSError, ValueError) as e:
            last = e
            time.sleep(2 ** i)
    raise CftcError(f"CFTC request failed ({last.__class__.__name__})") from None


def fetch(today: date | None = None) -> list[tuple]:
    """Rows (dataset, participant, code, date, oi, long, short) for every mapped market, about four years of reports."""
    today = today or date.today()
    since = (today - timedelta(days=config.CFTC_SINCE_DAYS)).isoformat()
    rows: list[tuple] = []
    for (dataset, participant), codes in cftc_codes().items():
        lcol, scol = PARTICIPANTS[(dataset, participant)]
        inlist = ",".join("'" + c + "'" for c in codes)
        q = {"$select": f"cftc_contract_market_code,report_date_as_yyyy_mm_dd,open_interest_all,{lcol},{scol}",
             "$where": f"cftc_contract_market_code in ({inlist}) AND report_date_as_yyyy_mm_dd >= '{since}'",
             "$order": "cftc_contract_market_code,report_date_as_yyyy_mm_dd", "$limit": "50000"}
        data = _get_json(f"{HOST}/{dataset}.json?{urllib.parse.urlencode(q)}")
        if not isinstance(data, list):
            raise CftcError(f"CFTC answered {dataset} with something other than a list")
        for r in data:
            try:
                rows.append((dataset, participant, r["cftc_contract_market_code"], r["report_date_as_yyyy_mm_dd"][:10],
                             float(r["open_interest_all"]), float(r[lcol]), float(r[scol])))
            except (KeyError, ValueError):
                continue
    if not rows:
        raise CftcError("the CFTC returned no rows")
    return rows


def merge(stored: list[tuple], fresh: list[tuple]) -> list[tuple]:
    by = {(r[0], r[1], r[2], r[3]): r for r in stored}
    by.update({(r[0], r[1], r[2], r[3]): r for r in fresh})
    return [by[k] for k in sorted(by)]


def to_parquet_bytes(rows: list[tuple]) -> bytes:
    cols = {n: [r[i] for r in rows] for i, n in enumerate(SCHEMA.names)}
    sink = pa.BufferOutputStream()
    pq.write_table(pa.table(cols, schema=SCHEMA), sink, compression="zstd")
    return sink.getvalue().to_pybytes()


def from_parquet(path) -> list[tuple]:
    try:
        t = pq.read_table(path).to_pydict()
    except FileNotFoundError:
        return []
    return list(zip(*(t[n] for n in SCHEMA.names)))


def history(rows: list[tuple]) -> dict[tuple[str, str, str], list[dict]]:
    """(dataset, participant, code) -> reports oldest first."""
    out: dict[tuple[str, str, str], list[dict]] = {}
    for ds, part, code, d, oi, lg, sh in rows:
        out.setdefault((ds, part, code), []).append({"date": d, "oi": oi, "long": lg, "short": sh})
    for v in out.values():
        v.sort(key=lambda r: r["date"])
    return out
