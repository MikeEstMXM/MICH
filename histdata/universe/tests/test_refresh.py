"""Daily refresh: only the pure parts are tested here (the fetches are the same cached fetchers the full build uses)."""
import pandas as pd

from mich_universe import refresh
from mich_universe.sources import edgar_index as ei


def rows(*r):
    return pd.DataFrame(r, columns=["symbol", "status", "terminal_delisting"])


def test_diff_new_and_newly_delisted_ignores_old_terminal_rows_of_a_reused_ticker():
    old = rows(("AAA", "active", False), ("BBB", "active", False), ("REUSE", "delisted", True), ("REUSE", "active", False))
    new = rows(("AAA", "active", False), ("BBB", "delisted", True), ("REUSE", "delisted", True), ("REUSE", "active", False), ("NEW", "active", False))
    d = refresh.diff_universe(old, new)
    assert d["new_symbols"] == ["NEW"] and d["newly_delisted"] == ["BBB"]


def test_diff_without_a_previous_build():
    assert refresh.diff_universe(None, rows(("A", "active", False)))["rows_after"] == 1


def test_a_failing_source_is_a_warning_not_an_exception():
    w = []
    assert refresh._step("x", lambda: 1 / 0, w) is False and "x failed: ZeroDivisionError" in w[0]
    assert refresh._step("y", lambda: None, w) is True and len(w) == 1


def test_only_the_running_quarter_is_refreshed(monkeypatch):
    calls = []

    def fake(y, q, refresh=False):
        calls.append((y, q, refresh))
        return {"status": 200, "body": ""}

    monkeypatch.setattr(ei, "fetch_quarter", fake)
    monkeypatch.setattr(ei, "quarters", lambda first_year=2001: iter([(2026, 2), (2026, 3), (2026, 4)]))
    monkeypatch.setattr(ei, "current_quarter", lambda today=None: (2026, 4))
    ei.all_rows(refresh_current=True)
    assert calls == [(2026, 2, False), (2026, 3, False), (2026, 4, True)]
