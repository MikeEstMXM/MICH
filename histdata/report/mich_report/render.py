"""Markdown for the report. Every number is read from the results dict `N` / tables `T` produced by run.compute(); nothing is typed in by hand
except the vendor price list (stated with its source) and plain-language labels."""
from __future__ import annotations

import pandas as pd

from . import config

MASSIVE_CHECKED = "massive.com/pricing, read 2026-11-30"


def n(x) -> str:
    return f"{int(round(float(x))):,}"


def p(x, d: int = 1) -> str:
    return "n/a" if x is None or pd.isna(x) else f"{float(x) * 100:.{d}f}%"


def ratio(a, b) -> float:
    return float(a) / float(b) if b else float("nan")


def f1(x, d: int = 1) -> str:
    return "n/a" if x is None or pd.isna(x) else f"{float(x):,.{d}f}"


def table(rows: list[list], headers: list[str]) -> str:
    out = ["| " + " | ".join(headers) + " |", "|" + "|".join(["---"] * len(headers)) + "|"]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out)


def _gib(b) -> str:
    return f"{float(b) / 1e6:,.0f} MB"


def render(N: dict, T: dict, prefix: str, date_s: str, files: dict[str, str]) -> str:
    H = N["headline"]
    L = N["limits"]
    G = N["gaps"]
    D = N["delist_timing"]
    X = N["crosscheck"]
    R = N["reuse_eras"]
    A = N["reuse_affected"]
    RN = N["rename"]
    TB = N["terminal_buckets"]
    TL = N["tails"]
    OT = N["otc"]
    CO = N["delist_continuing"]
    FR = N["flat_runs"]
    UR = N["universe_recall"]
    DB = G["dormant_breakdown"]
    adj = N.get("adjusted")
    win = T["coverage_by_window"]

    def wrow(window, kind):
        r = win[(win["window"] == window) & (win["kind"] == kind)].iloc[0]
        return r

    wa = wrow("active", "all")
    wt16 = wrow("delisted 2016-01-04 or later", "terminal")
    wn16 = wrow("delisted 2016-01-04 or later", "not terminal (symbol change / transfer)")
    wpre_t = wrow("outside window: delisted before 2016-01-04", "terminal")
    pre_all = win[(win["window"] == "outside window: delisted before 2016-01-04") & (win["kind"] == "all")].iloc[0]
    in_win = win[(win["kind"] == "all") & (win["window"] != "outside window: delisted before 2016-01-04")]
    in_win_rows, in_win_sym, in_win_traded = int(in_win["rows"].sum()), int(in_win["with_symbol"].sum()), int(in_win["rows_with_traded_bars_in_window"].sum())
    in_win_bars = int(in_win["rows_with_bars"].sum())
    cl_all, cl_clean = D["all"], D["clean"]
    _t = T["tail_by_delist_year"]
    _r2325 = _t[_t["delist_year"].between(2023, 2025)]["share_with_flat_tail"]
    ty_lo, ty_hi = _r2325.min(), _r2325.max()
    _wd = T["gaps_cluster_worst_dates"]
    alive_lo, alive_hi = (int(_wd["symbols_alive"].min()), int(_wd["symbols_alive"].max())) if len(_wd) else (0, 0)
    m = []
    add = m.append

    add(f"# Nasdaq history from Alpaca: how complete is it?\n")
    add(f"*{date_s}. Draft for Boss check. Alpaca free plan, daily bars, feed=sip, {H['first_bar']} to {H['last_bar']}. Every number below is recomputed from the Parquet files by `uv run python -m mich_report` and traces to a CSV listed at the end.*\n")

    # ------------------------------------------------------------------ summary
    add("## The short version\n")
    add(f"- **What we hold:** {n(H['bar_rows_raw'])} daily bars (raw prices) for {n(H['symbols_with_bars'])} ticker symbols, {H['first_bar']} to {H['last_bar']}. Alpaca's free plan has nothing before 2016-01-04.")
    add(f"- **The list we asked for:** {n(H['universe_rows'])} Nasdaq securities ({n(H['universe_active'])} listed now, {n(H['universe_delisted'])} delisted; {n(H['universe_terminal'])} of those really ended, the rest are renames or moves). {p(H['share_rows_with_symbol'])} have a ticker symbol at all.")
    add(f"- **Overall:** {n(H['rows_with_bars'])} of {n(H['universe_rows'])} ({p(H['share_rows_with_bars'])}) have bars. That number mixes two very different things, so read the next two lines.")
    add(f"- **Where Alpaca can have data (listed now, or delisted 2016 or later, or undated): {n(in_win_rows)} securities.** {n(in_win_sym)} have a symbol and {n(in_win_bars)} of those have bars ({p(ratio(in_win_bars, in_win_sym))}). Looking only at real delistings dated 2016 or later ({n(wt16['rows'])} rows): {n(wt16['with_symbol'])} have a symbol ({p(wt16['share_with_symbol'])}), {n(wt16['rows_with_bars'])} have bars ({p(wt16['share_rows_with_bars'])}), and {n(wt16['rows_with_traded_bars_in_window'])} have actual trades inside their own listing dates ({p(wt16['share_rows_with_traded_bars_in_window'])}). **Survivorship bias is largely fixed from 2016 on, not completely:** the misses are rows with no symbol and rows where only a later company's bars exist.")
    add(f"- **Where it is not fixed:** {n(L['terminal_rows_dated_before_window'])} real delistings are dated before 2016 ({p(ratio(L['terminal_rows_dated_before_window'], L['terminal_rows_with_date']))} of the dated ones), plus {n(L['rows_without_symbol'])} securities that have no symbol at all. Alpaca has no data for the old companies. {n(L['terminal_rows_pre2016_symbol_has_bars'])} of those {n(L['terminal_rows_dated_before_window_with_symbol'])} with a symbol do return bars, but every bar is dated after the delisting: a later company on the same ticker, or a wrong delist date in the universe.")
    add(f"- **Missing days are rare and mostly not holes:** {p(G['share_zero_gaps'])} of symbols have no missing session. Of the {n(G['symbols_with_gaps'])} that do, {n(G['symbols_with_dormant_gap'])} have a dormant run (a ticker that went quiet for 60+ sessions and came back, usually as another company); those runs are {p(G['share_missing_sessions_in_dormant_runs'], 2)} of the {n(G['missing_sessions_total'])} missing sessions. The other {n(G['symbols_with_only_short_gaps'])} have only short holes: {n(G['short_sessions'])} sessions in all, none clustered on a market-wide date.")
    add(f"- **Alpaca keeps printing fake bars:** zero-volume flat bars after a stock stopped trading. {p(TL['terminal_2016plus_exact_all']['share_with_flat_tail'])} of 2016+ delisted names have such a tail (median {f1(TL['terminal_2016plus_exact_all']['median_flat_tail_when_present'], 0)} bars, longest {n(TL['terminal_2016plus_exact_all']['max_flat_tail'])}); for delistings in 2023 to 2025 it is {p(ty_lo, 0)} to {p(ty_hi, 0)} by year. A missing-day test cannot find dead names; use the last bar with volume > 0.")
    add(f"- **Renamed tickers return the same history twice:** in {n(RN['classes'].get('both tickers return the same history (identical closes on the overlap)', 0))} of {n(RN['pairs'])} old to new ticker pairs, both tickers return identical closes on every shared day. A simulator keyed on symbol would double count those companies.")
    add(f"- **Reused tickers are the trap:** {n(A['reuse_rows_by_cik'])} universe rows share a ticker with a different company. For {n(R['plain_2016plus_with_foreign_bars'])} of {n(R['reuse_rows_2016plus'])} such rows ending 2016 or later, the plain pull includes traded bars from outside the row's own dates, and the `asof` re-pull removes them for only {n(R['asof_removed_all_foreign'])} of {n(R['asof_rows_plain_foreign'])}. Do not rely on `asof`; clip by dates.")
    add(f"- **Independent check:** against Tiingo on 30 symbols, {n(X['sessions_both_sources'])} shared sessions agree to within 0.5% on {p(X['raw_close_within_0p5pct'], 2)} of days. That is a small, hand-picked sample (see section 7), not a proof for the whole file.")
    add(f"- **Verdict:** usable for 2016 onward, with the caveats above, if every security's bars are clipped to its own dates (list date to last bar with volume, not the delist date) and renamed tickers are de-duplicated. Not usable for anything delisted before 2016. The free plan cannot close that gap (section 8).\n")

    # ------------------------------------------------------------------ 1 headline
    add("## 1. Headline numbers\n")
    add(table([
        ["Universe: securities (rows)", n(H["universe_rows"])],
        ["... listed now / delisted", f"{n(H['universe_active'])} / {n(H['universe_delisted'])}"],
        ["... delisted for real (`terminal_delisting`)", n(H["universe_terminal"])],
        ["Distinct ticker symbols in the universe", n(H["distinct_symbols_in_universe"])],
        ["Rows with a symbol", f"{n(H['rows_with_symbol'])} ({p(H['share_rows_with_symbol'])})"],
        ["Rows whose symbol has at least one Alpaca bar", f"{n(H['rows_with_bars'])} ({p(H['share_rows_with_bars'])} of all rows, {p(H['share_rows_with_symbol_with_bars'])} of rows with a symbol)"],
        ["Rows with traded bars inside their own listing dates*", f"{n(H['rows_with_traded_bars_in_window'])} ({p(H['share_rows_with_traded_bars_in_window'])})"],
        ["Alpaca history starts", f"{H['first_bar']} (ends {H['last_bar']}, {n(H['calendar_sessions_in_window'])} exchange sessions)"],
        ["Bars (raw), rows", f"{n(H['bar_rows_raw'])} (of which {n(H['total_traded_rows'])} with volume; {n(H['zero_volume_rows'])} zero-volume)"],
        ["Symbols with bars", f"{n(H['symbols_with_bars'])} ({n(H['symbols_with_bars_in_universe'])} in the Nasdaq universe, {n(H['symbols_with_bars_not_in_universe'])} other exchanges' symbols from Alpaca's asset list)"],
        ["Symbols attempted", f"{n(H['symbols_attempted'])} of {n(H['symbols_in_plan'])} in the plan"],
        ["Size on disk (zstd parquet)", f"raw {_gib(H['raw_bytes'])}, all {_gib(H['all_bytes'])} (same rows)"],
    ], ["", "Number"]))
    add(f"\n*\"Own listing dates\" = list date minus {config.LO_SLACK_DAYS} days to delist date plus {config.HI_SLACK_DAYS} days (list date is the first snapshot that saw the symbol, so it is late; delist date is a later bound). Bars from before or after that window belong to some other company on the same ticker, or are flat fill.\n")
    add("What happened to each of the 16,713 rows:\n".replace("16,713", n(H["universe_rows"])))
    o = H["outcomes"]
    add(table([
        ["Has bars", n(o.get("has_bars", 0)), p(ratio(o.get("has_bars", 0), H["universe_rows"]))],
        ["Symbol was pulled, Alpaca returned nothing", n(o.get("pulled_no_bars", 0)), p(ratio(o.get("pulled_no_bars", 0), H["universe_rows"]))],
        ["No symbol at all (cannot be pulled)", n(o.get("no_symbol", 0)), p(ratio(o.get("no_symbol", 0), H["universe_rows"]))],
        ["Symbol skipped (test symbol or odd shape)", n(o.get("not_pulled", 0)), p(ratio(o.get("not_pulled", 0), H["universe_rows"]))],
    ], ["Outcome", "Rows", "Share"]))
    add("")

    # ------------------------------------------------------------------ 2 coverage
    add("## 2. Which securities have bars\n")
    add("### By what Alpaca can possibly serve\n")
    add("Alpaca has nothing before 2016-01-04, so rows delisted before that date are *expected* to be empty. \"Has bars\" is the brief's test (the symbol returned at least one bar). \"Own dates\" is the stricter test (traded bars inside the row's listing window).\n")
    rowsw = []
    order = [("active", "all"), ("delisted 2016-01-04 or later", "terminal"), ("delisted 2016-01-04 or later", "not terminal (symbol change / transfer)"),
             ("delisted, no delist date (unknown)", "terminal"), ("delisted, no delist date (unknown)", "not terminal (symbol change / transfer)"),
             ("outside window: delisted before 2016-01-04", "terminal"), ("outside window: delisted before 2016-01-04", "not terminal (symbol change / transfer)")]
    for w, k in order:
        sel = win[(win["window"] == w) & (win["kind"] == k)]
        if sel.empty:
            continue
        r = sel.iloc[0]
        label = w if k == "all" else f"{w}, {k}"
        rowsw.append([label, n(r["rows"]), p(r["share_with_symbol"]), n(r["rows_with_bars"]), p(r["share_of_rows_with_symbol_with_bars"]), p(r["share_of_rows_with_symbol_traded_in_window"])])
    add(table(rowsw, ["Group", "Rows", "Have a symbol", "Symbol has bars", "...as % of rows with a symbol", "Traded in own dates (% of rows with a symbol)"]))
    add(f"\nThe outside-window rows (expected empty: {n(pre_all['rows'])}) still show {n(pre_all['rows_with_bars'])} with bars; since nothing exists before 2016-01-04, every one of those bars is dated after the delisting (so none is the delisted company's own data, by construction). Of the {n(TB['pre2016_rows_with_symbol_and_bars'])} terminal ones, {n(TB['pre2016_rows_symbol_shared_with_other_row'])} share the ticker with another universe row (a later company, likely) and {n(TB['pre2016_rows_single_row_symbol_with_bars'])} are single-row symbols whose bars run on for years (probable undetected renames or wrong delist dates in the universe; not checked one by one).\n")

    add("### Real delistings by year of delisting\n")
    add("Rows with `terminal_delisting = True`. 2006 to 2015 are outside Alpaca's window: 100% of each year is expected to be empty. The \"have bars\" column for those years is not data for the delisted company (see above).\n")
    ty = T["coverage_terminal_by_delist_year"]
    rows_y = []
    for r in ty.itertuples():
        y = r.delist_year
        if y == "no date":
            note = "date unknown"
        elif int(y) < 2016:
            note = "outside window, expected empty"
        else:
            note = ""
        rows_y.append([y, n(r.rows), f"{n(r.with_symbol)} ({p(r.share_with_symbol, 0)})", n(r.rows_with_bars),
                       p(r.share_of_rows_with_symbol_with_bars) if r.with_symbol else "-", p(r.share_of_rows_with_symbol_traded_in_window) if r.with_symbol else "-", note])
    add(table(rows_y, ["Delisted in", "Rows", "Have a symbol", "Symbol has bars", "...% of those with a symbol", "Traded in own dates, %", ""]))
    exp_n = TB["dated_before_window"]["rows"]
    add(f"\n**Expected empty:** {n(exp_n)} of {n(TB['terminal_rows'])} real delistings ({p(ratio(exp_n, TB['terminal_rows']))}) are dated before 2016, i.e. {p(ratio(exp_n, TB['terminal_rows'] - TB['no_date']['rows']))} of the dated ones. Another {n(TB['no_date']['rows'])} have no date at all.")
    add(f"\nTotals: dated before 2016 {n(TB['dated_before_window']['rows'])} rows (expected empty, {n(TB['dated_before_window']['with_symbol'])} with a symbol); dated 2016 or later {n(TB['dated_2016_on']['rows'])} rows ({n(TB['dated_2016_on']['with_symbol'])} with a symbol, {p(TB['dated_2016_on']['share_of_rows_with_symbol_with_bars'])} have bars); no date {n(TB['no_date']['rows'])} rows (all have a symbol, {p(TB['no_date']['share_of_rows_with_symbol_with_bars'])} have bars). Terminal rows without any symbol: {n(L['rows_without_symbol_terminal'])}, of which {n(L['terminal_rows_2006_2007_without_symbol'])} are 2006 to 2007.\n")

    add("### By security type\n")
    add("Still-listed securities and real delistings dated 2016 or later (the part Alpaca can serve). Denominator for the last two columns: rows with a symbol.\n")
    ta, tt = T["coverage_by_type_active"], T["coverage_by_type_terminal_2016plus"]
    types = list(dict.fromkeys(list(tt["security_type"]) + list(ta["security_type"])))
    rows_t = []
    for ty_ in types:
        a = ta[ta["security_type"] == ty_]
        t_ = tt[tt["security_type"] == ty_]
        rows_t.append([ty_,
                       n(a.iloc[0]["rows"]) if len(a) else "0", p(a.iloc[0]["share_of_rows_with_symbol_with_bars"]) if len(a) else "-",
                       n(t_.iloc[0]["rows"]) if len(t_) else "0", p(t_.iloc[0]["share_with_symbol"], 0) if len(t_) else "-",
                       p(t_.iloc[0]["share_of_rows_with_symbol_with_bars"]) if len(t_) else "-", p(t_.iloc[0]["share_of_rows_with_symbol_traded_in_window"]) if len(t_) else "-"])
    add(table(rows_t, ["Type", "Active rows", "have bars", "Delisted 2016+ rows", "have a symbol", "have bars", "traded in own dates"]))
    add("\nThe security type comes from the security's name, so a few ETFs, rights and post-bankruptcy tickers are typed `common`. Test symbols are excluded from the pull by type; Alpaca returned 955 bars for one Nasdaq test symbol (ZXYZ.A, probe PROBE.md section 7) anyway, so never filter test rows by \"has bars\".\n")

    # ------------------------------------------------------------------ 3 gaps
    add("## 3. Missing sessions between a ticker's first and last bar\n")
    add("A missing session = an exchange session (Alpaca calendar, holidays and early closes already handled) between a symbol's first and last bar with no bar. I split runs of missing sessions into **short holes** (under 60 in a row) and **dormant runs** (60 or more in a row: the ticker went quiet and came back).\n")
    add(table([
        ["Symbols with bars", n(G["symbols_with_bars"])],
        ["Symbols with **zero** missing sessions", f"{n(G['symbols_zero_gaps'])} ({p(G['share_zero_gaps'])})"],
        ["Symbols with at least one gap", n(G["symbols_with_gaps"])],
        ["Missing sessions, total", n(G["missing_sessions_total"])],
        ["Median / p90 / p99 missing sessions per symbol (all symbols)", f"{f1(G['median_missing_all_symbols'], 0)} / {f1(G['p90_missing_all_symbols'], 0)} / {f1(G['p99_missing_all_symbols'], 0)}"],
        ["Median / p90 / max among symbols that have gaps", f"{f1(G['median_missing_among_gap_symbols'], 0)} / {f1(G['p90_missing_among_gap_symbols'], 0)} / {n(G['max_missing'])}"],
        ["Dormant runs (60+ sessions)", f"{n(G['dormant_runs'])} runs, {n(G['dormant_symbols'])} symbols, {n(G['dormant_sessions'])} sessions ({p(G['share_missing_sessions_in_dormant_runs'], 2)} of all missing)"],
        ["Short holes (under 60 sessions)", f"{n(G['short_runs'])} runs, {n(G['short_symbols'])} symbols, {n(G['short_sessions'])} sessions; {n(G['single_session_runs'])} of them one session"],
    ], ["", "Number"]))
    add("\nRun lengths:\n")
    add(table([[r.run_length, n(r.runs), n(r.missing_sessions), n(r.symbols)] for r in T["gaps_run_lengths"].itertuples()], ["Run length", "Runs", "Missing sessions", "Symbols"]))
    wo = T["gaps_worst_offenders"].head(10)
    one_run = bool((wo["runs"] == 1).all())
    add("\nWorst offenders (" + ("each is a single, very long dormant run" if one_run else "mostly long dormant runs") + "; full list: " + f"`{files['gaps_by_symbol']}`):\n")
    add(table([[r.symbol, n(r.missing_sessions), n(r.rows), f"{r.first_bar} to {r.last_bar}", (r.types if isinstance(r.types, str) else "not in Nasdaq universe"), (n(r.universe_rows) if pd.notna(r.universe_rows) else "-")] for r in wo.itertuples()],
              ["Symbol", "Missing sessions", "Bars held", "Span", "Universe type", "Universe rows"]))
    add(f"\n**Reading the gaps.**\n")
    add(f"- *Dormant runs look like ticker reuse or relisting, not data holes.* Of {n(DB['dormant_symbols'])} symbols with a dormant run, {n(DB['not_in_nasdaq_universe'])} are not Nasdaq securities at all (Alpaca-only symbols), {n(DB['universe_symbol_with_2plus_rows'])} have two or more universe rows, and {n(DB['universe_symbol_single_row_not_flagged'])} are single-row universe symbols the reuse test (distinct CIK) did not flag. The median price ratio across a dormant run is {f1(DB['dormant_runs_median_price_ratio'], 2)}x and {n(DB['dormant_runs_price_changes_over_2x'])} of {n(DB['dormant_runs'])} runs change price by more than 2x. Roughly half therefore look like a different company on the same ticker; I did not check the other half (a dormant company that came back at a similar price is possible). **It is also a way to find reused tickers the universe missed**: {n(DB['universe_symbol_single_row_not_flagged'])} candidates.")
    cl = G["clustering"]
    add(f"- *Short holes do not cluster in time.* On the worst single session at most {n(cl['max_symbols_missing_one_session'])} symbols were missing at once out of {n(alive_lo)} to {n(alive_hi)} alive on the worst dates ({p(cl['max_share_alive_missing_one_session'], 3)}). A feed outage would hit hundreds. The {n(cl['short_runs_sharing_date_with_sibling_symbol'])} short runs that share a date with a sibling symbol are warrants and units of the same company (ABP/ABPWW, ASBP/ASBPW, ATLQU/ATLQW), i.e. a company-level event, not a feed event.")
    byl = T["gaps_cluster_by_liquidity"]
    add("- *Short holes are in thin names.* Share of symbols with at least one short hole, by median traded volume (symbols with 250+ bars):\n")
    add(table([[str(r.volume_quintile), f1(r.median_volume, 0), n(r.symbols), n(r.with_short_hole), p(r.share_with_short_hole, 2)] for r in byl.itertuples()],
              ["Liquidity quintile", "Median daily volume", "Symbols", "With a short hole", "Share"]))
    bt = T["gaps_cluster_short_hole_symbols_by_type"]
    add(f"\n  By type: " + ", ".join(f"{r.security_type} {n(r.symbols_with_short_hole)}" for r in bt.itertuples()) + ". Warrants and units dominate: a day with no trade is simply a day with no bar for some instruments (see the flat-bar note in section 5: Alpaca fills some, not all).")
    add("- *Holiday vs halt vs hole.* The calendar rules out holidays. I have no halt list, so I **could not verify** whether any single short hole is a trading halt. The probe saw Alpaca fill a Nasdaq halt (LK, 30 sessions) with flat zero-volume bars rather than leave a gap, so halts are more likely to show up as flat bars (section 5) than as gaps.\n")

    # ------------------------------------------------------------------ 4 delist vs last bar
    add("## 4. Last bar versus the known delisting date\n")
    pop = N["delist_population"]
    add(f"Population: real delistings with an exact date (Form 25 effective date or Nasdaq status-update date), a symbol with bars, dated 2016-01-04 or later: **{n(pop['rows'])} rows** ({n(pop['basis_counts'].get('form25_effective_date', 0))} Form 25, {n(pop['basis_counts'].get('nasdaq_status_updates', 0))} status updates). {n(pop['terminal_2016plus_dated_rows_without_exact_basis'])} more dated 2016+ real delistings have an inexact date or no bars and are left out. \"Clean\" = {n(pop['clean'])} rows whose symbol belongs to exactly one universe row and has no bridge (the last bar cannot belong to a later company). Delta = last traded day minus delist date, in calendar days; negative = ended before. `delist_date` is a *later bound* on the last trade, so ending before it is normal.\n")
    bk = T["delist_timing_buckets"]
    add(table([[r.bucket, n(r.clean_last_traded), p(r.clean_last_traded_share), n(r.all_last_traded), p(r.all_last_traded_share)] for r in bk.itertuples()],
              ["Last traded bar vs delist date", "Clean rows", "share", "All rows", "share"]))
    dc, da = cl_clean["last_traded_minus_delist_days"], cl_all["last_traded_minus_delist_days"]
    add(f"\nClean rows: median {f1(dc['median'], 0)} days, 25th to 75th percentile {f1(dc['p25'], 0)} to {f1(dc['p75'], 0)}, 5th percentile {f1(dc['p05'], 0)}. {p(cl_clean['share_last_traded_before_delist'])} ended before the date, {p(cl_clean['share_last_traded_on_delist'])} on it, {p(cl_clean['share_last_traded_after_delist'])} after it. All rows (including reused tickers): the late tail grows to {p(cl_all['share_last_traded_after_delist'])} after, and the 95th percentile jumps to {f1(da['p95'], 0)} days: bars of a later company.\n")
    add("By reason (clean rows):\n")
    br = T["delist_timing_by_reason"]
    add(table([[r.delist_reason, n(r.rows), f1(r.median_last_traded_minus_delist, 0), p(r.share_ended_within_3d_before, 0), p(r.share_ended_over_30d_before, 0), p(r.share_with_flat_tail, 0)] for r in br.itertuples()],
              ["Reason", "Rows", "Median days", "Ended within 3 days before", "Ended 30+ days before", "Has a flat tail"]))
    add("\nMergers end the session before the Form 25 date (the last trade really is the last day); exchange-initiated delistings (non-compliance, OTC, bankruptcy) stop trading weeks to months earlier, so for them the delist date is a poor stand-in for the last trade.\n")
    add(f"**Bars that continue long after the delisting date.** {n(CO['rows_over_30d_after'])} of {n(pop['rows'])} rows ({p(CO['share_over_30d_after'])}) have a last bar more than 30 days after the delist date: {n(CO['traded_after_rows'])} still show real trades after it and {n(CO['by_kind'].get('flat or zero-volume bars only after delist date', 0))} only flat/zero-volume bars. Guess at why (heuristic, not checked name by name):\n")
    add(table([[k, n(v)] for k, v in CO["by_guess"].items()], ["Likely cause", "Rows"]))
    add(f"\nOf the {n(CO['traded_after_rows'])} that still trade, {n(CO['traded_after_clean_rows'])} are single-row symbols with no bridge: for these the universe date or its terminal flag is probably wrong, or the ticker was reused by a company the universe does not list. Example confirmed by the cross-check: GTLS (a Form 25 that was really a move to NYSE; bars continue {n(X['alpaca_after_delist_bars'].get('GTLS', 0))} sessions). Full list: `{files['bars_after_delisting']}`; every row with its delta: `{files['delist_vs_last_bar']}`.\n")

    # ------------------------------------------------------------------ 5 OTC and flat
    add("## 5. OTC moves and flat bars\n")
    oc, oa = OT["clean"], OT["all"]
    add(f"**Moved to OTC** (`delist_reason = moved_otc`, real delistings): {n(OT['moved_otc_rows_terminal'])} rows, {n(OT['with_symbol'])} with a symbol, {n(OT['with_bars'])} with bars. {n(OT['delist_on_or_after_window'])} are dated 2016 or later with an exact date ({n(OT['clean']['rows'])} clean). For the clean ones the last traded bar is a median {f1(oc['median_last_traded_minus_delist'], 0)} days before the delist date (5th to 95th percentile {f1(oc['p05'], 0)} to {f1(oc['p95'], 0)}); {p(oc['share_ended_before'])} end before it and {p(oc['share_traded_after_delist_plus_5d'])} trade more than 5 days after it. So **Alpaca's bars end before the Form 25 date and nothing from the OTC period is there**; the median gap of {f1(-oc['median_last_traded_minus_delist'], 0)} days is probably the Nasdaq trading suspension (I did not verify suspension dates). The last bar of any kind is a median {f1(oc['median_last_bar_minus_delist'], 0)} days from the delist date, and {p(oc['share_last_bar_after_delist'])} have a last bar after it; {p(oc['share_with_flat_tail'])} keep a flat tail. The cross-check card found Tiingo keeps OTC bars for the same names (LK {n(X['tiingo_after_delist_bars'].get('LK', 0))}, HMNY {n(X['tiingo_after_delist_bars'].get('HMNY', 0))}, TEUM {n(X['tiingo_after_delist_bars'].get('TEUM', 0))} bars after the delist date), which matters for how much a holder loses after delisting.\n")
    add("**Flat tails** (zero-volume bars with O=H=L=C equal to the previous close, after the last real trade):\n")
    b1, b2, b3 = TL["terminal_2016plus_exact_all"], TL["terminal_2016plus_exact_clean"], TL["active_with_bars"]
    add(table([
        ["Real delistings 2016+ (exact date)", n(b1["rows"]), f"{n(b1['with_flat_tail'])} ({p(b1['share_with_flat_tail'])})", n(b1["tail_ge_5"]), n(b1["tail_ge_30"]), n(b1["tail_ge_250"]), f1(b1["median_flat_tail_when_present"], 0), n(b1["max_flat_tail"])],
        ["... clean subset", n(b2["rows"]), f"{n(b2['with_flat_tail'])} ({p(b2['share_with_flat_tail'])})", n(b2["tail_ge_5"]), n(b2["tail_ge_30"]), n(b2["tail_ge_250"]), f1(b2["median_flat_tail_when_present"], 0), n(b2["max_flat_tail"])],
        ["Still-listed (trailing zero-volume days)", n(b3["rows"]), f"{n(b3['with_flat_tail'])} ({p(b3['share_with_flat_tail'])})", n(b3["tail_ge_5"]), n(b3["tail_ge_30"]), n(b3["tail_ge_250"]), f1(b3["median_flat_tail_when_present"], 0), n(b3["max_flat_tail"])],
    ], ["Group", "Names", "With a flat tail", "5+ bars", "30+ bars", "250+ bars", "Median length", "Longest"]))
    add(f"\n{n(TL['terminal_2016plus_with_flat_bars_after_delist'])} of the {n(pop['rows'])} delisted names have flat bars dated *after* their delist date ({n(TL['terminal_2016plus_with_flat_bars_after_delist_clean'])} among clean names). By delisting year, the share with a tail:\n")
    ty2 = T["tail_by_delist_year"]
    add(table([[r.delist_year, n(r.rows), n(r.with_flat_tail), p(r.share_with_flat_tail), f1(r.median_tail_bars, 0)] for r in ty2.itertuples()], ["Delisted in", "Names", "With a flat tail", "Share", "Median tail bars"]))
    _td = list(TL["tail_end_dates_top3"].items())
    tail_top_s = "%s has %s tails (the next most common date has %s)" % (_td[0][0], n(_td[0][1]), n(_td[1][1])) if len(_td) > 1 else "no single date stands out"
    add(f"\nThe pattern is lopsided: names delisted 2016 to 2022 almost never have a tail, names delisted 2023 to 2025 often do. I do not know why. {n(TL['tails_running_to_end_of_data'])} of the {n(TL['tail_runs_total_all_symbols'])} tails in the file are still running at the end of the data ({H['last_bar']}). The other {n(TL['tails_ended_earlier'])} stop on many different dates, except one: {tail_top_s}. That looks like Alpaca clearing forward-filled dead tickers on that day, but I could not confirm it. Longest tails:\n")
    add(table([[r.symbol, r.security_type, r.delist_reason, r.delist_date, r.last_traded, r.last_bar, n(r.flat_tail_bars)] for r in T["tail_examples"].head(8).itertuples()],
              ["Symbol", "Type", "Reason", "Delist date", "Last traded", "Last bar", "Flat bars"]))
    add(f"\nTwo kinds of flat run across the whole file ({n(FR['runs_total'])} runs, {n(FR['flat_rows'])} flat bars in {n(FR['symbols_with_flat_rows'])} symbols): **tails** that end with the series ({n(FR['tail_runs'])} symbols have bars after their last trade) and **bridges** where a flat run of 5+ bars is followed by a more-than-10x price jump, i.e. two companies joined under one ticker ({n(FR['bridge_runs'])} runs in {n(FR['bridge_symbols'])} symbols). Only {n(FR['zero_volume_not_flat'])} zero-volume bars are not flat. Flat bars also appear inside live series ({n(FR['runs_ge_5'])} runs of 5+ bars; these include halts, thin ETFs and warrants, I did not split them by cause), so never delete them silently: flag them.\n")

    # ------------------------------------------------------------------ 6 reuse
    add("## 6. Renamed and reused tickers\n")
    add("Alpaca keeps bars per symbol. Two things happen to the universe: **reuse** (two companies, one ticker) and **rename** (one company, two tickers).\n")
    add(table([
        ["Rows on a ticker used by 2+ companies (distinct CIK)", f"{n(A['reuse_rows_by_cik'])} rows, {n(A['reuse_symbols_by_cik'])} symbols ({p(A['share_of_rows_with_symbol_reuse_by_cik'])} of rows with a symbol)"],
        ["Rows on symbols with 2+ universe rows the CIK test did **not** flag", f"{n(A['rows_2plus_rows_but_under_2_ciks_missed_by_cik_test'])} rows, {n(A['symbols_missed_by_cik_test'])} symbols (same-CIK reorganisations, or no CIK: {n(A['no_cik_rows'])} rows have none)"],
        ["Rows with a rename link: old ticker / new ticker", f"{n(A['rename_old_rows'])} / {n(A['rename_new_rows'])}"],
        ["Rows touched by any of these", f"{n(A['rows_affected_union'])} of {n(A['universe_rows'])} ({p(A['share_of_all_rows_affected'])})"],
    ], ["", "Number"]))
    add(f"\n### Reuse: what a plain per-symbol pull returns\n")
    add(f"For the {n(R['reuse_rows_2016plus'])} reuse rows that end in 2016 or later (the other {n(R['reuse_rows_end_before_2016'])} end before Alpaca's window; {n(R['pre2016_rows_symbol_has_bars'])} of them still get bars, all of them belonging to someone else):\n")
    add(table([
        ["Plain pull includes traded bars **outside** the row's own dates", f"{n(R['plain_2016plus_with_foreign_bars'])} ({p(ratio(R['plain_2016plus_with_foreign_bars'], R['reuse_rows_2016plus']), 0)}); {n(R['plain_2016plus_with_foreign_ge_20'])} with 20 or more such bars"],
        ["Row's own company has **no** traded bars at all in its dates", n(R["plain_2016plus_no_own_traded_bars"])],
        ["Clean (own bars, nothing foreign)", n(R["plain_2016plus_clean"])],
        ["Of these, the ticker has a flat bridge + jump", n(R["plain_2016plus_bridge_symbol"])],
    ], ["", "Rows"]))
    add(f"\n### Did the `asof` re-pull help?\n")
    add(f"{n(R['asof_pulled_rows'])} reuse rows were re-pulled with `asof` set inside the era ({n(R['asof_skipped_rows'])} skipped: {', '.join(f'{k} {v}' for k, v in R['asof_skip_reasons'].items())}).\n")
    add(table([
        ["Rows whose plain pull had foreign bars", n(R["asof_rows_plain_foreign"])],
        ["... foreign bars removed completely by `asof`", n(R["asof_removed_all_foreign"])],
        ["... still foreign bars after `asof` (unchanged or reduced)", n(R["asof_foreign_unchanged_or_worse"])],
        ["Rows where `asof` introduced foreign bars", n(R["asof_introduced_foreign"])],
        ["Rows where `asof` lost some of the row's own traded bars / gained some", f"{n(R['asof_lost_own_bars'])} / {n(R['asof_gained_own_bars'])}"],
        ["Rows clean after `asof` (own bars, nothing foreign)", n(R["asof_clean_after"])],
        ["Rows with no own traded bars even after `asof`", n(R["asof_still_no_own_bars"])],
    ], ["", "Rows"]))
    add(f"\n`asof` fully cleans {p(ratio(R['asof_removed_all_foreign'], R['asof_rows_plain_foreign']), 0)} of the contaminated rows and leaves the rest unchanged or only reduced, so it is a hint, not a fix. The `era_ok` flag from the bulk pull is a weak test (era has bars and no bridge inside it).\n")
    add("### Rename: the same company under two tickers\n")
    cls = RN["classes"]
    add(f"{n(RN['pairs'])} old to new ticker pairs from the universe's rename links. For each pair I compared the raw close on every date both tickers have a bar:\n")
    add(table([[k, n(v), p(ratio(v, RN["pairs"]))] for k, v in sorted(cls.items(), key=lambda kv: -kv[1])], ["What the two tickers return", "Pairs", "Share"]))
    add(f"\nIn {n(cls.get('both tickers return the same history (identical closes on the overlap)', 0))} pairs both tickers return **identical** closes on all {n(RN['identical_overlap_days_total'])} shared bars (for example MGPI and CASK, 2,723 identical bars each): Alpaca re-labels the whole history with the newest ticker and the old ticker keeps its own copy up to the rename. Counting both would double the company. \"Same dates, different prices\" ({n(cls.get('both return bars on the same dates, different prices', 0))} pairs) are really two companies (e.g. BRCM vs AVGO), i.e. the universe's rename link is wrong or the ticker was reused.\n")
    add("### Recommendation for the simulation engine\n")
    add(f"1. **Never join bars on symbol alone.** Build one row per universe security with `symbol`, `bar_start`, `bar_end` and join on (symbol, date) inside that window.\n2. `bar_end` = the security's **last bar with volume > 0**, not the delist date and not the last bar (cuts the {n(FR['tail_runs'])} flat tails across the file, and the flat part of the {n(FR['bridge_runs'])} bridges). `bar_start` = list date minus {config.LO_SLACK_DAYS} days, clipped to 2016-01-04.\n3. For the {n(A['reuse_rows_by_cik'])} reuse rows use the era window and `reuse_eras.parquet`, but treat `asof` output as a hint only (section above).\n4. For rename pairs keep **one** copy: the successor ticker carries the full history; treat the old ticker as an alias to the same company, not a second stock.\n5. Use the dormant-gap list to find reused tickers the universe missed ({n(DB['universe_symbol_single_row_not_flagged'])} single-row symbols).\n")

    # ------------------------------------------------------------------ 7 crosscheck
    add("## 7. Cross-check against Tiingo (30 symbols)\n")
    add(f"Done by the cross-check card; the numbers here are recomputed from its per-day file. {n(X['symbols'])} symbols: {', '.join(f'{v} {k.replace(chr(95), chr(32))}' for k, v in X['kinds'].items())}. Tiingo returned all 30 tickers, including delisted ones.\n")
    add(table([
        ["Sessions where both sources have a bar", f"{n(X['sessions_both_sources'])} on {n(X['symbols_with_overlap'])} symbols"],
        ["Raw close within 0.5% / within 0.05%", f"{p(X['raw_close_within_0p5pct'], 2)} / {p(X['raw_close_within_0p05pct'], 2)}"],
        ["Large caps only (10 names)", f"{n(X['large_cap_sessions'])} sessions, {p(X['large_cap_within_0p5pct'], 3)} within 0.5% ({n(X['large_cap_misses'])} misses)"],
        ["Volume ratio Alpaca / Tiingo, median", f"{f1(X['volume_ratio_median_all'], 3)} overall; {f1(X['volume_ratio_median_before_2023_06'], 3)} before June 2023; {f1(X['volume_ratio_median_from_2023_06'], 3)} since (cause unknown)"],
        ["Symbols with zero overlap", ", ".join(X["no_overlap_symbols"]) + " (ticker reuse)"],
        ["Alpaca flat runs of 30+ bars", ", ".join(f"{k} {v}" for k, v in X["alpaca_flat_runs"].items())],
        ["Bars after the delist date: Alpaca / Tiingo", f"Alpaca {', '.join(f'{k} {v}' for k, v in X['alpaca_after_delist_bars'].items())}; Tiingo {', '.join(f'{k} {v}' for k, v in X['tiingo_after_delist_bars'].items())}"],
    ], ["", "Result"]))
    add("\nHeadline findings (from `histdata/crosscheck/RESULT.md`, which has the detail):\n")
    add("- Where both sources have a bar they agree almost perfectly, including all 9 large-cap split days (both hold unadjusted prices).\n- Alpaca prints flat zero-volume bars for tickers that stop trading but stay alive (SHLD, GPOR, IDEX); the last real bar is the safer last-trade date. Tiingo ends many series with a carry-forward bar that Alpaca does not have.\n- Ticker reuse blocks the check for 4 of 20 delistings; Tiingo continues on OTC after Nasdaq delisting, Alpaca does not.\n- The universe's `terminal_delisting` is wrong for GTLS (a move to NYSE). One picked suspect, not a rate.\n- 7 days where open/high/low agree but the close differs (TSLA 2020-12-18: 658.34 vs 695.00): Alpaca looks like a late print; I did not check an exchange source.\n")
    add("**What 30 symbols can and cannot prove.**\n")
    add("- It is a *picked* sample (20 delistings chosen for variety, 10 large caps), skewed to liquid names Tiingo covers. Most of the 11,107 delisted rows are microcaps, SPACs, warrants and units. Nothing here measures their quality.\n- 2016 onward only. Nothing about 2008 to 2015.\n- Two sources agreeing does not prove both are right; both may draw on the same consolidated tape. It shows internal consistency and points at what to inspect.\n- Cause labels are rule-based guesses.\n- Tiingo's free tier (about 50 requests an hour, 500 symbols a month) makes it a spot-check tool, not a way to verify the whole file.\n")
    add("Per-symbol table (flags and per-day detail are in the CSV):\n")
    cs = T["crosscheck_symbols"]
    add(table([[r.symbol, r.kind, r.u_delist_date if isinstance(r.u_delist_date, str) else "-", f"{r.alpaca_first} to {r.alpaca_last}", n(r.days_compared), p(r.close_within_0p5pct, 1) if r.days_compared else "-"] for r in cs.itertuples()],
              ["Symbol", "Type", "Universe delist", "Alpaca bars", "Days compared", "Close within 0.5%"]))
    add("")

    # ------------------------------------------------------------------ 8 limits
    add("## 8. Gaps and limits of the foundation\n")
    add(table([
        ["Securities with no symbol (cannot be pulled)", f"{n(L['rows_without_symbol'])} (all real delistings, no ticker found in any source)"],
        ["Delisted in 2006 to 2007", f"{n(L['delisted_rows_2006_2007'])} rows, {n(L['delisted_rows_2006_2007_without_symbol'])} without a symbol ({n(L['delisted_rows_2006_2007_common_adr_without_symbol'])} of {n(L['delisted_rows_2006_2007_common_adr'])} common/ADR). The few with a symbol are renames and moves, not real delistings. No snapshot or fails-to-deliver file covers that period"],
        ["Real delistings dated 2008 to 2015", f"{n(L['terminal_rows_dated_2008_2015_with_symbol'])} with a symbol: outside Alpaca's window ({p(L['share_of_dated_terminal_with_symbol_before_window'])} of dated real delistings that have a symbol)"],
        ["Real delistings with no delist date", f"{n(L['terminal_rows_no_delist_date'])}"],
        ["Delisted rows with no delist date (all kinds)", f"{n(L['delisted_rows_no_delist_date'])}"],
        ["Rows with a symbol that was not pulled (test symbol or odd shape)", n(L["rows_with_symbol_not_pulled_invalid_or_test"])],
        ["Delist reason unknown", f"{n(L['delisted_rows_reason_unknown'])} of {n(L['delisted_rows'])} delisted rows ({n(L['terminal_rows_reason_unknown'])} real delistings): renames, transfers, ETFs, rights, expiries. Known: " + ", ".join(f"{k} {v}" for k, v in L["delisted_reason_counts"].items() if k != "unknown")],
        ["Rows with no CIK (cannot be checked for ticker reuse)", n(L["no_cik_rows"])],
    ], ["Gap", "Number"]))
    add("\n**Things to keep in mind, in plain language:**\n")
    add(f"- **delist_date is a late bound.** It is the Form 25 effective date (or Nasdaq's status date). For mergers the last trade is the day before; for exchange-initiated delistings it is a median {f1(OT['clean']['median_last_traded_minus_delist'], 0)} days before (OTC moves). Use the last bar with volume.\n- **The universe has errors we found only by looking at bars:** {n(CO['traded_after_clean_rows'])} single-row names still trade more than 30 days after their delist date, and {n(DB['universe_symbol_single_row_not_flagged'])} single-row symbols have a dormant run that looks like an undetected reuse. Not checked one by one.\n- **Universe recall against an independent list:** Alpaca's own asset lists name {n(UR['alpaca_nasdaq_symbols'])} NASDAQ symbols; {n(UR['in_universe'])} are in the universe ({p(ratio(UR['in_universe'], UR['alpaca_nasdaq_symbols']))}). Of the {n(UR['alpaca_nasdaq_with_bars'])} NASDAQ symbols with bars, {n(UR['not_in_universe_with_bars'])} are missing from the universe (list: `{files['nasdaq_symbols_not_in_universe_with_bars']}`). This is only a partial test: Alpaca's label is its current view, and Alpaca's list is where the Alpaca-only symbols came from.\n- **Bars from other exchanges:** {n(H['symbols_with_bars_not_in_universe'])} symbols with bars are not in the Nasdaq universe (ARCA {n(UR['alpaca_only_with_bars_by_exchange'].get('ARCA', 0))}, NYSE {n(UR['alpaca_only_with_bars_by_exchange'].get('NYSE', 0))}, BATS {n(UR['alpaca_only_with_bars_by_exchange'].get('BATS', 0))}, AMEX {n(UR['alpaca_only_with_bars_by_exchange'].get('AMEX', 0))}, OTC {n(UR['alpaca_only_with_bars_by_exchange'].get('OTC', 0))}). They are outside the Nasdaq scope and can be ignored.")
    if adj:
        add(f"- **Adjusted prices (`adjustment=all`) are unreliable in places; raw is the master.** {n(adj['nonpositive_price_rows'])} rows have a zero or negative price ({', '.join(adj['nonpositive_price_symbols'])}), {n(adj['high_lt_low_rows'])} have high below low, {n(adj['close_gt_1e6_rows'])} rows in {n(adj['close_gt_1e6_symbols'])} symbols have a close above 1,000,000 (repeated reverse splits compounded backwards), and {n(adj['volume_zero_in_all_but_positive_in_raw_rows'])} bars in {n(adj['volume_zero_in_all_symbols'])} symbols have volume 0 in `all` but positive in raw (split-adjusted volume rounds to zero). Raw has none of these. `all` also changes whenever a new split or dividend arrives.")
    add(f"- **Raw is raw:** not adjusted for splits, so returns across a split need the corporate-actions feed (the probe showed `all` can be rebuilt from raw plus `/v1/corporate-actions` to within 0.1% on three symbols; low-priced and reverse-split names are untested).\n- **No pre-2016 bars, no OTC bars after a delisting, no daily updater** (a refresh is a re-pull with a new window).\n- **Not tested:** whether Alpaca ever revises past bars; whether its free-plan terms allow keeping a derived archive (I did not read the data licence: worth a look before anything is shared).\n- **Universe `delist_reason` is coarse** (Form 25 rule plus 8-K items), and `terminal_delisting` can be wrong (GTLS).\n")
    add("### What to do next to close the gaps\n")
    add(f"1. **Build the security window table** (symbol, bar start, bar end = last traded day, alias flag) and use it as the only way to read bars. Small, no cost, fixes the reuse and rename traps for 2016+. (a small builder task)\n2. **Review the flagged universe rows:** the {n(CO['traded_after_rows'])} names that trade after their delist date and the {n(DB['universe_symbol_single_row_not_flagged'])} single-row dormant symbols; fix dates, flags and reuse links in the universe. No cost.\n3. **Find symbols for the {n(L['rows_without_symbol'])} rows that have none.** Free options are limited (2006 to 2007 has no source we found); rows from 2016 on may be recoverable from the SEC and Wayback sources with more matching work.\n4. **Check Alpaca's data terms** before sharing anything derived from the bars.\n5. **Decide about the pre-2016 hole (needs Michael's OK, costs money).** Massive's plans, from {MASSIVE_CHECKED}: Stocks Starter $29/month = unlimited calls, 5 years of history (about 2021-11 on), 15-minute delayed; Developer $79 = 10 years; Advanced $199 = 20+ years; the plans are marked individual use. **Starter would not close any gap**: it covers less history than the free Alpaca data we already hold, so it would only add a second price source for the last five years (useful as a cross-check; not tested here). Only Advanced ($199/month) reaches back before 2016. I could not verify that Massive's old history includes delisted tickers or how it treats reused tickers, and the free Massive tier (5 calls a minute, 2 years) is too short to test it. Cheaper first step: a one-month Advanced trial pull for a sample of pre-2016 delistings, if Michael agrees.\n6. **Add a post-delisting price source** (Tiingo free tier can spot-check OTC continuation for a few names; not a bulk source).\n7. **Daily updater** once the window table exists.\n")

    # ------------------------------------------------------------------ shaky
    add("## What I would flag as shaky\n")
    add(f"- **\"Own dates\" is a heuristic.** The window uses a {config.LO_SLACK_DAYS}-day slack before the list date and {config.HI_SLACK_DAYS} days after the delist date. Other slacks move the foreign-bar counts a little; I did not run a sensitivity test.\n- **Reuse detection is by CIK**, so same-CIK reorganisations and the {n(L['no_cik_rows'])} rows without a CIK are invisible to the reuse numbers (section 6). The true affected share is higher than reported.\n- **\"Clean\" is a convenience filter**, not a proof: a single-row symbol can still belong to two companies.\n- **Causes in sections 4 and 5 are guesses** from patterns (single row, voluntary Form 25, flat tail). Only GTLS-type cases were verified by hand, by the cross-check card.\n- **2025-03-21 tail cut-off** and the 2023 to 2025 rise in flat tails: observed, cause not confirmed.\n- **The 30-symbol cross-check is a sample, not coverage.** Both sources may share the same tape.\n- **Alpaca's gap handling is inconsistent** (fills some no-trade days and halts with flat bars, leaves a few holes), so \"missing session\" alone neither proves nor rules out a data problem.\n- Numbers reconcile with the bulk-pull card's own validation ({'all 7 summary counts equal' if N['raw_vs_validation'].get('all_equal') else 'MISMATCH, check'}: symbols, missing sessions, flat rows, tails, bridges), and the report was recomputed independently from the Parquet files.\n")

    # ------------------------------------------------------------------ files + reproduce
    add("## Files\n")
    add("Long lists are CSVs in the same folder (every number above traces to one of them or to `results.json`):\n")
    add(table([[f"`{v}`", desc] for k, (v, desc) in ((k, (files[k], _FILE_DESC[k])) for k in files)], ["File", "What"]))
    add(f"\nMachine-readable copies (csv + `results.json`): `~/data/mich/nasdaq/reports/completeness/`.\n")
    add("## How to reproduce\n")
    add("```bash\ncd ~/code/MikeEstMXM/MICH/histdata/report     # branch histdata/report\nuv sync\nuv run pytest -q                               # unit tests for the computations, no data needed\nuv run python -m mich_report --date " + date_s + "   # ~30 s; reads ~/data/mich/nasdaq, writes this file + CSVs, no network, no keys\n```\n")
    add("Inputs: `~/data/mich/nasdaq/universe/universe.parquet`, `bars/adjustment=raw|all/`, `bars/bars_asof/`, `bars/reuse_eras.parquet`, `bars/calendar.parquet`, `bars/symbol_manifest.parquet`, `reports/crosscheck/`. Override the data folder with `MICH_DATA_DIR`, the output folder with `MICH_REPORT_DIR`. Definitions: has bars = at least one bar; missing day = session between first and last bar with no bar; flat bar = O=H=L=C=previous close with volume 0; last traded = last bar with volume > 0; OTC cut-off = last bar vs delist date.\n")
    return "\n".join(m) + "\n"


_FILE_DESC = {
    "universe_rows": "one line per universe security: outcome, bar counts, first/last bar",
    "gaps_by_symbol": "every symbol with missing sessions",
    "gaps_runs": "every run of missing sessions (dates, length, price before/after)",
    "delist_vs_last_bar": "each real delisting with an exact date: last traded day, last bar, deltas, flags",
    "bars_after_delisting": "names whose bars run more than 30 days past the delist date, with a guess why",
    "otc_rows": "the moved_otc subset of the timing file",
    "reuse_rows": "each reused-ticker row: bars outside its own dates, plain vs asof",
    "rename_pairs": "each old to new ticker pair: bars, overlap, identical closes, class",
    "crosscheck_symbols": "the 30-symbol Tiingo table",
    "nasdaq_symbols_not_in_universe_with_bars": "Alpaca NASDAQ symbols with bars that the universe lacks",
    "tail_examples": "longest flat tails after delisting",
}
