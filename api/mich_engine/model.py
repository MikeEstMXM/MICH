"""Plain data types shared by the engine. No I/O, no third-party imports."""
from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import date
from enum import Enum
from typing import Mapping, Sequence


@dataclass(frozen=True, slots=True)
class Bar:
    """One session of *adjusted* prices (splits and dividends folded in, see the root CLAUDE.md, "Data facts")."""

    open: float
    high: float
    low: float
    close: float


@dataclass(slots=True)
class SecurityData:
    """One tradable life of one ticker.

    A ticker can belong to different companies at different times, so the engine never keys on a bare symbol:
    ``id`` identifies this life (the data layer decides how, e.g. ``GPOR@2021-05-18``) and ``bars`` only holds
    sessions inside it.

    first_date / last_date: first and last session with a real trade (volume > 0). ``delisted`` is True when
    trading stopped before the end of the dataset; the engine then sells any position at the close of last_date.
    Sessions between first_date and last_date that have no bar are *gaps* (price carried forward, flagged).
    """

    id: str
    symbol: str
    name: str | None
    bars: dict[date, Bar]
    first_date: date
    last_date: date
    delisted: bool = False
    delist_date: date | None = None  # official date when known; may differ from last_date
    delist_reason: str | None = None


DateRanges = Sequence[tuple[date, date]]  # inclusive (first, last) member days, sorted, not overlapping


def in_ranges(ranges: DateRanges, d: date) -> bool:
    i = bisect_right(ranges, (d, date.max)) - 1
    return i >= 0 and ranges[i][0] <= d <= ranges[i][1]


@dataclass(slots=True)
class MarketData:
    """Everything the engine may look at: the sessions of the run window and the securities that trade in it.

    ``indexes`` tags company-days with index membership, point in time: index id (``"sp500"``) -> security id ->
    inclusive date ranges in which that security was a member. A security that is missing from an index was never in it.
    """

    sessions: list[date]
    securities: dict[str, SecurityData]
    indexes: Mapping[str, Mapping[str, DateRanges]] = field(default_factory=dict)

    def is_member(self, index_id: str, security_id: str, d: date) -> bool:
        return in_ranges(self.indexes[index_id].get(security_id, ()), d)

    def __post_init__(self) -> None:
        if len(self.sessions) < 2:
            raise ValueError("a run needs at least 2 sessions")
        if any(b <= a for a, b in zip(self.sessions, self.sessions[1:])):
            raise ValueError("sessions must be strictly increasing")


class Status(str, Enum):
    PENDING = "pending"  # before the security's first trade
    LIVE = "live"  # has a bar today, can trade
    GAP = "gap"  # inside its life but no bar today: price carried forward, cannot trade
    ENDED = "ended"  # after its last trade


@dataclass(frozen=True, slots=True)
class Order:
    """What a strategy asks for. Exactly one of three sizes:

    * ``target_weight``: end up holding this fraction of total equity (0 closes the position)
    * ``shares``: signed change in share count (+buy, -sell)
    * ``value``: signed change in money (+buy, -sell), converted to shares at the fill price

    Long-only, no leverage: sells are capped at the position, buys at the cash available.
    """

    security_id: str
    kind: str  # "target_weight" | "shares" | "value"
    amount: float
    note: str = ""

    @staticmethod
    def target_weight(security_id: str, weight: float, note: str = "") -> "Order":
        return Order(security_id, "target_weight", float(weight), note)

    @staticmethod
    def shares(security_id: str, qty: float, note: str = "") -> "Order":
        return Order(security_id, "shares", float(qty), note)

    @staticmethod
    def value(security_id: str, amount: float, note: str = "") -> "Order":
        return Order(security_id, "value", float(amount), note)

    @staticmethod
    def close(security_id: str, note: str = "") -> "Order":
        return Order(security_id, "target_weight", 0.0, note)


@dataclass(frozen=True, slots=True)
class Fill:
    date: date
    security_id: str
    shares: float  # signed
    price: float  # execution price after slippage
    gross: float  # |shares| * price
    fee: float
    reason: str = ""  # "", "delisting", or the order's note


@dataclass(frozen=True, slots=True)
class Event:
    """Something the user should be told about. ``data`` holds the details, ``kind`` is one of:
    delisting, data_gap, late_start, order_rejected, orders_unfilled."""

    kind: str
    date: date
    security_id: str | None
    data: dict = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class RunConfig:
    initial_cash: float = 10_000.0
    fill: str = "next_open"  # "next_open" | "close"
    fee_bps: float = 0.0
    slippage_bps: float = 5.0
    # Index id (``"sp500"``): when set, a security can only be *bought* on a session where it is a member of that index
    # (point in time). Sales are never blocked, so a holding that leaves the index can still be trimmed or sold.
    members_only: str | None = None

    def __post_init__(self) -> None:
        if self.fill not in ("next_open", "close"):
            raise ValueError("fill must be 'next_open' or 'close'")
        if self.initial_cash <= 0:
            raise ValueError("initial_cash must be positive")
        for name, v in (("initial_cash", self.initial_cash), ("fee_bps", self.fee_bps), ("slippage_bps", self.slippage_bps)):
            if not math.isfinite(v):
                raise ValueError(f"{name} must be finite")
        if not (0 <= self.fee_bps < 10_000 and 0 <= self.slippage_bps < 10_000):
            raise ValueError("fee_bps and slippage_bps must be between 0 and 10,000")


class BacktestAborted(Exception):
    """Raised when the caller's deadline passes mid-run."""
