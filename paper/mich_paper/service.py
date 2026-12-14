"""The long-running loop, the operator CLI, and the event hook."""
from __future__ import annotations

import argparse
import json
import os
import shlex
import signal
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from . import snapshot
from .alpaca import AlpacaClient
from .commands import Inbox, read_result, write_command
from .config import Settings, assert_paper_environment, load_keys
from .db import Store, now_iso
from .engine import Trader
from .schedule import ET, RETRY_STATUSES, Calendar, Schedule


class Notifier:
    """The hook for @ledger: every warning/error/critical event is written as a JSON file in notify/ (a host-side watcher or
    @system-manager's notifier picks them up) and, if MICH_PAPER_NOTIFY_CMD is set, also piped to that command on stdin."""

    def __init__(self, outbox: Path, cmd: str | None = None):
        self.outbox, self.cmd = outbox, shlex.split(cmd) if cmd else None
        outbox.mkdir(parents=True, exist_ok=True)

    def __call__(self, event: dict) -> None:
        p = self.outbox / f"event-{event['id']:08d}.json"
        p.write_text(json.dumps(event, default=str))
        if self.cmd:
            subprocess.run(self.cmd, input=json.dumps(event, default=str).encode(), timeout=10, check=False)  # noqa: S603


class Service:
    def __init__(self, cfg: Settings, trader: Trader, schedule: Schedule, inbox: Inbox):
        self.cfg, self.trader, self.schedule, self.inbox = cfg, trader, schedule, inbox
        self.started = now_iso()
        self._last_snapshot = 0.0
        self._pending_immediate = False
        self._stop = False
        self._next_init = 0.0
        trader.recover()

    # one pass of the loop (tests call this directly)
    def tick(self) -> None:
        tr, s = self.trader, self.trader.store
        now = tr.now()
        if self.inbox.poll():
            self._write_snapshot(force=True)
        for ev in self.inbox.after_command:
            if ev["type"] in ("start", "stop", "run"):
                self._pending_immediate = True
        self.inbox.after_command.clear()
        if not s.initialised:
            if time.time() >= self._next_init:   # a refusal (account not flat) is retried every 5 minutes, not every tick
                self._next_init = time.time() + 300
                try:
                    tr.initialise()
                except Exception as e:  # noqa: BLE001
                    tr.event("error", "init_failed", f"{type(e).__name__}: {e}")
            self._write_snapshot(force=True)
            return
        day = tr.today_et()
        n_et = now.astimezone(ET)
        if self._pending_immediate and self.schedule.window_open(now):
            self._pending_immediate = False
            tr.run("decide", "immediate")
            self._write_snapshot(force=True)
        else:
            self._scheduled(day, now)
        self._refresh_minimums(now)
        self._refresh_marks(now)
        self._write_snapshot()

    def _scheduled(self, day, now: datetime) -> None:
        tr, s = self.trader, self.trader.store
        d = self.schedule.decide_time(day)
        if d is None:
            return
        if d <= now <= self.schedule.latest_decide(day):
            runs = s.q("SELECT status, finished_at, attempt FROM runs WHERE day=? AND kind='decide' AND trigger='schedule' ORDER BY id", day.isoformat())
            ok = any(r["status"] not in RETRY_STATUSES for r in runs)
            if not ok and len(runs) < self.cfg.max_attempts:
                last = runs[-1]["finished_at"] if runs else None
                due = last is None or (now - datetime.fromisoformat(last.replace("Z", "+00:00"))).total_seconds() >= 60 * self.cfg.retry_every_min
                if due:
                    tr.run("decide", "schedule", attempt=len(runs) + 1)
                    self._write_snapshot(force=True)
        e = self.schedule.eod_time(day)
        if e and now >= e and not s.one("SELECT 1 FROM runs WHERE day=? AND kind='eod'", day.isoformat()):
            cur = s.x("INSERT INTO runs(day,kind,trigger,started_at,status) VALUES(?,?,?,?,'running')", day.isoformat(), "eod", "schedule", now_iso())
            rid = int(cur.lastrowid or 0)
            status, summary = "done", {}
            try:
                summary = tr.eod()
            except Exception as ex:  # noqa: BLE001
                status = "error"
                summary = {"error": f"{type(ex).__name__}: {ex}"}
                tr.event("error", "eod_failed", summary["error"])
            s.x("UPDATE runs SET finished_at=?, status=?, summary=? WHERE id=?", now_iso(), status, json.dumps(summary, default=str), rid)
            self._write_snapshot(force=True)

    def _refresh_marks(self, now: datetime) -> None:
        """Open positions get fresh marks every 5 minutes while the market is open (for the page; no NAV row)."""
        tr, s = self.trader, self.trader.store
        d = self.schedule.decide_time(tr.today_et())
        e = self.schedule.eod_time(tr.today_et())
        if not (d and e and d <= now <= e) or not s.live_books():
            return
        m = s.getj("marks") or {}
        at = m.get("at")
        if at and (now - datetime.fromisoformat(at.replace("Z", "+00:00"))).total_seconds() < 300:
            return
        try:
            tr.update_marks()
        except Exception as ex:  # noqa: BLE001
            tr.event("warning", "marks_failed", f"{type(ex).__name__}: {ex}")

    def _refresh_minimums(self, now: datetime) -> None:
        tr = self.trader
        cached = tr._minimums
        age = time.time() - cached["_t"] if cached else 1e9
        open_now = self.schedule.cal.session(now.astimezone(ET).date()) is not None
        if age > (self.cfg.minimums_refresh_s if open_now else 6 * 3600):
            try:
                tr.minimums(fresh=True)
            except Exception as e:  # noqa: BLE001 - the page then shows the last known minimums
                tr.event("warning", "minimums_failed", f"{type(e).__name__}: {e}")
                tr._minimums = {"_t": time.time() - self.cfg.minimums_refresh_s + 300, **(tr.store.getj("minimums") or {})}

    def _write_snapshot(self, force: bool = False) -> None:
        if not force and time.time() - self._last_snapshot < 30:
            return
        tr = self.trader
        try:
            state = snapshot.build(tr.store, next_run=self.schedule.next_run(tr.now()), trader_started=self.started)
            state["schedule"]["decide_at_et"] = self.cfg.decide_at
            snapshot.write(self.cfg.public / "state.json", state)
            self._last_snapshot = time.time()
        except Exception as e:  # noqa: BLE001
            print(f"snapshot failed: {type(e).__name__}: {e}", file=sys.stderr)

    def serve(self) -> None:
        signal.signal(signal.SIGTERM, lambda *_: setattr(self, "_stop", True))
        signal.signal(signal.SIGINT, lambda *_: setattr(self, "_stop", True))
        print(f"mich-paper-trader up, dir {self.cfg.paper_dir}", flush=True)
        while not self._stop:
            try:
                self.tick()
            except Exception as e:  # noqa: BLE001 - the loop must survive anything a tick throws
                self.trader.event("error", "tick_failed", f"{type(e).__name__}: {e}")
            time.sleep(self.cfg.tick_seconds)


