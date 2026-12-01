"""Network step: pull every source into the raw cache (raw_api/). Safe to re-run; cached responses are not refetched."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor

from . import form25_events, pipeline
from .sources import edgar_form25 as f25, edgar_index as ei, edgar_submissions as ss, nasdaq_current as nc, sec_ftd as ftd, wayback as wb


def _pool(fn, items, workers=6, label=""):
    ok = 0
    with ThreadPoolExecutor(workers) as ex:
        for i, v in enumerate(ex.map(fn, items)):
            ok += bool(v)
            if i and i % 500 == 0:
                print(f"{label} {i}/{len(items)}", flush=True)
    print(f"{label} done {ok}/{len(items)}", flush=True)


def fetch_wayback() -> None:
    snaps = [s for f in wb.FILES for s in wb.cdx_snapshots(f)]
    print("wayback snapshots", len(snaps), flush=True)
    failed = 0
    for s in snaps:  # Wayback is flaky and rate-limited: sequential, tolerate failures
        try:
            wb.fetch_snapshot(s)
        except Exception as e:  # noqa: BLE001
            failed += 1
            print("wayback FAIL", s["ts"], s["file"], str(e)[:80], flush=True)
    print("wayback failed", failed, flush=True)


def fetch_current() -> None:
    nc.fetch_symdir_today()
    nc.fetch_screener()
    nc.fetch_symbol_changes()
    nc.fetch_company_tickers()
    for d in nc.status_days():
        nc.fetch_status_day(d)


def fetch_form25(refresh_current: bool = False) -> None:
    rows = ei.all_rows(refresh_current=refresh_current)
    seen = {}
    for r in rows:
        if r["date_filed"] < "2006-07-01":
            continue  # Nasdaq was not a registered exchange before 2006-07-31; pre-2006 Forms 25 are empty paper stubs
        if r["form_type"].startswith("25-NSE") and r["acc_prefix"] != "1354457":
            continue  # other exchanges' 25-NSE (NYSE 876661, Arca 1143362, Amex 1143313, Cboe 1417835, ...)
        seen.setdefault(r["accession"], r)
    todo = sorted(seen.values(), key=lambda r: r["date_filed"])
    print("form 25 filings to fetch", len(todo), flush=True)

    def go(r):
        try:
            f25.fetch_filing(r["path"], r["accession"])
            return 1
        except Exception as e:  # noqa: BLE001
            print("FAIL", r["accession"], str(e)[:80], flush=True)
            return 0

    _pool(go, todo, label="form25")


def fetch_submissions_and_ftd() -> None:
    events = form25_events.build_events(form25_events.load_filings())
    ciks = {e["cik"] for e in events}
    cte = pipeline._latest_entry("edgar_company_tickers")  # active Nasdaq issuers: their former names reveal renamed tickers
    if cte:
        ciks |= {str(r["cik"]) for r in nc.parse_company_tickers(cte["body"]) if r.get("exchange") == "Nasdaq"}
    ciks = sorted(ciks, key=int)
    print("CIKs", len(ciks), flush=True)

    def go(c):
        try:
            e = ss.fetch(c)
            if e["status"] != 200:
                return 0
            for n in ss.parse(e["body"])["extra_files"]:
                ss.fetch_extra(n)
            return 1
        except Exception as ex:  # noqa: BLE001
            print("FAIL", c, str(ex)[:80], flush=True)
            return 0

    _pool(go, ciks, label="submissions")
    links = ftd.list_files()
    print("ftd files", len(links), flush=True)

    def gf(link):
        try:
            ftd.fetch_file(link)
            return 1
        except Exception as ex:  # noqa: BLE001
            print("FAIL", link, str(ex)[:80], flush=True)
            return 0

    _pool(gf, links, workers=4, label="ftd")
