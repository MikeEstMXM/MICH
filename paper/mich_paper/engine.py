"""The trader: syncs with Alpaca, runs the books, books the fills, reconciles.

One `Trader` owns the store and the Alpaca client. Everything it does is a method here; service.py only decides *when*.
See docs/decisions.md (Paper trading) for why it is built this way.
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import time
from collections.abc import Callable
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from . import db, lifecycle
from .alpaca import AlpacaClient, AlpacaError, DuplicateClientOrderId, NotFound, is_option, parse_occ
from .config import Settings
from .db import Store, mult, now_iso
from .market import Market, MarketDataError, Quote, fetch_market, mark_quotes, quote_of, spot_from_snapshot
from .planner import (OrderPiece, UNDERLYING, account_coverage_ok, coverage_problems, incremental_split, make_cid, net,
                      option_limit, pieces_for, short_call_contracts, split_fill, stock_limit)
from .valuation import usable, value_positions
from .strategies import (CATALOG, BookView, Plan, citronix_commit, label_of, minimum_allocation, normalise_settings,
                         plan_book)

ET = ZoneInfo("America/New_York")
TERMINAL = {"filled", "canceled", "expired", "rejected", "done_for_day", "replaced", "suspended", "unsent", "skipped"}


def put_cash_needed(pos: dict[str, int], extra_shorts: list[tuple[float, str]] = ()) -> float:
    """Cash a book must hold for its short puts: each short is covered by one long put at the same or a higher strike that does not
    expire before it (a long is used once), every other short needs strike x 100 in cash. Greedy, highest shorts first, each
    taking the smallest long that fits: it may count a cover short, never one too many."""
    longs: list[tuple[float, str]] = []
    shorts: list[tuple[float, str]] = list(extra_shorts)
    for sym, q in pos.items():
        o = parse_occ(sym)
        if o and o["type"] == "put" and q:
            (longs if q > 0 else shorts).extend([(o["strike"], o["expiration"])] * abs(q))
    longs.sort()
    need = 0.0
    for k, e in sorted(shorts, reverse=True):
        for i, (lk, le) in enumerate(longs):
            if lk >= k and le >= e:
                del longs[i]
                break
        else:
            need += 100 * k
    return need


class Refused(Exception):
    """A command that is refused, with a message for the person."""


class Trader:
    def __init__(self, cfg: Settings, store: Store, client: AlpacaClient, *, now: Callable[[], datetime] | None = None,
                 sleep: Callable[[float], None] = time.sleep, notifier: Callable[[dict], None] | None = None):
        self.cfg, self.store, self.client = cfg, store, client
        self._now = now or (lambda: datetime.now(timezone.utc))
        db.set_clock(self._now)
        self._sleep = sleep
        self._notifier = notifier
        self.governors: dict = {}
        self._minimums: dict | None = None
        self._recent_events: dict[tuple[str, str], datetime] = {}
        self._linked = 0   # orders identified from a fill (counted so ingest knows when asking again can help)

    # ---- time and events ------------------------------------------------------------------------------------------
    def now(self) -> datetime:
        return self._now()

    def today_et(self) -> date:
        return self.now().astimezone(ET).date()

    def event(self, level: str, kind: str, message: str, **data) -> None:
        if level != "info":
            key, now = (kind, message), self.now()
            last = self._recent_events.get(key)
            if last and (now - last).total_seconds() < 600:
                return
            self._recent_events[key] = now
        eid = self.store.add_event(level, kind, message, data)
        if level in ("warning", "error", "critical") and self._notifier:
            try:
                self._notifier({"id": eid, "level": level, "kind": kind, "message": message, "data": data, "ts": now_iso()})
                self.store.x("UPDATE events SET notified=1 WHERE id=?", eid)
            except Exception:  # a broken notifier must never stop the trader
                pass

    def recover(self) -> None:
        """At start-up: runs a crash left 'running' are closed as aborted, and their orders settled."""
        n = self.store.x("UPDATE runs SET status='aborted', finished_at=? WHERE status='running'", now_iso()).rowcount
        if n:
            self.event("warning", "runs_aborted", f"{n} run(s) were interrupted by a restart; their orders are settled before the next run")

    # ---- account identity -----------------------------------------------------------------------------------------
    def initialise(self, *, force: bool = False) -> bool:
        """First start (or after an explicit re-init): record this account and start with all its cash unallocated."""
        s = self.store
        if s.initialised and not force:
            return True
        acct = self.client.get_account()
        positions = self.client.get_positions()
        orders = self.client.get_open_orders()
        if positions or orders:
            s.set_flag("needs_reinit", True, "the account has positions or open orders; flatten it, then re-init")
            self.event("critical", "init_refused", "cannot initialise: the paper account is not flat", positions=len(positions),
                       open_orders=len(orders))
            return False
        with s.tx():
            s.set("account_number", acct["account_number"])
            s.set("account_created_at", acct.get("created_at", ""))
            s.set("init_at", now_iso())
            s.set("inst", hashlib.sha1(f"{acct['account_number']}{now_iso()}{time.time_ns()}".encode()).hexdigest()[:4])
            s.set("unallocated_cash", repr(float(acct["cash"])))
            s.set("recon_fill_count", "0")
            s.set_flag("needs_reinit", False)
            s.set_flag("out_of_sync", False)
        self.event("info", "initialised", f"books initialised on account {acct['account_number']} with ${float(acct['cash']):,.2f}")
        return True

    def check_identity(self) -> bool:
        """False (and needs_reinit set) when Alpaca's account is not the one the books were built on."""
        s = self.store
        if s.flag("needs_reinit"):
            return False
        acct = self.client.get_account()
        problem = None
        if acct.get("account_number") != s.get("account_number"):
            problem = f"account number changed ({s.get('account_number')} -> {acct.get('account_number')})"
        elif s.get("account_created_at") and acct.get("created_at") != s.get("account_created_at"):
            problem = "the account was re-created (created_at changed)"
        else:
            last = s.one("SELECT alpaca_id FROM orders WHERE alpaca_id IS NOT NULL ORDER BY id DESC LIMIT 1")
            if last:
                try:
                    self.client.get_order(last["alpaca_id"])
                except NotFound:
                    problem = "an order we sent no longer exists at Alpaca (account history was wiped)"
        if problem:
            s.setj("new_account", {"number": acct.get("account_number"), "cash": float(acct.get("cash") or 0), "at": now_iso()})
            s.set_flag("needs_reinit", True, problem)
            self.event("critical", "needs_reinit", f"paper account reset detected: {problem}. Trading is stopped until re-init.")
            return False
        return True

    def reinit(self, requested_by: str = "") -> dict:
        """Explicit re-initialisation: archive the books (copy, never delete), start fresh on the current account."""
        s = self.store
        if not (s.flag("needs_reinit") or s.flag("out_of_sync")) and s.initialised:
            raise Refused("re-init is only for a reset account or books that are out of sync; nothing is wrong now")
        acct = self.client.get_account()
        if self.client.get_positions() or self.client.get_open_orders():
            raise Refused("the paper account has positions or open orders; flatten it first")
        arch = self.cfg.archive
        arch.mkdir(parents=True, exist_ok=True)
        old = s.get("account_number") or "none"
        dest = arch / f"books-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}-{old}.db"
        if s.path != ":memory:":
            dst = sqlite3.connect(str(dest))
            s.db.backup(dst)
            dst.close()
        with s.tx():
            for t in ("positions", "fills", "nav", "orders", "runs", "activities", "books", "meta"):
                s.x(f"DELETE FROM {t}")
            s.set("schema", "1")
        ok = self.initialise(force=True)
        self.event("warning", "reinit", f"books archived to {dest.name} and re-initialised on {acct['account_number']} by {requested_by or 'cli'}")
        return {"archived": dest.name, "initialised": ok}

    # ---- sync: activities, orders, reconciliation -----------------------------------------------------------------
    def ingest_activities(self) -> dict:
        s = self.store
        cursor = s.get("activity_cursor") or s.get("init_at") or "1970-01-01T00:00:00Z"
        # a day of overlap: ids are deduplicated, and late-posted rows (assignments appear overnight) are not missed
        after = (datetime.fromisoformat(cursor.replace("Z", "+00:00")) - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        acts = self.client.get_activities(after=after)
        init_ts = s.get("init_at") or "1970-01-01T00:00:00Z"
        linked_before = self._linked
        with s.tx():
            counts = lifecycle.process(s, acts, init_ts=init_ts, event=self.event, identify=self._identify_fill)
            for _ in range(3):   # a fill held only because an order of ours (listed after it) was not identified yet: ask again at once
                if not counts.get("held") or self._linked == linked_before:
                    break
                linked_before = self._linked
                again = lifecycle.process(s, acts, init_ts=init_ts, event=self.event, identify=self._identify_fill)
                held_now = again.pop("held", 0)
                counts = {**{k: v for k, v in counts.items() if k != "held"}, **{k: counts.get(k, 0) + v for k, v in again.items()}}
                if held_now:
                    counts["held"] = held_now
            if acts:
                s.set("activity_cursor", max((lifecycle._ts(a) for a in acts), key=lifecycle._sort_dt))
        return counts

    def _unresolved_orders(self) -> list[sqlite3.Row]:
        """Orders of ours that may exist at Alpaca although we do not hold their Alpaca id: sent without an answer ('planned'), or
        given up after Alpaca said 'not found' for two minutes ('unsent'). Ours are day orders, so an 'unsent' one that is more
        than a day old can no longer fill (sync_orders still asks for it for two days, to settle its row)."""
        recent = (self.now() - timedelta(days=1)).strftime("%Y-%m-%dT%H:%M:%SZ")
        return self.store.q("SELECT * FROM orders WHERE alpaca_id IS NULL AND (status='planned' OR (status='unsent' AND created_at > ?)) ORDER BY id", recent)

    def _in_flux(self, symbol: str) -> bool:
        """An order of ours in this symbol is still working (its fills may not have been read yet), or has fills that are not booked
        yet. A fill that is not ours is allocated to the books by what they hold, so it must wait until our own fills in that symbol
        are booked. An 'unsent' order (Alpaca said it does not exist) does not count."""
        done = ", ".join(f"'{x}'" for x in sorted(TERMINAL))
        return self.store.one(f"SELECT 1 FROM orders WHERE symbol=? AND (status NOT IN ({done}) OR booked_qty != filled_qty)", symbol) is not None

    def _identify_fill(self, a: dict) -> tuple[str, int | None]:
        """A FILL activity whose order id is not one of ours. While an order of ours in that symbol has no Alpaca id (its submit
        answer was lost, its lookup by client_order_id failed) the fill may be that order's, so it is never called foreign on a
        guess: ask Alpaca for the order the fill belongs to and compare its client_order_id with ours.
        ("own", id): the order is linked and its fills booked now, from the order. ("foreign", None): no order of ours can be it
        and none of ours in that symbol is waiting to be booked. ("hold", None): cannot tell yet; kept and retried at every sync."""
        try:
            sym, order_id = a.get("symbol"), a.get("order_id")
            held_before = self.store.one("SELECT 1 FROM activities WHERE id=? AND handled='held'", a.get("id")) is not None
            if not order_id:   # nothing to look up: once held it stays held (a fill of ours must never be released as foreign later)
                return self._hold(a, "the fill names no order") if (held_before or self._in_flux(sym)) else ("foreign", None)
            if not self._in_flux(sym) and not any(o["symbol"] == sym for o in self._unresolved_orders()):
                return "foreign", None   # nothing of ours in this symbol could be it, and none of ours is waiting to be booked
            try:
                alp = self.client.get_order(order_id)
            except AlpacaError as e:   # includes 'not found': a lookup that fails is a reason to wait, not to guess
                return self._hold(a, f"Alpaca would not say whose order {order_id} is ({e})")
            mine = next((o for o in self._unresolved_orders() if o["cid"] == alp.get("client_order_id")), None)
            if mine is not None:
                self._linked += 1
                self._apply_order_state(mine["id"], alp)   # links the order and books its fills (once, by booked_qty)
                self.event("info", "fill_identified", f"fill {a.get('id')} belongs to our order {mine['cid']} (its submit answer had been lost)")
                return "own", int(mine["id"])
            if self._in_flux(sym):
                return self._hold(a, f"not one of our orders, but an order of ours in {sym} is still unresolved or unbooked: booked after it")
            return "foreign", None
        except Exception as e:  # noqa: BLE001 - whatever goes wrong, the fill stays held rather than being booked on a guess
            return self._hold(a, f"{type(e).__name__}: {e}")

    def _hold(self, a: dict, why: str) -> tuple[str, int | None]:
        age = None
        try:
            age = (self.now() - lifecycle._dt(lifecycle._ts(a))).total_seconds()
        except Exception:  # noqa: BLE001
            pass
        late = age is not None and age > 3600
        self.event("critical" if late else "warning", "fill_held",
                   f"fill {a.get('id')} ({a.get('side')} {a.get('qty')} {a.get('symbol')}) is held, not booked: {why}. "
                   "It is booked as soon as its order is identified; until then the books are out of sync with Alpaca." + (" For @ledger." if late else ""),
                   activity=a)
        return "hold", None

    def _heal(self) -> bool:
        """After orders were settled (cancelled, booked) outside sync(): ask again about held fills and re-check the books, so a
        flag raised only because of them is cleared. True if the books match Alpaca."""
        s = self.store
        if s.one("SELECT 1 FROM activities WHERE handled='held' LIMIT 1") is None:
            return not s.flag("out_of_sync")
        self._retry_held()
        return bool(self.reconcile()["ok"])

    def _retry_held(self) -> None:
        """Ask again about the fills kept back (from their stored payloads; no new request for activities)."""
        s = self.store
        if s.one("SELECT 1 FROM activities WHERE handled='held' LIMIT 1") is None:
            return
        with s.tx():
            lifecycle.process(s, [], init_ts=s.get("init_at") or "1970-01-01T00:00:00Z", event=self.event, identify=self._identify_fill)

    def sync_orders(self) -> None:
        """Pick up fills of our own orders that arrived after the run (partial fills, slow fills) and settle unsent ones."""
        recent = (self.now() - timedelta(days=2)).strftime("%Y-%m-%dT%H:%M:%SZ")
        done = ", ".join(f"'{t}'" for t in sorted(TERMINAL))
        for o in self.store.q(f"SELECT * FROM orders WHERE status NOT IN ({done}) "
                              "OR booked_qty != filled_qty OR (status='unsent' AND created_at > ?) ORDER BY id", recent):   # an 'unsent' one may still turn up
            try:
                if not o["alpaca_id"]:
                    try:
                        alp = self.client.get_order_by_cid(o["cid"])
                    except NotFound:
                        age = (self.now() - datetime.fromisoformat(o["created_at"].replace("Z", "+00:00"))).total_seconds()
                        if age > 120 and o["status"] != "unsent":   # a younger one may only be slow to show up at Alpaca: ask again later, never resend
                            self.store.x("UPDATE orders SET status='unsent', updated_at=? WHERE id=?", now_iso(), o["id"])
                        continue
                    self.store.x("UPDATE orders SET alpaca_id=? WHERE id=?", alp["id"], o["id"])
                else:
                    alp = self.client.get_order(o["alpaca_id"])
                self._apply_order_state(o["id"], alp)
            except AlpacaError as e:
                self.event("warning", "order_sync_failed", f"order {o['cid']}: {e}")
            except Exception as e:  # noqa: BLE001 - one bad order must not stop every sync
                self.event("error", "order_book_failed", f"order {o['cid']}: {type(e).__name__}: {e}")

    def reconcile(self, *, after_run: bool = False) -> dict:
        """Sum of the books plus unallocated cash against Alpaca's positions and cash."""
        s = self.store
        acct = self.client.get_account()
        alp: dict[str, int] = {}
        for p in self.client.get_positions():
            alp[p["symbol"]] = int(float(p["qty"]))
        books: dict[str, int] = {}
        for r in s.q("SELECT symbol, SUM(qty) q FROM positions GROUP BY symbol"):
            if r["q"]:
                books[r["symbol"]] = r["q"]
        diffs = {sym: {"books": books.get(sym, 0), "alpaca": alp.get(sym, 0)}
                 for sym in set(books) | set(alp) if books.get(sym, 0) != alp.get(sym, 0)}
        book_cash = s.one("SELECT COALESCE(SUM(cash),0) c FROM books WHERE status IN ('starting','running','stopping')")["c"]
        drift = round(float(acct["cash"]) - (book_cash + s.unallocated), 2)
        fills_n = s.one("SELECT COUNT(*) n FROM fills WHERE source IN ('run','foreign_fill')")["n"]
        new_fills = fills_n - int(s.get("recon_fill_count") or 0)
        tol = 2.0 + 0.05 * max(new_fills, 0)
        held = s.one("SELECT COUNT(*) n FROM activities WHERE handled='held'")["n"]   # fills kept back until their order is identified
        res = {"ok": not diffs and abs(drift) <= tol and not held, "held_fills": held, "position_diffs": diffs, "cash_drift": drift, "tolerance": round(tol, 2),
               "alpaca_cash": float(acct["cash"]), "books_cash": round(book_cash, 2), "unallocated": round(s.unallocated, 2)}
        if res["ok"]:
            if drift:
                s.add_unallocated(drift)
                self.event("warning" if abs(drift) > 1.0 else "info", "fees_absorbed", f"cash drift {drift:+.2f} (regulatory fees and rounding) moved to unallocated cash")
            s.set("recon_fill_count", fills_n)
            if s.flag("out_of_sync"):
                s.set_flag("out_of_sync", False)
                self.event("info", "out_of_sync_cleared", "books match Alpaca again; Start is allowed")
        else:
            why = []
            if diffs:
                why.append("positions differ: " + ", ".join(f"{k} books {v['books']} alpaca {v['alpaca']}" for k, v in sorted(diffs.items())[:6]))
            if abs(drift) > tol:
                why.append(f"cash differs by {drift:+.2f} (tolerance {tol:.2f})")
            if held:
                why.append(f"{held} fill(s) held until their order is identified")
            msg = "; ".join(why)
            if not s.flag("out_of_sync") or s.get("flag_out_of_sync_reason") != msg:
                self.event("critical", "out_of_sync", f"books do not match Alpaca: {msg}. Start is blocked. For @ledger.", **res)
            s.set_flag("out_of_sync", True, msg)
        s.setj("last_reconcile", {**res, "at": now_iso()})
        return res

    def sync(self) -> bool:
        """Everything that must be true before trading: same account, activities booked, orders settled, books == Alpaca."""
        if not self.store.initialised:
            return False
        if not self.check_identity():
            return False
        self.sync_orders()
        self.ingest_activities()
        self.sync_orders()
        self._retry_held()   # a fill held for an order that the second pass has just booked
        self.reconcile()
        return not (self.store.flag("out_of_sync") or self.store.flag("needs_reinit"))

    # ---- orders: send, wait, book ---------------------------------------------------------------------------------
    def _apply_order_state(self, order_id: int, alp: dict) -> None:
        """Record Alpaca's view of one of our orders and book any new fills to the books."""
        row = self._record_order_state(order_id, alp)
        if row["filled_qty"] > row["booked_qty"]:
            self._book_fills(row, alp)

    def _record_order_state(self, order_id: int, alp: dict) -> sqlite3.Row:
        """Store Alpaca's id, status and filled quantity for one of our orders; nothing is booked here (an order whose
        filled_qty is ahead of its booked_qty is booked by the next sync_orders)."""
        s = self.store
        row = s.one("SELECT * FROM orders WHERE id=?", order_id)
        filled = int(float(alp.get("filled_qty") or 0))
        avg = float(alp["filled_avg_price"]) if alp.get("filled_avg_price") else 0.0
        status = alp.get("status", row["status"])
        s.x("UPDATE orders SET alpaca_id=?, status=?, filled_qty=?, filled_avg=?, updated_at=? WHERE id=?",
            alp["id"], status, filled, avg or None, now_iso(), order_id)
        return s.one("SELECT * FROM orders WHERE id=?", order_id)

    def _book_fills(self, row: sqlite3.Row, alp: dict) -> None:
        s = self.store
        sign = 1 if row["side"] == "buy" else -1
        filled, booked = row["filled_qty"], row["booked_qty"]
        requests = {int(k): v for k, v in json.loads(row["requests"]).items()}
        done = {r["book_id"]: r["q"] for r in s.q("SELECT book_id, SUM(qty) q FROM fills WHERE order_id=? GROUP BY book_id", row["id"])}
        total_req = sum(requests.values())
        alloc = incremental_split(requests, done, sign * filled, sign * booked) if total_req else {}
        delta = filled - booked
        avg_new = row["filled_avg"] or 0.0
        px = (filled * avg_new - booked * row["booked_avg"]) / delta if delta else avg_new
        ts = (alp.get("filled_at") or alp.get("updated_at") or now_iso())
        stopped = {b["id"] for b in s.q("SELECT id FROM books WHERE status='stopped'")}
        if stopped & {b for b, q in alloc.items() if q}:
            self.event("error", "fill_for_stopped_book", f"order {row['cid']} filled for a stopped book; not booked: {alloc}")
            alloc = {b: q for b, q in alloc.items() if b not in stopped}
        with s.tx():
            for book, q in alloc.items():
                if q:
                    s.apply_fill(book, symbol=row["symbol"], qty=q, price=round(px, 6), ts=ts, source="run",
                                 order_id=row["id"], run_id=row["run_id"], ref=row["cid"])
            s.x("UPDATE orders SET booked_qty=?, booked_avg=? WHERE id=?", filled, avg_new, row["id"])

    def _send(self, order_id: int, payload: dict) -> None:
        """Send one persisted order. A duplicate client_order_id means it already went out: fetch it, never mint a new id."""
        try:
            alp = self.client.submit_order(payload)
        except DuplicateClientOrderId:
            alp = self.client.get_order_by_cid(payload["client_order_id"])
            if (alp.get("symbol"), alp.get("side"), str(int(float(alp.get("qty") or 0)))) != (payload["symbol"], payload["side"], payload["qty"]):
                self.store.x("UPDATE orders SET status='rejected', error=?, updated_at=? WHERE id=?",
                             "client_order_id belongs to a different order at Alpaca", now_iso(), order_id)
                self.event("error", "cid_collision", f"client_order_id {payload['client_order_id']} already exists at Alpaca for a different order; not booked")
                return
        except AlpacaError as e:
            if e.status == 0 or e.status >= 500:   # outcome unknown (network, 5xx): ask Alpaca by the same id, never resend a new one
                try:
                    alp = self.client.get_order_by_cid(payload["client_order_id"])
                except NotFound:
                    alp = None
                except AlpacaError:
                    self.event("warning", "order_unknown", f"{payload['client_order_id']}: could not confirm; sync will settle it")
                    return
                if alp is not None:
                    self._apply_order_state(order_id, alp)
                    return
                # Not visible (yet): the request may still be in flight and arrive later. It stays 'planned' (counts as an open
                # order, so no run plans on top of it); sync_orders asks again by cid and only gives up after two minutes.
                self.event("warning", "order_unknown", f"{payload['client_order_id']}: no answer to the submit and not visible by id; sync will settle it")
                return
            self.store.x("UPDATE orders SET status='rejected', error=?, updated_at=? WHERE id=?", str(e)[:300], now_iso(), order_id)
            self.event("warning", "order_rejected", f"{payload['symbol']} {payload['side']} {payload['qty']}: {e}", cid=payload["client_order_id"])
            return
        self._apply_order_state(order_id, alp)

    def _wait(self, order_ids: list[int]) -> None:
        deadline = time.monotonic() + self.cfg.phase_timeout_s
        pending = list(order_ids)
        while pending:
            nxt = []
            for oid in pending:
                row = self.store.one("SELECT * FROM orders WHERE id=?", oid)
                if row["status"] in TERMINAL or not row["alpaca_id"]:
                    continue
                try:
                    self._apply_order_state(oid, self.client.get_order(row["alpaca_id"]))
                except AlpacaError as e:
                    self.event("warning", "order_poll_failed", f"{row['cid']}: {e}")
                if self.store.one("SELECT status FROM orders WHERE id=?", oid)["status"] not in TERMINAL:
                    nxt.append(oid)
            pending = nxt
            if pending:
                if time.monotonic() >= deadline:
                    break
                self._sleep(self.cfg.poll_s)
        for oid in pending:  # not filled in time: cancel what is left, then book whatever filled meanwhile
            row = self.store.one("SELECT * FROM orders WHERE id=?", oid)
            try:
                self.client.cancel_order(row["alpaca_id"])
                for _ in range(10):
                    alp = self.client.get_order(row["alpaca_id"])
                    self._apply_order_state(oid, alp)
                    if alp.get("status") in TERMINAL:
                        break
                    self._sleep(0.5)
            except AlpacaError as e:
                self.event("warning", "order_cancel_failed", f"{row['cid']}: {e}")

    def _open_orders(self) -> list:
        """Orders that are still working, and orders that have filled but whose fills are not all booked yet (a book must not be
        released, nor a run planned, on top of those)."""
        return [o for o in self.store.q("SELECT * FROM orders") if o["status"] not in TERMINAL or o["booked_qty"] != o["filled_qty"]]

    def _settle_open_orders(self) -> bool:
        """Cancel every order of ours that is still working and book what filled. False if something is still open."""
        for o in self._open_orders():
            if o["alpaca_id"] and o["status"] not in TERMINAL:   # (a filled order whose booking is pending is booked below, not cancelled)
                try:
                    self.client.cancel_order(o["alpaca_id"])
                except AlpacaError as e:
                    self.event("warning", "order_cancel_failed", f"{o['cid']}: {e}")
        for _ in range(10):
            self.sync_orders()
            left = self._open_orders()
            if not left:
                return True
            self._sleep(0.5)
        self.event("warning", "open_orders", "orders of ours are still working at Alpaca (" + ", ".join(o["cid"] for o in left[:4]) + "); no run until they are done")
        return False

    def _positions_now(self) -> dict[str, int]:
        return {p["symbol"]: int(float(p["qty"])) for p in self.client.get_positions()}

    def _quote_for(self, symbols: list[str], stock: Quote | None) -> Callable[[str], Quote | None]:
        opts = mark_quotes(self.client, [x for x in symbols if is_option(x)])
        return lambda sym: stock if sym == UNDERLYING else opts.get(sym)

    def _stock_quote(self) -> Quote | None:
        return quote_of(self.client.get_stock_snapshot(UNDERLYING))

    def _caps(self, phase: str, pieces: list[OrderPiece], run_summary: dict) -> list[OrderPiece]:
        """Re-check, with what is actually booked and held right now, that a phase cannot break the coverage or cash rules.
        The limits are cumulative per book across the pieces of one phase (two short calls share the same shares), and a piece
        whose cut flips its direction is dropped, never sent the other way round."""
        s = self.store
        out: list[OrderPiece] = []
        alp = self._positions_now()
        used_calls: dict[int, int] = {}      # short calls this phase already counts against a book's shares
        added_puts: dict[int, list[tuple[float, str]]] = {}   # short puts this phase already adds to a book (strike, expiry)
        acct_calls_used = 0
        for pc in pieces:
            req = dict(pc.requests)
            if phase == "B" and pc.symbol == UNDERLYING:
                for book, r in list(req.items()):   # a book never sells shares its own short calls still need, whatever the net does
                    if r < 0:
                        pos = s.positions(book)
                        own = max(0, pos.get(UNDERLYING, 0) - 100 * short_call_contracts(pos))
                        if -r > own:
                            req[book] = -own
                            run_summary["notes"].append(f"book {book}: share sale cut to {own} (its short calls need the rest)")
                req = {b: q for b, q in req.items() if q}
                qty = sum(req.values())
                if qty < 0:
                    free = max(0, alp.get(UNDERLYING, 0) - 100 * short_call_contracts(alp))
                    if -qty > free:
                        req = split_fill(req, -free) if free else {}
                        run_summary["notes"].append(f"share sale cut from {-qty} to {free}: short calls still need the shares")
            elif phase == "C2" and parse_occ(pc.symbol):
                p = parse_occ(pc.symbol)
                capped: dict[int, int] = {}
                for book, r in req.items():
                    if r >= 0:
                        capped[book] = r
                        continue
                    pos = s.positions(book)
                    if p["type"] == "call":
                        cap = max(0, pos.get(UNDERLYING, 0) // 100 - short_call_contracts(pos) - used_calls.get(book, 0))
                        take = min(-r, cap)
                        used_calls[book] = used_calls.get(book, 0) + take
                    else:  # short put: matched to a long put at the same or a higher strike (not expiring first), or secured by its own cash
                        mine = added_puts.setdefault(book, [])
                        cash_left = s.book(book)["cash"] - self.cfg.cash_reserve
                        take = 0
                        for _ in range(-r):
                            if put_cash_needed(pos, mine + [(p["strike"], p["expiration"])]) <= cash_left:
                                mine.append((p["strike"], p["expiration"]))
                                take += 1
                            else:
                                break
                    capped[book] = -take
                req = {b: q for b, q in capped.items() if q}
                if p["type"] == "call":
                    acct_free = max(0, alp.get(UNDERLYING, 0) // 100 - short_call_contracts(alp) - acct_calls_used)
                    tot = -sum(q for q in req.values() if q < 0)
                    if tot > acct_free:
                        shorts_only = {b: q for b, q in req.items() if q < 0}
                        kept = split_fill(shorts_only, -acct_free) if acct_free else {}
                        req = {**{b: q for b, q in req.items() if q > 0}, **kept}
                    acct_calls_used += -sum(q for q in req.values() if q < 0)
            net_qty = sum(req.values())
            if net_qty == 0:
                continue
            if (net_qty > 0) != (pc.side == "buy"):
                # the cut changed what is left of the net: the other direction is a different order, not this one; next run re-plans it
                run_summary["notes"].append(f"{pc.symbol}: after the coverage cut the net points the other way; not sent")
                continue
            if net_qty != sum(pc.requests.values()):
                run_summary["notes"].append(f"{pc.symbol}: order cut from {abs(sum(pc.requests.values()))} to {abs(net_qty)} (coverage)")
            out.append(OrderPiece(pc.symbol, pc.side, abs(net_qty), pc.intent, req, pc.phase))
        return out

    def _run_phase(self, run_id: int, day: str, phase: str, pieces: list[OrderPiece], summary: dict, *, round_no: int = 1) -> None:
        """Send one phase's net orders, wait, book the fills. Round 1 prices between mid and the touch (closes at the touch);
        whatever did not fill is re-quoted at the touch (suffix 'b') and then a hair through it (suffix 'c'), each under a new,
        equally deterministic id."""
        if not pieces:
            return
        if round_no == 1:
            pieces = self._caps(phase, pieces, summary)
            if not pieces:
                return
        s = self.store
        stock_q = self._stock_quote()
        qf = self._quote_for([p.symbol for p in pieces], stock_q)
        aggr = 1.0 if (phase == "A" or round_no >= 2) else self.cfg.option_aggressiveness
        ids: list[int] = []
        sends: list[tuple[int, dict]] = []
        for i, pc in enumerate(pieces):
            cid = make_cid(day, self.store.get("inst") or "0000", run_id, phase, i, "" if round_no == 1 else "bc"[round_no - 2])
            if pc.symbol == UNDERLYING:
                px, why = stock_limit(pc.side, stock_q, self.cfg.stock_limit_cap)
            else:
                px, why = option_limit(pc.side, qf(pc.symbol), aggr, self.cfg.max_spread_frac, through=round_no >= 3)
            cur = s.x("INSERT INTO orders(run_id,phase,cid,symbol,side,qty,intent,limit_price,requests,status,created_at,updated_at,error) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", run_id, phase, cid, pc.symbol, pc.side, pc.qty, pc.intent, px,
                      json.dumps(pc.requests, sort_keys=True), "planned" if px else "skipped", now_iso(), now_iso(), why or None)
            oid = int(cur.lastrowid or 0)
            if px is None:
                summary["notes"].append(f"{pc.symbol} {pc.side} {pc.qty} skipped: {why}")
                continue
            payload = {"symbol": pc.symbol, "qty": str(pc.qty), "side": pc.side, "type": "limit", "time_in_force": "day",
                       "limit_price": f"{px:.2f}", "client_order_id": cid}
            if pc.intent:
                payload["position_intent"] = pc.intent
            sends.append((oid, payload))
            ids.append(oid)
        for oid, payload in sends:
            self._send(oid, payload)
        self._wait(ids)
        again: list[OrderPiece] = []
        for oid in ids:
            r = s.one("SELECT * FROM orders WHERE id=?", oid)
            summary["orders"].append({k: r[k] for k in ("cid", "symbol", "side", "qty", "limit_price", "status", "filled_qty", "filled_avg", "error")})
            left = r["qty"] - r["filled_qty"]
            if left > 0 and r["status"] in ("canceled", "expired") and round_no < 3:
                sign = 1 if r["side"] == "buy" else -1
                reqs = {int(k): v for k, v in json.loads(r["requests"]).items()}
                done = {b["book_id"]: b["q"] for b in s.q("SELECT book_id, SUM(qty) q FROM fills WHERE order_id=? GROUP BY book_id", oid)}
                remaining = {b: q - done.get(b, 0) for b, q in reqs.items() if q - done.get(b, 0)}
                if remaining and sum(remaining.values()) == sign * left:
                    again.append(OrderPiece(r["symbol"], r["side"], left, r["intent"], remaining, phase))
        if again:
            self._run_phase(run_id, day, phase, again, summary, round_no=round_no + 1)

    # ---- one run --------------------------------------------------------------------------------------------------
    def run(self, kind: str = "decide", trigger: str = "schedule", only: set[int] | None = None, attempt: int = 1) -> dict:
        s = self.store
        day = self.today_et().isoformat()
        cur = s.x("INSERT INTO runs(day,kind,trigger,attempt,started_at,status) VALUES(?,?,?,?,?,'running')", day, kind, trigger, attempt, now_iso())
        run_id = int(cur.lastrowid or 0)
        summary: dict = {"orders": [], "notes": [], "books": {}}
        status = "error"
        try:
            status = self._run(run_id, day, only, summary)
        except MarketDataError as e:
            status = "no_data"
            summary["notes"].append(str(e))
            self.event("warning", "run_no_data", f"run {run_id} skipped: {e}")
        except Exception as e:  # noqa: BLE001 - a run must end in a recorded state, whatever happened
            summary["notes"].append(f"{type(e).__name__}: {e}")
            self.event("error", "run_failed", f"run {run_id} failed: {type(e).__name__}: {e}", run=run_id)
            try:
                self._settle_open_orders()  # whatever was sent before the failure is cancelled, and what filled is booked
            except Exception:  # noqa: BLE001
                pass
        s.x("UPDATE runs SET finished_at=?, status=?, summary=? WHERE id=?", now_iso(), status, json.dumps(summary, default=str), run_id)
        return {"run": run_id, "status": status, **summary}

    def _run(self, run_id: int, day: str, only: set[int] | None, summary: dict) -> str:
        s = self.store
        if not s.initialised:
            return "not_initialised"
        synced = self.sync()
        stops_only = False
        if not synced:
            if s.flag("needs_reinit") or not s.flag("out_of_sync"):
                return "blocked"
            stops_only = True   # out of sync: only stops that pass the coverage check may trade
        if not self.client.get_clock().get("is_open"):
            return "market_closed"
        if not self._settle_open_orders():
            return "open_orders"
        if stops_only and self._heal():   # the flag was only a fill held for an order that settling has just cleared
            stops_only = False
        books = [b for b in s.live_books() if only is None or b["id"] in only]
        if stops_only:
            books = [b for b in books if b["status"] == "stopping" and self.stop_blocked_reason(b["id"]) is None]
            if not books:
                return "blocked"
        if not books:
            return "idle"
        market = fetch_market(self.client, self.today_et(), now=self.now(), history_days=self.cfg.history_days,
                              max_age_s=self.cfg.quote_max_age_s)
        held = sorted({sym for b in books for sym in s.positions(b["id"]) if is_option(sym)})
        extra = mark_quotes(self.client, [h for h in held if h not in market.quotes])

        def quotes(sym: str) -> Quote | None:
            return market.quotes.get(sym) or extra.get(sym)

        plans: dict[int, Plan] = {}
        for b in books:
            pos = s.position_rows(b["id"])
            if b["status"] == "stopping":
                plan = Plan(d_shares=-pos[UNDERLYING]["qty"] if UNDERLYING in pos else 0,
                            d_options={sym: -r["qty"] for sym, r in pos.items() if is_option(sym)},
                            state=json.loads(b["state"] or "{}"))
            else:
                view = BookView(b["strategy"], json.loads(b["settings"]), b["cash"],
                                {sym: (r["qty"], r["avg_price"]) for sym, r in pos.items()}, json.loads(b["state"] or "{}"), b["id"])
                try:
                    plan = plan_book(view, market, self.today_et(), quotes, self.governors, self.cfg.cash_reserve, self.cfg.entry_reserve_pct)
                except Exception as e:  # noqa: BLE001
                    plan = Plan(ok=False, notes=[f"strategy failed: {type(e).__name__}: {e}"])
                    self.event("error", "strategy_failed", f"{b['strategy']} (book {b['id']}): {type(e).__name__}: {e}")
            if plan.ok and b["status"] != "stopping" and not s.positions(b["id"]) and not plan.opened:
                # a new book that cannot open a single option leg at today's price (SPY moved since Start): buying shares
                # alone would leave it unhedged, so it waits
                plan = Plan(ok=False, notes=["cannot open an option leg at today's SPY price with this allocation; waiting"],
                            state=json.loads(b["state"] or "{}"))
            plans[b["id"]] = plan
            summary["books"][b["id"]] = {"strategy": b["strategy"], **plan.as_json(), "ok": plan.ok}
        # coverage: each book's short calls are covered only by its own shares
        after = {}
        for b in books:
            pl = plans[b["id"]]
            if not pl.ok or b["status"] == "stopping":
                continue
            pos = dict(s.positions(b["id"]))
            pos[UNDERLYING] = pos.get(UNDERLYING, 0) + pl.d_shares
            for sym, d in pl.d_options.items():
                pos[sym] = pos.get(sym, 0) + d
            after[b["id"]] = pos
        for bid, why in coverage_problems(after).items():
            plans[bid] = Plan(ok=False, notes=[f"coverage: {why}"])
            summary["books"][bid]["ok"] = False
            self.event("warning", "coverage_refused", f"book {bid}: plan dropped, {why}")
        s.x("UPDATE runs SET plan=? WHERE id=?", json.dumps(summary["books"], default=str), run_id)

        requests = {bid: {**({UNDERLYING: p.d_shares} if p.d_shares else {}), **p.d_options}
                    for bid, p in plans.items() if p.ok and not p.empty}
        self._cross_internally(requests, run_id, market, quotes, summary)
        nets = net(requests)
        alp = self._positions_now()
        by_phase: dict[str, list[OrderPiece]] = {"A": [], "B": [], "C1": [], "C2": []}
        for sym, req in nets.items():
            for pc in pieces_for(sym, req, alp.get(sym, 0)):
                by_phase[pc.phase].append(pc)
        # account-level coverage before anything is sent
        sim = dict(alp)
        for pcs in by_phase.values():
            for pc in pcs:
                sim[pc.symbol] = sim.get(pc.symbol, 0) + (pc.qty if pc.side == "buy" else -pc.qty)
        if not account_coverage_ok(sim):
            self.event("error", "coverage_refused", "the netted orders would leave short calls uncovered at the account level; run aborted", sim=sim)
            summary["notes"].append("account-level coverage check failed; nothing sent")
            return "refused"
        for phase in ("A", "B", "C1", "C2"):
            self._run_phase(run_id, day, phase, by_phase[phase], summary)
        # state and status
        self.sync_orders()
        for b in books:
            pl = plans[b["id"]]
            if b["status"] == "stopping":
                continue
            if pl.ok:
                st = dict(pl.state)
                filled_ok = self._fully_filled(run_id, b["id"], pl)
                if not filled_ok:
                    st["active_expiration"] = None   # an incomplete entry is unwound and redone at the next run
                    summary["notes"].append(f"book {b['id']}: plan only partly filled")
                s.set_state(b["id"], {**st, "note": ""})
            else:
                st = json.loads(b["state"] or "{}")
                st["note"] = "; ".join(pl.notes)
                s.set_state(b["id"], st)
                if pl.notes and not s.one("SELECT 1 FROM events WHERE kind='book_cannot_trade' AND message LIKE ? AND ts > ?",
                                          f"book {b['id']}:%", (self.now() - timedelta(hours=20)).strftime("%Y-%m-%dT%H:%M:%SZ")):
                    self.event("warning", "book_cannot_trade", f"book {b['id']}: {b['strategy']} cannot trade today: {st['note']}")
            if b["status"] == "starting":
                s.x("UPDATE books SET status='running' WHERE id=?", b["id"])
        self.finalise_stops()
        self.reconcile(after_run=True)
        try:
            self.update_marks()
        except Exception:  # noqa: BLE001 - marks are for display only
            pass
        return "done_stops_only" if stops_only else "done"

    def _cross_internally(self, requests: dict[int, dict[str, int]], run_id: int, market: Market, quotes, summary: dict) -> None:
        """Symbols whose requests cancel exactly (one book sells what another buys): booked between the books at the mid,
        nothing goes to Alpaca. The requests are removed so they are not netted again."""
        by_symbol: dict[str, dict[int, int]] = {}
        for book, reqs in requests.items():
            for sym, q in reqs.items():
                by_symbol.setdefault(sym, {})[book] = q
        for sym, reqs in by_symbol.items():
            if len(reqs) < 2 or sum(reqs.values()) != 0:
                continue
            if sym == UNDERLYING and any(q < 0 and short_call_contracts(self.store.positions(book)) for book, q in reqs.items()):
                # a seller whose short calls are still open (a stop whose calls could not be closed yet): its shares are not
                # handed to another book here; they go through the net order, where the per-book coverage cut applies
                summary["notes"].append(f"{sym}: not crossed, a selling book still has short calls")
                continue
            if parse_occ(sym):
                opening = [b for b, q in reqs.items() if q < 0 and self.store.positions(b).get(sym, 0) + q < 0]
                if opening:
                    # a sale that leaves a book short must pass the coverage and cash caps (and its shares must exist first): it is not
                    # booked here. The other side (a close) stays in the requests and goes to Alpaca as a plain order.
                    summary["notes"].append(f"{sym}: not crossed, a book would open a short here; it is re-planned next run")
                    for b in opening:
                        requests[b].pop(sym, None)
                    continue
            q = Quote(market.spot - 0.01, market.spot + 0.01, market.spot) if sym == UNDERLYING else quotes(sym)
            if q is None or not q.two_sided or q.mid <= 0:   # a one-sided quote falls back to the last trade: no price to cross at
                summary["notes"].append(f"{sym}: requests cancel between books but there is no two-sided price to cross them at; left for the next run")
                for book in reqs:
                    requests[book].pop(sym, None)
                continue
            with self.store.tx():
                for book, qty in reqs.items():
                    self.store.apply_fill(book, symbol=sym, qty=qty, price=round(q.mid, 4), ts=now_iso(), source="cross", run_id=run_id,
                                          ref=f"cross-r{run_id}")
            for book in reqs:
                requests[book].pop(sym, None)
            self.event("info", "internal_cross", f"{sym}: {reqs} crossed between books at {q.mid:.2f}, no order sent", run=run_id)
            summary["notes"].append(f"{sym} crossed internally at {q.mid:.2f}: {reqs}")

    def _fully_filled(self, run_id: int, book_id: int, plan: Plan) -> bool:
        got: dict[str, int] = {}
        for r in self.store.q("SELECT symbol, SUM(qty) q FROM fills WHERE book_id=? AND run_id=? AND source IN ('run','cross') GROUP BY symbol", book_id, run_id):
            got[r["symbol"]] = r["q"]
        want = dict(plan.d_options)
        if plan.d_shares:
            want[UNDERLYING] = plan.d_shares
        return all(got.get(sym, 0) == q for sym, q in want.items())

    # ---- books: start, stop, finish -------------------------------------------------------------------------------
    def finalise_stops(self) -> None:
        """A stopping book with nothing left to close hands its cash back to the unallocated pool."""
        s = self.store
        open_books = {int(k) for o in [*self._open_orders(), *self._unresolved_orders()] for k in json.loads(o["requests"])}
        for b in s.q("SELECT * FROM books WHERE status='stopping'"):
            if s.positions(b["id"]) or b["id"] in open_books:
                continue
            with s.tx():
                s.add_unallocated(b["cash"])
                s.x("UPDATE books SET status='stopped', final_nav=?, cash=0, stopped_at=? WHERE id=?", b["cash"], now_iso(), b["id"])
            self.event("info", "book_stopped", f"book {b['id']} ({b['strategy']}) stopped; ${b['cash']:,.2f} released")

    def minimums(self, *, fresh: bool = False, market: Market | None = None) -> dict:
        """Per-strategy minimum allocation at the current SPY price (cached for cfg.minimums_refresh_s)."""
        cache = self._minimums
        if cache and not fresh and time.time() - cache["_t"] < self.cfg.minimums_refresh_s:
            return cache
        mk = market or fetch_market(self.client, self.today_et(), now=self.now(), history_days=self.cfg.history_days,
                                    max_age_s=10 * 86400 if not self.client.get_clock().get("is_open") else self.cfg.quote_max_age_s)
        out = {}
        for key in CATALOG:
            st = normalise_settings(key, None)
            out[key] = {"label": label_of(key), **minimum_allocation(key, st, mk, mk.option_quote, self.cfg.cash_reserve, self.governors, entry_reserve_pct=self.cfg.entry_reserve_pct)}
        self._minimums = {"_t": time.time(), "as_of": mk.fetched_at, "spot": mk.spot, "strategies": out}
        self.store.setj("minimums", {k: v for k, v in self._minimums.items() if k != "_t"})
        return self._minimums

    def start_book(self, strategy: str, settings: dict | None, amount: float | None, command_id: str = "") -> dict:
        s = self.store
        if not s.initialised:
            raise Refused("the trader is not initialised yet")
        if s.flag("needs_reinit"):
            raise Refused("the paper account was reset or changed; re-init is required before anything starts")
        if s.flag("out_of_sync"):
            raise Refused("the books do not match Alpaca (out_of_sync); Start is blocked until they do")
        if strategy not in CATALOG:
            raise Refused(f"unknown strategy {strategy!r}")
        if amount is not None and not (isinstance(amount, (int, float)) and not isinstance(amount, bool) and math.isfinite(amount) and amount > 0):
            raise Refused("the amount must be a positive number")
        try:
            eff = normalise_settings(strategy, settings)
        except (ValueError, OverflowError) as e:
            raise Refused(str(e) if isinstance(e, ValueError) else "settings: number out of range") from None
        dup = s.one("SELECT 1 FROM books WHERE status IN ('starting','running') AND strategy=? AND settings=? AND amount=? AND started_at > ?", strategy,
                    json.dumps(eff, sort_keys=True), amount if amount is not None else -1,
                    (self.now() - timedelta(seconds=120)).strftime("%Y-%m-%dT%H:%M:%SZ")) if amount is not None else s.one(
            "SELECT 1 FROM books WHERE status IN ('starting','running') AND strategy=? AND settings=? AND started_at > ?", strategy, json.dumps(eff, sort_keys=True),
            (self.now() - timedelta(seconds=120)).strftime("%Y-%m-%dT%H:%M:%SZ"))
        if dup:
            raise Refused("a book with the same strategy and settings was started a moment ago; wait two minutes if you really want a second one")
        if not self.client.get_clock().get("is_open"):
            clock_note = "market closed: the first orders go out at the next scheduled run"
        else:
            clock_note = ""
        market = fetch_market(self.client, self.today_et(), now=self.now(), history_days=self.cfg.history_days,
                              max_age_s=10 * 86400 if clock_note else self.cfg.quote_max_age_s)
        mn = minimum_allocation(strategy, eff, market, market.option_quote, self.cfg.cash_reserve, self.governors, entry_reserve_pct=self.cfg.entry_reserve_pct)
        if mn.get("amount") is None:
            raise Refused(f"{label_of(strategy)} cannot open a leg at today's SPY price: {mn.get('reason')}")
        floor = float(mn["amount"])
        amt = floor if amount is None else float(amount)
        if amt < floor * 0.995:   # the minimum moves with SPY between the page and the click; the probe below is exact
            raise Refused(f"amount ${amt:,.0f} is below the minimum for {label_of(strategy)} with these settings: ${floor:,.0f}")
        if amt > s.unallocated + 1e-6:
            raise Refused(f"amount ${amt:,.0f} is more than the unallocated paper cash: ${s.unallocated:,.2f}")
        import dataclasses
        higher = dataclasses.replace(market, spot=market.spot * 1.03)
        probes = [plan_book(BookView(strategy, eff, amt, {}), m, self.today_et(), market.option_quote, self.governors, self.cfg.cash_reserve,
                            self.cfg.entry_reserve_pct) for m in (market, higher)]
        if not all(p.ok and p.opened for p in probes):
            raise Refused(f"at ${amt:,.0f} {label_of(strategy)} cannot open a leg today (the strategy spends everything on shares "
                          f"and leaves too little for the options); the nearest amount that works is about ${floor:,.0f}")
        with s.tx():
            cur = s.x("INSERT INTO books(strategy,label,status,settings,citronix_commit,amount,cash,state,start_spot,started_at,command_id) "
                      "VALUES(?,?,?,?,?,?,?,?,?,?,?)", strategy, label_of(strategy), "starting", json.dumps(eff, sort_keys=True),
                      citronix_commit(), amt, amt, "{}", market.spot, now_iso(), command_id)
            bid = int(cur.lastrowid or 0)
            s.add_unallocated(-amt)
            s.x("INSERT INTO nav(book_id,day,kind,spot,cash,stock_value,option_value,nav) VALUES(?,?,?,?,?,?,?,?)",
                bid, self.today_et().isoformat(), "start", market.spot, amt, 0.0, 0.0, amt)
        self.event("info", "book_started", f"book {bid}: {label_of(strategy)} started with ${amt:,.2f} (minimum ${floor:,.0f})", settings=eff)
        return {"book": bid, "strategy": strategy, "amount": amt, "minimum": floor, "settings": eff, "note": clock_note}

    def stop_blocked_reason(self, book_id: int) -> str | None:
        """While the books do not match Alpaca, closing a book is allowed only if it cannot strand another book's short calls:
        the other books must still be covered by their own shares, and Alpaca must actually hold what this book would close."""
        s = self.store
        mine = s.positions(book_id)
        alp = self._positions_now()
        others = {b["id"]: s.positions(b["id"]) for b in s.live_books() if b["id"] != book_id}
        bad = coverage_problems(others)
        if bad:
            return "closing it is not safe while out of sync: other book(s) " + ", ".join(f"{b}: {w}" for b, w in sorted(bad.items()))
        for sym, q in mine.items():
            if (alp.get(sym, 0) > 0) != (q > 0) or abs(alp.get(sym, 0)) < abs(q):
                return f"closing it is not safe while out of sync: the book holds {q} {sym} but Alpaca holds {alp.get(sym, 0)}"
        after = dict(alp)
        for sym, q in mine.items():
            after[sym] = after.get(sym, 0) - q
        if not account_coverage_ok(after):
            return "closing it is not safe while out of sync: it would leave short calls in the account without shares"
        return None

    def stop_book(self, book_id: int) -> dict:
        s = self.store
        row = s.book(int(book_id))
        if row is None or row["status"] not in ("starting", "running", "stopping"):
            raise Refused("no running book with that id")
        if not self._settle_open_orders() and any(str(row["id"]) in json.loads(o["requests"]) for o in self._open_orders()):
            raise Refused("this book has an order that is still working at Alpaca; try again in a minute")
        self._heal()
        if (s.flag("out_of_sync") or s.flag("needs_reinit")) and s.positions(row["id"]):
            why = "the paper account was reset; re-init first" if s.flag("needs_reinit") else self.stop_blocked_reason(row["id"])
            if why:
                self.event("critical", "stop_refused", f"Stop of book {row['id']} ({row['strategy']}) refused: {why}. For @ledger.")
                raise Refused(why)
        s.x("UPDATE books SET status='stopping', stop_reason='requested' WHERE id=?", row["id"])
        self.finalise_stops()
        return {"book": row["id"], "status": s.book(row["id"])["status"]}

    # ---- marking --------------------------------------------------------------------------------------------------
    def _marks(self, books: list, *, close: bool) -> tuple[float, dict[str, float], dict]:
        """(SPY price, {symbol: mark}, {book: option value}) at the latest quotes. `close=True` takes SPY's daily close when
        Alpaca has today's bar, so the NAV and 'SPY since start' share one price."""
        s = self.store
        snap = self.client.get_stock_snapshot(UNDERLYING)
        daily = snap.get("dailyBar") or {}
        spot = float(daily.get("c") or 0) if (close and (daily.get("t") or "")[:10] == self.today_et().isoformat()) else 0.0
        if not spot:
            spot, _ = spot_from_snapshot(snap, self.now(), 10 * 86400)
        marks: dict[str, float] = {UNDERLYING: spot}
        syms = sorted({sym for b in books for sym in s.positions(b["id"]) if is_option(sym)})
        qs = mark_quotes(self.client, syms)
        for sym in syms:
            q = qs.get(sym)
            if q is None or not usable(q.mid):   # left out of the marks: valuation.py values it at each book's own entry price and says so
                self.event("warning", "mark_missing", f"no quote for {sym}: valued at its entry price")
            else:
                marks[sym] = q.mid
        return spot, marks, {}

    def update_marks(self) -> None:
        """Refresh the marks the page shows for open positions (no NAV row is written)."""
        books = self.store.live_books()
        if not books or self.store.flag("needs_reinit"):
            return
        _, marks, _ = self._marks(books, close=False)
        self.store.setj("marks", {"day": self.today_et().isoformat(), "at": now_iso(), "marks": marks})

    def mark_nav(self, kind: str = "eod") -> dict:
        """NAV of every live book at the latest marks: cash + shares at the SPY price + options at the quote mid."""
        s = self.store
        day = self.today_et().isoformat()
        books = s.live_books()
        spot, marks, _ = self._marks(books, close=True)
        out = {}
        for b in books:
            stock, opt, _missing = value_positions(s.position_rows(b["id"]), marks)
            nav = b["cash"] + stock + opt
            s.x("INSERT INTO nav(book_id,day,kind,spot,cash,stock_value,option_value,nav) VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(book_id,day,kind) DO UPDATE SET spot=excluded.spot, cash=excluded.cash, stock_value=excluded.stock_value, "
                "option_value=excluded.option_value, nav=excluded.nav", b["id"], day, kind, spot, b["cash"], stock, opt, nav)
            out[b["id"]] = round(nav, 2)
        s.setj("marks", {"day": day, "at": now_iso(), "marks": marks})
        return out

    def eod(self) -> dict:
        ok = self.sync()
        navs = self.mark_nav("eod") if self.store.initialised and not self.store.flag("needs_reinit") else {}
        self.finalise_stops()
        return {"synced": ok, "nav": navs}
