"""Buy and hold, and periodic rebalance: both aim for fixed target weights, they differ only in when they trade again.

Rules (see CLAUDE.md, "Engine rules"):
* Initial allocation at the start of the run, using the weights the user gave.
* A holding that stops trading (delisting) is sold by the engine; the target weights of the remaining names are
  rescaled to sum to 1. Buy and hold never trades again, so that cash stays idle; rebalance puts it to work at its
  next rebalance.
* A holding that has not started trading yet (IPO after the run start) keeps its share in cash until its first bar,
  then is bought with that cash. It is not redistributed in the meantime.
* Names in a data gap (no bar today) are left alone and picked up at the next chance.
"""
from __future__ import annotations

from ..model import Order, Status
from ..strategy import DayContext, Param, Strategy, register


class TargetWeights(Strategy):
    """Shared logic. Subclasses say when a full rebalance is due via ``rebalance_due``."""

    def __init__(self, holdings, **params):
        super().__init__(holdings, **params)
        self._awaiting: set[str] = set()  # names that had no bar at allocation time; bought on their first bar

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
                orders.append(Order.target_weight(sid, w, "allocate"))
                self._awaiting.discard(sid)
            elif st is Status.PENDING or (st is Status.GAP and ctx.shares(sid) == 0):
                self._awaiting.add(sid)
        return orders

    def on_start(self, ctx: DayContext) -> list[Order]:
        return self._allocate(ctx)

    def on_day(self, ctx: DayContext) -> list[Order]:
        if self.rebalance_due(ctx):
            return self._allocate(ctx)
        orders = []
        if self._awaiting:
            scaled = self._scaled(ctx)
            for sid in sorted(self._awaiting):
                st = ctx.status(sid)
                if st is Status.ENDED:
                    self._awaiting.discard(sid)
                elif st is Status.LIVE and sid in scaled:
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
