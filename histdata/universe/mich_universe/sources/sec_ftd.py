"""SEC fails-to-deliver files (semi-monthly, 2009-07 onward): (settlement date, CUSIP, symbol, description).

Used only as a *ticker-by-name-and-date* index for delisted issuers that no symbol-directory snapshot saw.
Public domain (SEC). Covers only names with >= 10,000 shares failing, so coverage is partial and Nasdaq-agnostic.
"""
from __future__ import annotations

import io
import re
import zipfile
from collections import defaultdict

from .. import cache, config

SOURCE = "sec_ftd"
PAGE = "https://www.sec.gov/data-research/sec-markets-data/fails-deliver-data"


def list_files() -> list[str]:
    e = cache.fetch(SOURCE, "_listing_page", PAGE, interval=config.SEC_MIN_INTERVAL)
    links = re.findall(r'href="(/files/data/[^"]*cnsfails\d{6}[ab]\.zip)"', e["body"])
    return sorted(set(links), key=lambda l: re.search(r"cnsfails(\d{6}[ab])", l).group(1))


def _unzip(r) -> str:
    z = zipfile.ZipFile(io.BytesIO(r.content))
    return z.read(z.namelist()[0]).decode("latin-1")


def fetch_file(link: str) -> dict:
    stem = re.search(r"(cnsfails\d{6}[ab])", link).group(1)
    return cache.fetch(SOURCE, stem, "https://www.sec.gov" + link, interval=config.SEC_MIN_INTERVAL, postprocess=_unzip, timeout=180)


def parse(body: str) -> list[tuple[str, str, str, str]]:
    out = []
    for ln in body.splitlines()[1:]:
        p = ln.rstrip("\r").split("|")
        if len(p) >= 5 and re.match(r"\d{8}$", p[0]):
            out.append((f"{p[0][:4]}-{p[0][4:6]}-{p[0][6:]}", p[1], p[2], p[4]))
    return out


def summarise(rows: list[tuple]) -> dict[tuple[str, str], dict]:
    """(symbol, description) -> {first, last, n}"""
    agg: dict[tuple[str, str], dict] = {}
    for d, cusip, sym, desc in rows:
        k = (sym, desc)
        a = agg.get(k)
        if a is None:
            agg[k] = {"first": d, "last": d, "n": 1, "cusip": cusip}
        else:
            a["first"], a["last"], a["n"] = min(a["first"], d), max(a["last"], d), a["n"] + 1
    return agg
