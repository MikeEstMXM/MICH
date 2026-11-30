"""Empirical probe of Alpaca's free plan (see ../PROBE.md). Every call goes through the cached client, so re-runs are free.

    uv run python -m mich_bars.probe q1_earliest q2_recency ...      (no args = all questions)

Results are written to <data>/reports/alpaca_probe_results.json (one key per question); saved results are kept unless --rerun. Nothing here prints keys.
"""
from __future__ import annotations

import json
import sys
import time
from datetime import date, datetime, timedelta, timezone

import pandas as pd

from . import config
from .client import AlpacaClient, session_date

SOURCE = "alpaca_probe"
BARS = "/v2/stocks/bars"


def results_path():
    d = config.data_dir() / "reports"
    d.mkdir(parents=True, exist_ok=True)
    return d / "alpaca_probe_results.json"


def load_results() -> dict:
    p = results_path()
    return json.loads(p.read_text()) if p.exists() else {}


def save(question: str, data) -> None:
    res = load_results()
    res[question] = data
    results_path().write_text(json.dumps(res, indent=1, default=str))


def new_client() -> AlpacaClient:
    return AlpacaClient(source=SOURCE, cache_errors=True)


def is_flat(b: dict, prev_close: float | None) -> bool:
    """Flat fill (brief): O=H=L=C equal to the previous close, volume 0."""
    return b["v"] == 0 and b["o"] == b["h"] == b["l"] == b["c"] and prev_close is not None and b["c"] == prev_close


def summarize(bars: list[dict]) -> dict:
    """first/last bar, count, gaps, flat-fill and zero-volume info for one symbol's bar list."""
    if not bars:
        return {"n": 0}
    ds = [session_date(b["t"]) for b in bars]
    gaps = [(str(a), str(b)) for a, b in zip(ds, ds[1:]) if (b - a).days > 5][:6]
    flat = [False] + [is_flat(b, p["c"]) for p, b in zip(bars, bars[1:])]
    tail = 0
    for f in reversed(flat):
        if not f:
            break
        tail += 1
    traded = [i for i, b in enumerate(bars) if b["v"] > 0]
    last_traded = str(ds[traded[-1]]) if traded else None
    return {"n": len(bars), "first": str(ds[0]), "last": str(ds[-1]), "last_traded_day": last_traded,
            "first_close": bars[0]["c"], "last_close": bars[-1]["c"], "flat_bars_total": sum(flat), "flat_tail_len": tail,
            "zero_volume_bars": sum(1 for b in bars if b["v"] == 0), "gaps_over_5_days": gaps,
            "last3": [(str(d), b["c"], b["v"]) for d, b in list(zip(ds, bars))[-3:]]}


def one(cl: AlpacaClient, sym: str, start: str, end: str | None = None, **kw) -> dict:
    """Paginated fetch of one symbol with the probe defaults (raw, sip). Returns summary + status; errors become data."""
    p = {"feed": "sip", "adjustment": "raw", **kw}
    try:
        r = cl.get_bars([sym], start, end, **p)
    except Exception as e:  # AlpacaError with status
        return {"error": str(e)[:300], "status": getattr(e, "status", None)}
    return {**summarize(r.bars.get(sym, [])), "pages": r.pages}


# ---------------------------------------------------------------------------------------------------------------
def q1_earliest(cl):
    out = {}
    for sym in ["AAPL", "MSFT", "WFM"]:
        for start in ["1990-01-01", "2010-01-01", "2015-12-01"]:
            r = cl.get_ok(BARS, {"symbols": sym, "timeframe": "1Day", "start": start, "feed": "sip", "adjustment": "raw", "limit": 1})
            b = (r.body["bars"] or {}).get(sym, [])
            out[f"{sym}|start={start}"] = {"first_bar_t": b[0]["t"] if b else None}
    # end before 2016 -> what happens?
    r = cl.get(BARS, {"symbols": "AAPL", "timeframe": "1Day", "start": "2010-01-01", "end": "2015-12-31", "feed": "sip", "adjustment": "raw"})
    out["AAPL|2010-01-01..2015-12-31"] = {"status": r.status, "bars": r.body.get("bars") if r.ok else str(r.body)[:200]}
    # iex earliest
    for sym in ["AAPL", "MSFT", "WFM"]:
        r = cl.get_ok(BARS, {"symbols": sym, "timeframe": "1Day", "start": "1990-01-01", "feed": "iex", "adjustment": "raw", "limit": 1})
        b = (r.body["bars"] or {}).get(sym, [])
        out[f"iex|{sym}|start=1990-01-01"] = {"first_bar_t": b[0]["t"] if b else None}
    # 1Min bar earliest, for context only (no bulk use)
    return out


