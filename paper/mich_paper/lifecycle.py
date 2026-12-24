"""Account activities -> books. Everything that happens to the account without us sending an order lands here.

* FILL of one of our orders: already booked from the order itself; checked against it, never booked twice.
* FILL of an order we did not send (Alpaca's expiry-day liquidation, a manual trade): allocated to the books that hold the
  position it reduces, pro rata; whatever no book holds is an event and will show up as out_of_sync at the reconciliation.
* FILL whose order id we do not know while one of our own orders has no Alpaca id yet (its submit answer was lost and the
  lookup by client_order_id has not worked): the trader's `identify` callback asks Alpaca whose order it is. Ours -> the order
  is linked and booked from the order (once, by engine.sync_orders). Unknown -> the fill is HELD (`handled='held'`): not booked
  anywhere, kept with its payload, tried again at every sync however old it gets, and counted by the reconciliation.
* OPASN / OPEXC (assignment / exercise): the option leaves the books that hold it and the shares and cash that go with it
  (strike x 100 per contract) are booked to the same books. OPEXP: the option leaves every book that holds it at price 0.
  OPTRD is the share leg of an assignment or exercise: recorded, not booked a second time.
* DIV / cash journals / fees / interest: DIV goes to the books holding shares (pro rata), the rest to unallocated cash.

The field layout of OPASN / OPEXP / OPEXC / OPTRD rows has NOT been observed on this paper account yet (no such event has
happened). The handlers read the documented fields (`symbol`, `qty`, `net_amount`, `price`, `date`) and are written so that a
wrong guess ends in an out_of_sync event, not in silently wrong books.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Callable

from .alpaca import is_option, parse_occ
from .db import Store
from .planner import UNDERLYING, split_fill

LIFECYCLE_TYPES = {"OPASN", "OPEXP", "OPEXC", "OPTRD", "OPCA"}
CASH_TYPES = {"JNLC", "JNLS", "CSD", "CSW", "ACATC", "ACATS", "FEE", "CFEE", "INT", "PTC", "MISC"}


def _dt(ts: str) -> datetime:
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(timezone.utc)


def _sort_dt(ts: str) -> datetime:
    """Like _dt, but an unreadable stamp sorts first instead of raising: one malformed row must not stop the others."""
    try:
        return _dt(ts)
    except (ValueError, AttributeError):
        return datetime.min.replace(tzinfo=timezone.utc)


def _ts(a: dict) -> str:
    return a.get("transaction_time") or a.get("created_at") or (a.get("date") or "") + "T00:00:00Z"


def _alloc_by_holdings(holders: dict[int, int], qty: int) -> dict[int, int]:
    """Pro rata to what each book holds (positive numbers), whole units, never more than it holds."""
    total = sum(holders.values())
    qty = min(qty, total)
    if qty <= 0 or total <= 0:
        return {}
    return {b: q for b, q in split_fill(holders, qty).items() if q}


def holders_of(store: Store, symbol: str, sign: int) -> dict[int, int]:
    """{book: |qty|} for books holding `symbol` long (sign > 0) or short (sign < 0)."""
    out: dict[int, int] = {}
    for r in store.q("SELECT p.book_id, p.qty FROM positions p JOIN books b ON b.id=p.book_id WHERE p.symbol=? ORDER BY p.book_id",
                     symbol):
        if (r["qty"] > 0) == (sign > 0) and r["qty"] != 0:
            out[r["book_id"]] = abs(r["qty"])
    return out


def held_activities(store: Store) -> list[dict]:
    """Fills kept back until their order is identified (payload as Alpaca sent it)."""
    return [json.loads(r["payload"]) for r in store.q("SELECT payload FROM activities WHERE handled='held' ORDER BY ts, id")]


def process(store: Store, activities: list[dict], *, init_ts: str, event: Callable[..., None],
            identify: Callable[[dict], tuple[str, int | None]] | None = None) -> dict:
    """Handle every activity not seen before, oldest first. Returns counts by outcome.

    `identify(fill)` decides about a FILL whose order id is not one of ours: ("own", order row id), ("foreign", None) or
    ("hold", None). Without it every such fill is foreign (the old rule)."""
    counts: dict[str, int] = {}
    own_orders = {r["alpaca_id"]: r["id"] for r in store.q("SELECT id, alpaca_id FROM orders WHERE alpaca_id IS NOT NULL")}
    todo = {a["id"]: a for a in held_activities(store)}   # a held fill is retried from its stored payload, however old
    todo.update({a["id"]: a for a in activities if a.get("id")})
    for a in sorted(todo.values(), key=lambda x: (_sort_dt(_ts(x)), str(x["id"]))):
        seen = store.one("SELECT handled FROM activities WHERE id=?", a["id"])
        if seen and seen["handled"] not in ("error", "held"):
            continue   # (a row that could not be booked is tried again at every sync until it falls out of the overlap window)
        typ = a.get("activity_type", "?")
        ts = _ts(a)
        store.x("SAVEPOINT act")
        try:
            how = _handle(store, a, typ, ts, init_ts, own_orders, event, identify)
            store.x("RELEASE act")
        except Exception as e:  # noqa: BLE001 - an unreadable row is recorded and raised, never allowed to block the rest
            store.x("ROLLBACK TO act")
            store.x("RELEASE act")
            how = "held" if seen and seen["handled"] == "held" else "error"   # a held fill must not drop out of its retry
            event("critical", "activity_unreadable", f"could not book account activity {typ} {a.get('id')}: {type(e).__name__}: {e}. "
                  "The books will not match Alpaca until this is looked at.", activity=a)
        if seen:
            store.x("UPDATE activities SET handled=? WHERE id=?", how, a["id"])
        else:
            store.x("INSERT INTO activities(id,type,day,ts,payload,handled) VALUES(?,?,?,?,?,?)",
                    a["id"], typ, a.get("date") or ts[:10], ts, json.dumps(a, sort_keys=True), how)
        counts[how] = counts.get(how, 0) + 1
    return counts


def _handle(store: Store, a: dict, typ: str, ts: str, init_ts: str, own_orders: dict, event, identify=None) -> str:
    if _dt(ts) < _dt(init_ts):
        return "pre_init"
    if typ == "FILL":
        return _fill(store, a, ts, own_orders, event, identify)
    if typ in ("OPASN", "OPEXC"):
        return _assign_or_exercise(store, a, typ, ts, event)
    if typ == "OPEXP":
        return _expire(store, a, ts, event)
    if typ in ("OPTRD", "OPCA"):
        event("warning" if typ == "OPCA" else "info", f"activity_{typ.lower()}",
              f"{typ} {a.get('symbol')} {a.get('qty')} recorded, not booked (share leg of an exercise/assignment or a corporate action)",
              activity=a)
        return "recorded"
    if typ in ("DIV", "DIVCGL", "DIVCGS", "DIVNRA", "DIVTAX", "DIVFT", "DIVWH", "DIVROC", "DIVTXEX"):
        return _dividend(store, a, ts, event)
    amount = float(a.get("net_amount") or 0)
    if typ in CASH_TYPES or amount:
        store.add_unallocated(amount)
        event("info" if typ in ("FEE", "CFEE", "INT") else "warning", "cash_activity",
              f"{typ} {amount:+.2f} added to unallocated cash", activity=a)
        return "unallocated_cash"
    event("warning", "unknown_activity", f"unhandled account activity {typ}", activity=a)
    return "unhandled"


def _fill(store: Store, a: dict, ts: str, own_orders: dict, event, identify=None) -> str:
    if a.get("order_id") in own_orders:
        return "own_fill"
    if identify is not None:
        verdict, order_row = identify(a)
        if verdict == "own":
            own_orders[a["order_id"]] = order_row   # the order now has its Alpaca id; engine.sync_orders books the fill from the order
            return "own_fill"
        if verdict == "hold":
            return "held"
    sym = a["symbol"]
    q = int(float(a["qty"]))
    price = float(a["price"])
    signed = -q if a["side"] in ("sell", "sell_short") else q
    holders = holders_of(store, sym, -signed)          # a sale reduces longs, a purchase reduces shorts
    alloc = _alloc_by_holdings(holders, abs(signed))
    for book, k in alloc.items():
        store.apply_fill(book, symbol=sym, qty=(-k if signed < 0 else k), price=price, ts=ts, source="foreign_fill",
                         ref=a["id"])
    left = abs(signed) - sum(alloc.values())
    event("warning" if left == 0 else "error", "foreign_fill",
          f"fill not from our orders: {a['side']} {q} {sym} @ {price}; booked {sum(alloc.values())} to books, {left} to no book",
          activity=a, allocation=alloc)
    return "foreign_fill" if left == 0 else "foreign_fill_unallocated"


def _contract_effect(p: dict, k: int, long: bool, exercised: bool) -> tuple[int, float]:
    """(share change, strike) for k contracts delivered. Short call assigned: -100k shares; short put assigned: +100k;
    long call exercised: +100k; long put exercised: -100k."""
    per = 100 * k
    if p["type"] == "call":
        return (per if long else -per), p["strike"]
    return (-per if long else per), p["strike"]


def _assign_or_exercise(store: Store, a: dict, typ: str, ts: str, event) -> str:
    sym = a.get("symbol") or ""
    p = parse_occ(sym)
    if p is None:
        event("error", "lifecycle_unparsed", f"{typ} without an option symbol", activity=a)
        return "unhandled"
    long = typ == "OPEXC"
    holders = holders_of(store, sym, +1 if long else -1)
    k_total = abs(int(float(a.get("qty") or 0)))
    alloc = _alloc_by_holdings(holders, k_total)
    for book, k in alloc.items():
        store.apply_fill(book, symbol=sym, qty=(-k if long else k), price=0.0, ts=ts, source=typ, ref=a["id"])
        d_shares, strike = _contract_effect(p, k, long, True)
        store.apply_fill(book, symbol=UNDERLYING, qty=d_shares, price=strike, ts=ts, source=typ, ref=a["id"])
        _clear_expiry_if_flat(store, book)
    left = k_total - sum(alloc.values())
    event("warning" if left == 0 else "error", f"lifecycle_{typ.lower()}",
          f"{typ} {sym} x{k_total}: allocated {alloc}" + (f", {left} contract(s) with no holder" if left else ""),
          activity=a, allocation=alloc)
    return "lifecycle" if left == 0 else "lifecycle_unallocated"


def _expire(store: Store, a: dict, ts: str, event) -> str:
    sym = a.get("symbol") or ""
    if parse_occ(sym) is None:
        event("error", "lifecycle_unparsed", "OPEXP without an option symbol", activity=a)
        return "unhandled"
    n = 0
    for r in store.q("SELECT book_id, qty FROM positions WHERE symbol=?", sym):
        store.apply_fill(r["book_id"], symbol=sym, qty=-r["qty"], price=0.0, ts=ts, source="OPEXP", ref=a["id"])
        _clear_expiry_if_flat(store, r["book_id"])
        n += abs(r["qty"])
    event("info", "lifecycle_opexp", f"OPEXP {sym}: {n} contract(s) expired across the books", activity=a)
    return "lifecycle"


def _clear_expiry_if_flat(store: Store, book_id: int) -> None:
    """No option left in the book: let the strategy enter again at the next run."""
    if any(is_option(s) for s in store.positions(book_id)):
        return
    row = store.book(book_id)
    if row is None:
        return
    st = json.loads(row["state"] or "{}")
    if st.get("active_expiration"):
        st["active_expiration"] = None
        store.set_state(book_id, st)


def _dividend(store: Store, a: dict, ts: str, event) -> str:
    amount = float(a.get("net_amount") or 0)
    sym = a.get("symbol") or UNDERLYING
    holders = holders_of(store, sym, +1)
    total = sum(holders.values())
    given = 0.0
    if total > 0:
        for book, sh in holders.items():
            part = round(amount * sh / total, 2)
            store.x("UPDATE books SET cash = cash + ? WHERE id=?", part, book)
            store.x("INSERT INTO fills(book_id,order_id,run_id,ts,symbol,qty,price,cash,source,ref) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    book, None, None, ts, sym, 0, 0.0, part, "DIV", a["id"])
            given += part
    store.add_unallocated(round(amount - given, 2))
    event("info", "dividend", f"{a.get('activity_type')} {amount:+.2f} {sym}: {given:+.2f} to books, {amount - given:+.2f} unallocated",
          activity=a)
    return "dividend"
