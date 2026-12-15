"""OptionsDX end-of-day option chains -> citronix's per-session parquet files (the layout the worker reads: `<root>/<SYMBOL>/<YYYY-MM-DD>.parquet`).

    cd worker && PYTHONPATH=vendor/citronix uv run --no-project --python 3.12 --with pandas --with pyarrow --with numpy --with exchange_calendars \\
        python scripts/ingest_optionsdx.py ingest --symbol QQQ --archives ~/data/mich/options-raw/optionsdx/QQQ --out ~/data/mich/options
    ... same command with `report` instead of `ingest` rewrites docs/qqq-data-quality.md from what `ingest` wrote.

Needs `7z` on the PATH (the vendor ships .7z archives holding monthly .txt files: 144 files in 20 archives for QQQ 2012-2023) and `worker/vendor/citronix`
(run `worker/build.sh --vendor`). Safe by construction: everything is built under `<out>/.stage-<SYMBOL>` first, checked, and only then renamed into place; an
existing `<out>/<SYMBOL>/` is replaced only with `--replace` (and kept as `<SYMBOL>.prev`, which must not exist); an empty result, or one with fewer sessions than
the folder it would replace, is refused (`--allow-shrink`). The per-day table goes to `--days-csv` (default `<work>/<symbol>-ingest-days.csv`; the committed copy
is `docs/qqq-ingest-days.csv`, pass it to refresh the report).

What is reused and what is ours
  citronix's `KaggleSPYIngestor` (the code that produced the SPY set, at the pinned commit in worker/vendor) does the conversion proper: one call row and
  one put row per strike line, OCC symbol, the schema and dtypes, `mid`, volume/open-interest/IV/greeks defaults, and the quote filter (a side with
  ask <= 0 or ask < bid is quarantined, not written). It is called unedited.
  This script adds, before it: reading the vendor's text format, and the session rule below; and after it: a check that what was written is what was
  expected. Everything is counted per day (docs/qqq-ingest-days.csv) so the quality report is a table, not a claim.

The rules (the same list is printed in the report)
  R1  A quote date that is not an NYSE session is dropped whole. (The vendor includes snapshots for days the exchange was closed: 2012-10-29/30 Sandy,
      2018-12-05, nine holidays in 2022. Their chains are stale copies; keeping them would add trading days that did not exist.)
  R2  Rows with a strike <= 0 or an underlying price <= 0 are dropped. Duplicate (date, expiry, strike) rows are dropped, first kept.
  R3  A call or put side is written only if ask > 0 and ask >= bid (citronix's rule). Missing quotes, zero asks and crossed quotes are therefore
      not written; a one-sided market (bid 0, ask > 0) is kept, as in the SPY set.
  R4  Implied volatility and greeks the vendor left empty are filled with citronix's defaults (IV 0.20, delta +-0.50, others 0), as in the SPY set. Vendor IVs <= 0
      are kept as given (the SPY set has them too; the composer's volatility condition ignores IV <= 0). The report counts every fill.
  R5  Nothing is invented otherwise: no chain is created for a missing day, no price is interpolated.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent          # worker/
REPO = HERE.parent
sys.path[:0] = [str(HERE / "vendor" / "citronix")]

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402

FIRST, LAST = "2012-01-01", "2023-12-31"

TEXT_COLUMNS = {"QUOTE_READTIME", "QUOTE_DATE", "EXPIRE_DATE", "C_SIZE", "P_SIZE"}
OCC = re.compile(r"^[A-Z]{1,5}\d{6}[CP]\d{8}$")
EXPECTED_TYPES = {"snapshot_timestamp": "timestamp[ns, tz=UTC]", "underlying_symbol": "string", "underlying_price": "double", "occ_symbol": "string",
                  "expiration_date": "string", "strike": "double", "option_type": "string", "bid": "double", "ask": "double", "volume": "int64",
                  "implied_volatility": "double", "delta": "double", "gamma": "double", "theta": "double", "vega": "double", "last": "double",
                  "available_at": "timestamp[ns, tz=UTC]", "open_interest": "int64", "mid": "double", "quoted": "bool"}   # = the SPY files' schema, in order
EXPECTED_SCHEMA = ["snapshot_timestamp", "underlying_symbol", "underlying_price", "occ_symbol", "expiration_date", "strike", "option_type", "bid", "ask",
                   "volume", "implied_volatility", "delta", "gamma", "theta", "vega", "last", "available_at", "open_interest", "mid", "quoted"]


# ---- the rules, as pure functions over a month of raw rows ---------------------------------------------------------------------------------

def read_month(path: Path) -> pd.DataFrame:
    """One vendor monthly text file -> typed frame (vendor column names without brackets; empty fields are NaN)."""
    df = pd.read_csv(path, skipinitialspace=True, low_memory=False)
    df.columns = [c.strip().strip("[]") for c in df.columns]
    for c in df.columns:
        if c not in TEXT_COLUMNS:
            df[c] = pd.to_numeric(df[c], errors="coerce")
    for c in ("QUOTE_DATE", "EXPIRE_DATE"):
        df[c] = df[c].astype(str).str.strip()
    return df


def nyse_sessions(first: str = FIRST, last: str = LAST) -> set[str]:
    import exchange_calendars
    return set(exchange_calendars.get_calendar("XNYS").sessions_in_range(first, last).strftime("%Y-%m-%d"))


def side_masks(df: pd.DataFrame, s: str) -> dict[str, pd.Series]:
    """Per-row booleans for one side (s = 'C' or 'P') that the rules and the report both use."""
    b, a = df[f"{s}_BID"], df[f"{s}_ASK"]
    nan = b.isna() | a.isna()
    bid, ask = b.fillna(0).clip(lower=0), a.fillna(0).clip(lower=0)        # citronix: NaN -> 0, negative -> 0
    crossed = (ask > 0) & (ask < bid)
    zero_ask = ask <= 0
    return {"nan": nan, "crossed": crossed, "zero_ask": zero_ask & ~nan, "valid": (ask >= bid) & (ask > 0),
            "one_sided": (ask > 0) & (bid <= 0) & (ask >= bid)}


def clean_month(df: pd.DataFrame, sessions: set[str]) -> tuple[pd.DataFrame, list[dict]]:
    """Apply R1-R2 and count R3-R4 per quote date. -> (rows to hand to the citronix ingestor, one stats dict per quote date in the file)."""
    stats: list[dict] = []
    df = df.copy()
    base_ok = (df["STRIKE"] > 0) & (df["UNDERLYING_LAST"] > 0)
    dup = df.duplicated(["QUOTE_DATE", "EXPIRE_DATE", "STRIKE"], keep="first")
    keep = base_ok & ~dup
    for day, g in df.groupby("QUOTE_DATE", sort=True):
        row = {"date": day, "raw_rows": len(g), "session": day in sessions, "spot": float(g["UNDERLYING_LAST"].iloc[0]),
               "spots": int(g["UNDERLYING_LAST"].nunique()), "expiries": int(g["EXPIRE_DATE"].nunique()),
               "bad_strike_or_spot": int((~base_ok.loc[g.index]).sum()), "duplicates": int((dup & base_ok).loc[g.index].sum())}
        k = g[keep.loc[g.index]]
        for s, name in (("C", "call"), ("P", "put")):
            m = side_masks(k, s)
            row.update({f"{name}_quotes": len(k), f"{name}_nan": int(m["nan"].sum()), f"{name}_zero_ask": int(m["zero_ask"].sum()),
                        f"{name}_crossed": int(m["crossed"].sum()), f"{name}_written": int(m["valid"].sum()), f"{name}_one_sided": int((m["one_sided"] & m["valid"]).sum())})
            v = k[m["valid"]]
            iv, dl = v[f"{s}_IV"], v[f"{s}_DELTA"]
            row.update({f"{name}_iv_filled": int(iv.isna().sum()), f"{name}_iv_nonpos": int((iv <= 0).sum()),
                        f"{name}_delta_filled": int(dl.isna().sum()), f"{name}_greeks_filled": int(v[f"{s}_GAMMA"].isna().sum())})
        # the per-side counts say what the rules do to the day's rows; `written` is what reached the files (nothing for a day that is not a session)
        row["written"] = row["call_written"] + row["put_written"] if row["session"] else 0
        stats.append(row)
    return df[keep & df["QUOTE_DATE"].isin(sessions)], stats


# ---- the run -------------------------------------------------------------------------------------------------------------------------------

def unpack(archive: Path, dest: Path) -> list[Path]:
    dest.mkdir(parents=True, exist_ok=True)
    subprocess.run(["7z", "x", "-y", f"-o{dest}", str(archive)], check=True, stdout=subprocess.DEVNULL)
    files = sorted(dest.rglob("*.txt"))
    if not files:
        raise SystemExit(f"{archive.name} holds no .txt file")
    return files


def ingest(symbol: str, archives: Path, out: Path, work: Path, replace: bool, allow_shrink: bool, days_csv: Path, first: str = FIRST, last: str = LAST) -> None:
    from options_backtester.data.ingest_kaggle_spy import KaggleSPYIngestor
    final, prev = out / symbol, out / f"{symbol}.prev"
    have = len(list(final.glob("*.parquet"))) if final.is_dir() else 0
    if final.exists() and any(final.iterdir()) and not replace:
        raise SystemExit(f"{final} is not empty: pass --replace to rebuild it (the old folder is kept as {symbol}.prev)")
    if replace and have and prev.exists():
        raise SystemExit(f"{prev} already exists: remove it (or move it away) first, it is the only copy before the one being replaced")
    arcs = sorted(archives.glob("*.7z"))
    if not arcs:
        raise SystemExit(f"no .7z archive in {archives}")
    out.mkdir(parents=True, exist_ok=True)
    stage_root = out / f".stage-{symbol}"            # inside <out>: the final rename is on one filesystem
    shutil.rmtree(stage_root, ignore_errors=True)
    sessions = nyse_sessions(first, last)
    ing = KaggleSPYIngestor(output_dir=str(stage_root), symbol=symbol, quarantine_dir=work / "quarantine" / symbol)
    ing.audit_manifest_path = work / f"{symbol.lower()}_ingestion_quality_audit.json"
    all_stats: list[dict] = []
    files = 0
    for arc in arcs:
        tmp = work / "raw"
        shutil.rmtree(tmp, ignore_errors=True)
        for txt in unpack(arc, tmp):
            cleaned, stats = clean_month(read_month(txt), sessions)
            all_stats += stats
            files += 1
            if cleaned.empty:
                continue
            pq = work / f"{txt.stem}.parquet"        # the ingestor names its quarantine file and audit entry after this: one per month
            cleaned.to_parquet(pq, index=False)
            ing.ingest_file(pq)
            pq.unlink()
        shutil.rmtree(tmp, ignore_errors=True)
        print(f"{arc.name}: {len(all_stats)} quote dates so far", flush=True)
    write_days(all_stats, days_csv)
    conform(stage_root / symbol)
    n = verify(symbol, stage_root / symbol, all_stats)
    if n == 0:
        raise SystemExit("nothing was written (no session with a usable quote): refusing to publish an empty folder")
    if have and n < have and not allow_shrink:
        raise SystemExit(f"this run has {n} sessions, the folder it would replace has {have}: refusing (--allow-shrink to publish anyway)")
    if final.exists():
        final.rename(prev)
    (stage_root / symbol).rename(final)
    shutil.rmtree(stage_root, ignore_errors=True)
    print(f"wrote {n} sessions to {final} from {files} monthly files; per-day table {days_csv}")


def conform(folder: Path) -> None:
    """The vendored ingestor writes the SPY files' columns in another order and, under pandas 3, as large_string / microsecond timestamps; rewrite each
    file with the SPY files' column order and types (reads are by name, this makes the two sets identical in layout)."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    kinds = {"string": pa.string(), "double": pa.float64(), "int64": pa.int64(), "bool": pa.bool_(), "timestamp[ns, tz=UTC]": pa.timestamp("ns", tz="UTC")}
    target = pa.schema([(c, kinds[EXPECTED_TYPES[c]]) for c in EXPECTED_SCHEMA])
    for p in sorted(folder.glob("*.parquet")):
        t = pq.read_table(p)
        if t.schema.names != EXPECTED_SCHEMA or {f.name: str(f.type) for f in t.schema} != EXPECTED_TYPES:
            pq.write_table(t.select(EXPECTED_SCHEMA).cast(target), p)


