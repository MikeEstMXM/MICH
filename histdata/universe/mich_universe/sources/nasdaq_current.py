"""Current-day public files: Nasdaq symbol directory, nasdaq.com screener + symbol changes, SEC company_tickers_exchange."""
from __future__ import annotations

import html
import json
import re
import urllib.parse
from datetime import date, timedelta

from .. import cache, config
from . import wayback

BROWSER_UA = {"User-Agent": "Mozilla/5.0 (X11; Linux x86_64) harmlab-mich research"}  # api.nasdaq.com rejects bot UAs


def today() -> str:
    return date.today().isoformat()


def fetch_symdir_today() -> dict[str, dict]:
    out = {}
    for f in wayback.FILES:
        out[f] = cache.fetch(
            "nasdaqtrader_symdir", f"{today()}_{f}", f"https://www.nasdaqtrader.com/dynamic/SymDir/{f}",
            headers=BROWSER_UA, refresh=False,
        )
    return out


def fetch_screener() -> dict:
    return cache.fetch(
        "nasdaq_screener", today(), "https://api.nasdaq.com/api/screener/stocks?tableonly=true&limit=25&download=true",
        headers=BROWSER_UA, timeout=120,
    )


def parse_screener(body: str) -> list[dict]:
    rows = json.loads(body)["data"]["rows"]
    return [
        {"symbol": r["symbol"].strip(), "name": r["name"], "ipo_year": r.get("ipoyear") or None,
         "country": r.get("country") or None, "sector": r.get("sector") or None, "industry": r.get("industry") or None}
        for r in rows
    ]


def fetch_symbol_changes() -> dict:
    return cache.fetch(
        "nasdaq_symbol_changes", today(),
        "https://api.nasdaq.com/api/quote/list-type-extended/symbolchangehistory", headers=BROWSER_UA,
    )


def parse_symbol_changes(body: str) -> list[dict]:
    rows = json.loads(body)["data"]["symbolChangeHistoryTable"]["rows"]
    out = []
    for r in rows:
        m, d, y = r["effective"].split("/")
        out.append({"name": r["companyName"], "old_symbol": r["oldSymbol"], "new_symbol": r["newSymbol"], "effective": f"{y}-{m}-{d}"})
    return out


def fetch_company_tickers() -> dict:
    return cache.fetch(
        "edgar_company_tickers", today(), "https://www.sec.gov/files/company_tickers_exchange.json",
        interval=config.SEC_MIN_INTERVAL,
    )


def parse_company_tickers(body: str) -> list[dict]:
    j = json.loads(body)
    fields = j["fields"] if "fields" in j else ["cik", "name", "ticker", "exchange"]
    return [dict(zip(fields, r)) for r in j["data"]]


# --- Nasdaq "Security Status Updates" (daily list of additions / deletions / suspensions), ~2024-01 onwards ---
STATUS_URL = "https://www.nasdaqtrader.com/Trader.aspx?id=nasdaq-security-status-updates&from={d}&to={d}"
STATUS_FIRST_DAY = date(2024, 1, 1)


def fetch_status_day(d: date, refresh: bool = False) -> list[dict]:
    """All pages (50 rows each) of the status-updates list for one day; each page is cached separately."""
    s = urllib.parse.quote(d.strftime("%m/%d/%Y"), safe="")
    recent = refresh or (date.today() - d).days <= 2
    first = cache.fetch("nasdaq_status_updates", d.isoformat(), STATUS_URL.format(d=s), headers=BROWSER_UA, refresh=recent)
    pages = [first]
    if first["status"] == 200:
        n_pages = max([int(x) for x in re.findall(r"&page=(\d+)", first["body"])] or [1])
        for p in range(2, n_pages + 1):
            pages.append(cache.fetch("nasdaq_status_updates", f"{d.isoformat()}_p{p}", STATUS_URL.format(d=s) + f"&page={p}",
                                     headers=BROWSER_UA, refresh=recent))
    return pages


def parse_status_page(body: str) -> list[dict]:
    out = []
    for tr in re.findall(r"(?s)<tr[^>]*>(.*?)</tr>", body):
        cells = [html.unescape(re.sub(r"<[^>]+>", "", c)).strip() for c in re.findall(r"(?s)<t[dh][^>]*>(.*?)</t[dh]>", tr)]
        if len(cells) >= 4 and re.match(r"\d{4}-\d\d-\d\d$", cells[0]):
            out.append({"effective": cells[0], "symbol": cells[1], "name": cells[2], "event": cells[3]})
    return out


def status_days():
    d = STATUS_FIRST_DAY
    while d <= date.today():
        if d.weekday() < 5:
            yield d
        d += timedelta(days=1)
