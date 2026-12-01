"""One-off (2026-12-01): turn the as-of-only spans into `add` rows of map_overrides.csv now that their bars exist.

For every `asof` span of index_membership_spans.parquet, take the bars of a candidate symbol inside the span and keep the stretch
from the first to the last bar in it. A candidate passes only if the stretch has no missing session inside, <= 2% zero-volume
bars and no one-day move of 100%+ (a different security under a reused ticker shows up as one of these); the rest is printed, not
written. Candidates: the span's as-of ticker, except the renames below (Alpaca holds the identical series under old and new
ticker; the tag follows the successor, which carries the whole history, like FB/META), and the predecessor tickers in ALIAS.
Run: `uv run python scripts/gen_gap_overrides.py [--write]` from histdata/sp500 (reads ~/data/mich, prints a table).
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import pandas as pd
import pyarrow.parquet as pq

H = Path(os.environ.get("MICH_ROOT", Path.home() / "data" / "mich"))
OUT = Path(__file__).resolve().parents[1] / "map_overrides.csv"
RENAMED = {"SP0522": "FBIN", "SP0149": "GAP", "SP0456": "BFH", "SP0568": "DINO"}        # FBHS, GPS, ADS, HFC: same series under the new ticker
ALIAS = {"SP0332": "TSO", "SP0140": "BHI", "SP0118": "PX", "SP0127": "CBS", "SP0631": "CDAY"}  # predecessor tickers with their own bars
# per spell, per symbol: the dates that are this company's (the ticker was another company before/after)
CLIP = {("SP0348", "COG"): (None, "2021-10-01"), ("SP0348", "CTRA"): ("2021-10-04", None),   # CTRA before 2021-10-04 is Contura Energy
        ("SP0137", "ARNC"): ("2016-11-01", None)}                                              # AA's 2016-10 bars are Alcoa Corp, not Arconic Inc
EXTRA = {"SP0348": ["COG"], "SP0137": ["ARNC"]}
SKIP = {("SP0137", "AA")}


def bars(sym: str) -> pd.DataFrame:
    f = H / "nasdaq" / "bars" / "adjustment=raw" / f"letter={sym[0]}" / "part-0.parquet"
    t = pq.read_table(f, columns=["date", "close", "volume"], filters=[("symbol", "=", sym)]).to_pandas()
    t["date"] = pd.to_datetime(t["date"])
    return t.sort_values("date")


def main(write: bool) -> None:
    spans = pd.read_parquet(H / "sp500" / "index_membership_spans.parquet")
    cal = pd.to_datetime(pd.read_parquet(H / "nasdaq" / "bars" / "calendar.parquet")["date"])
    last_bar = pd.Timestamp(pq.read_table(H / "nasdaq" / "bars" / "adjustment=raw" / "letter=A" / "part-0.parquet", columns=["date"]).to_pandas()["date"].max())
    sess = cal[(cal >= "2016-01-04") & (cal <= last_bar)]
    rows, shown = [], []
    for r in spans[spans.symbol_basis == "asof"].itertuples():
        cands = [RENAMED.get(r.spell_id, r.symbol)] + ([ALIAS[r.spell_id]] if r.spell_id in ALIAS else []) + EXTRA.get(r.spell_id, [])
        for sym in dict.fromkeys(cands):
            if (r.spell_id, sym) in SKIP:
                continue
            f = pd.Timestamp(r.from_date)
            t = pd.Timestamp(r.to_date) if r.to_date is not None else last_bar
            lo, hi = CLIP.get((r.spell_id, sym), (None, None))
            f = max(f, pd.Timestamp(lo)) if lo else f
            t = min(t, pd.Timestamp(hi)) if hi else t
            b = bars(sym)
            x = b[(b.date >= f) & (b.date <= t)]
            if x.empty:
                continue
            first, last = x.date.min(), x.date.max()
            inner = sess[(sess >= first) & (sess <= last)]
            missing = len(inner) - len(set(x.date) & set(inner))
            zero = float((x.volume == 0).mean())
            jump = float(x.close.pct_change().abs().max()) if len(x) > 1 else 0.0
            ok = missing == 0 and zero <= 0.02 and jump < 1.0
            shown.append((r.spell_id, sym, first.date(), last.date(), len(x), missing, round(zero, 3), round(jump, 2), "ok" if ok else "REFUSED"))
            if ok:
                why = (f"bars of {sym} fill the as-of stretch {first.date()}..{last.date()} ({len(x)} sessions, no gap, {zero:.1%} zero-volume, "
                       f"largest one-day move {jump:.0%}); added 2026-12-01 after the NYSE symbols were pulled (extra_symbols.csv)")
                if r.spell_id in RENAMED:
                    why = f"successor ticker of {r.symbol}: Alpaca holds the identical series under both, the tag follows {sym}; " + why
                rows.append(dict(spell_id=r.spell_id, action="add", symbol=sym, from_date=first.date().isoformat(), to_date=last.date().isoformat(), reason=why))
    print(pd.DataFrame(shown, columns=["spell", "symbol", "first", "last", "bars", "missing", "zero_vol", "max_jump", "verdict"]).to_string())
    new = pd.DataFrame(rows)
    if write:
        old = pd.read_csv(OUT, dtype=str)
        keep = old[~old["reason"].str.contains("added 2026-12-01", na=False)]
        pd.concat([keep, new], ignore_index=True).to_csv(OUT, index=False)
        print(f"wrote {len(new)} rows to {OUT}")


if __name__ == "__main__":
    main("--write" in sys.argv)
