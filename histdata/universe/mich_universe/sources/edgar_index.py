"""SEC EDGAR quarterly form index -> Form 25 / 25-NSE rows (2001 to date)."""
from __future__ import annotations

import gzip
import re
from datetime import date

from .. import cache, config

SOURCE = "edgar_form_index"
FORM_TYPES = {"25", "25/A", "25-NSE", "25-NSE/A"}  # (253G1/253G2 are Reg A offering forms; not delistings)
_ROW = re.compile(
    r"^(?P<form>\S+)\s+(?P<name>.*?)\s+(?P<cik>\d{1,10})\s+(?P<filed>\d{4}-\d{2}-\d{2}|\d{8})\s+(?P<path>edgar/\S+)\s*$"
)


def _keep(r) -> str:
    text = gzip.decompress(r.content).decode("latin-1")
    kept = [ln for ln in text.splitlines() if ln.split(" ", 1)[0] in FORM_TYPES]
    return "\n".join(kept)


def fetch_quarter(year: int, qtr: int, refresh: bool = False) -> dict:
    url = f"https://www.sec.gov/Archives/edgar/full-index/{year}/QTR{qtr}/form.gz"
    return cache.fetch(
        SOURCE, f"form_{year}_Q{qtr}", url, interval=config.SEC_MIN_INTERVAL, postprocess=_keep, timeout=180, refresh=refresh
    )


def parse_index_lines(text: str) -> list[dict]:
    out = []
    for ln in text.splitlines():
        m = _ROW.match(ln)
        if not m or m["form"] not in FORM_TYPES:
            continue
        filed = m["filed"]
        if "-" not in filed:
            filed = f"{filed[:4]}-{filed[4:6]}-{filed[6:]}"
        path = m["path"]
        acc = path.rsplit("/", 1)[-1].removesuffix(".txt")
        out.append(
            {
                "form_type": m["form"],
                "company_name": m["name"].strip(),
                "cik": str(int(m["cik"])),
                "date_filed": filed,
                "path": path,
                "accession": acc,
                "acc_prefix": acc.split("-")[0].lstrip("0"),
            }
        )
    return out


def quarters(first_year: int = config.FIRST_YEAR):
    today = date.today()
    for y in range(first_year, today.year + 1):
        for q in range(1, 5):
            if y == today.year and q > (today.month - 1) // 3 + 1:
                return
            yield y, q


def current_quarter(today: date | None = None) -> tuple[int, int]:
    today = today or date.today()
    return today.year, (today.month - 1) // 3 + 1


def all_rows(first_year: int = config.FIRST_YEAR, fetch: bool = True, refresh_current: bool = False) -> list[dict]:
    """Form 25 rows of every quarter. `refresh_current` re-downloads the running quarter (the index grows daily; older
    quarters are final and come from the cache)."""
    rows: list[dict] = []
    now = current_quarter()
    for y, q in quarters(first_year):
        e = fetch_quarter(y, q, refresh=refresh_current and (y, q) == now) if fetch else cache.read_cache(SOURCE, f"form_{y}_Q{q}")
        if not e or e["status"] != 200:
            print(f"WARN no index for {y} Q{q}: {e and e['status']}")
            continue
        rows.extend(parse_index_lines(e["body"]))
    return rows
