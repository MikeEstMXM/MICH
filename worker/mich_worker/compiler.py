"""Spec -> citronix strategy.

`compile_spec(spec)` returns a `HistoricalStrategy` subclass (so citronix's own engine runs it: chain loading, mark-to-market NAV,
early-assignment check, the per-day loop) whose `on_step` is written once, here, for every spec. It reuses what the built-in
strategies use: the same expiry choice, the same strike choice, `ExecutionMatcher` for fills, `TransactionCostModel` for fees,
`OptionLifecycleManager` for cash settlement at expiry, and the same order of work in a session.

Correctness is pinned by `tests/test_gate.py`: three built-ins written as specs reproduce the built-ins' results.

Rules that are *this* module's, because the built-ins never needed them (documented in docs/composer-spec.md):
* Each leg is a slot with a "next due" date. A leg is (re)opened on the first session on/after that date; every leg due on the same
  session is sent as one combined order, like the built-ins' multi-leg orders. The date is the expiry chosen at entry, so a leg that
  exits early (take profit, stop, close at N days) waits for its cycle's original expiry before it is opened again.
* A cycle whose order cannot be filled is skipped until its expiry (what the built-ins do). A cycle that finds no listed expiry or no
  strike, or whose `when` conditions are not met, is tried again next session.
* `when` conditions are checked when legs are about to be opened, never on positions already held.
* The core is bought once, at the first session. It is not rebalanced.
"""
from __future__ import annotations

import math
from datetime import date
from typing import Any

import numpy as np
import pandas as pd

from options_backtester.ledger.execution import ExecutionMatcher
from options_backtester.runner.historical_engine import BacktestPosition, HistoricalDataStore, HistoricalStrategy

from mich_composer.describe import describe
from mich_composer.spec import spec_hash, validate

from .underlying import SymbolMixin

WINDOW_LO, WINDOW_HI = 2 / 3, 11 / 6   # listed expiries considered: 2/3 .. 11/6 of the target (20..55 days for 30, as the built-ins)
TICK_TOL = 1e-4
DEBIT_LIMIT = 0.05   # a package may cost at most the cash on hand plus this share of the account


def expiry_window(dte: int) -> tuple[int, int]:
    return max(1, round(dte * WINDOW_LO)), round(dte * WINDOW_HI)


def pick_expiry(df: pd.DataFrame, session_date: date, dte: int):
    """The listed expiry nearest to `dte` days out, among those 2/3..11/6 of it away. None if there is none. (Same arithmetic as the
    built-in strategies' `_select_*`, which this reproduces for dte=30.)"""
    lo, hi = expiry_window(dte)
    if "d_diff" not in df.columns:
        df["d_diff"] = (pd.to_datetime(df["expiration_date"]) - pd.to_datetime(session_date)).dt.days
    valid = df[(df["d_diff"] >= lo) & (df["d_diff"] <= hi)]["expiration_date"].unique()
    if len(valid) == 0:
        return None
    exp_dt = pd.to_datetime(valid)
    target = pd.to_datetime(session_date) + pd.Timedelta(days=dte)
    diffs = np.abs((exp_dt - target).total_seconds())
    return valid[diffs.argmin()]


def pick_row(sub: pd.DataFrame, leg: dict, spot: float):
    """The listed contract this leg selects within one expiry. None if the expiry has no such contracts (or no usable deltas)."""
    side = sub[sub["option_type"] == leg["type"]]
    if side.empty:
        return None
    k = leg["strike"]
    if "delta" in k:
        if "delta" not in sub.columns or not (sub["delta"] != 0).any():
            return None
        idx = (side["delta"].abs() - k["delta"]).abs().idxmin()
        return side.loc[idx]
    target = spot * (k["pct_of_spot"] / 100.0)
    snap = k["snap"]
    if snap == "down":
        pool = side[side["strike"] <= (target + TICK_TOL)]
        if not pool.empty:
            return side.loc[pool["strike"].idxmax()]
    elif snap == "up":
        pool = side[side["strike"] >= (target - TICK_TOL)]
        if not pool.empty:
            return side.loc[pool["strike"].idxmin()]
    return side.loc[(side["strike"] - target).abs().idxmin()]


