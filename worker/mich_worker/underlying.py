"""What citronix hard-codes to SPY, made to follow the strategy's symbol, from outside citronix (which stays unedited).

citronix's `HistoricalStrategy` keeps its shares in the ledger under the key "SPY" (the `shares` property), looks dividends up with
`InstrumentMaster.get_dividend("SPY", ...)`, and prices expiries and early assignment with `{"SPY": spot}`. Its data store, option ledger,
fill matcher, lifecycle manager and metrics are symbol-neutral (they read the symbol from the OCC code of each contract). So the whole of the
SPY coupling sits in a handful of methods of the strategy classes, and a strategy that overrides those, which is what `SymbolMixin` does,
runs any symbol through the same engine, the same chain loading and the same fills:

* `shares`: the ledger key is `SYMBOL`.
* `_dividend(day)`: `InstrumentMaster.get_dividend(SYMBOL, day)`. SPY's table is citronix's own; QQQ's is installed by `symbols.install_dividends`.
* `_evaluate_early_assignments`: the engine calls it after every `on_step`; the copy below is the engine's with the symbol made a variable.
* `SymbolBuyHold`: the benchmark (citronix has only `SPYBuyHoldStrategy`): the same buy, interest and dividend lines, on `SYMBOL`.

Everything here is checked against citronix on SPY: tests/test_underlying.py, and the gate (the three built-ins still reproduce).
"""
from __future__ import annotations

from datetime import date, timedelta
from typing import List

from options_backtester.instruments.master import InstrumentMaster
from options_backtester.runner.historical_engine import HistoricalDataStore, HistoricalStrategy, _NYSE_CALENDAR


class SymbolMixin:
    """Put in front of `HistoricalStrategy` (`class X(SymbolMixin, HistoricalStrategy)`) with `SYMBOL` set."""

    SYMBOL = "SPY"

    # ---- shares ----
    @property
    def shares(self) -> int:
        return self.ledger.shares.get(self.SYMBOL, 0)

    @shares.setter
    def shares(self, value: int) -> None:
        if value == 0:
            self.ledger.shares.pop(self.SYMBOL, None)
        else:
            if getattr(self, "base_shares", 0) == 0 and value >= 100:   # as citronix's setter: the first block held is the baseline
                self.base_shares = value
            self.ledger.shares[self.SYMBOL] = value

    # ---- dividends ----
    def _dividend(self, day: date) -> float:
        return InstrumentMaster.get_dividend(self.SYMBOL, day)

    # ---- early assignment (citronix `HistoricalStrategy._evaluate_early_assignments`, symbol made a variable) ----
    def _evaluate_early_assignments(self, session_date: date, spot: float, data_store: HistoricalDataStore, risk_free_rate: float = 0.045,
                                    dividend_yield: float = 0.015, next_date: date | None = None) -> List[dict]:
        if not self.positions:
            return []
        from options_backtester.ledger.lifecycle import OptionLifecycleManager, SettlementMode
        from options_backtester.ledger.portfolio import OptionPosition

        if not any(getattr(p, "quantity", 0) < 0 and str(getattr(p, "option_type", "")).lower() == "call" for p in self.positions.values()):
            return []
        eval_next = next_date
        if eval_next is None:
            for offset in range(1, 5):
                cand = session_date + timedelta(days=offset)
                if _NYSE_CALENDAR.is_trading_day(cand):
                    eval_next = cand
                    break
            if eval_next is None:
                eval_next = session_date + timedelta(days=1)
        if self._dividend(eval_next) <= 0.0:
            return []
        converted, meta = {}, {}
        for occ, pos in self.positions.items():
            converted[occ] = OptionPosition(option_id=occ, symbol=occ, strike=pos.strike, expiration=pos.expiration_date, option_type=pos.option_type,
                                            quantity=pos.quantity, average_open_price=getattr(pos, "entry_price", 0.0))
            meta[occ] = {"strike": pos.strike, "expiration_date": pos.expiration_date, "option_type": pos.option_type, "iv": getattr(pos, "iv_at_entry", 0.20)}
        raw = data_store.query_quotes(session_date, set(self.positions.keys()), contract_meta=meta, risk_free_rate=risk_free_rate, dividend_yield=dividend_yield)
        quotes = {occ: {"bid": q.get("bid", 0.0), "ask": q.get("ask", 0.0), "mark_price": q.get("mid", 0.0), "last_trade_price": q.get("last", 0.0)}
                  for occ, q in raw.items()}
        events, _, _ = OptionLifecycleManager(settlement_mode=SettlementMode.STOCK_DELIVERY).evaluate_early_assignment(
            positions=converted, current_date=session_date, underlying_prices={self.SYMBOL: spot}, next_date=eval_next, option_quotes=quotes,
            settlement_mode=SettlementMode.STOCK_DELIVERY)
        for ev in events:
            self.cash += ev["cash_flow"]
            self.shares += ev["shares_delta"]
            self.positions.pop(ev["option_id"], None)
            self.early_assignment_events.append(ev)
            self.trade_journal.append({"date": session_date.isoformat(), "action": "EARLY_ASSIGNED", "occ_symbol": ev["option_id"], "strike": ev["strike"],
                                       "quantity": ev["quantity"], "shares_delta": ev["shares_delta"], "cash_flow": ev["cash_flow"], "ex_date": ev["ex_date"]})
        return events


class SymbolBuyHold(SymbolMixin, HistoricalStrategy):
    """The benchmark: all the cash into shares of SYMBOL on the first session, dividends and interest kept as cash.
    For SPY it is citronix's `SPYBuyHoldStrategy`, line for line (tests prove the same NAV every day)."""

    def __init__(self, symbol: str = "SPY") -> None:
        self.SYMBOL = symbol
        super().__init__(name=f"{symbol}_BUY_HOLD", description=f"Unhedged 100% {symbol} Buy & Hold with dividend and cash yield reinvestment")

    def on_step(self, session_date: date, spot: float, data_store: HistoricalDataStore, spots_history: List[float], risk_free_rate: float,
                dividend_yield: float) -> None:
        if self.shares == 0 and self.cash > 0:
            self.shares = int(self.cash // spot)
            self.cash -= self.shares * spot
            self.trade_journal.append({"date": session_date.isoformat(), "action": "BUY_SHARES", "shares": self.shares, "price": spot})
        if self.cash > 0:
            self.cash += self.cash * (risk_free_rate / 252.0)
        if self.shares > 0:
            div = self._dividend(session_date)
            if div > 0:
                self.cash += self.shares * div
