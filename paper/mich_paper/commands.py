"""The hand-off between the MICH API and the trader: a spool directory, not a shared database.

    API  --writes-->  inbox/<id>.json            (the only place the API can write; it never holds Alpaca keys)
    trader validates, executes, then writes
    API  <--reads---  public/commands/<id>.json  (result of that command)
    API  <--reads---  public/state.json          (snapshot of the books, rewritten by the trader)

Why files: the API container needs no access to the books database (no locking across containers, no SQLite file it could
corrupt), mounts `inbox/` read-write and `public/` read-only, and the trader re-validates every command as if it came from
anyone: strict JSON shape, size cap, regular files only (no symlinks), whitelisted types, strategy and settings checked
against citronix's own parameters, amount between the strategy's minimum and the unallocated cash. The worst a compromised
API can do is start or stop books inside those limits.

`cli/` (not mounted into the API) takes the same files plus operator-only types (`run`, `eod`).
"""
from __future__ import annotations

import json
import os
import re
import stat
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .db import Store, now_iso
from .engine import Refused, Trader

MAX_BYTES = 8192
ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
API_TYPES = {"start", "stop", "reinit"}
CLI_TYPES = API_TYPES | {"run", "eod", "minimums"}
MAX_PER_TICK = 10


def write_command(inbox: Path, cmd: dict) -> str:
    """Atomic write (tmp + rename) of one command file. Returns the command id. Used by the API and the CLI."""
    cid = cmd.get("id") or uuid.uuid4().hex
    cmd = {**cmd, "id": cid, "ts": now_iso()}
    inbox.mkdir(parents=True, exist_ok=True)
    tmp = inbox / f".{cid}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o660)
    with os.fdopen(fd, "w") as f:
        json.dump(cmd, f)
    os.replace(tmp, inbox / f"{cid}.json")
    return cid


def read_result(results: Path, cid: str, timeout_s: float = 0.0, poll_s: float = 0.25) -> dict | None:
    if not ID_RE.match(cid):
        return None
    deadline = time.monotonic() + timeout_s
    while True:
        p = results / f"{cid}.json"
        try:
            return json.loads(p.read_text())
        except (OSError, ValueError):
            pass
        if time.monotonic() >= deadline:
            return None
        time.sleep(poll_s)


def _validate(raw: dict, allowed: set[str]) -> dict:
    """Shape check of a command. Raises Refused with the field that is wrong."""
    if not isinstance(raw, dict):
        raise Refused("command must be a JSON object")
    t = raw.get("type")
    if t not in allowed:
        raise Refused(f"type: must be one of {sorted(allowed)}")
    out: dict[str, Any] = {"type": t}
    by = raw.get("requested_by", "")
    out["requested_by"] = by[:120] if isinstance(by, str) else ""
    if t == "start":
        if not isinstance(raw.get("strategy"), str):
            raise Refused("strategy: required")
        out["strategy"] = raw["strategy"]
        if raw.get("settings") is not None and not isinstance(raw["settings"], dict):
            raise Refused("settings: must be an object")
        out["settings"] = raw.get("settings") or {}
        amt = raw.get("amount")
        if amt is not None and (isinstance(amt, bool) or not isinstance(amt, (int, float)) or not (0 < amt < 1e9)):
            raise Refused("amount: must be a positive number")
        out["amount"] = amt
    elif t == "stop":
        b = raw.get("book")
        if isinstance(b, bool) or not isinstance(b, int) or b < 1:
            raise Refused("book: required, the book id")
        out["book"] = b
    elif t == "reinit":
        if raw.get("confirm") != "reinit":
            raise Refused('confirm: must be "reinit"')
    elif t == "run":
        out["kind"] = raw.get("kind", "decide")
        if out["kind"] not in ("decide",):
            raise Refused("kind: decide")
    return out