def write_days(stats: list[dict], path: Path) -> None:
    if not stats:
        raise SystemExit("no quote date in any file")
    path.parent.mkdir(parents=True, exist_ok=True)
    cols = list(stats[0])
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=cols)
        w.writeheader()
        for r in sorted(stats, key=lambda r: r["date"]):
            w.writerow({**r, "spot": f"{r['spot']:.4f}"})


def verify(symbol: str, folder: Path, stats: list[dict]) -> int:
    """What is on disk is what the rules said: the schema, the OCC format, the sessions, the row counts, one spot per file. SystemExit on any miss."""
    import pyarrow.parquet as pq
    expected = {r["date"]: r["written"] for r in stats if r["session"] and r["written"]}
    files = {p.stem: p for p in folder.glob("*.parquet")}
    problems: list[str] = []
    if set(files) != set(expected):
        problems.append(f"sessions on disk differ from expected: {sorted(set(files) ^ set(expected))[:10]}")
    for d, p in sorted(files.items()):
        t = pq.read_table(p)
        if t.schema.names != EXPECTED_SCHEMA or {f.name: str(f.type) for f in t.schema} != EXPECTED_TYPES:
            problems.append(f"{d}: columns/types {[(f.name, str(f.type)) for f in t.schema]}")
            break
        df = t.to_pandas()
        if len(df) != expected.get(d):
            problems.append(f"{d}: {len(df)} rows, expected {expected.get(d)}")
        if set(df["underlying_symbol"]) != {symbol} or not df["occ_symbol"].str.match(OCC).all() or not df["occ_symbol"].str.startswith(symbol).all():
            problems.append(f"{d}: symbol/OCC")
        if df["underlying_price"].nunique() != 1 or df["snapshot_timestamp"].nunique() != 1 or df["occ_symbol"].duplicated().any():
            problems.append(f"{d}: spot/timestamp/duplicate contract")
        if not ((df["ask"] > 0) & (df["ask"] >= df["bid"])).all() or (df["bid"] < 0).any():
            problems.append(f"{d}: bad quotes written")
    if problems:
        raise SystemExit("verification failed:\n  " + "\n  ".join(problems[:20]))
    print(f"verified {len(files)} files: schema, OCC, row counts, one spot and timestamp per file, quotes")
    return len(files)


