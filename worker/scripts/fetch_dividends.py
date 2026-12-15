"""Rebuilds a symbol's dividend series (`mich_worker/data/dividends/<SYMBOL>.csv`) from two free public sources, no keys needed.

    python scripts/fetch_dividends.py QQQ            # prints the CSV; add --write to replace the file in the package
    python scripts/fetch_dividends.py SPY --check    # compares Yahoo with citronix's own SPY table (needs the vendored citronix)

Sources (cash dividends per share on the ex-dividend date, US dollars, no split in the window):
  1. Nasdaq (api.nasdaq.com/api/quote/<SYM>/dividends?assetclass=etf): five decimals, the issuer's published amounts. Starts 2012-06-15 for QQQ
     and only knows Nasdaq-listed symbols.
  2. Yahoo Finance (chart API, events=div, daily bars): three decimals. Fills dates Nasdaq does not have (QQQ 2012-03-16, 09-21, 12-21).
Where both have a date they must agree to 0.002 (this script stops if not). Nasdaq wins.

Checked once by hand when the file was made (2026-12-15), results in docs/decisions.md > Per-symbol data: Yahoo's SPY series equals
citronix's hand-kept SPY table on all 48 ex-dates 2012-2023 to the cent; Alpaca's corporate-actions feed (paper keys, read path) agrees with the
QQQ file on the 32 dates it has (2016 on; it lacks 2012-2015, repeats 2022-09-19 and differs by 0.002 on 2018-06-18).
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
import urllib.request
from pathlib import Path

FIRST, LAST = dt.date(2012, 1, 1), dt.date(2023, 12, 31)   # the options data we test on lives inside this window
HERE = Path(__file__).resolve().parent.parent
UA = "Mozilla/5.0 (X11; Linux x86_64)"


def _get(url: str) -> dict:
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
    with urllib.request.urlopen(req, timeout=60) as r:   # noqa: S310  (fixed https URLs above)
        return json.loads(r.read())


def nasdaq(symbol: str) -> dict[dt.date, float]:
    rows = (_get(f"https://api.nasdaq.com/api/quote/{symbol}/dividends?assetclass=etf").get("data") or {}).get("dividends", {}).get("rows") or []
    out = {}
    for r in rows:
        if r.get("type") != "Cash":
            continue
        m, d, y = r["exOrEffDate"].split("/")
        out[dt.date(int(y), int(m), int(d))] = float(r["amount"].lstrip("$"))
    return out


def yahoo(symbol: str) -> dict[dt.date, float]:
    p1 = int(dt.datetime(FIRST.year - 1, 1, 1, tzinfo=dt.timezone.utc).timestamp())
    p2 = int(dt.datetime(LAST.year + 1, 2, 1, tzinfo=dt.timezone.utc).timestamp())
    res = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?period1={p1}&period2={p2}&interval=1d&events=div")["chart"]["result"][0]
    if res["meta"].get("exchangeTimezoneName") != "America/New_York":
        raise SystemExit("unexpected exchange time zone: the event dates would not be New York dates")
    return {dt.datetime.fromtimestamp(v["date"], dt.timezone.utc).date(): float(v["amount"]) for v in res.get("events", {}).get("dividends", {}).values()}


def merge(symbol: str) -> list[tuple[dt.date, float, str]]:
    n, y = nasdaq(symbol), yahoo(symbol)
    rows: dict[dt.date, tuple[float, str]] = {}
    for d, a in y.items():
        rows[d] = (a, "yahoo")
    for d, a in n.items():
        if d in y and abs(y[d] - a) > 0.002:
            raise SystemExit(f"Nasdaq and Yahoo disagree on {d}: {a} vs {y[d]}")
        rows[d] = (a, "nasdaq")
    return [(d, a, src) for d, (a, src) in sorted(rows.items()) if FIRST <= d <= LAST]


def render(symbol: str, rows: list[tuple[dt.date, float, str]]) -> str:
    head = [
        f"# {symbol} cash dividends per share by ex-dividend date, {rows[0][0]}..{rows[-1][0]}, fetched {dt.date.today()}",
        f"# covers: {FIRST.isoformat()}..{LAST.isoformat()} (the window the dividends were fetched over; a quarterly payer's first ex-date can fall weeks after the window opens)",
        "# Built by worker/scripts/fetch_dividends.py: Nasdaq (api.nasdaq.com, 5 decimals) where it has the date, else Yahoo Finance (3 decimals).",
        "# Includes the 2023-12-27 distribution (cash paid to holders; Alpaca calls it special). Documented in docs/decisions.md > Per-symbol data.",
        "ex_date,amount,source",
    ]
    return "\n".join(head + [f"{d.isoformat()},{a:g},{src}" for d, a, src in rows]) + "\n"


def check_spy_against_citronix() -> None:
    sys.path[:0] = [str(HERE / "vendor" / "citronix")]
    from options_backtester.instruments.master import InstrumentMaster
    theirs = {d: a for d, a in InstrumentMaster.get_instrument("SPY").dividend_schedule.items() if FIRST <= d <= LAST}
    mine = {d: a for d, a in yahoo("SPY").items() if FIRST <= d <= LAST}
    print(f"citronix {len(theirs)} dates, yahoo {len(mine)}; only citronix: {sorted(set(theirs) - set(mine))}; only yahoo: {sorted(set(mine) - set(theirs))}")
    print("largest difference:", max(abs(theirs[d] - mine[d]) for d in set(theirs) & set(mine)))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("symbol")
    ap.add_argument("--write", action="store_true", help="replace mich_worker/data/dividends/<SYMBOL>.csv")
    ap.add_argument("--check", action="store_true", help="SPY only: compare Yahoo with citronix's table")
    a = ap.parse_args()
    sym = a.symbol.upper()
    if a.check:
        return check_spy_against_citronix()
    text = render(sym, merge(sym))
    if a.write:
        out = HERE / "mich_worker" / "data" / "dividends" / f"{sym}.csv"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(text)
        print(f"wrote {out}")
    else:
        print(text, end="")


if __name__ == "__main__":
    main()