def atm_iv(df: pd.DataFrame, session_date: date, spot: float) -> float | None:
    """ATM implied volatility (decimal): at the expiry nearest 30 days, the strike nearest spot, mean of its call and put."""
    exp = pick_expiry(df, session_date, 30)
    if exp is None:
        return None
    sub = df[df["expiration_date"] == exp]
    if sub.empty:
        return None
    strike = sub.loc[(sub["strike"] - spot).abs().idxmin(), "strike"]
    iv = sub[sub["strike"] == strike]["implied_volatility"].astype(float)
    iv = iv[(iv > 0) & np.isfinite(iv)]
    return float(iv.mean()) if len(iv) else None


def _quote(row: pd.Series, side: str, policy: str) -> dict | None:
    """(bid, ask, mid) the matcher is shown for one leg, or None if the leg cannot be priced.

    skip:             the side we trade must be quoted (ask for a buy, bid for a sell), else the package is not traded (partial covered call).
                      A one-sided market is traded at the quoted side (a put with no bid is bought at its ask, not at half of it).
    use_last:         a missing side is priced at the last trade with the other side made 10% away; never traded = not priced (collar 95/110).
    use_last_or_zero: a missing side is priced at the last trade, or zero, and the other side stays as quoted: a call with no bid is
                      sold at about half its ask (put-spread collar). Whether the matcher then fills is up to its own checks.
    The three exist because the three built-ins differ here; `skip` is the cautious one."""
    bid, ask, last = float(row.get("bid", 0.0)), float(row.get("ask", 0.0)), float(row.get("last", 0.0))
    if policy == "use_last_or_zero":
        if side == "buy" and ask <= 0:
            ask = last
        elif side == "sell" and bid <= 0:
            bid = last
    elif side == "buy":
        if ask <= 0:
            if policy != "use_last" or last <= 0:
                return None
            ask, bid = last, last * 0.90
        elif bid <= 0:
            bid = ask * 0.90 if policy == "use_last" else ask
    else:
        if bid <= 0:
            if policy != "use_last" or last <= 0:
                return None
            bid, ask = last, last * 1.10
        elif ask <= 0:
            ask = bid * 1.10 if policy == "use_last" else bid
    return {"bid": bid, "ask": ask, "mid": (bid + ask) / 2}


