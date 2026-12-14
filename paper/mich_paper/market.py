"""Live market view for one run: SPY spot, daily history, and the SPY option chain in citronix's DataFrame shape.

Our own adapter (the upstream one falls back to a synthetic chain and fills missing fields with made-up defaults; this one
fails loudly instead). `StrategyData` is the small object citronix's strategies call during `on_step`.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any

import pandas as pd

from .alpaca import AlpacaClient, parse_occ, to_padded

UNDERLYING = "SPY"
COLUMNS = ["session_date", "available_at", "underlying", "occ_symbol", "expiration_date", "strike", "option_type", "bid",
           "ask", "mid", "last", "quoted", "volume", "open_interest", "implied_volatility", "delta", "gamma", "theta",
           "vega", "rho"]


class MarketDataError(RuntimeError):
    pass


@dataclass
class Quote:
    bid: float
    ask: float
    last: float

    @property
    def two_sided(self) -> bool:
        return self.bid > 0 and self.ask > 0 and self.ask >= self.bid

    @property
    def mid(self) -> float:
        if self.two_sided:
            return round((self.bid + self.ask) / 2, 4)
        return self.last or max(self.bid, self.ask)


def quote_of(snap: dict) -> Quote:
    q, t = snap.get("latestQuote") or {}, snap.get("latestTrade") or {}
    daily = snap.get("dailyBar") or {}
    last = float(t.get("p") or daily.get("c") or (snap.get("prevDailyBar") or {}).get("c") or 0.0)
    return Quote(float(q.get("bp") or 0.0), float(q.get("ap") or 0.0), last)


def _age_s(ts: str | None, now: datetime) -> float:
    if not ts:
        return math.inf
    try:
        t = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    except ValueError:
        return math.inf
    return (now - t).total_seconds()


def chain_frame(snaps: dict, session_day: date) -> pd.DataFrame:
    rows = []
    for compact, s in snaps.items():
        p = parse_occ(compact)
        if p is None or p["root"] != UNDERLYING:
            continue
        q = quote_of(s)
        g = s.get("greeks") or {}
        rows.append({
            "session_date": session_day.isoformat(), "available_at": f"{session_day.isoformat()}T20:00:00Z",
            "underlying": UNDERLYING, "occ_symbol": to_padded(compact), "expiration_date": p["expiration"],
            "strike": p["strike"], "option_type": p["type"], "bid": q.bid, "ask": q.ask, "mid": q.mid, "last": q.last,
            "quoted": q.two_sided, "volume": int((s.get("dailyBar") or {}).get("v") or 0),
            "open_interest": 0,  # not in the snapshot; no citronix strategy filters on it
            "implied_volatility": float(s.get("impliedVolatility") or 0.0),
            "delta": float(g.get("delta") or 0.0), "gamma": float(g.get("gamma") or 0.0),
            "theta": float(g.get("theta") or 0.0), "vega": float(g.get("vega") or 0.0), "rho": float(g.get("rho") or 0.0),
        })
    return pd.DataFrame(rows, columns=COLUMNS)


class StrategyData:
    """What citronix strategies read from `data_store` in on_step: the chain (and nothing else we have to invent)."""

    def __init__(self, chain: pd.DataFrame, spot: float, rate: float):
        self._chain, self.spot, self.rate = chain, spot, rate

    def load_chain_df(self, session_date: date | None = None) -> pd.DataFrame:
        return self._chain.copy()

    def get_spot_price(self, session_date: date | None = None) -> float:
        return self.spot

    def get_risk_free_rate(self, session_date: date | None = None) -> float:
        return self.rate


@dataclass
class Market:
    day: date                      # the New York trading date the data belongs to
    spot: float
    spot_time: str | None
    history: list[float]           # completed sessions' closes before `day`, oldest first
    chain: pd.DataFrame
    quotes: dict[str, Quote] = field(default_factory=dict)   # compact OCC symbol -> quote (from the chain)
    fetched_at: str = ""

    @property
    def rate(self) -> float:
        return 0.045  # only feeds the strategies' own interest accrual, which the trader discards

    def data(self) -> StrategyData:
        return StrategyData(self.chain, self.spot, self.rate)

    def spots(self) -> list[float]:
        return self.history + [self.spot]

    def option_quote(self, compact: str) -> Quote | None:
        return self.quotes.get(compact)


def spot_from_snapshot(snap: dict, now: datetime, max_age_s: int) -> tuple[float, str | None]:
    """Mid of a fresh two-sided quote when sane, else the last trade. Refuses a stale or empty snapshot."""
    q, t = snap.get("latestQuote") or {}, snap.get("latestTrade") or {}
    bid, ask, last = float(q.get("bp") or 0), float(q.get("ap") or 0), float(t.get("p") or 0)
    qa, ta = _age_s(q.get("t"), now), _age_s(t.get("t"), now)
    if bid > 0 and ask >= bid and qa <= max_age_s and (ask - bid) / ask < 0.01:
        return round((bid + ask) / 2, 4), q.get("t")
    if last > 0 and ta <= max_age_s:
        return last, t.get("t")
    raise MarketDataError("no fresh SPY quote or trade")


def fetch_market(client: AlpacaClient, day: date, *, now: datetime | None = None, history_days: int = 1400,
                 max_age_s: int = 900, dte: tuple[int, int] = (15, 70), with_chain: bool = True) -> Market:
    now = now or datetime.now(timezone.utc)
    snap = client.get_stock_snapshot(UNDERLYING)
    spot, spot_time = spot_from_snapshot(snap, now, max_age_s)
    bars = client.get_daily_closes(UNDERLYING, (day - timedelta(days=history_days)).isoformat(),
                                   (day - timedelta(days=1)).isoformat())
    history = [c for d, c in bars if d < day.isoformat()]
    if len(history) < 60:
        raise MarketDataError(f"only {len(history)} daily SPY bars")
    chain = pd.DataFrame(columns=COLUMNS)
    quotes: dict[str, Quote] = {}
    if with_chain:
        snaps = client.get_option_chain(UNDERLYING, (day + timedelta(days=dte[0])).isoformat(),
                                        (day + timedelta(days=dte[1])).isoformat(), round(spot * 0.70), round(spot * 1.30))
        chain = chain_frame(snaps, day)
        if chain.empty:
            raise MarketDataError("empty SPY option chain")
        quotes = {k: quote_of(v) for k, v in snaps.items()}
    return Market(day, spot, spot_time, history, chain, quotes, now.strftime("%Y-%m-%dT%H:%M:%SZ"))


def mark_quotes(client: AlpacaClient, symbols: list[str]) -> dict[str, Quote]:
    """Quotes for specific contracts (marking held positions, limit prices at close time)."""
    if not symbols:
        return {}
    return {k: quote_of(v) for k, v in client.get_option_snapshots(symbols).items()}
