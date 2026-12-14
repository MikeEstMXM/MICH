"""The API side of the paper trader hand-off. The API holds no Alpaca keys and never opens the trader's database.

    GET  state   <- reads  MICH_PAPER_DIR/public/state.json          (mounted read-only; the trader rewrites it)
    POST command -> writes MICH_PAPER_DIR/inbox/<id>.json            (the only writable mount; one small JSON file)
         result  <- reads  MICH_PAPER_DIR/public/commands/<id>.json  (the trader's answer, waited for a few seconds)

The trader re-validates every command (shape, strategy, settings, minimum allocation, unallocated cash, account state), so the
checks here only exist to answer quickly with a precise 422 and to stay out of the trader's way when it is down.
"""
from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from .errors import ApiError, bad

MAX_STATE = 5_000_000
MAX_BODY = 4096
STALE_AFTER_S = 600          # the trader rewrites the snapshot at least every minute; ten minutes of silence = offline
WAIT_S = 8.0
STRATEGY_RE = re.compile(r"^[A-Z0-9_]{1,48}$")
MIN_SLACK = 0.995            # same tolerance as the trader: the minimum moves with SPY between page and click


def _unavailable(msg: str = "The paper trader is not available right now.") -> ApiError:
    return ApiError(503, "paper_unavailable", msg, headers={"Retry-After": "30"})


def _age_s(ts: str | None) -> float | None:
    try:
        return (datetime.now(timezone.utc) - datetime.fromisoformat(str(ts).replace("Z", "+00:00"))).total_seconds()
    except (TypeError, ValueError):
        return None


class PaperBridge:
    def __init__(self, directory: Path | None):
        self.dir = Path(directory) if directory else None
        self._lock = threading.Lock()
        self._sent: list[float] = []

    # ---- read -----------------------------------------------------------------------------------------------------
    def state(self) -> dict:
        if self.dir is None:
            raise _unavailable()
        p = self.dir / "public" / "state.json"
        try:
            if p.stat().st_size > MAX_STATE:
                raise ValueError("too large")
            st = json.loads(p.read_bytes())
            if not isinstance(st, dict) or st.get("schema") != 1:
                raise ValueError("schema")
        except (OSError, ValueError):
            raise _unavailable() from None
        age = _age_s(st.get("generated_at"))
        st["trader"] = {"alive": age is not None and age < STALE_AFTER_S, "age_s": None if age is None else round(age)}
        return st

    def live_state(self) -> dict:
        st = self.state()
        if not st["trader"]["alive"]:
            raise _unavailable("The paper trader has not reported for a while, so nothing was sent.")
        return st

    # ---- write ----------------------------------------------------------------------------------------------------
    def _throttle(self) -> None:
        now = time.monotonic()
        with self._lock:
            self._sent = [t for t in self._sent if now - t < 60]
            if len(self._sent) >= 10:
                raise ApiError(429, "rate_limited", "Too many paper commands in a minute.", headers={"Retry-After": "10"})
            self._sent.append(now)

    def submit(self, cmd: dict, email: str) -> dict:
        """Write one command file and wait briefly for the trader's answer. -> the trader's result dict, or {status: pending}."""
        if self.dir is None:
            raise _unavailable()
        self._throttle()
        cid = uuid.uuid4().hex
        body = {**cmd, "id": cid, "requested_by": email, "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        inbox = self.dir / "inbox"
        tmp = inbox / f".{cid}.tmp"
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o660)
            with os.fdopen(fd, "w") as f:
                json.dump(body, f)
            os.replace(tmp, inbox / f"{cid}.json")
        except OSError:
            raise _unavailable("Could not hand the command to the trader.") from None
        deadline = time.monotonic() + WAIT_S
        res_path = self.dir / "public" / "commands" / f"{cid}.json"
        while time.monotonic() < deadline:
            try:
                return json.loads(res_path.read_text())
            except (OSError, ValueError):
                time.sleep(0.25)
        return {"id": cid, "status": "pending", "message": "The trader has not answered yet; check the page in a moment."}


# ---- request validation (the trader repeats all of it) --------------------------------------------------------------
def parse_start(body: object, st: dict) -> dict:
    if not isinstance(body, dict):
        raise bad("invalid_body", "the body must be a JSON object")
    extra = set(body) - {"strategy", "settings", "amount"}
    if extra:
        raise bad("unknown_field", f"unknown field '{sorted(extra)[0]}'", sorted(extra)[0])
    s = body.get("strategy")
    if not isinstance(s, str) or not STRATEGY_RE.match(s) or s not in (st.get("strategies") or {}):
        raise bad("invalid_strategy", "unknown strategy", "strategy")
    settings = body.get("settings")
    if settings is not None and (not isinstance(settings, dict) or len(settings) > 30 or not all(isinstance(k, str) for k in settings)):
        raise bad("invalid_settings", "settings must be an object of setting: value", "settings")
    cmd = {"type": "start", "strategy": s, "settings": settings or {}}
    amt = body.get("amount")
    if amt is not None:
        if isinstance(amt, bool) or not isinstance(amt, (int, float)) or not (0 < amt < 1e9):
            raise bad("invalid_amount", "amount must be a positive number", "amount")
        mn = ((st.get("minimums") or {}).get("strategies") or {}).get(s, {}).get("amount")
        if mn is not None and amt < mn * MIN_SLACK:
            raise bad("below_minimum", f"amount is below the minimum for this strategy: {mn:,.0f}", "amount", minimum=mn)
        if amt > (st.get("unallocated") or 0) + 1e-6:
            raise bad("not_enough_cash", f"amount is more than the unallocated paper cash: {st.get('unallocated'):,.2f}", "amount",
                      unallocated=st.get("unallocated"))
        cmd["amount"] = amt
    return cmd


def parse_stop(body: object, st: dict) -> dict:
    if not isinstance(body, dict) or set(body) - {"book"}:
        raise bad("invalid_body", "the body must be {\"book\": <id>}")
    b = body.get("book")
    if isinstance(b, bool) or not isinstance(b, int) or b < 1:
        raise bad("invalid_book", "book must be a book id", "book")
    live = [x for x in st.get("books", []) if x.get("id") == b and x.get("status") in ("new", "running", "stopping")]
    if not live:
        raise bad("unknown_book", "no running book with that id", "book")
    return {"type": "stop", "book": b}


def parse_reinit(body: object, st: dict) -> dict:
    if not isinstance(body, dict) or set(body) - {"confirm"} or body.get("confirm") != "reinit":
        raise bad("confirm_required", "send {\"confirm\": \"reinit\"}", "confirm")
    if not (st.get("status") or {}).get("needs_reinit") and not (st.get("status") or {}).get("out_of_sync"):
        raise ApiError(409, "not_needed", "Re-initialising is only available after an account reset or when the books are out of sync.")
    return {"type": "reinit", "confirm": "reinit"}
