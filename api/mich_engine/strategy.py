"""The Strategy interface, its parameter specs and the registry.

Adding a strategy = one small file in ``strategies/``:

    @register
    class MovingAverageCross(Strategy):
        key = "ma"                       # short id used in URLs: ?s=ma&fast=20&slow=100
        label = "Moving-average cross"
        description = "Hold a stock while its fast average is above its slow one."
        params = (
            Param.int("fast", "Fast days", default=20, min=2, max=250),
            Param.int("slow", "Slow days", default=100, min=5, max=500),
        )

        def on_day(self, ctx):
            ...  # look at ctx, return a list of Orders

Parameters are declared once; the registry validates raw input against them and the API lists them for the UI, so a
new strategy needs no change to the API or the web app. Strategies only ever see ``DayContext`` (today and the past),
so they cannot peek at future bars.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Any, ClassVar, Mapping, Sequence

from .model import MarketData, Order, Status

# Query-string names the app uses for itself; a strategy parameter may not reuse them.
RESERVED_PARAM_NAMES = frozenset({"h", "from", "to", "p", "a", "s", "b", "fee", "slip", "fill", "r", "u"})


class ParamError(ValueError):
    """Raw parameter input did not validate. ``name`` says which one."""

    def __init__(self, name: str, message: str):
        super().__init__(message)
        self.name = name


@dataclass(frozen=True, slots=True)
class Param:
    name: str
    label: str
    kind: str  # "choice" | "int" | "float"
    default: Any
    choices: tuple[tuple[str, str], ...] = ()  # (value, label) for kind == "choice"
    min: float | None = None
    max: float | None = None
    help: str = ""

    @staticmethod
    def choice(name: str, label: str, choices: Sequence[tuple[str, str]], default: str, help: str = "") -> "Param":
        return Param(name, label, "choice", default, tuple(choices), help=help)

    @staticmethod
    def int(name: str, label: str, default: int, min: int, max: int, help: str = "") -> "Param":
        return Param(name, label, "int", default, min=min, max=max, help=help)

    @staticmethod
    def float(name: str, label: str, default: float, min: float, max: float, help: str = "") -> "Param":
        return Param(name, label, "float", default, min=min, max=max, help=help)

    def parse(self, raw: Any) -> Any:
        """Validate one raw value (usually a query-string str). Raises ParamError."""
        try:
            if self.kind == "choice":
                value = str(raw)
                if value not in {c[0] for c in self.choices}:
                    raise ParamError(self.name, f"{self.label}: pick one of {', '.join(c[0] for c in self.choices)}")
                return value
            value = int(raw) if self.kind == "int" else float(raw)
        except (TypeError, ValueError):
            raise ParamError(self.name, f"{self.label}: not a valid {self.kind}") from None
        if value != value or value in (float("inf"), float("-inf")):
            raise ParamError(self.name, f"{self.label}: not a finite number")
        if (self.min is not None and value < self.min) or (self.max is not None and value > self.max):
            raise ParamError(self.name, f"{self.label}: must be between {self.min} and {self.max}")
        return value

    def describe(self) -> dict:
        d: dict[str, Any] = {"name": self.name, "label": self.label, "kind": self.kind, "default": self.default}
        if self.choices:
            d["choices"] = [{"value": v, "label": lbl} for v, lbl in self.choices]
        if self.min is not None:
            d["min"] = self.min
        if self.max is not None:
            d["max"] = self.max
        if self.help:
            d["help"] = self.help
        return d


class DayContext:
    """What a strategy sees at the close of one session. Built by the simulator; everything is as of today."""

    __slots__ = (
        "date", "index", "_sessions", "cash", "equity", "_positions", "_last_price", "_status", "_history",
        "_market", "_members_only",
    )

    def __init__(self, sessions: list[date], market: "MarketData | None" = None, members_only: str | None = None):
        self._sessions = sessions
        self._market = market
        self._members_only = members_only
        self.date: date = sessions[0]
        self.index = 0
        self.cash = 0.0
        self.equity = 0.0
        self._positions: Mapping[str, float] = {}
        self._last_price: Mapping[str, float] = {}
        self._status: Mapping[str, Status] = {}
        self._history: Mapping[str, list[float | None]] = {}

    # -- calendar ------------------------------------------------------------------------------------------------
    @property
    def sessions(self) -> tuple[date, ...]:
        """Sessions up to and including today. The rest of the run is deliberately not visible."""
        return tuple(self._sessions[: self.index + 1])

    @property
    def is_new_month(self) -> bool:
        """First session of a calendar month (never true on the first session of the run)."""
        return self.index > 0 and self.date.month != self._sessions[self.index - 1].month

    @property
    def is_new_quarter(self) -> bool:
        return self.is_new_month and self.date.month in (1, 4, 7, 10)

    # -- index membership (point in time: as of today) -----------------------------------------------------------
    @property
    def members_only(self) -> str | None:
        """The index this run may buy from (``"sp500"``), or None when it is not restricted."""
        return self._members_only

    def in_index(self, security_id: str, index_id: str) -> bool:
        """Is this security a member of the index today? False when the run carries no data for that index."""
        m = self._market
        return m is not None and index_id in m.indexes and m.is_member(index_id, security_id, self.date)

    def index_members(self, index_id: str) -> tuple[str, ...]:
        """Securities of this run that are members of the index today."""
        m = self._market
        if m is None or index_id not in m.indexes:
            return ()
        return tuple(sid for sid in m.securities if m.is_member(index_id, sid, self.date))

    def eligible(self, security_id: str) -> bool:
        """May the run buy this security today? True unless the run is limited to an index it is not in today."""
        return self._members_only is None or self.in_index(security_id, self._members_only)

    # -- market and portfolio ------------------------------------------------------------------------------------
    def status(self, security_id: str) -> Status:
        return self._status[security_id]

    def is_tradable(self, security_id: str) -> bool:
        return self._status[security_id] is Status.LIVE

    def price(self, security_id: str) -> float | None:
        """Latest adjusted close (carried forward over gaps); None before the first bar."""
        return self._last_price.get(security_id)

    def history(self, security_id: str, n: int) -> list[float | None]:
        """The last ``n`` daily closes up to and including today, oldest first (carried over gaps; None = no price yet)."""
        h = self._history[security_id]
        return h[max(0, len(h) - n):]

    def shares(self, security_id: str) -> float:
        return self._positions.get(security_id, 0.0)

    def position_value(self, security_id: str) -> float:
        px = self._last_price.get(security_id)
        return self.shares(security_id) * px if px is not None else 0.0

    def weight(self, security_id: str) -> float:
        return self.position_value(security_id) / self.equity if self.equity > 0 else 0.0


class Strategy:
    """Base class. Subclass, set the class attributes, implement ``on_day``."""

    key: ClassVar[str]
    label: ClassVar[str]
    description: ClassVar[str] = ""
    params: ClassVar[tuple[Param, ...]] = ()
    # Filling at the same close that produced the decision is look-ahead for anything that reacts to prices. Only a
    # strategy whose orders do not depend on today's prices (fixed target weights) may say True.
    allows_close_fill: ClassVar[bool] = False

    def __init__(self, holdings: Mapping[str, float], **params: Any):
        # holdings: security id -> weight (fractions summing to 1). Signal strategies may treat it as just the
        # candidate universe, or as per-name caps; the strategy decides.
        self.holdings: dict[str, float] = dict(holdings)
        for p in self.params:
            setattr(self, p.name, params.get(p.name, p.default))

    @property
    def universe(self) -> tuple[str, ...]:
        return tuple(self.holdings)

    @classmethod
    def build(cls, holdings: Mapping[str, float], raw: Mapping[str, Any]) -> "Strategy":
        """Validate raw parameter values (strings are fine) and construct. Unknown names are an error."""
        known = {p.name: p for p in cls.params}
        unknown = sorted(set(raw) - set(known))
        if unknown:
            raise ParamError(unknown[0], f"unknown parameter '{unknown[0]}' for strategy '{cls.key}'")
        parsed = {name: known[name].parse(value) for name, value in raw.items()}
        return cls(holdings, **parsed)

    @classmethod
    def describe(cls) -> dict:
        return {"key": cls.key, "label": cls.label, "description": cls.description,
                "allows_close_fill": cls.allows_close_fill, "params": [p.describe() for p in cls.params]}

    def on_start(self, ctx: DayContext) -> list[Order]:
        """Orders placed before the first session, filled at its open (or its close with fill='close').
        Meant for the initial allocation, which is not a signal and so involves no look-ahead."""
        return []

    def on_day(self, ctx: DayContext) -> list[Order]:
        """Called after each session closes. Orders fill at the next open (or at this close with fill='close')."""
        raise NotImplementedError


REGISTRY: dict[str, type[Strategy]] = {}


def register(cls: type[Strategy]) -> type[Strategy]:
    if cls.key in REGISTRY:
        raise ValueError(f"duplicate strategy key {cls.key!r}")
    clash = RESERVED_PARAM_NAMES & {p.name for p in cls.params}
    if clash:
        raise ValueError(f"strategy {cls.key!r} uses reserved parameter names: {sorted(clash)}")
    REGISTRY[cls.key] = cls
    return cls


def get_strategy(key: str) -> type[Strategy]:
    try:
        return REGISTRY[key]
    except KeyError:
        raise ParamError("s", f"unknown strategy '{key}'") from None
