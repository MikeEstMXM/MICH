"""The daily event loop.

Order of events on every session ``d`` (this is the whole contract; the tests pin it down):

 1. Orders waiting from the previous session fill at today's open (``fill="next_open"``).
 2. Today's close is recorded (price carried forward over gaps).
 3. A position in a security whose last trade is today is sold at today's close and a ``delisting`` event is emitted.
 4. Equity is recorded.
 5. The strategy's ``on_day`` sees the close and returns orders. They wait for tomorrow's open, or, with
    ``fill="close"``, fill right now at today's close (look-ahead for signal strategies: only for plain allocation).

Orders from ``Strategy.on_start`` take the place of step 5 of a session before the first one: they fill at the first
session's open (or its close with ``fill="close"``).

Prices are the adjusted series. Costs: a buy pays price x (1 + slippage) plus a fee on that notional, a sell receives
price x (1 - slippage) minus the fee. Long-only, no leverage, fractional shares.
"""
from __future__ import annotations

import math
import time
from datetime import date
from types import MappingProxyType

from .metrics import compute_metrics, drawdown_series
from .model import BacktestAborted, Event, Fill, MarketData, Order, RunConfig, SecurityData, Status
from .result import BacktestResult, HoldingResult
from .strategy import DayContext, Strategy

_EPS = 1e-9


def _status(sd: SecurityData, d: date) -> Status:
    if d < sd.first_date:
        return Status.PENDING
    if d > sd.last_date:
        return Status.ENDED
    return Status.LIVE if d in sd.bars else Status.GAP


def _fresh(old: list[Order], new: list[Order]) -> list[Order]:
    """Orders still waiting (a gap delayed them) that a newer decision has not replaced."""
    replaced = {o.security_id for o in new}
    return [o for o in old if o.security_id not in replaced]


