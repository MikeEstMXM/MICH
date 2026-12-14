"""Pure order logic: netting, pro rata split, coverage, client order ids, limit prices. No I/O.

Books ask for quantities per symbol (signed: + buy, - sell). The trader sends Alpaca only the net per symbol and gives every
book back its share of what actually filled.
"""
from __future__ import annotations

import math
from dataclasses import dataclass
from fractions import Fraction

from .alpaca import parse_occ
from .market import Quote

UNDERLYING = "SPY"


# ---- netting and the split -------------------------------------------------------------------------------------------
def net(requests_by_book: dict[int, dict[str, int]]) -> dict[str, dict[int, int]]:
    """{book: {symbol: qty}} -> {symbol: {book: qty}} for the symbols whose net is not zero."""
    by_symbol: dict[str, dict[int, int]] = {}
    for book, reqs in requests_by_book.items():
        for sym, q in reqs.items():
            if q:
                by_symbol.setdefault(sym, {})[book] = q
    return {s: r for s, r in sorted(by_symbol.items()) if sum(r.values()) != 0}


def _largest_remainder(requests: dict[int, int], total: int) -> dict[int, int]:
    """Same-sign requests: give each its share of `total` (same sign, |total| <= |sum|), whole units, largest remainder first
    (ties: lower book id), never more than it asked for."""
    n = sum(requests.values())
    if total == 0 or n == 0:
        return {b: 0 for b in requests}
    if total == n:
        return dict(requests)
    exact = {b: Fraction(r * total, n) for b, r in requests.items()}
    base = {b: int(x) for b, x in exact.items()}  # toward zero
    left = total - sum(base.values())
    sign = 1 if total > 0 else -1
    order = sorted((b for b, r in requests.items() if abs(base[b]) < abs(r)), key=lambda b: (-abs(exact[b] - base[b]), b))
    i = 0
    while left != 0 and order:
        b = order[i % len(order)]
        if abs(base[b]) < abs(requests[b]):
            base[b] += sign
            left -= sign
        i += 1
        if i > 10 * len(order) + abs(left):
            break
    if left != 0:
        raise ValueError("could not split the fill")
    return base


def split_fill(requests: dict[int, int], filled: int) -> dict[int, int]:
    """Give each book its share of `filled` (signed, same sign as the net, |filled| <= |net|).

    Books on the net's side share the fill pro rata to their requests (whole units, largest remainder, ties by lower book id,
    never more than asked). Books on the opposite side are crossed against them internally: they get their whole request at the
    same price, and the books on the net's side are credited that many extra units, so the parts always add up to `filled`.
    A fully filled net order returns every request unchanged.
    """
    n = sum(requests.values())
    if filled == 0 or n == 0:
        return {b: 0 for b in requests}
    if (filled > 0) != (n > 0) or abs(filled) > abs(n):
        raise ValueError(f"fill {filled} does not fit the net request {n}")
    if filled == n:
        return dict(requests)
    sign = 1 if n > 0 else -1
    dominant = {b: r for b, r in requests.items() if r * sign > 0}
    opposite = {b: r for b, r in requests.items() if r * sign < 0}
    crossed = -sum(opposite.values())          # units on the dominant side matched internally (same sign as n)
    alloc = _largest_remainder(dominant, filled + crossed)
    alloc.update(opposite)
    for b, r in requests.items():
        alloc.setdefault(b, 0)
    return alloc


def incremental_split(requests: dict[int, int], booked: dict[int, int], filled_total: int, booked_total: int) -> dict[int, int]:
    """Allocation of the fills that arrived since the last booking: pro rata to what each book still wants."""
    remaining = {b: r - booked.get(b, 0) for b, r in requests.items()}
    return split_fill(remaining, filled_total - booked_total)


# ---- coverage --------------------------------------------------------------------------------------------------------
def short_call_contracts(positions: dict[str, int]) -> int:
    n = 0
    for sym, q in positions.items():
        p = parse_occ(sym)
        if p and p["type"] == "call" and q < 0:
            n += -q
    return n


def coverage_problems(after: dict[int, dict[str, int]]) -> dict[int, str]:
    """After the plan, every book must hold at least 100 of its own shares per short call (and no short stock).

    `after` is {book: {symbol: qty after the trade}}. Returns {book: why not} for the books that fail.
    """
    bad: dict[int, str] = {}
    for book, pos in after.items():
        shares = pos.get(UNDERLYING, 0)
        shorts = short_call_contracts(pos)
        if shares < 0:
            bad[book] = f"would be short {-shares} shares"
        elif shares < 100 * shorts:
            bad[book] = f"{shorts} short call(s) need {100 * shorts} of its own shares, it would hold {shares}"
    return bad