class Inbox:
    def __init__(self, store: Store, trader: Trader, inbox: Path, cli: Path, results: Path):
        self.store, self.trader = store, trader
        self.sources = [(inbox, API_TYPES), (cli, CLI_TYPES)]
        self.results = results
        for d in (inbox, cli, results):
            d.mkdir(parents=True, exist_ok=True)
        self._stuck: set[tuple[str, str]] = set()
        self.after_command: list[dict] = []   # what the service should react to (start/stop -> immediate run)

    def _result(self, cid: str, status: str, message: str, **extra) -> None:
        body = {"id": cid, "status": status, "message": message, "at": now_iso(), **extra}
        tmp = self.results / f".{cid}.tmp"
        tmp.write_text(json.dumps(body))
        os.replace(tmp, self.results / f"{cid}.json")

    def _discard(self, d: Path, name: str, why: str) -> None:
        try:
            os.unlink(d / name)
        except OSError:
            self._stuck.add((str(d), name))   # something we cannot delete (a directory, say): skipped from now on, reported once
        self.store.add_event("warning", "command_discarded", f"inbox entry {name[:40]!r} discarded: {why}")

    def poll(self) -> int:
        handled = 0
        for d, allowed in self.sources:
            try:
                names = sorted(n for n in os.listdir(d) if n.endswith(".json") and not n.startswith(".") and (str(d), n) not in self._stuck)
            except OSError:
                continue
            for name in names[:MAX_PER_TICK]:
                path = d / name
                cid = name[:-5]
                if not ID_RE.match(cid):
                    self._discard(d, name, "bad id")
                    continue
                try:
                    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)   # never follows a symlink, never blocks on a FIFO
                except OSError:
                    self._discard(d, name, "not a plain file")
                    continue
                try:
                    st = os.fstat(fd)
                    if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_BYTES:
                        os.close(fd)
                        self._discard(d, name, "not a small regular file")
                        continue
                    with os.fdopen(fd, "rb") as f:
                        raw = json.loads(f.read(MAX_BYTES + 1))
                except (OSError, ValueError):
                    self._discard(d, name, "unreadable")
                    continue
                try:
                    os.unlink(path)
                except OSError:
                    self._stuck.add((str(d), name))
                handled += 1
                self._handle(cid, raw, allowed)
        return handled

    def _handle(self, cid: str, raw: Any, allowed: set[str]) -> None:
        if self.store.one("SELECT 1 FROM commands WHERE id=?", cid):
            return  # replayed file: never run a command twice
        by = raw.get("requested_by", "") if isinstance(raw, dict) else ""
        self.store.x("INSERT INTO commands(id,ts,type,payload,status,requested_by) VALUES(?,?,?,?,?,?)", cid, now_iso(),
                     str(raw.get("type") if isinstance(raw, dict) else "?")[:20], json.dumps(raw)[:MAX_BYTES], "received", str(by)[:120])
        try:
            cmd = _validate(raw, allowed)
            result = self._execute(cid, cmd)
        except Refused as e:
            self.store.x("UPDATE commands SET status='refused', result=? WHERE id=?", str(e), cid)
            self._result(cid, "refused", str(e))
            return
        except Exception as e:  # noqa: BLE001
            self.store.x("UPDATE commands SET status='error', result=? WHERE id=?", f"{type(e).__name__}: {e}", cid)
            self.store.add_event("error", "command_failed", f"command {cid} failed: {type(e).__name__}: {e}")
            self._result(cid, "error", "the trader could not do that (see its events)")   # internals stay out of the API's answer
            return
        self.store.x("UPDATE commands SET status='accepted', result=? WHERE id=?", json.dumps(result, default=str), cid)
        self._result(cid, "accepted", result.pop("message", "ok"), result=result)

    def _execute(self, cid: str, cmd: dict) -> dict:
        t, tr = cmd["type"], self.trader
        if t == "start":
            r = tr.start_book(cmd["strategy"], cmd["settings"], cmd["amount"], command_id=cid)
            self.after_command.append({"type": "start", "book": r["book"]})
            r["message"] = r.get("note") or "started; the first orders go out at the next run window"
            return r
        if t == "stop":
            r = tr.stop_book(cmd["book"])
            self.after_command.append({"type": "stop", "book": r["book"]})
            r["message"] = "stopped" if r["status"] == "stopped" else "stopping: positions are closed at the next run"
            return r
        if t == "reinit":
            r = tr.reinit(cmd["requested_by"])
            r["message"] = "re-initialised" if r["initialised"] else "archived, but the account is not flat so it is not initialised"
            return r
        if t == "run":
            self.after_command.append({"type": "run", "kind": cmd["kind"]})
            return {"message": "run requested"}
        if t == "eod":
            return {"message": "eod done", **tr.eod()}
        if t == "minimums":
            return {"message": "minimums refreshed", "minimums": tr.minimums(fresh=True)["strategies"]}
        raise Refused("unknown type")
