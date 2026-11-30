"""Numbers for the completeness write-up + known-case spot checks. Reads universe.parquet only."""
from __future__ import annotations

import itertools
from collections import Counter

import pandas as pd

from . import config


def load() -> tuple[pd.DataFrame, pd.DataFrame]:
    d = config.universe_dir()
    return pd.read_parquet(d / "universe.parquet"), pd.read_parquet(d / "universe_source_rows.parquet", columns=["source", "security_id"])


def summary(uni: pd.DataFrame, src: pd.DataFrame) -> dict:
    out: dict = {}
    out["rows"] = len(uni)
    out["by_status"] = uni.status.value_counts().to_dict()
    out["by_status_and_type"] = uni.groupby(["status", "security_type"]).size().unstack(fill_value=0).to_dict("index")
    out["source_row_counts"] = src.source.value_counts().to_dict()
    out["source_rows_linked"] = int(src.security_id.notna().sum())
    cnt: Counter = Counter()
    for s in uni.sources:
        for x in s:
            cnt[x] += 1
    out["securities_per_source"] = dict(cnt)
    combos = Counter(tuple(s) for s in uni.sources)
    out["source_combinations"] = {" + ".join(k): v for k, v in combos.most_common(12)}
    pair: Counter = Counter()
    for s in uni.sources:
        for a, b in itertools.combinations(sorted(s), 2):
            pair[f"{a} & {b}"] += 1
    out["source_pair_overlap"] = dict(pair.most_common(15))
    dl = uni[uni.status == "delisted"]
    out["delisted"] = {
        "total": len(dl),
        "with_symbol": int(dl.symbol.notna().sum()),
        "with_delist_date": int(dl.delist_date.notna().sum()),
        "with_reason_not_unknown": int((dl.delist_reason != "unknown").sum()),
        "with_form25": int(dl.form25_effective_date.notna().sum()),
        "reason_counts": dl.delist_reason.value_counts().to_dict(),
        "date_basis": dl.delist_date_basis.value_counts(dropna=False).to_dict(),
    }
    eq = dl[dl.security_type.isin(["common", "adr"])]
    out["delisted_common_adr"] = {
        "total": len(eq),
        "with_symbol": int(eq.symbol.notna().sum()),
        "with_delist_date": int(eq.delist_date.notna().sum()),
        "with_reason_not_unknown": int((eq.delist_reason != "unknown").sum()),
        "with_form25": int(eq.form25_effective_date.notna().sum()),
        "reason_counts": eq.delist_reason.value_counts().to_dict(),
    }
    return out


def by_year(uni: pd.DataFrame) -> pd.DataFrame:
    """Per year: Nasdaq Form 25 delistings (dated, authoritative) and how many got a symbol / a non-unknown reason / a status-update
    date; plus rows that ended without any Form 25 (bucketed by last-seen year; snapshot-gap evidence only)."""
    dl = uni[uni.status == "delisted"].copy()
    f = dl[dl.form25_effective_date.notna()].copy()
    f["year"] = f.form25_effective_date.str[:4]
    f["is_eq"] = f.security_type.isin(["common", "adr"])
    f["has_sym"] = f.symbol.notna()
    f["has_reason"] = f.delist_reason != "unknown"
    g = f.groupby("year").agg(form25_all=("security_id", "size"), form25_with_symbol=("has_sym", "sum"), form25_with_reason=("has_reason", "sum"))
    e = f[f.is_eq].groupby("year").agg(common_adr=("security_id", "size"), common_adr_with_symbol=("has_sym", "sum"))
    n = dl[dl.form25_effective_date.isna()].copy()
    n["year"] = n.last_seen_date.fillna(n.delist_date).str[:4]
    n = n.groupby("year").size().rename("ended_without_form25")
    return g.join(e, how="outer").join(n, how="outer").fillna(0).astype(int)


