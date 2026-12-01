"""Turn the researcher's membership spells into the two index-membership tables.

Rules (docs/decisions.md has the reasons):

* A company is a member on session ``d`` when ``added_date <= d < removed_date`` (still-members have no end).
* Bars are keyed by symbol and are not stitched across renames or reused tickers, so the tag is attached to the bars
  symbol the researcher's ``membership_bars_symbol_map`` names for those dates, never to the as-of ticker. Days the map
  does not cover are kept in ``spans`` as ``symbol_basis='asof'`` rows (membership is a fact even when we hold no bars)
  and never reach the daily table.
* ``spans``: one row per (spell, symbol, date range). The truth, small (about 740 rows), goes beyond the bars window.
* ``daily``: one row per (symbol, date) that is a member AND has a bar in ``adjustment=raw``. This is the tag itself.

Everything here is a pure function of its inputs, so the tests run on tiny frames.
"""
from __future__ import annotations

import hashlib
import json
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pandas as pd

from . import config

FAR = date(9999, 12, 30)  # "no end"
ONE = timedelta(days=1)

SPAN_COLS = ["index_id", "spell_id", "symbol", "symbol_basis", "from_date", "to_date", "company_name", "issuer_cik", "flags"]
DAILY_COLS = ["index_id", "symbol", "date", "spell_id"]


def _d(x) -> date | None:
    if x is None or x is pd.NaT or (isinstance(x, float) and x != x):
        return None
    return x.date() if isinstance(x, datetime) else x  # pd.Timestamp is a datetime


def _s(x) -> str | None:
    return None if x is None or x is pd.NA or (isinstance(x, float) and x != x) or x == "" else str(x)


def _has_session(sessions: list[date], a: date, b: date) -> bool:
    i = bisect_left(sessions, a)
    return i < len(sessions) and sessions[i] <= b


# -- pending changes -----------------------------------------------------------------------------------------------

@dataclass
class Pending:
    applied: list[dict]
    waiting: list[dict]
    skipped: list[dict]


def apply_pending(members: pd.DataFrame, bars_map: pd.DataFrame, pending: pd.DataFrame, as_of: date
                  ) -> tuple[pd.DataFrame, pd.DataFrame, Pending]:
    """Announced changes that take effect on or before ``as_of`` are applied; later ones are only reported.
    A change the source already contains (the replaced company is no longer a member) is skipped, not doubled."""
    members, bars_map = members.copy(), bars_map.copy()
    out = Pending([], [], [])
    for _, p in pending.sort_values("effective_date").iterrows():
        eff = date.fromisoformat(str(p["effective_date"])[:10])
        info = {"index_id": p["index_id"], "effective_date": eff.isoformat(), "remove": p["remove_ticker"], "add": p["add_ticker"]}
        if eff > as_of:
            out.waiting.append({**info, "note": f"not applied: build date {as_of} is before the effective date"})
            continue
        gone = members[(members["ticker_current"] == p["remove_ticker"]) & members["removed_date"].isna()]
        if gone.empty:
            out.skipped.append({**info, "note": "source already has this change (replaced company is not a current member)"})
            continue
        members.loc[gone.index, "removed_date"] = pd.Timestamp(eff)
        members.loc[gone.index, "still_member"] = False
        members.loc[gone.index, "flags"] = [
            ";".join(x for x in str(f or "").split(";") if x and not x.startswith("PENDING_REMOVAL")) for f in members.loc[gone.index, "flags"]]
        n = int(members["spell_id"].str.slice(2).astype(int).max()) + 1
        sid = f"SP{n:04d}"
        row = {c: None for c in members.columns}
        row.update(spell_id=sid, company_name=p["add_company_name"], ticker_current=p["add_ticker"], ticker_at_start=p["add_ticker"],
                   ticker_at_end=p["add_ticker"], ticker_lineage=p["add_ticker"], added_date=pd.Timestamp(eff),
                   added_basis="pending_changes.csv", left_censored=False, still_member=True, bars_symbol=p["add_bars_symbol"],
                   flags="pending_applied")
        members = pd.concat([members, pd.DataFrame([row])], ignore_index=True)
        bars_map = pd.concat([bars_map, pd.DataFrame([{"spell_id": sid, "ticker_current": p["add_ticker"], "symbol": p["add_bars_symbol"],
                                                       "from_date": pd.Timestamp(eff), "to_date": pd.Timestamp(FAR), "days": 0}])],
                             ignore_index=True)
        out.applied.append({**info, "spell_id": sid})
    return members, bars_map, out