class _Sim:
    def __init__(self, market: MarketData, strategy: Strategy, config: RunConfig):
        self.market, self.strategy, self.cfg = market, strategy, config
        self.cash = config.initial_cash
        self.shares: dict[str, float] = {sid: 0.0 for sid in market.securities}
        self.last_px: dict[str, float] = {}
        self.hist: dict[str, list[float | None]] = {sid: [] for sid in market.securities}
        self.status: dict[str, Status] = {}
        self.ledger = {sid: {"bought": 0.0, "sold": 0.0, "fees": 0.0} for sid in market.securities}
        self.fills: list[Fill] = []
        self.events: list[Event] = []
        self.slip = config.slippage_bps / 10_000.0
        self.fee = config.fee_bps / 10_000.0
        self.refused: set[str] = set()  # securities whose purchases are being refused as non-members (one event per stretch)

    # -- accounting ------------------------------------------------------------------------------------------------
    def equity(self, marks: dict[str, float] | None = None) -> float:
        total = self.cash
        for sid, q in self.shares.items():
            if q:
                px = marks.get(sid) if marks and sid in marks else self.last_px.get(sid)
                if px is not None:
                    total += q * px
        return total

    def _record(self, d: date, sid: str, qty: float, px: float, reason: str) -> None:
        gross = abs(qty) * px
        fee = gross * self.fee
        led = self.ledger[sid]
        if qty > 0:
            self.cash -= gross + fee
            led["bought"] += gross + fee
        else:
            self.cash += gross - fee
            led["sold"] += gross - fee
        led["fees"] += fee
        self.shares[sid] += qty
        if abs(self.shares[sid]) < _EPS:
            self.shares[sid] = 0.0
        self.fills.append(Fill(d, sid, qty, px, gross, fee, reason))

    # -- order execution ---------------------------------------------------------------------------------------------
    def execute(self, orders: list[Order], d: date, at_open: bool) -> list[Order]:
        """Fill what can be filled at today's open/close. Returns orders to try again (security in a gap)."""
        if not orders:
            return []
        sd_map = self.market.securities
        retry: list[Order] = []
        live: list[Order] = []
        for o in orders:
            st = self.status.get(o.security_id)
            if st is None:
                self.events.append(Event("order_rejected", d, o.security_id, {"reason": "unknown security"}))
            elif st is Status.LIVE:
                live.append(o)
            elif st is Status.GAP:
                retry.append(o)
            else:
                self.events.append(Event("order_rejected", d, o.security_id,
                                         {"reason": "not trading yet" if st is Status.PENDING else "stopped trading"}))
        if not live:
            return retry

        def mid(sid: str) -> float:
            bar = sd_map[sid].bars[d]
            return bar.open if at_open else bar.close

        marks = {sid: mid(sid) for sid, q in self.shares.items() if q and self.status[sid] is Status.LIVE}
        equity = self.equity(marks)

        # One net position change per security, so duplicate or retried orders can never sell twice or buy twice.
        proj: dict[str, float] = {}  # security -> shares it should hold once this batch has filled
        notes: dict[str, str] = {}
        for o in live:
            sid, p = o.security_id, mid(o.security_id)
            if not math.isfinite(o.amount):
                self.events.append(Event("order_rejected", d, sid, {"reason": "invalid order size"}))
                continue
            x = proj.get(sid, self.shares[sid])
            if o.kind == "target_weight":
                x = o.amount * equity / p
            elif o.kind == "shares":
                x += o.amount
            elif o.kind == "value":
                x += o.amount / p
            else:
                raise ValueError(f"unknown order kind {o.kind!r}")
            proj[sid] = max(0.0, x)
            notes.setdefault(sid, o.note)
        if self.cfg.members_only:  # limited to an index: no purchase of a security that is not a member today
            index = self.cfg.members_only
            for sid in list(proj):
                if self.market.is_member(index, sid, d):
                    self.refused.discard(sid)
                elif proj[sid] > self.shares[sid]:
                    proj[sid] = self.shares[sid]
                    if sid not in self.refused:
                        self.refused.add(sid)
                        self.events.append(Event("order_rejected", d, sid, {"reason": f"not in the {index} on this day"}))
        sells: list[tuple[str, float, str]] = []
        buys: list[tuple[str, float, str]] = []
        for sid, target in proj.items():
            delta = target - self.shares[sid]
            if delta < 0:
                sells.append((sid, -delta, notes[sid]))
            elif delta > 0:
                buys.append((sid, delta, notes[sid]))

        for sid, qty, note in sells:
            if qty * mid(sid) < _EPS:
                continue
            self._record(d, sid, -qty, mid(sid) * (1.0 - self.slip), note)

        if buys:
            unit = {sid: mid(sid) * (1.0 + self.slip) for sid, _, _ in buys}
            total = sum(q * unit[sid] * (1.0 + self.fee) for sid, q, _ in buys)
            scale = min(1.0, max(self.cash, 0.0) / total) if total > 0 else 0.0
            for sid, qty, note in buys:
                qty *= scale
                if qty * unit[sid] >= _EPS:
                    self._record(d, sid, qty, unit[sid], note)
        return retry

    def liquidate(self, sid: str, sd: SecurityData, d: date) -> None:
        qty = self.shares[sid]
        if qty <= 0:
            return
        px = sd.bars[d].close * (1.0 - self.slip)
        self._record(d, sid, -qty, px, "delisting")
        proceeds = qty * px * (1.0 - self.fee)
        self.events.append(Event("delisting", d, sid, {
            "shares": qty, "price": px, "last_close": sd.bars[d].close, "proceeds": proceeds, "last_trade": sd.last_date,
            "delist_date": sd.delist_date, "reason": sd.delist_reason}))