def build_service(cfg: Settings | None = None, client: AlpacaClient | None = None) -> Service:
    cfg = cfg or Settings()
    assert_paper_environment()
    if client is None:
        key, secret = load_keys()
        client = AlpacaClient(key, secret)
    for d in (cfg.paper_dir, cfg.public, cfg.notify_outbox):
        d.mkdir(parents=True, exist_ok=True)
    store = Store(cfg.db_path)
    trader = Trader(cfg, store, client, notifier=Notifier(cfg.notify_outbox, os.environ.get("MICH_PAPER_NOTIFY_CMD")))
    inbox = Inbox(store, trader, cfg.inbox, cfg.paper_dir / "cli", cfg.results)
    return Service(cfg, trader, Schedule(cfg, Calendar(client)), inbox)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mich_paper")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("serve", help="run the trader")
    sub.add_parser("status", help="print the current state.json")
    c = sub.add_parser("send", help="send a command through the operator spool and wait for the result")
    c.add_argument("type", choices=["start", "stop", "reinit", "run", "eod", "minimums"])
    c.add_argument("--strategy")
    c.add_argument("--amount", type=float)
    c.add_argument("--book", type=int)
    c.add_argument("--wait", type=float, default=90)
    a = ap.parse_args(argv)
    cfg = Settings()
    if a.cmd == "serve":
        build_service(cfg).serve()
        return 0
    if a.cmd == "status":
        print((cfg.public / "state.json").read_text())
        return 0
    cmd: dict = {"type": a.type, "requested_by": "cli"}
    if a.type == "start":
        cmd.update(strategy=a.strategy, amount=a.amount)
    elif a.type == "stop":
        cmd.update(book=a.book)
    elif a.type == "reinit":
        cmd.update(confirm="reinit")
    cid = write_command(cfg.paper_dir / "cli", cmd)
    res = read_result(cfg.results, cid, a.wait)
    print(json.dumps(res, indent=1) if res else f"no result within {a.wait}s (command {cid} is queued)")
    return 0 if res and res["status"] == "accepted" else 1


if __name__ == "__main__":
    raise SystemExit(main())
