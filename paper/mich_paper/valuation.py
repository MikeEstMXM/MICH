"""What a book is worth: one rule, used by the NAV the trader records (engine.mark_nav) and by the value the page shows (snapshot.py).

A position is valued at its mark (SPY's price, an option's quote mid). When there is no mark for a symbol it is valued at the
book's own entry price, for shares and for options alike, and the symbol is reported as missing, so the number is never silently
too low (a share with no mark used to count as 0) and never presented as a market value.
"""
from __future__ import annotations

import math

from .alpaca import is_option


def usable(mark: float | None) -> bool:
    """A mark is a positive, finite number. Zero is what an empty quote works out to, not a price."""
    return mark is not None and isinstance(mark, (int, float)) and math.isfinite(mark) and mark > 0


def price_of(symbol: str, entry_price: float, marks: dict[str, float]) -> tuple[float, bool]:
    """(price to value one unit at, True if it is a real mark). No usable mark -> the entry price."""
    m = marks.get(symbol)
    if not usable(m):
        return float(entry_price), False
    return float(m), True


def value_positions(positions: dict, marks: dict[str, float]) -> tuple[float, float, list[str]]:
    """(stock value, option value, symbols valued without a mark) for `positions` = {symbol: row with qty and avg_price}."""
    stock = opts = 0.0
    missing: list[str] = []
    for sym, r in sorted(positions.items()):
        px, marked = price_of(sym, r["avg_price"], marks)
        if not marked:
            missing.append(sym)
        if is_option(sym):
            opts += r["qty"] * 100 * px
        else:
            stock += r["qty"] * px
    return stock, opts, missing