# -- open-ended segments --------------------------------------------------------------------------------------------

def extend_open_segments(members: pd.DataFrame, bars_map: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """The researcher's symbol map stops on the last day of the bars it saw (2026-11-27). A current member's last segment is
    open-ended in reality: the same bars symbol carries on, so bars that arrive later are tagged too. (A member that renames
    or changes ticker after that date needs an ``add``/``drop`` row in map_overrides.csv; the daily Wikipedia check shows it.)"""
    ended = bars_map.loc[bars_map["to_date"] < pd.Timestamp(FAR), "to_date"]
    if ended.empty:
        return bars_map, 0
    source_end = ended.max()
    removed = members.set_index("spell_id")["removed_date"]  # NaT = still a member
    # still a member, or removal announced for after the map's last day (a pending change applied by this build): the same
    # bars symbol carries on until the day before the removal
    carries_on = removed[removed.isna() | (removed > source_end)]
    hit = bars_map["spell_id"].isin(set(carries_on.index)) & (bars_map["to_date"] == source_end)
    out = bars_map.copy()
    last_day = out.loc[hit, "spell_id"].map(lambda sid: pd.Timestamp(FAR) if pd.isna(removed[sid]) else removed[sid] - pd.Timedelta(days=1))
    out.loc[hit, "to_date"] = last_day
    return out, int(hit.sum())


# -- map overrides -------------------------------------------------------------------------------------------------

OVERRIDE_COLS = ["spell_id", "action", "symbol", "from_date", "to_date", "reason"]


def apply_overrides(bars_map: pd.DataFrame, overrides: pd.DataFrame) -> tuple[pd.DataFrame, list[dict]]:
    """Corrections to the researcher's symbol map that were checked against the bars (``map_overrides.csv``).

    ``drop``: remove the stretch from_date..to_date of (spell, symbol) from the map (a segment that only partly overlaps
    is cut, the rest stays). ``add``: map the stretch to a symbol. Days left without a bars symbol become ``asof`` spans.
    An override that matches nothing is an error: it means the source changed and the override must be re-checked."""
    bars_map, applied = bars_map.copy(), []
    for o in overrides.itertuples(index=False):
        f, t = pd.Timestamp(o.from_date), pd.Timestamp(o.to_date)
        if o.action == "add":
            bars_map = pd.concat([bars_map, pd.DataFrame([{"spell_id": o.spell_id, "ticker_current": o.symbol, "symbol": o.symbol,
                                                           "from_date": f, "to_date": t, "days": 0}])], ignore_index=True)
        elif o.action == "drop":
            hit = (bars_map["spell_id"] == o.spell_id) & (bars_map["symbol"] == o.symbol) & (bars_map["from_date"] <= t) & (bars_map["to_date"] >= f)
            if not hit.any():
                raise ValueError(f"override matches no map row (source changed? re-check it): {o}")
            keep = []
            for r in bars_map[hit].to_dict("records"):
                if r["from_date"] < f:
                    keep.append({**r, "to_date": f - ONE})
                if r["to_date"] > t:
                    keep.append({**r, "from_date": t + ONE})
            bars_map = pd.concat([bars_map[~hit], pd.DataFrame(keep, columns=bars_map.columns)], ignore_index=True)
        else:
            raise ValueError(f"unknown override action {o.action!r}")
        applied.append({"spell_id": o.spell_id, "action": o.action, "symbol": o.symbol, "from": str(o.from_date), "to": str(o.to_date)})
    return bars_map, applied


# -- spans ---------------------------------------------------------------------------------------------------------

def make_spans(members: pd.DataFrame, bars_map: pd.DataFrame, sessions: list[date], index_id: str = config.INDEX_ID) -> pd.DataFrame:
    """One row per (spell, symbol, date range). ``sessions`` are the sessions that have bars (calendar up to the last
    bar): a stretch of member days that holds no session at all (weekend, holiday, before the data starts, after it
    ends) is absorbed by its neighbour instead of becoming a row of its own."""
    segs: dict[str, list[tuple[date, date, str]]] = {}
    for r in bars_map.itertuples(index=False):
        segs.setdefault(r.spell_id, []).append((_d(r.from_date), _d(r.to_date), r.symbol))
    rows: list[dict] = []
    for m in members.itertuples(index=False):
        a = _d(m.added_date)
        removed = _d(m.removed_date)
        e = removed - ONE if removed else FAR
        meta = dict(index_id=index_id, spell_id=m.spell_id, company_name=_s(m.company_name), issuer_cik=_s(m.issuer_cik), flags=_s(m.flags))
        pieces: list[list] = []  # [from, to, symbol, basis]
        cov = sorted((max(f, a), min(t, e), s) for f, t, s in segs.get(m.spell_id, []) if min(t, e) >= max(f, a))
        if not cov:
            pieces.append([a, e, _s(m.ticker_at_end) or _s(m.ticker_current), "asof"])
        else:
            cur = a
            for f, t, s in cov:
                if t < cur:
                    continue  # inside what an earlier segment already covers
                start = max(f, cur)
                if start > cur:  # a stretch before this segment that the map does not cover
                    if _has_session(sessions, cur, start - ONE):
                        sym = _s(m.ticker_at_start) if not pieces else _s(m.ticker_at_end)
                        pieces.append([cur, start - ONE, sym or _s(m.ticker_current), "asof"])
                    elif pieces:
                        pieces[-1][1] = start - ONE  # no session in between (weekend, holiday): neighbour absorbs it
                    else:
                        start = cur  # nothing before the first bar: membership starts at added_date
                pieces.append([start, t, s, "bars"])
                cur = t + ONE
            if cur <= e:
                if _has_session(sessions, cur, e):
                    pieces.append([cur, e, _s(m.ticker_at_end) or _s(m.ticker_current), "asof"])
                else:
                    pieces[-1][1] = e
        for f, t, s, basis in pieces:
            rows.append({**meta, "symbol": s, "symbol_basis": basis, "from_date": f, "to_date": None if t >= FAR else t})
    out = pd.DataFrame(rows, columns=SPAN_COLS)
    return out.sort_values(["index_id", "symbol", "from_date", "spell_id"], kind="stable").reset_index(drop=True)


def expand(spans: pd.DataFrame, sessions: list[date], basis: str | None = None) -> pd.DataFrame:
    """(index_id, symbol, date, spell_id) for every session inside a span (optionally only one basis)."""
    out = []
    sp = spans if basis is None else spans[spans["symbol_basis"] == basis]
    for r in sp.itertuples(index=False):
        i0 = bisect_left(sessions, r.from_date)
        i1 = len(sessions) if r.to_date is None else bisect_right(sessions, r.to_date)
        if i1 > i0:
            out.append(pd.DataFrame({"index_id": r.index_id, "symbol": r.symbol, "date": sessions[i0:i1], "spell_id": r.spell_id}))
    return pd.concat(out, ignore_index=True) if out else pd.DataFrame(columns=DAILY_COLS)


def members_per_session(spans: pd.DataFrame, sessions: list[date]) -> pd.Series:
    """Number of members on each session (all spans, matched to bars or not)."""
    diff = [0] * (len(sessions) + 1)
    for r in spans.itertuples(index=False):
        i0 = bisect_left(sessions, r.from_date)
        i1 = len(sessions) if r.to_date is None else bisect_right(sessions, r.to_date)
        if i1 > i0:
            diff[i0] += 1
            diff[i1] -= 1
    run, counts = 0, []
    for i in range(len(sessions)):
        run += diff[i]
        counts.append(run)
    return pd.Series(counts, index=pd.Index(sessions, name="date"), name="members")


# -- the build -----------------------------------------------------------------------------------------------------

def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _write_parquet(df: pd.DataFrame, path: Path) -> None:
    import pyarrow as pa
    import pyarrow.parquet as pq

    tbl = pa.Table.from_pandas(df, preserve_index=False)
    for name in ("from_date", "to_date", "date"):
        if name in tbl.column_names:
            i = tbl.column_names.index(name)
            tbl = tbl.set_column(i, name, tbl.column(name).cast(pa.date32()))
    tmp = path.with_suffix(".tmp")
    pq.write_table(tbl, tmp, compression="zstd")
    tmp.replace(path)


def bars_window(nasdaq: Path) -> tuple[list[date], date]:
    """Sessions that have bars: the calendar up to the last raw bar (the calendar itself runs to the end of the year)."""
    import duckdb

    bars = nasdaq / "bars"
    last = duckdb.sql(f"select max(date) from read_parquet('{bars}/adjustment=raw/letter=*/*.parquet')").fetchall()[0][0]
    cal = duckdb.sql(f"select cast(date as date) from read_parquet('{bars}/calendar.parquet') order by 1").fetchall()
    return [r[0] for r in cal if r[0] <= last], last


def match_bars(cand: pd.DataFrame, nasdaq: Path) -> pd.DataFrame:
    """Keep the candidate (symbol, date) rows that have a bar in adjustment=raw."""
    import duckdb

    con = duckdb.connect()
    con.register("cand", cand)
    pat = f"{nasdaq}/bars/adjustment=raw/letter=*/*.parquet"
    return con.execute(f"""select c.index_id, c.symbol, c.date, c.spell_id from cand c
                           where exists (select 1 from read_parquet('{pat}') r where r.symbol = c.symbol and r.date = c.date)
                           order by c.index_id, c.symbol, c.date""").df()


def build(as_of: date | None = None, out: Path | None = None, nasdaq: Path | None = None, source: Path | None = None,
          pending_file: Path | None = None, overrides_file: Path | None = None) -> dict:
    as_of = as_of or date.today()
    out, nasdaq, source = out or config.out_dir(), nasdaq or config.nasdaq_dir(), source or config.source_dir()
    members = pd.read_parquet(source / "membership.parquet")
    bars_map = pd.read_parquet(source / "membership_bars_symbol_map.parquet")
    pend_path = pending_file or config.PENDING_FILE
    pending = pd.read_csv(pend_path, dtype=str) if pend_path.exists() else pd.DataFrame(
        columns=["index_id", "effective_date", "remove_ticker", "add_ticker", "add_company_name", "add_bars_symbol"])
    members, bars_map, pend = apply_pending(members, bars_map, pending, as_of)
    bars_map, n_extended = extend_open_segments(members, bars_map)
    ov_path = overrides_file or config.OVERRIDES_FILE
    overrides = pd.read_csv(ov_path, dtype=str) if ov_path.exists() else pd.DataFrame(columns=OVERRIDE_COLS)
    bars_map, ov_applied = apply_overrides(bars_map, overrides)

    sessions, last_bar = bars_window(nasdaq)
    spans = make_spans(members, bars_map, sessions)
    cand = expand(spans, sessions, basis="bars")
    daily = match_bars(cand, nasdaq)
    if daily.duplicated(["index_id", "symbol", "date"]).any():
        dup = daily[daily.duplicated(["index_id", "symbol", "date"], keep=False)].head(5)
        raise ValueError(f"two members claim one (symbol, date):\n{dup}")

    per_day = members_per_session(spans, sessions)
    member_days = int(per_day.sum())
    by_year = []
    dd = pd.to_datetime(daily["date"]).dt.year.value_counts().sort_index()
    for y, n in per_day.groupby(pd.to_datetime(per_day.index).year).sum().items():
        by_year.append({"year": int(y), "member_days": int(n), "with_bar": int(dd.get(y, 0)), "coverage_pct": round(100 * int(dd.get(y, 0)) / int(n), 2)})
    sp_asof = spans[spans["symbol_basis"] == "asof"]
    out.mkdir(parents=True, exist_ok=True)
    _write_parquet(spans, out / config.SPANS_FILE)
    _write_parquet(daily, out / config.DAILY_FILE)
    info = {
        "built_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"), "as_of": as_of.isoformat(), "index_id": config.INDEX_ID,
        "bars_first_session": sessions[0].isoformat(), "bars_last_session": last_bar.isoformat(),
        "inputs": {p.name: sha256(p) for p in (source / "membership.parquet", source / "membership_bars_symbol_map.parquet", pend_path, ov_path) if p.exists()},
        "spells": len(members), "spans": len(spans), "spans_asof_only": len(sp_asof), "daily_rows": len(daily),
        "member_days": member_days, "member_days_with_bar": len(daily), "coverage_pct": round(100 * len(daily) / member_days, 2),
        "members_per_session": {"min": int(per_day.min()), "max": int(per_day.max()), "mean": round(float(per_day.mean()), 2)},
        "by_year": by_year,
        "open_segments_extended": n_extended, "map_overrides_applied": ov_applied, "pending_applied": pend.applied, "pending_not_applied": pend.waiting, "pending_skipped": pend.skipped,
    }
    (out / config.BUILD_FILE).write_text(json.dumps(info, indent=2) + "\n")
    return info