# ---- the report ----------------------------------------------------------------------------------------------------------------------------

def vendor_note(symbol: str, nyse: set[str], have: set[str], extra: list[str], missing: list[str], compare_dir: Path | None) -> str:
    """Are the gaps this set's own or the vendor's? Against the SPY files of the same vendor (citronix's set), over the same window."""
    text = "The gaps and the closed-day snapshots come from the vendor's files, not from this ingest."
    if compare_dir is None or not compare_dir.is_dir():
        return text + "\n"
    spy = {p.stem for p in compare_dir.glob("*.parquet") if min(nyse | have) <= p.stem <= max(nyse | have)}
    spy_missing, spy_extra = sorted(nyse - spy), sorted(spy - nyse)
    both, only_spy_lacks = [d for d in missing if d in spy_missing], [d for d in spy_missing if d not in missing]
    return (text + f" SPY's set from the same vendor ({len(spy)} sessions in this window) lacks {len(both)} of the {len(missing)} days missing here"
            + (f" and {len(only_spy_lacks)} more ({', '.join(only_spy_lacks)})" if only_spy_lacks else "")
            + f", and keeps {len(spy_extra)} dates that were not sessions ({', '.join(spy_extra) or 'none'}), not the other {len(extra) - len([d for d in extra if d in spy_extra])} that {symbol}'s files carry"
            + "; see `worker/vendor/citronix/options_backtester/data/vendor_session_exceptions.json`. The engine simply has no session on a missing day.\n")