def q2_recency(cl):
    out = {}
    today = date.today()
    # end=today, end=tomorrow, end omitted, end as full timestamp now, end in the future
    cases = {
        "end omitted": {},
        "end=today": {"end": str(today)},
        "end=yesterday": {"end": str(today - timedelta(days=1))},
        "end=tomorrow": {"end": str(today + timedelta(days=1))},
        "end=now(ISO Z)": {"end": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")},
        "end=now-5min": {"end": (datetime.now(timezone.utc) - timedelta(minutes=5)).strftime("%Y-%m-%dT%H:%M:%SZ")},
        "end=now-20min": {"end": (datetime.now(timezone.utc) - timedelta(minutes=20)).strftime("%Y-%m-%dT%H:%M:%SZ")},
    }
    for name, extra in cases.items():
        for feed in ["sip", "iex"]:
            r = cl.get(BARS, {"symbols": "AAPL", "timeframe": "1Day", "start": str(today - timedelta(days=7)), "feed": feed, "adjustment": "raw", **extra}, refresh=True)
            if r.ok:
                b = (r.body["bars"] or {}).get("AAPL", [])
                out[f"{name}|{feed}"] = {"status": 200, "n": len(b), "last_t": b[-1]["t"] if b else None, "last_v": b[-1]["v"] if b else None}
            else:
                out[f"{name}|{feed}"] = {"status": r.status, "body": str(r.body)[:300]}
    return out


def q2_iex_vs_sip(cl):
    out = {}
    syms = ["AAPL", "WFM", "SHLD", "LK", "XLNX"]
    for feed in ["sip", "iex"]:
        for sym in syms:
            out[f"{sym}|{feed}|2016-01-01..2017-12-31"] = one(cl, sym, "2016-01-01", "2017-12-31", feed=feed)
    a = cl.get_ok(BARS, {"symbols": "AAPL", "timeframe": "1Day", "start": "2016-03-01", "end": "2016-03-12", "feed": "sip", "adjustment": "raw"}).body["bars"].get("AAPL", [])
    b = cl.get_ok(BARS, {"symbols": "AAPL", "timeframe": "1Day", "start": "2016-03-01", "end": "2016-03-12", "feed": "iex", "adjustment": "raw"}).body["bars"].get("AAPL", [])
    out["AAPL 2016-03-01..12 days sip/iex"] = [len(a), len(b)]
    # same recent window both feeds: how different are the numbers?
    a = cl.get_ok(BARS, {"symbols": "AAPL", "timeframe": "1Day", "start": "2024-03-01", "end": "2024-03-12", "feed": "sip", "adjustment": "raw"}).body["bars"]["AAPL"]
    b = cl.get_ok(BARS, {"symbols": "AAPL", "timeframe": "1Day", "start": "2024-03-01", "end": "2024-03-12", "feed": "iex", "adjustment": "raw"}).body["bars"]["AAPL"]
    out["AAPL 2024-03 sample (date, sip_vol, iex_vol, sip_trades, iex_trades, sip_close, iex_close)"] = [(x["t"][:10], x["v"], y["v"], x["n"], y["n"], x["c"], y["c"]) for x, y in zip(a, b)]
    return out


def universe() -> pd.DataFrame:
    return pd.read_parquet(config.data_dir() / "universe" / "universe.parquet")


def q3_assets(cl):
    from collections import Counter
    out, assets = {}, {}
    for st in ["active", "inactive"]:
        r = cl.get_ok("/v2/assets", {"status": st, "asset_class": "us_equity"}, api="trading")
        assets[st] = r.body
        out[f"{st}: count"] = len(r.body)
        out[f"{st}: by exchange"] = dict(Counter(a.get("exchange") for a in r.body).most_common())
        out[f"{st}: tradable"] = dict(Counter(a.get("tradable") for a in r.body))
        out[f"{st}: fields"] = sorted(r.body[0].keys()) if r.body else []
        out[f"{st}: sample"] = r.body[:2]
    u = universe()
    us = u[u.symbol.notna()]
    out["universe rows / with symbol / distinct symbols"] = [len(u), len(us), us.symbol.nunique()]
    act = {a["symbol"] for a in assets["active"]}
    ina = {a["symbol"] for a in assets["inactive"]}
    ina_nasdaq = {a["symbol"] for a in assets["inactive"] if a.get("exchange") == "NASDAQ"}
    out["alpaca active/inactive overlap symbols"] = len(act & ina)
    for label, mask in [("all with symbol", us.symbol.notna()), ("status=active", us.status == "active"), ("status=delisted", us.status == "delisted"),
                        ("delisted & terminal", (us.status == "delisted") & us.terminal_delisting.fillna(False).astype(bool))]:
        syms = set(us[mask].symbol)
        out[f"universe[{label}]: symbols / in alpaca active / in alpaca inactive / in either / in neither"] = [
            len(syms), len(syms & act), len(syms & ina), len(syms & (act | ina)), len(syms - act - ina)]
    out["WFM in active / inactive"] = ["WFM" in act, "WFM" in ina]
    out["other known-delisted in active/inactive"] = {s: [s in act, s in ina] for s in ["SHLD", "LK", "XLNX", "FB", "META", "TWTR", "ATVI"]}
    out["inactive NASDAQ count / of which in universe"] = [len(ina_nasdaq), len(ina_nasdaq & set(us.symbol))]
    out["alpaca active symbols not in universe (any status)"] = len(act - set(us.symbol))
    out["alpaca active NASDAQ symbols not in universe"] = len({a["symbol"] for a in assets["active"] if a["exchange"] == "NASDAQ"} - set(us.symbol))
    return out


LAST_FULL_SESSION = "2026-11-27"  # fixed so reruns hit the cache (end=today is rejected for SIP, see q2)


def pick_delisted(u: pd.DataFrame, seed: int = 7) -> pd.DataFrame:
    """8 terminal common-stock delistings across 2008-2025, mixed reasons, pre- and post-2016. Deterministic."""
    import random
    d = u[(u.status == "delisted") & u.terminal_delisting.fillna(False).astype(bool) & u.symbol.notna() & u.delist_date.notna()
          & (u.security_type == "common") & (u.confidence >= 0.85) & (u.symbol.str.len() <= 4)].copy()
    d["y"] = pd.to_datetime(d.delist_date).dt.year
    wanted = [(2009, "merger"), (2012, "bankruptcy"), (2014, "moved_otc"), (2017, "bankruptcy"), (2019, "moved_otc"),
              (2021, "merger"), (2023, "bankruptcy"), (2025, "moved_otc")]
    rng, rows = random.Random(seed), []
    for y, reason in wanted:
        pool = d[(d.y == y) & (d.delist_reason == reason)].sort_values("security_id")
        rows.append(pool.iloc[rng.randrange(len(pool))])
    return pd.DataFrame(rows)


def q4_delisted(cl):
    u = universe()
    out = {"named": {}, "picked": {}, "reuse_and_rename": {}}
    named = {"WFM": "2017-08-25 expected", "SHLD": "Sears -> 2018-11", "LK": "2020", "XLNX": "2022-02"}
    for sym, note in named.items():
        row = u[(u.symbol == sym)].iloc[0]
        out["named"][sym] = {"note": note, "universe_delist_date": str(row.delist_date), **one(cl, sym, "2016-01-01", LAST_FULL_SESSION)}
    for _, row in pick_delisted(u).iterrows():
        out["picked"][row.symbol] = {"security_id": row.security_id, "name": row["name"], "reason": row.delist_reason,
                                     "universe_delist_date": str(row.delist_date), **one(cl, row.symbol, "2016-01-01", LAST_FULL_SESSION)}
    # ticker reuse / renames
    rr = out["reuse_and_rename"]
    for sym, asof in [("SHLD", None), ("SHLD", "2017-01-03"), ("SHLD", "2021-01-04"), ("FB", None), ("FB", "2016-06-01"), ("FB", "2021-06-01"),
                      ("META", None), ("META", "2022-06-01")]:
        rr[f"{sym}|asof={asof}"] = one(cl, sym, "2016-01-01", LAST_FULL_SESSION, asof=asof)
    return out


def q4b_reuse(cl):
    """Tickers the universe says belong to >1 company: what does Alpaca return with no asof vs asof inside each era?"""
    u = universe()
    us = u[u.symbol.notna()]
    out = {"symbols with >=2 universe rows and >=2 CIKs / rows involved": None}
    multi = [s for s, d in us.groupby("symbol") if len(d) >= 2 and d.cik.nunique() >= 2]
    out["symbols with >=2 universe rows and >=2 CIKs / rows involved"] = [len(multi), int(us.symbol.isin(multi).sum()), len(us)]
    for sym in ["ACET", "AKTS", "ALF", "AACI", "BBBY"]:
        eras = us[us.symbol == sym].sort_values("list_date")
        e = {"eras": [(r.name[:28], r.list_date, str(r.delist_date)) for r in eras.itertuples()]}
        e["asof=None"] = one(cl, sym, "2016-01-01", LAST_FULL_SESSION)
        for r in eras.itertuples():
            ld = pd.Timestamp(r.list_date)
            dd = pd.Timestamp(r.delist_date) if pd.notna(r.delist_date) else pd.Timestamp(LAST_FULL_SESSION)
            mid = (ld + (dd - ld) / 2)
            mid = max(mid, pd.Timestamp("2016-01-04"))
            e[f"asof={mid.date()} (mid of {r.name[:20]} era)"] = one(cl, sym, "2016-01-01", LAST_FULL_SESSION, asof=str(mid.date()))
        out[sym] = e
    return out


def q5_batching(cl):
    u = universe()
    pool = sorted(u[(u.status == "active") & (u.security_type == "common") & u.symbol.notna() & ~u.symbol.str.contains(r"[.\-]", regex=True)].symbol.unique())
    out = {"pool": len(pool), "batches": {}}
    start, end = "2023-01-01", "2023-12-31"
    off = 0
    pool_all = sorted(u[u.symbol.notna() & u.symbol.str.fullmatch(r"[A-Z]{1,5}")].symbol.unique())[::-1]  # Z..A, disjoint from `pool` start
    for n in [1, 10, 50, 100, 200, 500, 1000, 2000, 3000, 5000, 8000]:
        if n <= 1000:
            syms = pool[off:off + n]
            off += n
        else:
            syms = pool_all[:n]
        t0 = time.time()
        try:
            r = cl.get_bars(syms, start, end)
            dt = time.time() - t0
            first = cl.cache.read(SOURCE, __import__("mich_bars.client", fromlist=["x"]).request_key("GET", "data:" + BARS, {"symbols": ",".join(syms), "timeframe": "1Day", "start": start, "end": end, "feed": "sip", "adjustment": "raw", "limit": 10000}))
            out["batches"][n] = {"symbols_requested": len(syms), "symbols_with_bars": len(r.bars), "bars": r.n_bars, "pages": r.pages,
                                 "symbols_per_page": r.symbols_per_page, "wall_s": round(dt, 2), "server_s_sum": round(r.elapsed_s, 2),
                                 "url_chars_symbols_param": len(",".join(syms)), "first_page_bars": sum(len(v) for v in first["body"]["bars"].values()) if first else None}
        except Exception as e:
            out["batches"][n] = {"error": str(e)[:300], "status": getattr(e, "status", None), "url_chars_symbols_param": len(",".join(syms))}
    # page behaviour: is a symbol ever split across pages? is pagination by total bars?
    syms = pool[:200]
    pages = []
    token = None
    while True:
        r = cl.get_ok(BARS, {"symbols": ",".join(syms), "timeframe": "1Day", "start": start, "end": end, "feed": "sip", "adjustment": "raw", "limit": 10000, "page_token": token})
        b = r.body["bars"]
        keys = list(b)
        pages.append({"bars": sum(map(len, b.values())), "first_sym": keys[0], "last_sym": keys[-1], "last_sym_bars": len(b[keys[-1]]), "alphabetical": keys == sorted(keys)})
        token = r.body.get("next_page_token")
        if not token:
            break
    out["200 symbols page structure"] = pages
    # limit parameter bounds
    for lim in [1, 1000, 10000, 10001, 50000]:
        r = cl.get(BARS, {"symbols": ",".join(pool[:50]), "timeframe": "1Day", "start": start, "end": end, "feed": "sip", "adjustment": "raw", "limit": lim})
        out[f"limit={lim}"] = {"status": r.status, "bars_on_page": sum(map(len, (r.body.get("bars") or {}).values())) if r.ok else str(r.body)[:200], "has_next": bool(r.body.get("next_page_token")) if r.ok else None}
    return out


def q5b_rate_limit(cl):
    """Deliberately exceed 200 calls/min with 1-bar requests (no limiter, no retry) to see the 429 behaviour. Not cached."""
    import requests
    url = cl.bases["data"] + BARS
    t0 = time.time()
    log, first429, consec = [], None, 0
    for i in range(1, 331):
        r = cl._session.get(url, params={"symbols": "AAPL", "timeframe": "1Day", "start": "2024-01-02", "feed": "sip", "limit": 1}, headers=cl._headers, timeout=30)
        t = time.time() - t0
        h = {k.lower(): v for k, v in r.headers.items() if k.lower() in ("x-ratelimit-limit", "x-ratelimit-remaining", "x-ratelimit-reset", "retry-after")}
        log.append((i, r.status_code, round(t, 2), h.get("x-ratelimit-remaining"), h.get("retry-after")))
        if r.status_code == 429:
            first429 = first429 or {"call_no": i, "t_s": round(t, 2), "headers": h, "body": r.text[:200]}
            consec += 1
            if consec >= 3:
                break
        else:
            consec = 0
    out = {"calls_made": len(log), "elapsed_s": round(time.time() - t0, 1), "first_429": first429,
           "ok_before_first_429": (first429["call_no"] - 1) if first429 else len(log), "sample_every_25": [x for x in log if x[0] % 25 == 0 or x[1] == 429][:20]}
    # recovery: poll once a second until a 200 comes back
    if first429:
        t1 = time.time()
        while time.time() - t1 < 90:
            r = cl._session.get(url, params={"symbols": "AAPL", "timeframe": "1Day", "start": "2024-01-02", "feed": "sip", "limit": 1}, headers=cl._headers, timeout=30)
            if r.status_code == 200:
                out["recovered_after_s"] = round(time.time() - t1, 1)
                break
            time.sleep(1)
    return out


def bars_of(cl, sym, start, end, **kw):
    return cl.get_bars([sym], start, end, **{"feed": "sip", **kw}).bars.get(sym, [])


def q6_adjustments(cl):
    out = {}
    for sym, start, end in [("NVDA", "2024-06-05", "2024-06-13"), ("AAPL", "2020-08-26", "2020-09-03")]:
        tab = {}
        for adj in ["raw", "split", "dividend", "all"]:
            for b in bars_of(cl, sym, start, end, adjustment=adj):
                tab.setdefault(str(session_date(b["t"])), {})[adj] = (b["c"], b["v"])
        out[f"{sym} split window: date -> adjustment -> (close, volume)"] = tab
    # dividend: AAPL ex-div 2024-11-08 ($0.25)
    tab = {}
    for adj in ["raw", "split", "dividend", "all"]:
        for b in bars_of(cl, "AAPL", "2024-11-04", "2024-11-12", adjustment=adj):
            tab.setdefault(str(session_date(b["t"])), {})[adj] = b["c"]
    out["AAPL dividend window (ex-div 2024-11-08, $0.25): date -> adjustment -> close"] = tab
    # factor from raw vs all over a long window: steps at split dates?
    raw = {str(session_date(b["t"])): b for b in bars_of(cl, "NVDA", "2016-01-01", LAST_FULL_SESSION, adjustment="raw")}
    al = {str(session_date(b["t"])): b for b in bars_of(cl, "NVDA", "2016-01-01", LAST_FULL_SESSION, adjustment="all")}
    sp = {str(session_date(b["t"])): b for b in bars_of(cl, "NVDA", "2016-01-01", LAST_FULL_SESSION, adjustment="split")}
    fac = {d: al[d]["c"] / raw[d]["c"] for d in raw if d in al}
    steps, prev = [], None
    ds = sorted(fac)
    for d in ds:
        if prev is not None and abs(fac[d] / fac[prev] - 1) > 0.02:
            steps.append((d, round(fac[prev], 5), round(fac[d], 5)))
        prev = d
    out["NVDA all/raw close ratio: first, last, steps >2%"] = [round(fac[ds[0]], 6), round(fac[ds[-1]], 6), steps]
    sfac = {d: sp[d]["c"] / raw[d]["c"] for d in raw if d in sp}
    out["NVDA split/raw ratio: first, last"] = [round(sfac[ds[0]], 6), round(sfac[ds[-1]], 6)]
    out["NVDA volume raw/all/split on 2024-06-07 and 2024-06-10"] = {d: [raw[d]["v"], al[d]["v"], sp[d]["v"]] for d in ["2024-06-07", "2024-06-10"]}
    out["NVDA same days in raw and all: n"] = [len(raw), len(al), len(sp)]
    # corporate actions endpoint on the free plan?
    for typ in ["forward_split", "cash_dividend"]:
        r = cl.get("/v1/corporate-actions", {"symbols": "NVDA", "types": typ, "start": "2016-01-01", "end": "2026-11-27"})
        out[f"/v1/corporate-actions types={typ}"] = {"status": r.status, "body": (json.dumps(r.body)[:500])}
    return out


def q7_symbols(cl):
    out = {}

    def probe(label, syms, **kw):
        r = cl.get(BARS, {"symbols": ",".join(syms), "timeframe": "1Day", "start": "2024-06-03", "end": "2024-06-14", "feed": "sip", "adjustment": "raw", **kw})
        if r.ok:
            out[label] = {"status": 200, "returned": {k: len(v) for k, v in (r.body["bars"] or {}).items()}, "missing_from_response": [s for s in syms if s not in (r.body["bars"] or {})]}
        else:
            out[label] = {"status": r.status, "body": str(r.body)[:200]}

    probe("AAPL + NOSUCH (valid shape, never existed)", ["AAPL", "NOSUCHSYM"])
    probe("AAPL + ZXZZ (unlisted test shape)", ["AAPL", "ZXZZ"])
    probe("AAPL + ZXZ~ (Nasdaq test symbol with ~)", ["AAPL", "ZXZ~"])
    probe("AAPL + empty element 'AAPL,,MSFT'", ["AAPL", "", "MSFT"])
    probe("lowercase aapl,msft", ["aapl", "msft"])
    probe("AAPL + delisted-before-2016 (DPTR)", ["AAPL", "DPTR"])
    probe("class shares: BRK.B BRK-B BRKB BRK/B (one at a time below)", ["AAPL"])
    for s in ["BRK.B", "BRK-B", "BRKB", "BRK/B", "BF.B", "BF-B", "BF/B"]:
        probe(f"single {s}", [s])
    # Nasdaq-style SPAC suffixes (what the universe uses) vs dotted
    for s in ["AACIW", "AACI.WS", "AACIU", "AACI.U", "AACPR", "AACP.RT", "ACGLO", "ACGL.PRO", "ACGL-PO"]:
        probe(f"single {s}", [s], start="2024-06-03")
    # the full 2025-2026 window for a few warrants/units/rights to see if they carry real bars
    for s in ["AACIW", "AACIU", "AACPR"]:
        r = cl.get(BARS, {"symbols": s, "timeframe": "1Day", "start": "2025-01-01", "end": "2026-11-27", "feed": "sip", "adjustment": "raw", "limit": 10000})
        b = (r.body.get("bars") or {}).get(s, []) if r.ok else []
        out[f"{s} 2025-01..2026-11"] = {"status": r.status, **summarize(b)} if b else {"status": r.status, "n": 0}
    # symbols with invalid characters found in the universe
    u = universe()
    bad = u[u.symbol.notna() & ~u.symbol.str.fullmatch(r"[A-Z]{1,5}")].symbol.tolist()
    out["universe symbols not matching [A-Z]{1,5}: count, list"] = [len(bad), bad]
    for s in bad:
        r = cl.get(BARS, {"symbols": s, "timeframe": "1Day", "start": "2016-01-01", "end": "2026-11-27", "feed": "sip", "adjustment": "raw"})
        out[f"universe odd symbol {s}"] = {"status": r.status, "msg": (str(r.body)[:120] if not r.ok else {k: len(v) for k, v in (r.body["bars"] or {}).items()})}
    return out


def q8_timestamps(cl):
    from collections import Counter
    out = {}
    bars = bars_of(cl, "AAPL", "2016-01-01", LAST_FULL_SESSION)
    out["AAPL bars"] = len(bars)
    out["time-of-day (UTC) counts"] = dict(Counter(b["t"][11:] for b in bars))
    # DST check: 04:00Z <=> EDT (Mar-Nov), 05:00Z <=> EST
    bad = [b["t"] for b in bars if (b["t"][11:16] == "04:00") != bool(__import__("datetime").datetime.fromisoformat(b["t"].replace("Z", "+00:00")).astimezone(__import__("mich_bars.client", fromlist=["NY"]).NY).dst())]
    out["bars whose UTC hour disagrees with NY DST"] = len(bad)
    out["session_date(t) at NY midnight == t[:10] for every bar"] = all(str(session_date(b["t"])) == b["t"][:10] for b in bars)
    cal = cl.get_ok("/v2/calendar", {"start": "2016-01-01", "end": "2026-12-31"}, api="trading").body
    cal_days = {c["date"]: c for c in cal}
    have = {str(session_date(b["t"])) for b in bars}
    upto = [d for d in cal_days if d <= LAST_FULL_SESSION]
    out["calendar: sessions 2016-01-01..2026-12-31 / <= last full session / first / last"] = [len(cal), len(upto), cal[0]["date"], cal[-1]["date"]]
    out["calendar entry sample"] = cal[0]
    out["AAPL bars not on a calendar session"] = sorted(have - set(cal_days))
    out["calendar sessions (<= last full) with no AAPL bar"] = sorted(set(upto) - have)
    early = [c["date"] for c in cal if c["close"] != "16:00"]
    out["early-close sessions in calendar: n, sample"] = [len(early), early[:5]]
    out["AAPL bar on early-close days"] = sum(1 for d in early if d in have)
    # bars on 1Day with start/end as dates: is `end` inclusive?
    r = bars_of(cl, "AAPL", "2024-06-03", "2024-06-05")
    out["end=2024-06-05 inclusive? last bar"] = str(session_date(r[-1]["t"]))
    r = bars_of(cl, "AAPL", "2024-06-04", "2024-06-05")
    out["start=2024-06-04 inclusive? first bar"] = str(session_date(r[0]["t"]))
    return out


def corp_actions(cl, sym: str, typ: str) -> list[dict]:
    """All pages of /v1/corporate-actions for one symbol and type."""
    out, token = [], None
    while True:
        r = cl.get_ok("/v1/corporate-actions", {"symbols": sym, "types": typ, "start": "2016-01-01", "end": LAST_FULL_SESSION, "limit": 1000, "page_token": token})
        for lst in r.body["corporate_actions"].values():
            out.extend(lst)
        token = r.body.get("next_page_token")
        if not token:
            return out


def rebuild_adjusted(raw: list[dict], splits: list[dict], divs: list[dict]) -> dict[str, float]:
    """Standard back-adjustment: close * prod(old/new for later splits) * prod(1 - div/prev_raw_close for later dividends)."""
    days = [str(session_date(b["t"])) for b in raw]
    close = {d: b["c"] for d, b in zip(days, raw)}
    events = [(sp["ex_date"], sp["old_rate"] / sp["new_rate"], None) for sp in splits] + [(dv["ex_date"], None, dv["rate"]) for dv in divs]
    fac = {d: 1.0 for d in days}
    for ex, split_f, div in events:
        prev = [d for d in days if d < ex]
        if not prev:
            continue
        f = split_f if split_f is not None else 1 - div / close[prev[-1]]
        for d in prev:
            fac[d] *= f
    return {d: close[d] * fac[d] for d in days}


def q6b_rebuild(cl):
    out = {}
    for sym in ["AAPL", "NVDA", "WFM"]:
        raw = bars_of(cl, sym, "2016-01-01", LAST_FULL_SESSION, adjustment="raw")
        al = {str(session_date(b["t"])): b["c"] for b in bars_of(cl, sym, "2016-01-01", LAST_FULL_SESSION, adjustment="all")}
        splits = corp_actions(cl, sym, "forward_split") + corp_actions(cl, sym, "reverse_split")
        for sp in splits:
            sp.setdefault("old_rate", 1)
            sp.setdefault("new_rate", 1)
        divs = corp_actions(cl, sym, "cash_dividend")
        mine = rebuild_adjusted(raw, splits, divs)
        rel = sorted((abs(mine[d] / al[d] - 1), d) for d in mine if d in al)
        out[sym] = {"splits": [(x["ex_date"], x["new_rate"], x["old_rate"]) for x in splits], "dividends": len(divs), "bars": len(mine),
                    "max_rel_diff_vs_all": [round(rel[-1][0], 6), rel[-1][1]], "median_rel_diff": round(rel[len(rel) // 2][0], 7),
                    "share_within_0.1%": round(sum(1 for r, _ in rel if r < 0.001) / len(rel), 4), "share_within_0.5%": round(sum(1 for r, _ in rel if r < 0.005) / len(rel), 4)}
    return out


def q5c_sustained(cl):
    """~150 s of continuous calls through the client's limiter (150/min) on 4 threads (threads finish their last call after the
    deadline; the recorded run took 180 s): any 429s? what rate is achieved?"""
    from concurrent.futures import ThreadPoolExecutor
    from itertools import count
    ctr = count()
    deadline = time.time() + 150
    stats0 = dict(cl.stats)
    start_ends = [str(d.date()) for d in pd.bdate_range("2023-01-03", periods=400)]

    def work(_):
        n = 0
        while time.time() < deadline:
            i = next(ctr)
            cl.get(BARS, {"symbols": "AAPL,MSFT", "timeframe": "1Day", "start": "2022-01-03", "end": start_ends[i % len(start_ends)], "feed": "sip", "adjustment": "raw", "limit": 1000, "asof": f"2022-01-{3 + (i // len(start_ends)):02d}"})
            n += 1
        return n

    t0 = time.time()
    with ThreadPoolExecutor(4) as ex:
        done = sum(ex.map(work, range(4)))
    el = time.time() - t0
    return {"seconds": round(el, 1), "calls": done, "calls_per_min": round(done / el * 60, 1), "429s": cl.stats["429"] - stats0["429"],
            "network_calls": cl.stats["network_calls"] - stats0["network_calls"], "retries": cl.stats["retries"] - stats0["retries"]}


def q10_sample_pull(cl):
    """Real sample of the bulk pull: 1,000 random universe symbols (valid shape, not test), 2016-01-04..last full session, raw, batches of 200.
    Gives bars/symbol, share of symbols with any bar by universe status, calls per symbol -> extrapolation to the full universe."""
    u = universe()
    ok = u[u.symbol.notna() & u.symbol.str.fullmatch(r"[A-Z]{1,5}") & (u.security_type != "test")]
    syms = sorted(ok.symbol.unique())
    import random
    sample = random.Random(11).sample(syms, 1000)
    t0 = time.time()
    got, calls, pages = {}, 0, 0
    for i in range(0, len(sample), 200):
        r = cl.get_bars(sample[i:i + 200], "2016-01-04", LAST_FULL_SESSION)
        got.update(r.bars)
        pages += r.pages
    el = time.time() - t0
    nb = sum(len(v) for v in got.values())
    # per-symbol status: a symbol can have several universe rows; use "any active row" / "all rows delisted"
    st = ok.groupby("symbol").status.agg(lambda x: "active" if (x == "active").any() else "delisted")
    term = ok.groupby("symbol").apply(lambda d: bool(d.terminal_delisting.fillna(False).any()) and not (d.status == "active").any(), include_groups=False)
    dd = pd.to_datetime(ok[ok.status == "delisted"].groupby("symbol").delist_date.max())
    rows = []
    for sym in sample:
        rows.append((sym, st[sym], bool(term[sym]), str(dd.get(sym, pd.NaT))[:4], len(got.get(sym, []))))
    df = pd.DataFrame(rows, columns=["symbol", "status", "terminal", "delist_year", "n_bars"])
    out = {"sample_symbols": len(sample), "symbols_with_bars": int((df.n_bars > 0).sum()), "bars": nb, "pages": pages, "wall_s": round(el, 1),
           "bars_per_symbol_with_bars": round(nb / max(1, (df.n_bars > 0).sum()), 1), "bars_per_sampled_symbol": round(nb / len(sample), 1),
           "pages_per_symbol": round(pages / len(sample), 4), "universe_distinct_symbols_eligible": len(syms)}
    out["by status: n, with bars"] = {k: [int(len(g)), int((g.n_bars > 0).sum())] for k, g in df.groupby("status")}
    out["terminal delisted by delist year: n, with bars"] = {k: [int(len(g)), int((g.n_bars > 0).sum())] for k, g in df[(df.status == "delisted") & df.terminal].groupby("delist_year")}
    out["extrapolated_total_bars"] = int(out["bars_per_sampled_symbol"] * len(syms))
    out["extrapolated_pages_raw_one_adjustment"] = int(out["pages_per_symbol"] * len(syms))
    return out


def q9_calendar(cl):
    from .sessions import get_calendar
    df = get_calendar(cl)
    return {"sessions": len(df), "first": df.date.iloc[0], "last": df.date.iloc[-1], "early_closes": int(df.early_close.sum()),
            "sessions_through_last_full_session": int((df.date <= LAST_FULL_SESSION).sum()), "saved_to": str(config.bars_dir() / "calendar.parquet")}


def q10b_live_timing(cl):
    """Re-fetch the q10 sample from the live API (refresh=True, not read from cache) to measure real time per page, and check
    whether a symbol is cut across two pages (pages are cut at 10,000 bars, not at symbol boundaries)."""
    import random
    u = universe()
    ok = u[u.symbol.notna() & u.symbol.str.fullmatch(r"[A-Z]{1,5}") & (u.security_type != "test")]
    sample = random.Random(11).sample(sorted(ok.symbol.unique()), 1000)
    pages, split_symbols, t0 = [], 0, time.time()
    for i in range(0, 1000, 200):
        token, prev_keys = None, set()
        while True:
            t1 = time.time()
            r = cl.get_ok(BARS, {"symbols": ",".join(sample[i:i + 200]), "timeframe": "1Day", "start": "2016-01-04", "end": LAST_FULL_SESSION,
                                 "feed": "sip", "adjustment": "raw", "limit": 10000, "page_token": token}, refresh=True)
            b = r.body["bars"] or {}
            split_symbols += len(prev_keys & set(b))
            prev_keys = set(b)
            pages.append((round(time.time() - t1, 3), sum(map(len, b.values())), len(b)))
            token = r.body.get("next_page_token")
            if not token:
                break
    el = time.time() - t0
    full = [p for p in pages if p[1] == 10000]
    return {"pages": len(pages), "wall_s": round(el, 1), "wall_s_per_page_mean": round(el / len(pages), 3),
            "full_pages": len(full), "full_page_wall_s_mean": round(sum(p[0] for p in full) / len(full), 3),
            "symbols_per_full_page_mean": round(sum(p[2] for p in full) / len(full), 2),
            "symbols_that_continue_from_previous_page": split_symbols, "calls_per_min_single_thread_no_limiter_wait": round(len(pages) / el * 60, 1)}


# these two hammer the API for minutes and are not cached, so they only run when named explicitly
LIVE_ONLY = {"q5b_rate_limit", "q5c_sustained", "q10b_live_timing"}

ALL = [q1_earliest, q2_recency, q2_iex_vs_sip, q3_assets, q4_delisted, q4b_reuse, q5_batching, q5b_rate_limit, q5c_sustained, q6_adjustments, q6b_rebuild, q7_symbols, q8_timestamps, q9_calendar, q10_sample_pull, q10b_live_timing]


def main(argv=None):
    argv = argv if argv is not None else sys.argv[1:]
    rerun = "--rerun" in argv
    argv = [a for a in argv if a != "--rerun"]
    cl = new_client()
    saved = load_results()
    for fn in ALL:
        if (argv and fn.__name__ not in argv) or (not argv and fn.__name__ in LIVE_ONLY):
            continue
        if fn.__name__ in saved and not rerun:
            print(f"== {fn.__name__}: saved result kept (--rerun recomputes from the cache; its wall times would then be meaningless)")
            continue
        t0 = time.time()
        data = fn(cl)
        save(fn.__name__, data)
        print(f"== {fn.__name__} ({time.time() - t0:.1f}s) calls={cl.stats}")
        print(json.dumps(data, indent=1, default=str)[:6000])


if __name__ == "__main__":
    main()