CASES = {
    "WFM (Whole Foods, merger 2017)": {"symbols": ["WFM"]},
    "SHLD (Sears Holdings, bankruptcy 2018)": {"symbols": ["SHLD"]},
    "LK (Luckin Coffee, delisted -> OTC 2020)": {"symbols": ["LK"]},
    "FB -> META (rename 2022)": {"symbols": ["FB", "META"]},
    "XLNX (Xilinx, merger 2022)": {"symbols": ["XLNX"]},
    "SHLD (ticker reuse: Sears Holdings, later a VictoryShares ETF)": {"symbols": ["SHLD"]},
    "ENDP (old registrant delisted, symbol continues under successor)": {"symbols": ["ENDP"]},
}
SHOW = ["security_id", "symbol", "name", "cik", "status", "list_date", "delist_date", "delist_reason", "delist_detail",
        "successor_symbol", "prior_symbols", "sources", "confidence", "form25_rule", "form25_class"]


def spotcheck(uni: pd.DataFrame | None = None) -> str:
    if uni is None:
        uni, _ = load()
    lines = []
    for title, spec in CASES.items():
        lines.append(f"### {title}")
        sub = uni[uni.symbol.isin(spec["symbols"])]
        if sub.empty:
            lines.append("NOT FOUND in universe\n")
            continue
        for _, r in sub.iterrows():
            lines.append("- " + "; ".join(f"{c}={r[c]}" for c in SHOW if r[c] is not None and not (isinstance(r[c], float) and pd.isna(r[c]))))
        lines.append("")
    text = "\n".join(lines)
    print(text)
    return text


def validate_quotelinks(uni: pd.DataFrame | None = None) -> dict:
    """Independent check (not an input): Quotelinks' list of $1B+ delistings Oct 2021 - Oct 2026 (CC BY 4.0, credit Quotelinks).
    For each Nasdaq name: is there a delisted universe row with that symbol (or its CIK), and is delist_date within 20 days of
    their Form 25 / close date?"""
    import csv

    if uni is None:
        uni, _ = load()
    path = config.raw_dir() / "validation" / "quotelinks_delisted_companies.csv"
    rows = [r for r in csv.DictReader(open(path)) if r["exchange"] == "Nasdaq"]
    res = {"n": len(rows), "symbol_found": 0, "cik_found": 0, "found_delisted": 0, "date_within_20d": 0, "has_form25": 0, "missing": []}
    from datetime import date

    for r in rows:
        ref = r["form25_date"] or r["closed"] or None
        m = uni[(uni.symbol == r["symbol"])]
        res["symbol_found"] += int(len(m) > 0)
        mc = uni[uni.cik == str(int(r["cik"]))] if r["cik"] else uni.iloc[0:0]
        res["cik_found"] += int(len(mc) > 0)
        cand = pd.concat([m, mc]).drop_duplicates("security_id")
        cand = cand[cand.status == "delisted"]
        if len(cand):
            res["found_delisted"] += 1
            res["has_form25"] += int(cand.form25_effective_date.notna().any())
            if ref and len(ref) >= 10:
                d0 = date.fromisoformat(ref[:10])
                ok = any(abs((date.fromisoformat(x) - d0).days) <= 20 for x in list(cand.delist_date) + list(cand.form25_filed_date) if isinstance(x, str))
                res["date_within_20d"] += int(ok)
        else:
            res["missing"].append(f"{r['symbol']} ({r['company']}, {r['year']})")
    print({k: v for k, v in res.items() if k != "missing"})
    print("missing:", res["missing"][:40])
    return res


def main() -> None:
    uni, src = load()
    s = summary(uni, src)
    import json

    print(json.dumps(s, indent=1, default=str))
    yr = by_year(uni)
    print(yr.to_string())
    spotcheck(uni)
    validate_quotelinks(uni)
    out = config.reports_dir()
    (out / "summary.json").write_text(json.dumps(s, indent=1, default=str))
    yr.to_csv(out / "delistings_by_year.csv")