def pct(a, b) -> str:
    return f"{100.0 * a / b:.2f}%" if b else "-"


def report(symbol: str, out: Path, bars: Path | None, days_csv: Path, report_md: Path, first: str = FIRST, last: str = LAST, compare_dir: Path | None = None) -> None:
    days = pd.read_csv(days_csv)
    sess = sorted(nyse_sessions(first, last))
    kept = days[days["session"] & (days["written"] > 0)]
    nyse = pd.Series(sess)
    have = set(kept["date"])
    missing = [d for d in sess if d not in have]
    extra = sorted(set(days["date"]) - set(sess))
    dropped_other = days[days["session"] & (days["written"] == 0)]["date"].tolist()
    yr = lambda s: s.str[:4]
    L: list[str] = []
    w = L.append
    w(f"# {symbol} option chains: data quality\n")
    w(f"Source: OptionsDX end-of-day chains, {days['date'].min()} to {days['date'].max()} (as downloaded; `~/data/mich/options-raw/optionsdx/{symbol}/`). "
      f"Converted by `worker/scripts/ingest_optionsdx.py` into per-session parquet files in citronix's schema at `~/data/mich/options/{symbol}/`. "
      f"Every number below is computed from `docs/{symbol.lower()}-ingest-days.csv` (one row per vendor quote date) and the written files; "
      f"`scripts/ingest_optionsdx.py report --days-csv docs/{symbol.lower()}-ingest-days.csv --report docs/{symbol.lower()}-data-quality.md` regenerates this file.\n")
    w("## Rules applied\n")
    w("| | Rule | Effect |\n|---|---|---|")
    n_nonsession = int((~days["session"]).sum())
    w(f"| R1 | A quote date that is not an NYSE session is dropped whole. | {n_nonsession} dates, {int(days[~days['session']]['raw_rows'].sum()):,} vendor rows |")
    w(f"| R2 | Strike <= 0, underlying <= 0, or a repeated (date, expiry, strike) row is dropped. | {int(days['bad_strike_or_spot'].sum())} bad rows, {int(days['duplicates'].sum())} duplicates |")
    ks = days[days["session"]]
    cr, za, nn = (int(ks[f'call_{k}'].sum() + ks[f'put_{k}'].sum()) for k in ("crossed", "zero_ask", "nan"))
    w(f"| R3 | A call or put side is written only if ask > 0 and ask >= bid (citronix's rule). One-sided markets (bid 0, ask > 0) are kept. | {cr:,} crossed, {za:,} zero ask, {nn:,} empty quotes not written |")
    ivf, dlf = int(ks['call_iv_filled'].sum() + ks['put_iv_filled'].sum()), int(ks['call_delta_filled'].sum() + ks['put_delta_filled'].sum())
    w(f"| R4 | Empty IV / greeks get citronix's defaults (IV 0.20, delta +-0.50, other greeks 0), as in the SPY set; vendor IV <= 0 is kept. | {ivf:,} IVs, {dlf:,} deltas filled |")
    w("| R5 | Nothing else is invented: no chain for a missing day, no interpolated price. | |\n")
    tot_valid = int(days[days['session']]['written'].sum())
    tot_quotes = int(days[days['session']][['call_quotes', 'put_quotes']].sum().sum())
    nk = int(days[~days['session']]['raw_rows'].sum())
    w(f"Vendor strike lines: {int(days['raw_rows'].sum()):,} (each is one call and one put), of which {nk:,} are on dates dropped by R1. "
      f"On the kept sessions: {tot_quotes:,} contract quotes, **{tot_valid:,} written ({pct(tot_valid, tot_quotes)})**.\n")
    w("## Sessions against the NYSE calendar\n")
    w(f"NYSE regular sessions {FIRST[:4]}-{LAST[:4]}: **{len(sess)}**. Sessions written: **{len(have)}**. Missing: **{len(missing)}**. Vendor dates that were not sessions (dropped): **{len(extra)}**.\n")
    ys = pd.DataFrame({"year": yr(nyse), "nyse": 1}).groupby("year").sum()
    ys["written"] = kept.groupby(yr(kept["date"])).size()
    ys["missing"] = ys["nyse"] - ys["written"].fillna(0).astype(int)
    ys["not_session"] = days[~days["session"]].groupby(yr(days[~days["session"]]["date"])).size()
    ys = ys.fillna(0).astype(int)
    rd = kept.groupby(yr(kept["date"]))["written"].agg(["min", "median", "max"]).astype(int)
    ls = kept.groupby(yr(kept["date"]))["raw_rows"].median().astype(int)
    w("| Year | NYSE sessions | Written | Missing | Vendor dates dropped (not sessions) | Contract rows/day min | median | max |\n|---|---|---|---|---|---|---|---|")
    for y, r in ys.iterrows():
        w(f"| {y} | {r['nyse']} | {r['written']} | {r['missing']} | {r['not_session']} | {rd.loc[y,'min']:,} | {rd.loc[y,'median']:,} | {rd.loc[y,'max']:,} |")
    w(f"| **All** | {ys['nyse'].sum()} | {ys['written'].sum()} | {ys['missing'].sum()} | {ys['not_session'].sum()} | {kept['written'].min():,} | {int(kept['written'].median()):,} | {kept['written'].max():,} |\n")
    w("Missing NYSE sessions (no vendor file for the day): " + (", ".join(missing) or "none") + ".")
    w("Vendor dates dropped by R1 (the exchange was closed): " + (", ".join(extra) or "none") + ".")
    if dropped_other:
        w("Sessions with a vendor file but nothing writable: " + ", ".join(dropped_other) + ".")
    w("\n" + vendor_note(symbol, set(sess), have, extra, missing, compare_dir))
    w("## Quote quality (per side, kept sessions)\n")
    k = days[days["session"]]
    w("| | Calls | Puts |\n|---|---|---|")
    for lab, key in (("Strike lines", "quotes"), ("Empty bid/ask", "nan"), ("Zero ask (not written)", "zero_ask"), ("Crossed, ask < bid (not written)", "crossed"),
                     ("Written", "written"), ("of which one-sided (bid 0, ask > 0)", "one_sided")):
        c, p = int(k[f"call_{key}"].sum()), int(k[f"put_{key}"].sum())
        w(f"| {lab} | {c:,} ({pct(c, int(k['call_quotes'].sum()))}) | {p:,} ({pct(p, int(k['put_quotes'].sum()))}) |")
    bad_days = k.assign(x=k["call_crossed"] + k["put_crossed"]).sort_values("x", ascending=False).head(5)
    w("\nDays with the most crossed quotes: " + ", ".join(f"{r['date']} ({int(r['x'])})" for _, r in bad_days.iterrows()) + ".\n")
    w("## IV and greeks coverage (written rows)\n")
    w("| | Calls | Puts |\n|---|---|---|")
    for lab, key in (("IV empty at the vendor (filled 0.20)", "iv_filled"), ("IV <= 0 at the vendor (kept)", "iv_nonpos"), ("Delta empty (filled +-0.50)", "delta_filled"), ("Gamma/vega/theta empty (filled 0)", "greeks_filled")):
        c, p = int(k[f"call_{key}"].sum()), int(k[f"put_{key}"].sum())
        w(f"| {lab} | {c:,} ({pct(c, int(k['call_written'].sum()))}) | {p:,} ({pct(p, int(k['put_written'].sum()))}) |")
    w("")
    L += core_region_section(symbol, out)
    L += spot_section(symbol, kept, bars)
    report_md.write_text("\n".join(L) + "\n")
    print(f"wrote {report_md}")