def run_backtest(market: MarketData, strategy: Strategy, config: RunConfig | None = None,
                 deadline: float | None = None) -> BacktestResult:
    """Simulate ``strategy`` over ``market.sessions``. ``deadline`` is a ``time.monotonic()`` value; passing it raises
    BacktestAborted instead of running on."""
    cfg = config or RunConfig()
    for sd in market.securities.values():
        for bar in sd.bars.values():
            if not all(math.isfinite(v) and v > 0 for v in (bar.open, bar.high, bar.low, bar.close)):
                raise ValueError(f"{sd.id}: prices must be finite and positive")
    if cfg.members_only and cfg.members_only not in market.indexes:
        raise ValueError(f"no membership data for index {cfg.members_only!r}")
    sim = _Sim(market, strategy, cfg)
    sessions, secs = market.sessions, market.securities
    n = len(sessions)
    ctx = DayContext(sessions, market, cfg.members_only)
    ctx._positions, ctx._last_price = MappingProxyType(sim.shares), MappingProxyType(sim.last_px)
    ctx._status, ctx._history = MappingProxyType(sim.status), MappingProxyType(sim.hist)

    dates: list[date] = []
    equity: list[float] = []
    gap_run: dict[str, tuple[date, date, int]] = {}  # sid -> (first missing, latest missing, count)
    prev_status: dict[str, Status] = {}
    pending: list[Order] = []

    def refresh_status(d: date) -> None:
        for sid, sd in secs.items():
            st = _status(sd, d)
            old = prev_status.get(sid)
            sim.status[sid] = st
            if st is Status.GAP:
                run = gap_run.get(sid)
                gap_run[sid] = (run[0], d, run[2] + 1) if run else (d, d, 1)
            elif sid in gap_run:
                first, last, cnt = gap_run.pop(sid)
                sim.events.append(Event("data_gap", first, sid, {"to": last, "sessions": cnt}))
            if st is Status.LIVE and old is Status.PENDING and d > sessions[0]:
                sim.events.append(Event("late_start", d, sid, {"first_trade": d}))
            prev_status[sid] = st

    def fill_context(i: int, d: date) -> None:
        ctx.index, ctx.date, ctx.cash = i, d, sim.cash
        ctx.equity = sim.equity()

    # before the first session: the strategy's opening orders
    refresh_status(sessions[0])
    fill_context(0, sessions[0])
    ctx.equity = cfg.initial_cash
    start_orders = strategy.on_start(ctx)
    if cfg.fill == "next_open":
        pending = list(start_orders)
        start_orders = []

    for i, d in enumerate(sessions):
        if deadline is not None and (i & 31) == 0 and time.monotonic() > deadline:
            raise BacktestAborted("deadline passed")
        if i > 0:
            refresh_status(d)
        # 1. orders from yesterday fill at today's open
        if pending and cfg.fill == "next_open":
            pending = sim.execute(pending, d, at_open=True)
        # 2. today's close
        for sid, sd in secs.items():
            bar = sd.bars.get(d) if sim.status[sid] is Status.LIVE else None
            if bar is not None:
                sim.last_px[sid] = bar.close
            sim.hist[sid].append(sim.last_px.get(sid))
        # 3. delistings
        for sid, sd in secs.items():
            if sd.delisted and d == sd.last_date and sim.status[sid] is Status.LIVE:
                sim.liquidate(sid, sd, d)
                sim.status[sid] = Status.ENDED  # after the close it is gone: no same-day re-buy at a rebalance
        # 4/5. strategy and (for close fills) execution
        fill_context(i, d)
        last = i == n - 1
        if cfg.fill == "close":
            orders = start_orders + strategy.on_day(ctx)
            start_orders = []
            pending = sim.execute(_fresh(pending, orders) + orders, d, at_open=False) if orders or pending else []
        elif not last:
            new = strategy.on_day(ctx)
            pending = _fresh(pending, new) + new
        dates.append(d)
        equity.append(sim.equity())

    for sid, (first, lastd, cnt) in gap_run.items():
        sim.events.append(Event("data_gap", first, sid, {"to": lastd, "sessions": cnt}))
    if pending:
        sim.events.append(Event("orders_unfilled", sessions[-1], None, {"count": len(pending)}))

    # -- assemble the result -----------------------------------------------------------------------------------------
    initial = cfg.initial_cash
    holdings = []
    for sid, sd in secs.items():
        led = sim.ledger[sid]
        px = sim.last_px.get(sid)
        end_value = sim.shares[sid] * px if px is not None else 0.0
        pnl = led["sold"] + end_value - led["bought"]
        holdings.append(HoldingResult(
            security_id=sid, symbol=sd.symbol, name=sd.name, weight=strategy.holdings.get(sid, 0.0),
            shares_end=sim.shares[sid], end_value=end_value, bought=led["bought"], sold=led["sold"],
            fees=led["fees"], pnl=pnl, ret=(pnl / led["bought"]) if led["bought"] > 0 else None,
            contribution=pnl / initial, delisted=sd.delisted and sd.last_date <= sessions[-1],
            last_trade=sd.last_date if sd.delisted else None))
    sim.events.sort(key=lambda e: (e.date, e.kind, e.security_id or ""))
    return BacktestResult(
        strategy=strategy.key, config=cfg, dates=dates, equity=equity,
        drawdown=drawdown_series(equity, initial), metrics=compute_metrics(dates, equity, initial),
        holdings=holdings, events=sim.events, fills=sim.fills,
        fees_paid=sum(f.fee for f in sim.fills), traded_notional=sum(f.gross for f in sim.fills))
