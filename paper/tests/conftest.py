"""Shared test setup: a fake Alpaca account, a trader on a temp directory, a clock the test controls."""
from __future__ import annotations

import sys
from datetime import timedelta
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))

from fake_alpaca import FakeAlpaca  # noqa: E402
from mich_paper.commands import Inbox  # noqa: E402
from mich_paper.config import Settings  # noqa: E402
from mich_paper.db import Store  # noqa: E402
from mich_paper.engine import Trader  # noqa: E402
from mich_paper.schedule import Calendar, Schedule  # noqa: E402
from mich_paper.service import Service  # noqa: E402


class Env:
    def __init__(self, tmp: Path):
        self.tmp = tmp
        self.fake = FakeAlpaca()
        self.cfg = Settings(paper_dir=tmp, phase_timeout_s=0.05, poll_s=0.0)
        self.store = Store(self.cfg.db_path)
        self.notes: list[dict] = []
        self.trader = Trader(self.cfg, self.store, self.fake, now=lambda: self.fake.clock_now,  # type: ignore[arg-type]
                             sleep=lambda s: None, notifier=self.notes.append)
        self.inbox = Inbox(self.store, self.trader, self.cfg.inbox, self.cfg.paper_dir / "cli", self.cfg.results)
        self.service = Service(self.cfg, self.trader, Schedule(self.cfg, Calendar(self.fake)), self.inbox)  # type: ignore[arg-type]

    def events(self, kind: str | None = None) -> list:
        if kind:
            return self.store.q("SELECT * FROM events WHERE kind=? ORDER BY id", kind)
        return self.store.q("SELECT * FROM events ORDER BY id")

    def start(self, strategy="SPY_30D_95_110_COLLAR", amount=None, settings=None) -> dict:
        return self.trader.start_book(strategy, settings, amount)


@pytest.fixture()
def env(tmp_path):
    e = Env(tmp_path)
    assert e.trader.initialise()
    e.fake.clock_now += timedelta(minutes=1)   # everything the test does happens after the books were initialised
    yield e
    e.store.close()