def core_region_section(symbol: str, out: Path) -> list[str]:
    """IV / delta coverage and spreads where the composer trades: strikes 80-120% of spot, 20-45 days out, from the files that were written."""
    import pyarrow.parquet as pq
    folder = out / symbol
    n = ivbad = ivfill = dl = 0
    one = 0
    spread: list[float] = []
    atm_days = atm_bad = 0
    cov: dict[str, list[tuple[float, float]]] = {}      # year -> per session (call overshoot, put overshoot) in percentage points; nan = no strike listed
    for p in sorted(folder.glob("*.parquet")):
        d = pq.read_table(p).to_pandas()
        day = date.fromisoformat(p.stem)
        dte = (pd.to_datetime(d["expiration_date"]) - pd.Timestamp(day)).dt.days
        m = d["strike"] / d["underlying_price"]
        c = d[m.between(0.8, 1.2) & dte.between(20, 45)]
        n += len(c)
        ivbad += int((c["implied_volatility"] <= 0).sum())
        ivfill += int((c["implied_volatility"] == 0.20).sum())
        one += int((c["bid"] <= 0).sum())
        dl += int((c["delta"].abs() == 0.5).sum())
        tight = c[c["bid"] > 0]
        spread += ((tight["ask"] - tight["bid"]) / tight["mid"]).tolist()[:2000]
        e = d[(dte - 30).abs() == (dte - 30).abs().min()]
        a = e.loc[(e["strike"] - e["underlying_price"]).abs().idxmin(), "strike"]
        iv = e[e["strike"] == a]["implied_volatility"]
        atm_days += 1
        atm_bad += int(not (iv > 0).any())
        # the strike a 95/110 collar gets: the expiry nearest 30 days among 20..55 (as the engine), the call snapped up from 110% of spot, the put down from 95%
        win = d[dte.between(20, 55)]
        if len(win):
            exps = pd.Series(win["expiration_date"].unique())
            ex = exps.iloc[((pd.to_datetime(exps) - pd.Timestamp(day)).dt.days - 30).abs().argmin()]
            sub = win[win["expiration_date"] == ex]
            S = float(sub["underlying_price"].iloc[0])
            ck, pk = sub[sub["option_type"] == "call"]["strike"], sub[sub["option_type"] == "put"]["strike"]
            c_ok, p_ok = ck[ck >= 1.10 * S - 1e-4], pk[pk <= 0.95 * S + 1e-4]
            cov.setdefault(p.stem[:4], []).append((100 * (float(c_ok.min()) / S - 1.10) if len(c_ok) else float("nan"), 100 * (0.95 - float(p_ok.max()) / S) if len(p_ok) else float("nan")))
    sp = np.array(spread)
    rows = []
    for y, v in sorted(cov.items()):
        c, q = np.array([x[0] for x in v]), np.array([x[1] for x in v])
        rows.append(f"| {y} | {len(v)} | {pct(int((c > 1.0).sum()), len(v))} | {np.nanmedian(c):.2f} | {pct(int((q > 1.0).sum()), len(v))} | {np.nanmedian(q):.2f} |")
    allc, allq = np.array([x[0] for v in cov.values() for x in v]), np.array([x[1] for v in cov.values() for x in v])
    rows.append(f"| **All** | {len(allc)} | {pct(int((allc > 1.0).sum()), len(allc))} | {np.nanmedian(allc):.2f} | {pct(int((allq > 1.0).sum()), len(allq))} | {np.nanmedian(allq):.2f} |")
    return ["## Where strategies trade (strikes 80-120% of spot, 20-45 days to expiry)\n",
            f"Rows: {n:,}. Zero bid (one-sided): {pct(one, n)}. IV <= 0: {pct(ivbad, n)}. IV exactly 0.20 (mostly fills): {pct(ivfill, n)}. Delta exactly +-0.50: {pct(dl, n)}. "
            f"Relative bid-ask spread of two-sided quotes: median {100 * np.median(sp):.2f}%, 90th percentile {100 * np.percentile(sp, 90):.2f}%. "
            f"Days whose at-the-money IV (the 30-day expiry, strike nearest spot) has no positive value: {atm_bad} of {atm_days}.\n",
            "## The strikes a 95/110 collar actually gets\n",
            "A leg is asked for a percent of spot and takes the nearest listed strike on the right side of it (call: first strike at or above 110%; put: last at or below 95%), in the expiry nearest 30 days "
            "among 20-55. Where the chain is sparse that strike lies further out than asked. Per session (the sample: every session, not a trace of the engine), the gap beyond the target in percentage points:\n",
            "| Year | Sessions | Call more than 1 pt above 110% | Median call gap (pts) | Put more than 1 pt below 95% | Median put gap (pts) |\n|---|---|---|---|---|---|", *rows, ""]


