"""Contract codes: `ESH27` = root ES, month code H (March), year 27, and the Yahoo symbol `ESH27.CME`.

Month codes are the exchanges' own: F G H J K M N Q U V X Z = January ... December. `expiry_month` is the month the exchange
labels the contract with ("Mar 27"); the last trading day can fall earlier (crude oil, natural gas, heating oil, gasoline and Brent
stop trading in the month BEFORE the one in the name).
"""
from __future__ import annotations

import re
from datetime import date

MONTH_CODES = "FGHJKMNQUVXZ"
_CODE = re.compile(r"^[A-Z0-9]{1,6}[FGHJKMNQUVXZ]\d{2}$")


def month_code(month: int) -> str:
    if not 1 <= month <= 12:
        raise ValueError(f"month {month} is not 1-12")
    return MONTH_CODES[month - 1]


def contract_code(root: str, month: int, year: int) -> str:
    """('ES', 3, 2027) -> 'ESH27'. Years are 2000-2099 (the code has two digits and parse_contract reads them as 20yy)."""
    if not 2000 <= year <= 2099:
        raise ValueError(f"year {year} is outside 2000-2099")
    return f"{root}{month_code(month)}{year % 100:02d}"


def yahoo_symbol(root: str, month: int, year: int, suffix: str) -> str:
    """('ES', 3, 2027, 'CME') -> 'ESH27.CME'."""
    return f"{contract_code(root, month, year)}.{suffix}"


def parse_contract(code: str) -> tuple[str, int, int]:
    """'ESH27' or 'ESH27.CME' -> ('ES', 3, 2027). The last three characters are always month letter + two-digit year, so roots
    that end in a month letter (GF, ZB's neighbours...) or start with a digit (6E) are not ambiguous."""
    code = code.split(".", 1)[0]
    if not _CODE.match(code):
        raise ValueError(f"not a contract code: {code!r}")
    return code[:-3], MONTH_CODES.index(code[-3]) + 1, 2000 + int(code[-2:])


def expiry_month(code: str) -> str:
    """'ESH27.CME' -> '2027-03'."""
    _, m, y = parse_contract(code)
    return f"{y:04d}-{m:02d}"


def split_symbol(symbol: str) -> tuple[str, str]:
    """'ESH27.CME' -> ('ESH27', 'CME'); 'ES=F' -> ('ES=F', '')."""
    code, _, suffix = symbol.partition(".")
    return code, suffix


def is_front(symbol: str) -> bool:
    return symbol.endswith("=F")


class Discovery:
    """Which contract codes to try for one root, and in what order. Yahoo has no list of contracts, so we ask for each code and
    keep the ones that answer. To keep the number of calls small:

      * the current year and the next are probed month by month (that shows the root's cycle: ES H M U Z, CL all twelve; months of
        the current year that have already passed are asked for too, since some markets keep expired contracts for months);
      * later years are probed only for months in that cycle, and probing stops at the first year with no contract at all;
      * a contract that has already expired is usually gone from Yahoo within days (a few markets keep them for months), so earlier
        years are probed only when asked for (`first_year`), month by month, and never end the walk.
    """

    def __init__(self, root: str, suffix: str, today: date, last_year: int | None = None, first_year: int | None = None):
        self.root, self.suffix, self.today = root, suffix, today
        self.max_year = last_year or today.year + 15
        self.cycle: set[int] = set()
        self._queue: list[tuple[int, int]] = []
        self._year = max(2000, min(first_year or today.year, today.year))
        self._hits_in_year = 0
        self._done = False
        self._fill()

    def _fill(self) -> None:
        y = self._year
        months = range(1, 13) if y <= self.today.year + 1 else sorted(self.cycle)
        self._queue = [(y, m) for m in months]
        self._hits_in_year = 0

    def next_symbol(self) -> str | None:
        while not self._queue:
            if self._done:
                return None
            if self._year > self.today.year and not self._hits_in_year:
                self._done = True       # a whole year with nothing: the listing ends before it
                return None
            self._year += 1
            if self._year > self.max_year:
                self._done = True
                return None
            self._fill()
        y, m = self._queue.pop(0)
        self._current = (y, m)
        return yahoo_symbol(self.root, m, y, self.suffix)

    def report(self, found: bool) -> None:
        """Tell the discovery whether the symbol returned by the last next_symbol() exists."""
        if found:
            y, m = self._current
            self._hits_in_year += 1
            if y >= self.today.year + 1:
                self.cycle.add(m)
