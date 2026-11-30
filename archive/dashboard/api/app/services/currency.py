"""Currency conversion. Holdings are stored in original currency and converted
ONLY at display time. Conversion supports direct rates, inverse rates, and
triangulation through a pivot currency (USD by default).
"""

from __future__ import annotations

RateMap = dict[tuple[str, str], float]


class MissingRateError(ValueError):
    pass


def convert(
    amount: float,
    from_ccy: str,
    to_ccy: str,
    rates: RateMap,
    pivot: str = "USD",
) -> float:
    """Convert `amount` from `from_ccy` to `to_ccy` using `rates`.

    `rates` maps (base, quote) -> rate, meaning 1 base = rate quote.
    Tries direct, then inverse, then triangulation via `pivot`.
    """
    from_ccy = from_ccy.upper()
    to_ccy = to_ccy.upper()
    if from_ccy == to_ccy:
        return amount

    rate = _resolve_rate(from_ccy, to_ccy, rates, pivot)
    return amount * rate


def _resolve_rate(from_ccy: str, to_ccy: str, rates: RateMap, pivot: str) -> float:
    if (from_ccy, to_ccy) in rates:
        return rates[(from_ccy, to_ccy)]
    if (to_ccy, from_ccy) in rates:
        return 1.0 / rates[(to_ccy, from_ccy)]

    # Triangulate: from -> pivot -> to
    pivot = pivot.upper()
    if from_ccy != pivot and to_ccy != pivot:
        from_to_pivot = _direct_or_inverse(from_ccy, pivot, rates)
        pivot_to_to = _direct_or_inverse(pivot, to_ccy, rates)
        if from_to_pivot is not None and pivot_to_to is not None:
            return from_to_pivot * pivot_to_to

    raise MissingRateError(f"No FX rate available for {from_ccy}->{to_ccy}")


def _direct_or_inverse(a: str, b: str, rates: RateMap) -> float | None:
    if (a, b) in rates:
        return rates[(a, b)]
    if (b, a) in rates:
        return 1.0 / rates[(b, a)]
    return None
