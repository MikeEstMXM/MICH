"""`python -m mich_futures.nightly`: v1 update, then the price job; the exit code is 1 if either failed."""
import pytest

from mich_futures import nightly


@pytest.mark.parametrize("v1_rc,prices_rc,want", [(0, 0, 0), (1, 0, 1), (0, 1, 1), (1, 1, 1)])
def test_both_steps_always_run_and_either_failing_fails_the_night(monkeypatch, v1_rc, prices_rc, want):
    calls = []
    monkeypatch.setattr(nightly.v1, "main", lambda argv: calls.append(("v1", argv)) or v1_rc)
    monkeypatch.setattr(nightly.prices.run, "main", lambda argv: calls.append(("prices", argv)) or prices_rc)
    assert nightly.main(["--dry-run"]) == want
    assert calls == [("v1", ["--dry-run"]), ("prices", ["--dry-run"])]          # the prices step runs even after a failed closes step


def test_flags_go_to_the_step_that_understands_them(monkeypatch):
    seen = {}
    monkeypatch.setattr(nightly.v1, "main", lambda argv: seen.setdefault("v1", argv) and 0)
    monkeypatch.setattr(nightly.prices.run, "main", lambda argv: seen.setdefault("prices", argv) and 0)
    nightly.main(["--markets", "ES,CL", "--no-backup", "--today", "2026-12-24", "--dry-run"])
    assert seen["v1"] == ["--today", "2026-12-24", "--dry-run"]
    assert seen["prices"] == ["--today", "2026-12-24", "--dry-run", "--markets", "ES,CL", "--no-backup"]
