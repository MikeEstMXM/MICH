"""Buy and hold, and periodic rebalance: both aim for fixed target weights, they differ only in when they trade again.

Rules (see api/mich_engine/CLAUDE.md, "Engine rules"):
* Initial allocation at the start of the run, using the weights the user gave.
* A holding that stops trading (delisting) is sold by the engine; the target weights of the remaining names are
  rescaled to sum to 1. Buy and hold never trades again, so that cash stays idle; rebalance puts it to work at its
  next rebalance.
* A holding that has not started trading yet (IPO after the run start) keeps its share in cash until its first bar,
  then is bought with that cash. It is not redistributed in the meantime.
* With a run limited to an index (``members_only``), a name that is not a member today is not bought: its share stays
  in cash until the day it joins, like a late listing. A held name that leaves the index is kept (sales are never blocked).
* Names in a data gap (no bar today) are left alone. A rebalance that falls on a day when a held name is in a gap
  waits (up to 5 sessions) so the rest of the portfolio is not traded against a stale price.
* The decision is made at a close and filled at the next open, so "monthly" means: decided at the first close of the
  month, traded at the next session's open. A late-listing name is bought the same way, one session after its first bar,
  for weight x current equity, limited to the cash available.
"""
from __future__ import annotations

from ..model import Order, Status
from ..strategy import DayContext, Param, Strategy, register


class TargetWeights(Strategy):
    """Shared logic. Subclasses say when a full rebalance is due via ``rebalance_due``."""

    allows_close_fill = True  # fixed target weights: the orders do not depend on today's prices

    def __init__(self, holdings, **params):
        super().__init__(holdings, **params)
        self._awaiting: set[str] = set()  # names that had no bar at allocation time; bought on their first bar
        self._waiting_days = 0  # sessions a due rebalance has been held back by a data gap

    def rebalance_due(self, ctx: DayContext) -> bool:
        return False

    def _scaled(self, ctx: DayContext) -> dict[str, float]:
        """Target weights of every name that has not ended, rescaled to sum to 1."""
        alive = {sid: w for sid, w in self.holdings.items() if ctx.status(sid) is not Status.ENDED}
        total = sum(alive.values())
        return {sid: w / total for sid, w in alive.items()} if total > 0 else {}

    def _allocate(self, ctx: DayContext) -> list[Order]:
        orders = []
        for sid, w in self._scaled(ctx).items():
            st = ctx.status(sid)
            if st is Status.LIVE:
                orders.append(Order.target_weight(sid, w, "allocate"))  # the engine refuses a purchase of a non-member
                if ctx.eligible(sid):
                    self._awaiting.discard(sid)
                elif ctx.shares(sid) == 0:
                    self._awaiting.add(sid)  # not in the index today: bought on the day it joins (like a late listing)
            elif st is Status.PENDING or (st is Status.GAP and ctx.shares(sid) == 0):
                self._awaiting.add(sid)
        return orders

    def on_start(self, ctx: DayContext) -> list[Order]:
        return self._allocate(ctx)

    def _gap_held(self, ctx: DayContext) -> bool:
        return any(ctx.status(sid) is Status.GAP and ctx.shares(sid) > 0 for sid in self.holdings)

    def on_day(self, ctx: DayContext) -> list[Order]:
        if self.rebalance_due(ctx) or self._waiting_days:
            if self._gap_held(ctx) and self._waiting_days < 5:
                self._waiting_days += 1
                return []
            self._waiting_days = 0
            return self._allocate(ctx)
        orders = []
        if self._awaiting:
            scaled = self._scaled(ctx)
            for sid in sorted(self._awaiting):
                st = ctx.status(sid)
                if st is Status.ENDED:
                    self._awaiting.discard(sid)
                elif st is Status.LIVE and sid in scaled and ctx.eligible(sid):
                    orders.append(Order.target_weight(sid, scaled[sid], "first bar"))
                    self._awaiting.discard(sid)
        return orders


@register
class BuyAndHold(TargetWeights):
    key = "hold"
    label = "Buy and hold"
    description = "Buy the portfolio once and never trade again."


@register
class PeriodicRebalance(TargetWeights):
    key = "rebal"
    label = "Rebalance"
    description = "Trade back to the starting weights at the start of every month or quarter."
    params = (
        Param.choice("freq", "Rebalance", (("M", "Monthly"), ("Q", "Quarterly")), default="M"),
    )

    def rebalance_due(self, ctx: DayContext) -> bool:
        return ctx.is_new_quarter if self.freq == "Q" else ctx.is_new_month
