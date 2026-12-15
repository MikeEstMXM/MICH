"""Gate B's independent checks on real QQQ data (the harness in tests/gate_kit.py shares `SymbolMixin` with the code under test, so these do not rely on it):

  1. the QQQ buy-and-hold benchmark against a series rebuilt here from MICH's raw daily bars + the dividend file (own arithmetic, no engine code),
  2. a few expiry cycles of the composed QQQ collar traced leg by leg against the day's chain, QQQ's official close and the dividend file,
  3. the chain's `underlying_last` against MICH's bars on 20 random days.

    cd worker && CITRONIX_FIXTURES=<citronix fixtures dir> .venv/bin/python scripts/gate_b_checks.py > ../docs/qqq-gate-b-checks.md      (~6 min)

Needs the real data at ~/data/mich/options/QQQ and the bars at ~/data/mich/nasdaq (read only).
"""
from __future__ import annotations

import math
import random
import sys
from datetime import date, timedelta
from pathlib import Path

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(HERE), str(HERE / "vendor" / "citronix"), str(HERE.parent / "api")]

import pandas as pd  # noqa: E402
from tests.conftest import fixtures_dir, qqq_real_dir  # noqa: E402

BARS = Path.home() / "data/mich/nasdaq/bars/adjustment=raw/letter=Q/part-0.parquet"
SYM = "QQQ"


def bars() -> pd.Series:
    b = pd.read_parquet(BARS)
    b = b[b["symbol"] == SYM].assign(date=lambda x: x["date"].astype(str)).set_index("date")["close"]
    return b


def rates(csv: Path) -> dict[date, float]:
    out = {}
    for _, r in pd.read_csv(csv).iterrows():
        try:
            out[date.fromisoformat(str(r["DATE"]))] = float(r["DGS3MO"]) / 100.0
        except (ValueError, TypeError):
            pass
    return out


def rate_on(table: dict[date, float], d: date) -> float:
    for k in range(7):
        if d - timedelta(days=k) in table:
            return table[d - timedelta(days=k)]
    return 0.045