def compile_spec(spec_in: dict) -> type[HistoricalStrategy]:
    spec = validate(spec_in)
    digest = spec_hash(spec)
    LEGS: list[dict] = spec["legs"]
    UNDER: str = spec["underlying"]   # the one symbol of this strategy (a per-leg symbol would be read per leg, see spec.leg_underlying)
    CORE = spec["core"]["pct"] / 100.0
    DTE: int = spec["dte"]
    WHEN: dict = spec["when"]
    SLIP: float = float(spec["execution"]["slippage"])
    POLICY: str = spec["execution"]["no_quote"]

    class ComposedStrategy(SymbolMixin, HistoricalStrategy):
        SYMBOL = UNDER
        SPEC = spec
        SPEC_HASH = digest

        def __init__(self) -> None:
            super().__init__(name=f"COMPOSED_{digest[:8]}", description=describe(spec))
            self._fresh()

        # ---- state ----
        def _fresh(self) -> None:
            self._started = False
            self.slot_next: list[date | None] = [None] * len(LEGS)   # a leg is due on the first session on/after this date
            self.leg_of: dict[str, int] = {}                          # open contract -> index of the leg that opened it

        def reset(self, initial_capital: float) -> None:
            super().reset(initial_capital)
            self._fresh()

        # ---- the day ----
        def on_step(self, session_date: date, spot: float, data_store: HistoricalDataStore, spots_history: list[float],
                    risk_free_rate: float, dividend_yield: float) -> None:
            if not self._started:
                self._started = True
                n = int((self.cash * CORE) // spot) if CORE > 0 else 0
                if n > 0:
                    self.shares = n
                    self.cash -= n * spot
                self.base_shares = n
            if self.cash > 0:
                self.cash += self.cash * (risk_free_rate / 252.0)
            elif self.cash < 0:
                self.cash += self.cash * ((risk_free_rate + 0.02) / 252.0)
            if self.shares > 0:
                div_amt = self._dividend(session_date)
                if div_amt > 0:
                    self.cash += self.shares * div_amt
            self._settle_expired(session_date, spot)
            self._run_exits(session_date, spot, data_store, risk_free_rate, dividend_yield)
            self._restore_core(spot)
            self._enter(session_date, spot, data_store, spots_history, risk_free_rate, dividend_yield)
            live = [d for d in self.slot_next if d is not None]
            self.active_expiration = min(live) if live else None

        # ---- expiry ----
        def _settle_expired(self, session_date: date, spot: float) -> None:
            expired = {o: p for o, p in self.positions.items() if p.expiration_date <= session_date}
            if not expired:
                return
            from options_backtester.ledger.lifecycle import OptionLifecycleManager, SettlementMode
            from options_backtester.ledger.portfolio import OptionPosition
            conv = {o: OptionPosition(option_id=o, symbol=o, strike=p.strike, expiration=p.expiration_date, option_type=p.option_type,
                                      quantity=p.quantity, average_open_price=getattr(p, "entry_price", 0.0)) for o, p in expired.items()}
            _, cash_delta, _ = OptionLifecycleManager(settlement_mode=SettlementMode.CASH_PAYOFF).process_expirations(
                conv, session_date, {self.SYMBOL: spot})
            self.cash += cash_delta
            for o in expired:
                self._forget(o)

        def _forget(self, occ: str) -> None:
            self.positions.pop(occ, None)
            self.leg_of.pop(occ, None)

        # ---- early exits ----
        def _run_exits(self, session_date: date, spot: float, data_store, rf: float, dy: float) -> None:
            watch = {o: LEGS[i] for o, i in self.leg_of.items() if o in self.positions and LEGS[i]["exit"]["type"] != "expiry"}
            if not watch:
                return
            quotes = None
            for occ, leg in watch.items():
                pos, ex = self.positions[occ], leg["exit"]
                if ex["type"] == "close_at_dte":
                    if (pos.expiration_date - session_date).days <= ex["dte"]:
                        self._close(occ, session_date, data_store, rf, dy)
                    continue
                if quotes is None:
                    meta = {o: {"strike": p.strike, "expiration_date": p.expiration_date, "option_type": p.option_type, "iv": p.iv_at_entry}
                            for o, p in self.positions.items()}
                    quotes = data_store.query_quotes(session_date, set(self.positions), contract_meta=meta, risk_free_rate=rf, dividend_yield=dy)
                q = quotes.get(occ)
                if not q or not (q.get("mid") or 0) > 0:
                    continue
                mark, entry, frac = float(q["mid"]), float(pos.entry_price), ex["pct"] / 100.0
                short = pos.quantity < 0
                if ex["type"] == "take_profit_pct":
                    hit = (entry - mark) >= frac * entry if short else mark >= entry * (1 + frac)
                else:
                    hit = (mark - entry) >= frac * entry if short else mark <= entry * (1 - frac)
                if hit:
                    self._close(occ, session_date, data_store, rf, dy, quotes)

        def _close(self, occ: str, session_date: date, data_store, rf: float, dy: float, quotes: dict | None = None) -> None:
            """Close one contract at the natural side (buy back at the ask, sell at the bid) through the matcher; not quoted = try tomorrow."""
            pos = self.positions[occ]
            if quotes is None:
                meta = {occ: {"strike": pos.strike, "expiration_date": pos.expiration_date, "option_type": pos.option_type, "iv": pos.iv_at_entry}}
                quotes = data_store.query_quotes(session_date, {occ}, contract_meta=meta, risk_free_rate=rf, dividend_yield=dy)
            q = quotes.get(occ)
            if not q:
                return
            n, short = abs(int(pos.quantity)), pos.quantity < 0
            bid, ask = float(q.get("bid", 0.0)), float(q.get("ask", 0.0))
            if (short and ask <= 0) or (not short and bid <= 0):
                return
            if short and bid <= 0:
                bid = ask   # a one-sided market: buy back at the ask, not at half of it
            elif not short and ask <= 0:
                ask = bid
            qt = {occ: {"bid": bid, "ask": ask, "mid": (bid + ask) / 2}}
            m = ExecutionMatcher(slippage_factor=SLIP)
            res = m.match_order([{"option_id": occ, "side": "buy" if short else "sell", "ratio_quantity": 1}], quantity=n,
                                limit_price=9999.0 if short else -9999.0, direction="debit" if short else "credit", current_quotes=qt)
            if not res["filled"]:
                return
            self.cash += (-1 if short else 1) * n * 100 * res["fill_price"]
            self._apply_option_transaction_costs(n, num_legs=1)
            self._forget(occ)

        # ---- the core ----
        def _restore_core(self, spot: float) -> None:
            """After shares were called away early, buy them back up to the starting count once no short call is open."""
            if self.base_shares <= self.shares or self.cash < spot:
                return
            if any(p.quantity < 0 and p.option_type == "call" for p in self.positions.values()):
                return
            add = min(self.base_shares - self.shares, int(self.cash // spot))
            if add > 0:
                self.shares += add
                self.cash -= add * spot

        # ---- entries ----
        @staticmethod
        def _cap_cover(active: list[int], counts: dict[int, int], blocks: int) -> None:
            """Rounding each leg separately can add up to more sold contracts than the cover allows (two 0.5 calls on 3 blocks round to 2 + 2).
            Sold calls are limited to the blocks held plus bought calls held to expiry, sold puts to bought puts held to expiry: trim the biggest."""
            def trim(sold: list[int], allowed: int) -> None:
                while sum(counts[i] for i in sold) > allowed:
                    biggest = max(sold, key=lambda i: counts[i])
                    counts[biggest] -= 1
            for kind, base in (("call", blocks), ("put", 0)):
                sold = [i for i in active if LEGS[i]["side"] == "sell" and LEGS[i]["type"] == kind and counts[i] > 0]
                held = sum(counts[i] for i in active if LEGS[i]["side"] == "buy" and LEGS[i]["type"] == kind and LEGS[i]["exit"]["type"] == "expiry" and counts[i] > 0)
                if sold:
                    trim(sold, base + held)

        def _sma_ok(self, spots: list[float], spot: float) -> bool:
            s = WHEN.get("vs_sma")
            if not s:
                return True
            if len(spots) < s["days"]:
                return False   # not enough history yet (the SMA only sees this run's sessions, as citronix's own SMA strategies)
            sma = sum(spots[-s["days"]:]) / float(s["days"])
            return (spot >= sma) == (s["side"] == "above")

        def _iv_ok(self, chain: pd.DataFrame, spot: float, session_date: date) -> bool:
            iv = WHEN.get("iv")
            if not iv:
                return True
            v = atm_iv(chain, session_date, spot)
            return v is not None and ((v * 100.0) > iv["pct"]) == (iv["side"] == "above")

        def _enter(self, session_date: date, spot: float, data_store, spots: list[float], rf: float, dy: float) -> None:
            due = [i for i, d in enumerate(self.slot_next) if d is None or session_date >= d]
            if not due:
                return
            if not self._sma_ok(spots, spot):
                return
            blocks = self.shares // 100
            budget_legs = [i for i in due if "risk_budget_pct" in LEGS[i]["qty"]]
            if not any("per_100_shares" in LEGS[i]["qty"] and int(round(blocks * LEGS[i]["qty"]["per_100_shares"])) > 0 for i in due) and not budget_legs:
                return
            chain = data_store.load_chain_df(session_date)
            if not self._iv_ok(chain, spot, session_date):
                return
            exp = pick_expiry(chain, session_date, DTE)
            if exp is None:
                return
            sub = chain[chain["expiration_date"] == exp]
            exp_date = date.fromisoformat(str(exp)[:10])
            nav = None
            counts: dict[int, int] = {}
            rows: dict[int, Any] = {}
            quotes: dict[str, dict] = {}
            for i in due:   # per-100 legs first as the built-ins size them; a leg that sizes to zero contracts is left out
                q = LEGS[i]["qty"]
                if "per_100_shares" in q:
                    n = int(round(blocks * q["per_100_shares"]))
                    if n <= 0:
                        continue
                    counts[i] = n
                elif i in budget_legs:
                    counts[i] = -1   # sized below, from its price
            active = sorted(counts)
            for i in active:   # all or nothing: a leg with no contract holds the whole package back until tomorrow
                row = pick_row(sub, LEGS[i], spot)
                if row is None:
                    return
                rows[i] = row
            for i in active:   # the built-ins fix the next date as soon as a package is chosen, even if it then cannot fill
                self.slot_next[i] = exp_date
            occs = [str(rows[i]["occ_symbol"]) for i in active]
            if len(set(occs)) < len(occs) or any(o in self.positions for o in occs):
                return
            for i in active:
                qt = _quote(rows[i], LEGS[i]["side"], POLICY)
                if qt is None:
                    return
                quotes[str(rows[i]["occ_symbol"])] = qt
            for i in [j for j in active if counts[j] == -1]:   # budget leg: the year's budget, per cycle, over the cost of one contract
                if nav is None:
                    nav = self.get_nav(session_date, spot, data_store, rf, dy)
                per_cycle = nav * LEGS[i]["qty"]["risk_budget_pct"] / 100.0 * DTE / 365.0
                cost = quotes[str(rows[i]["occ_symbol"])]["ask"] * 100.0
                counts[i] = int(per_cycle // cost) if cost > 0 else 0
            self._cap_cover(active, counts, blocks)
            for i in [j for j in active if counts[j] <= 0]:
                active.remove(i)
                counts.pop(i)
            if not active:
                return
            order = sorted(active)
            g = 0
            for i in order:
                g = math.gcd(g, counts[i])
            legs_order = [{"option_id": str(rows[i]["occ_symbol"]), "side": LEGS[i]["side"], "ratio_quantity": counts[i] // g} for i in order]
            net_mid = sum((1 if LEGS[i]["side"] == "buy" else -1) * (counts[i] // g) * quotes[str(rows[i]["occ_symbol"])]["mid"] for i in order)
            direction = "debit" if net_mid >= 0 else "credit"
            res = ExecutionMatcher(slippage_factor=SLIP).match_order(
                legs_order, quantity=g, limit_price=9999.0 if direction == "debit" else -9999.0, direction=direction, current_quotes=quotes)
            if not res["filled"]:
                return
            if direction == "debit" and g * 100 * res["fill_price"] > max(0.0, self.cash) + DEBIT_LIMIT * (self.cash + self.shares * spot):
                return   # a cycle that would cost more than the cash at hand plus 5% of the account is not traded (no unlimited borrowing)
            if direction == "debit":
                self.cash -= g * 100 * res["fill_price"]
            else:
                self.cash += g * 100 * res["fill_price"]
            if len(set(counts.values())) == 1:
                self._apply_option_transaction_costs(counts[order[0]], num_legs=len(order))
            else:
                for i in order:
                    self._apply_option_transaction_costs(counts[i], num_legs=1)
            fills = {l["option_id"]: l["fill_price"] for l in res["legs"]}
            for i in order:
                row, occ = rows[i], str(rows[i]["occ_symbol"])
                self.positions[occ] = BacktestPosition(
                    occ_symbol=occ, strike=float(row["strike"]), expiration_date=exp_date, option_type=LEGS[i]["type"],
                    quantity=counts[i] if LEGS[i]["side"] == "buy" else -counts[i], entry_price=fills[occ], entry_date=session_date,
                    iv_at_entry=float(row.get("implied_volatility", 0.20)))
                self.leg_of[occ] = i

    ComposedStrategy.__name__ = ComposedStrategy.__qualname__ = f"Composed_{digest[:8]}"
    return ComposedStrategy
