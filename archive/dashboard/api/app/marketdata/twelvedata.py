"""Twelve Data client: prices, benchmark/index series, instrument metadata, FX.

Single first-class market-data provider. UK fund/OEIC coverage is partial, so
every method returns empty/None on miss instead of raising — callers degrade
gracefully. Parsing is separated from HTTP so the parsers are unit-testable.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date

import httpx

from app.core.config import get_settings

_BASE = "https://api.twelvedata.com"


@dataclass(frozen=True)
class PricePoint:
    date: date
    close: float


def parse_time_series(payload: dict) -> list[PricePoint]:
    """Parse a Twelve Data /time_series response. Returns [] on error/missing."""
    if not payload or payload.get("status") == "error":
        return []
    values = payload.get("values") or []
    points: list[PricePoint] = []
    for v in values:
        try:
            d = date.fromisoformat(v["datetime"][:10])
            points.append(PricePoint(date=d, close=float(v["close"])))
        except (KeyError, ValueError, TypeError):
            continue
    points.sort(key=lambda p: p.date)
    return points


def parse_quote_metadata(payload: dict) -> dict:
    """Extract instrument metadata (type, exchange, currency) from /quote. Partial-safe."""
    if not payload or payload.get("status") == "error":
        return {}
    return {
        "name": payload.get("name"),
        "exchange": payload.get("exchange"),
        "currency": payload.get("currency"),
        "type": payload.get("type"),
    }


def parse_fx_rate(payload: dict) -> float | None:
    if not payload or payload.get("status") == "error":
        return None
    try:
        return float(payload["rate"])
    except (KeyError, ValueError, TypeError):
        return None


class TwelveDataClient:
    def __init__(self, api_key: str | None = None, client: httpx.Client | None = None):
        self.api_key = api_key or get_settings().twelvedata_api_key
        self._client = client or httpx.Client(timeout=20.0)

    def _get(self, path: str, params: dict) -> dict:
        params = {**params, "apikey": self.api_key}
        try:
            resp = self._client.get(f"{_BASE}{path}", params=params)
            resp.raise_for_status()
            return resp.json()
        except (httpx.HTTPError, ValueError):
            return {}

    def time_series(
        self, symbol: str, start: date, end: date, interval: str = "1day"
    ) -> list[PricePoint]:
        payload = self._get(
            "/time_series",
            {
                "symbol": symbol,
                "interval": interval,
                "start_date": start.isoformat(),
                "end_date": end.isoformat(),
                "outputsize": 5000,
            },
        )
        return parse_time_series(payload)

    def quote_metadata(self, symbol: str) -> dict:
        return parse_quote_metadata(self._get("/quote", {"symbol": symbol}))

    def fx_rate(self, base: str, quote: str) -> float | None:
        if base == quote:
            return 1.0
        return parse_fx_rate(self._get("/exchange_rate", {"symbol": f"{base}/{quote}"}))