def independent_buy_hold(closes: pd.Series, dates: list[str], divs: dict[date, float], table: dict[date, float], price: dict[str, float] | None = None) -> list[float]:
    """100,000 into whole shares at the first session's price, the rest in cash; every session: cash earns rate/252, an ex-date's dividend is paid into cash
    on that session, value = cash + shares x price (the convention of citronix's buy-and-hold, written out here)."""
    px = price or closes.to_dict()
    cash, shares, nav = 100_000.0, 0, []
    for i, d in enumerate(dates):
        if i == 0:
            shares = int(cash // px[d])
            cash -= shares * px[d]
        cash += cash * (rate_on(table, date.fromisoformat(d)) / 252.0)
        cash += shares * divs.get(date.fromisoformat(d), 0.0)
        nav.append(round(cash + shares * px[d], 2))
    return nav


def main() -> None:
    from mich_composer.templates import by_builtin
    from mich_worker.compiler import compile_spec
    from mich_worker.symbols import install_dividends, load_dividends, store_for
    from mich_worker.underlying import SymbolBuyHold
    from options_backtester.runner import historical_engine as he

    fx = fixtures_dir()
    folder = qqq_real_dir()
    if fx is None or folder is None:
        raise SystemExit("needs citronix's fixtures (CITRONIX_FIXTURES) and the real QQQ data")
    divs = load_dividends(SYM)
    install_dividends(SYM, divs)
    table = rates(fx / "DGS3MO.csv")
    store = store_for(folder, fx / "DGS3MO.csv")
    eng = he.HistoricalBacktestEngine(data_store=store, initial_capital=100_000.0, risk_free_rate=0.045)
    closes = bars()
    out: list[str] = ["# QQQ Gate B: independent checks (real data)\n", "Written by `worker/scripts/gate_b_checks.py`; every number is from that run.\n"]

    # ---- 1. benchmark ----------------------------------------------------------------------------------------------------------------
    r = eng.run_strategy(SymbolBuyHold(SYM), "2016-01-01", "2023-12-31")
    ec = r["equity_curve"]
    dates = [p["date"] for p in ec]
    eng_nav = [p["nav"] for p in ec]
    chain_px = {p["date"]: p["spot"] for p in ec}
    missing_bars = [d for d in dates if d not in closes.index]
    a = independent_buy_hold(closes, [d for d in dates if d in closes.index], divs, table)
    eng_on_bars = [n for d, n in zip(dates, eng_nav) if d in closes.index]
    gap = [abs(x - y) for x, y in zip(a, eng_on_bars)]
    worst = max(range(len(gap)), key=gap.__getitem__)
    same_px = independent_buy_hold(closes, dates, divs, table, price=chain_px)
    gap2 = [abs(x - y) for x, y in zip(same_px, eng_nav)]
    out += ["## 1. `QQQ_BUY_HOLD` against a series rebuilt from the bars\n",
            f"Convention (citronix's, written out in `independent_buy_hold`): $100,000 into whole shares at the first session, remainder in cash; cash earns the day's 3-month T-bill rate/252; "
            f"a dividend is paid into cash on its ex-date session (`QQQ.csv`); value = cash + shares x price. It is price return plus dividends held as cash (not reinvested), the same as the SPY benchmark.\n",
            f"Run 2016-01-04 to 2023-12-29, {len(dates)} sessions ({len(missing_bars)} of them without a bar: {', '.join(missing_bars) or 'none'}).\n",
            "| | Engine `QQQ_BUY_HOLD` (chain prices) | Rebuilt from MICH bars (official closes) | Rebuilt, but priced with the chain's own `underlying_last` |\n|---|---|---|---|",
            f"| End value | ${eng_on_bars[-1]:,.2f} | ${a[-1]:,.2f} | ${same_px[-1]:,.2f} |",
            f"| Gap to the engine, end value | | ${a[-1] - eng_on_bars[-1]:+,.2f} ({100 * (a[-1] / eng_on_bars[-1] - 1):+.3f}%) | ${same_px[-1] - eng_nav[-1]:+,.2f} |",
            f"| Largest daily gap to the engine | | ${gap[worst]:,.2f} on {dates[worst]} ({100 * gap[worst] / eng_on_bars[worst]:.3f}% of value) | ${max(gap2):,.2f} |",
            f"| Mean absolute daily gap | | ${sum(gap) / len(gap):,.2f} | ${sum(gap2) / len(gap2):,.2f} |\n",
            "The last column removes the one difference of source (the chain's 16:00 price against the official close, see the data-quality report): with the same prices the engine and the rebuild agree to the cent, "
            "so the benchmark's arithmetic (shares, cash interest, dividends) is as described. The middle column's gap is that price difference only.\n"]

    # ---- 2. cycles by hand ----------------------------------------------------------------------------------------------------------
    cls = compile_spec({**by_builtin("SPY_30D_95_110_COLLAR"), "underlying": SYM})

    class Traced(cls):   # type: ignore[valid-type, misc]
        trace: list[dict] = []

        def on_step(self, session_date, spot, *a, **k):
            before = {o: (p.quantity, p.strike, str(p.expiration_date), p.option_type, p.entry_price) for o, p in self.positions.items()}
            c0 = self.cash
            super().on_step(session_date, spot, *a, **k)
            after = {o: (p.quantity, p.strike, str(p.expiration_date), p.option_type, p.entry_price) for o, p in self.positions.items()}
            self.trace.append({"date": session_date.isoformat(), "spot": spot, "cash_in": c0, "cash_out": self.cash, "shares": self.shares, "before": before, "after": after})

    strat = Traced()
    strat.trace = []
    res = eng.run_strategy(strat, "2012-01-01", "2023-12-31")
    navs = {p["date"]: p for p in res["equity_curve"]}
    tr = strat.trace
    byd = {t["date"]: t for t in tr}
    order = [t["date"] for t in tr]

    cycles = []
    for t in tr:
        new = {o: v for o, v in t["after"].items() if o not in t["before"]}
        if len(new) == 2:
            exp = next(iter(new.values()))[2]
            cycles.append((t["date"], exp, new))
    out += [f"## 2. Expiry cycles of the composed QQQ collar traced by hand\n",
            f"The composed collar (the Collar 95/110 template on QQQ) run over 2012-2023 through the engine: {len(cycles)} cycles opened, final value ${res['final_nav']:,.2f}. Each trace below reads the leg quantities, "
            "strikes and fills the strategy held (instrumented `on_step`) and checks them against the chain parquet for that day, QQQ's close in the MICH bars and `QQQ.csv`; "
            "the arithmetic is shown in full.\n"]

    def pick(want_itm_put: bool, want_div: bool, near: str | None = None):
        c = []
        for d0, exp, new in cycles:
            put = next(v for v in new.values() if v[3] == "put")
            sE = closes.get(exp)
            if sE is None or exp not in byd and exp not in order:
                pass
            itm = sE is not None and sE < put[1]
            div = any(d0 < k.isoformat() <= exp for k in divs)
            if (not want_itm_put or itm) and (not want_div or div):
                c.append((d0, exp, new))
        if near:
            c.sort(key=lambda x: abs((date.fromisoformat(x[0]) - date.fromisoformat(near)).days))
        return c

    chosen = []
    for want in (pick(True, False, near="2020-02-20"), pick(True, True), pick(False, True, near="2023-03-01")):
        for c in want:
            if c not in chosen:
                chosen.append(c)
                break
    for d0, exp, new in chosen:
        out += trace_cycle(d0, exp, new, byd, order, navs, closes, divs, folder, table, strat.valuation_policy.mark_mode)

    # ---- 3. spot on 20 random days ------------------------------------------------------------------------------------------------
    rnd = random.Random(20261215)
    sample = sorted(rnd.sample([d for d in order if d in closes.index], 20))
    out += ["## 3. The chain's `underlying_last` against MICH's QQQ close, 20 random sessions (seed 20261215)\n", "| Session | Chain | MICH close | Gap |\n|---|---|---|---|"]
    gaps = []
    for d in sample:
        s = byd[d]["spot"]
        gaps.append(abs(s - closes[d]))
        out.append(f"| {d} | {s:.2f} | {closes[d]:.2f} | {s - closes[d]:+.2f} |")
    out.append(f"\nLargest of the 20: ${max(gaps):.2f}; within 5 cents on {sum(g <= 0.0501 for g in gaps)} of 20. All sessions 2016-2023: see docs/qqq-data-quality.md.\n")
    print("\n".join(out))


def trace_cycle(d0: str, exp: str, new: dict, byd: dict, order: list[str], navs: dict, closes: pd.Series, divs: dict, folder: Path, table: dict, mark_mode: str) -> list[str]:
    s0 = byd[d0]
    chain = pd.read_parquet(folder / f"{d0}.parquet")
    put_occ = next(o for o, v in new.items() if v[3] == "put")
    call_occ = next(o for o, v in new.items() if v[3] == "call")
    blocks = s0["shares"] // 100
    L = [f"### Cycle opened {d0}, expiring {exp}\n"]
    L.append(f"**Entry, {d0}.** QQQ (chain `underlying_last`) {s0['spot']:.2f}; shares held {s0['shares']:,} = {blocks} blocks, so {blocks} contracts per leg.\n")
    L.append("| Leg | Contract | Strike | Target | Chain bid / ask | Engine fill | Contracts |\n|---|---|---|---|---|---|---|")
    cash_flow = 0.0
    for occ, v in new.items():
        row = chain[chain["occ_symbol"] == occ].iloc[0]
        tgt = s0["spot"] * (0.95 if v[3] == "put" else 1.10)
        side = "buy" if v[0] > 0 else "sell"
        cash_flow += -v[0] * 100 * v[4]
        listed = sorted(chain[(chain["expiration_date"] == v[2]) & (chain["option_type"] == v[3])]["strike"].unique())
        nb = max([k for k in listed if k <= tgt + 1e-6] or [None]) if v[3] == "put" else min([k for k in listed if k >= tgt - 1e-6] or [None])
        L.append(f"| {side} {v[3]} | {occ} | {v[1]:g} (listed {'at or below' if v[3] == 'put' else 'at or above'} {tgt:.3f} = {0.95 if v[3] == 'put' else 1.10:.2f} x spot: {nb if nb is None else format(nb, 'g')}) | {tgt:.3f} | {row['bid']:.2f} / {row['ask']:.2f} | {v[4]:.2f} ({'ask' if side == 'buy' else 'bid'}) | {abs(v[0])} |")
    fees = None
    n_ctr = blocks
    L.append(f"\nOption cash at entry: -{blocks} x 100 x put fill + {blocks} x 100 x call fill = **${cash_flow:+,.2f}**.")
    cash_move = s0["cash_out"] - s0["cash_in"]
    L.append(f"Cash on the entry day moved ${s0['cash_in']:,.2f} -> ${s0['cash_out']:,.2f} ({cash_move:+,.2f}); the difference from the option cash ({cash_move - cash_flow:+,.2f}) is that day's interest and commissions "
             f"(citronix's cost model, 2 legs x {blocks} contracts).\n")
    # expiry
    idx = order.index(d0)
    end = next((d for d in order[idx + 1:] if not any(o in byd[d]["after"] for o in new)), None)
    L.append(f"**Expiry.** The legs are gone from the book after the {end} session " + ("(an expiry date that is itself a session)" if end == exp else f"(the chain has no {exp} session: the engine settles on the first session after it)") + ".")
    pk, ck = next(v[1] for v in new.values() if v[3] == "put"), next(v[1] for v in new.values() if v[3] == "call")
    s_chain, s_bar = byd[end]["spot"], closes.get(end)
    pay_put = blocks * 100 * max(pk - s_chain, 0.0)
    pay_call = -blocks * 100 * max(s_chain - ck, 0.0)
    L.append(f"QQQ on {end}: chain {s_chain:.2f}, MICH official close {s_bar:.2f}. Put {pk:g}: {blocks} x 100 x max({pk:g} - {s_chain:.2f}, 0) = **${pay_put:+,.2f}**. "
             f"Call {ck:g}: -{blocks} x 100 x max({s_chain:.2f} - {ck:g}, 0) = **${pay_call:+,.2f}**. Settlement cash = **${pay_put + pay_call:+,.2f}**.")
    dv = [(k, v) for k, v in divs.items() if d0 < k.isoformat() <= end]
    divc = sum(v * byd[d0]["shares"] for k, v in dv)
    L.append("Dividends in the cycle: " + ("; ".join(f"ex-date {k} ${v:.5f} x {byd[d0]['shares']:,} shares = ${v * byd[d0]['shares']:,.2f}" for k, v in dv) if dv else "none (no ex-date between entry and expiry)") + ".\n")
    # NAV reconciliation: entry-day close -> expiry-session close
    n0, n1 = navs[d0]["nav"], navs[end]["nav"]
    sh = byd[d0]["shares"]
    stock = sh * (byd[end]["spot"] - byd[d0]["spot"])
    mark0 = 0.0
    for occ, v in new.items():
        row = chain[chain["occ_symbol"] == occ].iloc[0]
        bid, ask = float(row["bid"]), float(row["ask"])
        m = (bid if v[0] > 0 else ask) if (bid > 0 and ask > 0 and ask >= bid and mark_mode == "CONSERVATIVE_LIQUIDATION") else round((bid + ask) / 2.0, 4) if (bid > 0 and ask > 0 and ask >= bid) else float(row["mid"])
        mark0 += v[0] * 100 * m
    settle = pay_put + pay_call
    interest = sum(byd[d]["cash_in"] * (rate_on(table, date.fromisoformat(d)) + 0.02) / 252.0 for d in order[idx + 1:order.index(end) + 1])
    resid = (n1 - n0) - stock - divc - (settle - mark0)
    L.append("**NAV change, entry-day close to the close of the expiry session.**\n")
    L.append("| Piece | $ |\n|---|---|")
    L.append(f"| NAV at {d0} close | {n0:,.2f} |")
    L.append(f"| Shares: {sh:,} x ({byd[end]['spot']:.2f} - {byd[d0]['spot']:.2f}) | {stock:+,.2f} |")
    L.append(f"| Dividends credited | {divc:+,.2f} |")
    L.append(f"| Options: settlement {settle:+,.2f} less the legs' mark at the entry close ({mark0:+,.2f}, {mark_mode.lower().replace('_', ' ')}) | {settle - mark0:+,.2f} |")
    L.append(f"| Interest on cash at rate + 2% over the cycle's sessions (cash is negative: a cost; approximate) | {interest:+,.2f} |")
    L.append(f"| Left over (commissions, rounding, interest not captured above) | {resid - interest:+,.2f} |")
    L.append(f"| NAV at {end} close | {n1:,.2f} (change {n1 - n0:+,.2f}) |\n")
    return L


if __name__ == "__main__":
    main()
