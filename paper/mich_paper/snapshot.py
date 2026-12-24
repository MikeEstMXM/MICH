"""public/state.json: what the API serves. Rewritten atomically by the trader; the API only reads it.

No keys, no order ids at Alpaca. The account number is masked.
"""
from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path

from .alpaca import parse_occ
from .db import Store, now_iso
from .strategies import CATALOG, citronix_commit, default_params, label_of
from .valuation import usable, value_positions

SCHEMA = 1


def _mask(n: str | None) -> str | None:
    return None if not n else (n[:2] + "…" + n[-2:] if len(n) > 4 else n)


def _position(sym: str, r, marks: dict) -> dict:
    p = parse_occ(sym)
    mark = marks.get(sym)
    mark = mark if usable(mark) else None   # a missing, zero or NaN mark is "no mark" (the book's value then uses the entry price)
    mult = 100 if p else 1
    return {"symbol": sym, "kind": "option" if p else "stock", "right": p["type"] if p else None,
            "strike": p["strike"] if p else None, "expiry": p["expiration"] if p else None, "qty": r["qty"],
            "avg_price": round(r["avg_price"], 4), "mark": mark,
            "value": round(r["qty"] * mult * mark, 2) if mark is not None else None}


def build(store: Store, *, next_run: datetime | None, trader_started: str, extra_status: dict | None = None) -> dict:
    marks = (store.getj("marks") or {}).get("marks", {})
    books = []
    for b in store.q("SELECT * FROM books ORDER BY id"):
        pos = store.position_rows(b["id"])
        navs = store.q("SELECT day, kind, spot, nav FROM nav WHERE book_id=? ORDER BY day, kind", b["id"])
        hist = [{"date": r["day"], "nav": round(r["nav"], 2), "spy": r["spot"], "kind": r["kind"]} for r in navs if r["kind"] in ("start", "eod")]
        live = b["status"] in ("starting", "running", "stopping")
        stock, opts, missing = value_positions(pos, marks)   # same rule as the NAV: no mark -> the entry price, named in marks_missing
        value = round(b["cash"] + stock + opts, 2) if live else b["final_nav"]
        fills = store.q("SELECT ts, symbol, qty, price, cash, source FROM fills WHERE book_id=? AND qty != 0 ORDER BY id DESC LIMIT 10", b["id"])
        books.append({
            "id": b["id"], "code": b["strategy"], "label": b["label"] or label_of(b["strategy"]),
            "status": {"starting": "new"}.get(b["status"], b["status"]), "started": b["started_at"], "stopped": b["stopped_at"],
            "allocated": b["amount"], "cash": round(b["cash"], 2), "value": value,
            "marks_missing": missing if live else [], "settings": json.loads(b["settings"]),
            "defaults": default_params(b["strategy"]) if b["strategy"] in CATALOG else {},
            "citronix_commit": b["citronix_commit"], "start_spot": b["start_spot"],
            "next_run": next_run.isoformat() if (next_run and live) else None,
            "stopping_at": next_run.isoformat() if (next_run and b["status"] == "stopping") else None,
            "positions": [_position(s, r, marks) for s, r in sorted(pos.items())],
            "nav": hist, "fills": [dict(f) for f in fills],
            "note": json.loads(b["state"] or "{}").get("note") or None,
        })
    flags = {"out_of_sync": store.flag("out_of_sync"), "needs_reinit": store.flag("needs_reinit")}
    state = "needs_reinit" if flags["needs_reinit"] else "out_of_sync" if flags["out_of_sync"] else "ok"
    status = {"state": state, "reason": store.get(f"flag_{state}_reason") or None, **flags}
    if state != "ok":
        ev = store.one("SELECT ts FROM events WHERE kind IN ('needs_reinit','out_of_sync','init_refused') ORDER BY id DESC LIMIT 1")
        status["since"] = ev["ts"] if ev else None
    if state == "needs_reinit":
        na = store.getj("new_account") or {}
        status["new_account"] = {"number": _mask(na.get("number")), "cash": na.get("cash")}
        status["archives_books"] = store.one("SELECT COUNT(*) n FROM books")["n"]
    mins = store.getj("minimums") or {}
    return {
        "schema": SCHEMA, "generated_at": now_iso(), "trader_started": trader_started,
        "citronix_commit": citronix_commit(),
        "status": {**status, **(extra_status or {})},
        "account": {"number": _mask(store.get("account_number")), "initialised": store.initialised,
                    "last_reconcile": store.getj("last_reconcile")},
        "unallocated": round(store.unallocated, 2),
        "minimums": {"as_of": mins.get("as_of"), "spot": mins.get("spot"), "strategies": mins.get("strategies", {})},
        "strategies": {k: {"label": v[1], "defaults": default_params(k)} for k, v in CATALOG.items()},
        "books": books,
        "recent_fills": [dict(f) for f in store.q(
            "SELECT ts, book_id, symbol, qty, price, cash, source FROM fills WHERE qty != 0 ORDER BY id DESC LIMIT 20")],
        "events": [dict(e) for e in store.q("SELECT ts, level, kind, message FROM events WHERE level != 'info' ORDER BY id DESC LIMIT 10")],
        "runs": [dict(r) for r in store.q("SELECT id, day, kind, trigger, started_at, finished_at, status FROM runs ORDER BY id DESC LIMIT 5")],
        "schedule": {"decide_at_et": None, "next_run": next_run.isoformat() if next_run else None},
    }


def write(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(state, default=str))
    os.chmod(tmp, 0o644)
    os.replace(tmp, path)