def spot_section(symbol: str, kept: pd.DataFrame, bars: Path | None) -> list[str]:
    """The chain's underlying price against MICH's own daily bars (official close) wherever the bars cover."""
    w = ["## Underlying price against MICH's daily bars\n"]
    if bars is None or not bars.exists():
        return w + ["(bars not available when this report was written)\n"]
    b = pd.read_parquet(bars)
    b = b[b["symbol"] == symbol].assign(date=lambda x: x["date"].astype(str)).set_index("date")["close"]
    j = pd.concat([kept.set_index("date")["spot"].rename("chain"), b.rename("bar")], axis=1).dropna()
    j = j[j.index <= LAST]
    d = (j["chain"] - j["bar"]).abs()
    rel = d / j["bar"]
    worst = d.sort_values(ascending=False).head(3)
    w.append(f"The chain's `underlying_last` (the vendor's 16:00 price) against the official close in `bars/adjustment=raw`, {j.index.min()} to {j.index.max()} ({len(j)} sessions in common): "
             f"median gap ${d.median():.2f} ({100 * rel.median():.3f}%), 90th percentile ${d.quantile(.9):.2f}, 99th ${d.quantile(.99):.2f}, "
             f"largest {', '.join(f'{k} ${v:.2f} ({100 * rel[k]:.2f}%)' for k, v in worst.items())}. Within one cent on {int((d <= 0.0101).sum())} sessions "
             f"({pct(int((d <= 0.0101).sum()), len(j))}), within 5 cents on {pct(int((d <= 0.0501).sum()), len(j))}. The chain price is what the engine uses for strikes "
             f"and settlement; it is not replaced by the bar close.\n")
    return w


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["ingest", "report"])
    ap.add_argument("--symbol", default="QQQ")
    ap.add_argument("--archives", type=Path, default=Path.home() / "data/mich/options-raw/optionsdx/QQQ")
    ap.add_argument("--out", type=Path, default=Path.home() / "data/mich/options", help="root; files go to <out>/<SYMBOL>/")
    ap.add_argument("--work", type=Path, default=None, help="scratch folder (unpacked archives, quarantine, audit); default a temp dir, removed when the run succeeds")
    ap.add_argument("--replace", action="store_true", help="rebuild an existing <out>/<SYMBOL>/ (old one kept as <SYMBOL>.prev, which must not exist)")
    ap.add_argument("--allow-shrink", action="store_true", help="publish even if the new set has fewer sessions than the folder it replaces")
    ap.add_argument("--days-csv", type=Path, default=None, help="the per-day table: written by ingest, read by report (default <work>/<symbol>-ingest-days.csv for ingest, docs/<symbol>-ingest-days.csv for report)")
    ap.add_argument("--report", type=Path, default=None, help="where report writes (default docs/<symbol>-data-quality.md)")
    ap.add_argument("--first", default=FIRST, help="first day of the NYSE calendar the sessions are checked against (the vendor window; default 2012-01-01 = QQQ)")
    ap.add_argument("--last", default=LAST)
    ap.add_argument("--compare", type=Path, default=Path.home() / "code/MikeEstMXM/citronix-f1/options_backtester/fixtures/options_data/SPY", help="SPY's per-session files, for the vendor-gaps note")
    ap.add_argument("--bars", type=Path, default=Path.home() / "data/mich/nasdaq/bars/adjustment=raw/letter=Q/part-0.parquet")
    a = ap.parse_args()
    sym = a.symbol.upper()
    low = sym.lower()
    if a.cmd == "ingest":
        own = a.work is None
        work = a.work or Path(tempfile.mkdtemp(prefix=f"ingest-{sym}-"))
        work.mkdir(parents=True, exist_ok=True)
        ingest(sym, a.archives, a.out, work, a.replace, a.allow_shrink, a.days_csv or work / f"{low}-ingest-days.csv", a.first, a.last)
        if own and a.days_csv:
            shutil.rmtree(work, ignore_errors=True)
        elif own:
            print(f"scratch kept at {work} (it holds the per-day table); delete it when done")
    else:
        report(sym, a.out, a.bars, a.days_csv or REPO / "docs" / f"{low}-ingest-days.csv", a.report or REPO / "docs" / f"{low}-data-quality.md", a.first, a.last, a.compare)


if __name__ == "__main__":
    main()