def account_coverage_ok(positions_after: dict[str, int]) -> bool:
    return positions_after.get(UNDERLYING, 0) >= 100 * short_call_contracts(positions_after)


# ---- ids and prices --------------------------------------------------------------------------------------------------
def make_cid(day: str, inst: str, run_id: int, phase: str, index: int, part: str = "") -> str:
    """Deterministic, <= 48 chars: mich-20261214-k3f9-r12-A-03. Same inputs, same id: a retry can never mint a second one.
    `inst` is fixed per initialisation of the books, so a re-init (run ids start again at 1) cannot reuse an old id."""
    cid = f"mich-{day.replace('-', '')}-{inst}-r{run_id}-{phase}-{index:02d}{part}"
    assert len(cid) <= 48
    return cid


def _tick_up(x: float) -> float:
    return math.ceil(round(x * 100, 6)) / 100


def _tick_down(x: float) -> float:
    return math.floor(round(x * 100, 6)) / 100


def option_limit(side: str, q: Quote | None, aggressiveness: float, max_spread_frac: float,
                 through: bool = False) -> tuple[float | None, str]:
    """Limit price between mid and the touch, never past the touch, unless `through` (the last round, for a quote that moved
    while the order waited): then a little past it, at most 1 % of the mid and never more than 2 %. (None, reason) when the
    leg should not be traded."""
    if q is not None and side == "buy" and q.bid <= 0 < q.ask <= 0.10:
        return round(q.ask, 2), ""  # buying back a nearly worthless short: pay the (tiny) ask
    if q is None or not q.two_sided:
        return None, "no two-sided quote"
    spread = q.ask - q.bid
    mid = (q.ask + q.bid) / 2
    if spread > max(0.50, max_spread_frac * mid):
        return None, f"spread {spread:.2f} too wide for mid {mid:.2f}"
    if side == "buy":
        px = min(_tick_up(mid + aggressiveness * spread / 2), q.ask)
        if through:
            px = _tick_up(q.ask + min(max(0.03, 0.01 * mid), 0.02 * mid))
    else:
        px = max(_tick_down(mid - aggressiveness * spread / 2), q.bid)
        if through:
            px = _tick_down(q.bid - min(max(0.03, 0.01 * mid), 0.02 * mid))
    if px <= 0:
        return None, "price would be zero"
    return round(px, 2), ""


def stock_limit(side: str, q: Quote | None, cap: float) -> tuple[float | None, str]:
    """Marketable limit: at most `cap` (fraction) through the touch. Refuses a missing or crossed quote."""
    if q is None or not q.two_sided:
        return None, "no two-sided SPY quote"
    if (q.ask - q.bid) / q.ask > 0.01:
        return None, "SPY spread over 1%"
    return (round(_tick_up(q.ask * (1 + cap)), 2) if side == "buy" else round(_tick_down(q.bid * (1 - cap)), 2)), ""


@dataclass
class OrderPiece:
    symbol: str
    side: str            # buy | sell
    qty: int
    intent: str | None   # options only: buy_to_open ...
    requests: dict[int, int]
    phase: str           # A (option closes) | B (shares) | C1 (long opens) | C2 (short opens)


def pieces_for(symbol: str, requests: dict[int, int], account_qty: int) -> list[OrderPiece]:
    """One net order per symbol; for an option that both reduces and then exceeds the account's position it is two orders
    (the closing part and the opening part), because Alpaca needs the intent."""
    n = sum(requests.values())
    side = "buy" if n > 0 else "sell"
    if parse_occ(symbol) is None:
        return [OrderPiece(symbol, side, abs(n), None, dict(requests), "B")]
    closing = 0
    if account_qty != 0 and (account_qty > 0) != (n > 0):
        closing = min(abs(n), abs(account_qty))
    out: list[OrderPiece] = []
    sign = 1 if n > 0 else -1
    if closing:
        req_close = split_fill(requests, sign * closing)
        out.append(OrderPiece(symbol, side, closing, f"{side}_to_close", req_close, "A"))
        rest = {b: requests[b] - req_close.get(b, 0) for b in requests}
    else:
        rest = dict(requests)
    opening = abs(n) - closing
    if opening:
        out.append(OrderPiece(symbol, side, opening, f"{side}_to_open", {b: r for b, r in rest.items() if r},
                              "C1" if side == "buy" else "C2"))
    return out
