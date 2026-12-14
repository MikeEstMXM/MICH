#!/usr/bin/env python3
"""One real end-to-end run on the Alpaca PAPER account (market hours, 10:00-15:00 ET, account flat).

    cd paper && ./build.sh --vendor && uv run python scripts/e2e.py [--strategy SPY_30D_95_110_COLLAR] [--keep-dir]

Uses a throwaway MICH_PAPER_DIR, the real paper keys (env or MICH_PAPER_KEY_FILE), and the same paths production uses:
a Start command through the spool, one run, books compared with Alpaca, a Stop command, the account checked flat.
Prints a JSON evidence record at the end (client order ids, fills, final state). Exit 0 only if everything held.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "vendor" / "citronix"))

from mich_paper.commands import read_result, write_command  # noqa: E402
from mich_paper.config import Settings  # noqa: E402
from mich_paper.service import build_service  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--strategy", default="SPY_30D_95_110_COLLAR")
    ap.add_argument("--keep-dir", action="store_true")
    ap.add_argument("--out")
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="mich-paper-e2e-"))
    cfg = Settings(paper_dir=tmp)
    svc = build_service(cfg)
    tr, store, client = svc.trader, svc.trader.store, svc.trader.client
    ev: dict = {"dir": str(tmp), "steps": []}
    ok = True

    def step(name: str, **kw):
        ev["steps"].append({"step": name, **kw})
        print(f"[{name}] {json.dumps(kw, default=str)[:600]}", flush=True)

    def check(name: str, cond: bool, **kw):
        nonlocal ok
        ok &= bool(cond)
        step(("PASS " if cond else "FAIL ") + name, **kw)

    clock = client.get_clock()
    check("market open", clock["is_open"], clock=clock["timestamp"])
    check("account flat before", not client.get_positions() and not client.get_open_orders())
    if not ok:
        return 2
    svc.tick()  # initialise
    check("initialised", store.initialised, unallocated=store.unallocated, account=store.get("account_number"))
    mins = tr.minimums(fresh=True)
    step("minimums", spot=mins["spot"], strategies={k: v.get("amount") for k, v in mins["strategies"].items()})
    cid = write_command(cfg.paper_dir / "cli", {"type": "start", "strategy": a.strategy, "requested_by": "e2e"})
    svc.tick()
    res = read_result(cfg.results, cid, 5)
    check("start accepted", bool(res) and res["status"] == "accepted", result=res)
    if not (res and res["status"] == "accepted"):
        return 1
    book = res["result"]["book"]
    amount = res["result"]["amount"]
    svc.tick()  # immediate run
    run = store.one("SELECT * FROM runs ORDER BY id DESC LIMIT 1")
    step("run", id=run["id"], status=run["status"], summary=json.loads(run["summary"] or "{}"))
    orders = [dict(o) for o in store.q("SELECT cid, phase, symbol, side, qty, intent, limit_price, alpaca_id, status, filled_qty, filled_avg, requests FROM orders ORDER BY id")]
    step("orders", orders=orders)
    fills = [dict(f) for f in store.q("SELECT ts, symbol, qty, price, cash, source, ref FROM fills ORDER BY id")]
    step("fills", fills=fills)
    time.sleep(2)
    rec = tr.reconcile()
    check("books equal Alpaca after the run", rec["ok"], reconcile=rec)
    alp_pos = {p["symbol"]: int(float(p["qty"])) for p in client.get_positions()}
    pos = store.positions(book)
    check("book positions == Alpaca positions", alp_pos == pos, book=pos, alpaca=alp_pos)
    check("orders were all ours and deterministic", all(o["cid"].startswith("mich-") for o in orders) and len(orders) >= 2)
    check("an option leg was opened", any("SPY2" in s for s in pos))
    b = store.book(book)
    step("book after run", cash=b["cash"], status=b["status"], state=b["state"])
    # NAV mark
    step("nav", nav=tr.mark_nav("eod"))
    # stop
    cid = write_command(cfg.paper_dir / "cli", {"type": "stop", "book": book, "requested_by": "e2e"})
    svc.tick()
    res = read_result(cfg.results, cid, 5)
    check("stop accepted", bool(res) and res["status"] == "accepted", result=res)
    for _ in range(3):
        if store.book(book)["status"] == "stopped":
            break
        svc.tick()
        time.sleep(1)
    run = store.one("SELECT * FROM runs ORDER BY id DESC LIMIT 1")
    step("stop run", id=run["id"], status=run["status"], summary=json.loads(run["summary"] or "{}"))
    time.sleep(2)
    tr.ingest_activities()
    tr.sync_orders()
    rec = tr.reconcile()
    b = store.book(book)
    acct = client.get_account()
    check("book stopped", b["status"] == "stopped", final_nav=b["final_nav"])
    check("account flat after Stop", not client.get_positions() and not client.get_open_orders())
    check("books equal Alpaca at the end", rec["ok"], reconcile=rec)
    step("final", alpaca_cash=acct["cash"], alpaca_equity=acct["equity"], unallocated=store.unallocated,
         book_cost=round(amount - (b["final_nav"] or 0), 2), events=[dict(e) for e in store.q("SELECT level, kind, message FROM events WHERE level != 'info'")])
    ev["ok"] = ok
    if a.out:
        Path(a.out).write_text(json.dumps(ev, indent=1, default=str))
    print("E2E", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
