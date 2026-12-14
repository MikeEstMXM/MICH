"""An in-memory Alpaca paper account for tests: orders fill against a synthetic SPY chain, FILL activities are written, and
lifecycle events (assignment, expiry, liquidation, account reset) can be injected. Same method names as AlpacaClient."""
from __future__ import annotations

import itertools
import math
from datetime import date, datetime, timedelta, timezone

from mich_paper.alpaca import AlpacaError, DuplicateClientOrderId, NotFound, parse_occ


def occ(day: date, typ: str, strike: float) -> str:
    return f"SPY{day:%y%m%d}{typ}{int(round(strike * 1000)):08d}"


class FakeAlpaca:
    def __init__(self, cash: float = 100_000.0, spot: float = 700.0, today: date = date(2026, 12, 14),
                 account_number: str = "PA0000001", created_at: str = "2026-11-30T16:47:14Z"):
        self.account_number, self.created_at = account_number, created_at
        self.cash = cash
        self.spot = spot
        self.today = today
        self.open = True
        self.positions: dict[str, int] = {}
        self.avg: dict[str, float] = {}
        self.orders: dict[str, dict] = {}
        self.by_cid: dict[str, str] = {}
        self.activities: list[dict] = [{"id": "20261130000000000::jnlc", "activity_type": "JNLC", "date": "2026-11-30",
                                        "created_at": "2026-11-30T16:52:16Z", "net_amount": str(cash), "status": "executed"}]
        self.fill_fraction = 1.0          # share of each order that fills when it is sent
        self.lose_response_once = False   # accept the next order but answer with a network error
        self.reject_next: str | None = None
        self.sent: list[dict] = []        # every order payload received, in order
        self.calendar_closed: set[date] = set()
        self.early_close: dict[date, str] = {}
        self.quote_override: dict[str, tuple[float, float]] = {}
        self.clock_now = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)
        self._ids = itertools.count(1)
        self.now_str = lambda: self.clock_now.strftime("%Y-%m-%dT%H:%M:%S.000000Z")

    # ---- the market -----------------------------------------------------------------------------------------------
    def _expirations(self) -> list[date]:
        d, out = self.today + timedelta(days=1), []
        while d <= self.today + timedelta(days=80):
            if d.weekday() == 4:
                out.append(d)
            d += timedelta(days=1)
        return out

    def _price(self, sym: str) -> tuple[float, float, float]:
        """(bid, ask, delta) of a synthetic but sane option price."""
        p = parse_occ(sym)
        if p is None:
            return self.spot - 0.01, self.spot + 0.01, 1.0
        if sym in self.quote_override:
            b, a = self.quote_override[sym]
            return b, a, 0.3
        k, call = p["strike"], p["type"] == "call"
        dte = max((date.fromisoformat(p["expiration"]) - self.today).days, 0)
        intr = max(self.spot - k, 0) if call else max(k - self.spot, 0)
        tv = 0.16 * self.spot * math.sqrt(max(dte, 1) / 365) * 0.4 * math.exp(-abs(math.log(k / self.spot)) * 9)
        mid = round(max(intr + tv, 0.1), 2)
        z = (self.spot - k) / (self.spot * 0.16 * math.sqrt(max(dte, 1) / 365))
        delta = 0.5 * (1 + math.erf(z / math.sqrt(2)))
        delta = delta if call else delta - 1
        return round(max(mid - 0.02, 0.05), 2), round(mid + 0.02, 2), round(delta, 4)

    def _snap(self, sym: str) -> dict:
        b, a, d = self._price(sym)
        t = self.now_str()
        return {"latestQuote": {"bp": b, "ap": a, "t": t}, "latestTrade": {"p": (a + b) / 2, "t": t},
                "dailyBar": {"c": (a + b) / 2, "v": 100, "t": f"{self.today}T05:00:00Z"},
                "greeks": {"delta": d, "gamma": 0.01, "theta": -0.1, "vega": 0.1, "rho": 0.01}, "impliedVolatility": 0.2}

    def get_stock_snapshot(self, symbol: str) -> dict:
        b, a = self.quote_override.get(symbol, (self.spot - 0.01, self.spot + 0.01))
        t = self.now_str()
        return {"latestQuote": {"bp": b, "ap": a, "t": t}, "latestTrade": {"p": self.spot, "t": t},
                "dailyBar": {"c": self.spot, "t": f"{self.today}T05:00:00Z"}}

    def get_daily_closes(self, symbol: str, start: str, end: str) -> list[tuple[str, float]]:
        out, d = [], date.fromisoformat(end)
        i = 0
        while len(out) < 900:
            if d.weekday() < 5:
                out.append((d.isoformat(), round(self.spot * (1 - 0.0002 * i), 2)))
                i += 1
            d -= timedelta(days=1)
        return sorted(x for x in out if x[0] >= start)

    def get_option_chain(self, underlying: str, exp_gte: str, exp_lte: str, strike_gte: float, strike_lte: float) -> dict:
        out = {}
        for e in self._expirations():
            if not (exp_gte <= e.isoformat() <= exp_lte):
                continue
            k = math.ceil(strike_gte / 5) * 5
            while k <= strike_lte:
                for typ in "CP":
                    s = occ(e, typ, k)
                    out[s] = self._snap(s)
                k += 5
        return out

    def get_option_snapshots(self, symbols: list[str]) -> dict:
        return {s: self._snap(s) for s in symbols}

    # ---- account --------------------------------------------------------------------------------------------------
    def get_account(self) -> dict:
        return {"account_number": self.account_number, "created_at": self.created_at, "cash": f"{self.cash:.2f}",
                "status": "ACTIVE"}

    def get_clock(self) -> dict:
        return {"is_open": self.open, "timestamp": self.now_str()}

    def get_calendar(self, start: str, end: str) -> list[dict]:
        out, d = [], date.fromisoformat(start)
        while d <= date.fromisoformat(end):
            if d.weekday() < 5 and d not in self.calendar_closed:
                out.append({"date": d.isoformat(), "open": "09:30", "close": self.early_close.get(d, "16:00")})
            d += timedelta(days=1)
        return out

    def get_positions(self) -> list[dict]:
        return [{"symbol": s, "qty": str(q), "avg_entry_price": str(self.avg.get(s, 0))} for s, q in self.positions.items() if q]

    def get_open_orders(self) -> list[dict]:
        return [o for o in self.orders.values() if o["status"] in ("new", "partially_filled")]

    def get_order(self, order_id: str) -> dict:
        if order_id not in self.orders:
            raise NotFound(404, "order not found")
        return dict(self.orders[order_id])

    def get_order_by_cid(self, cid: str) -> dict:
        if cid not in self.by_cid:
            raise NotFound(404, "order not found")
        return dict(self.orders[self.by_cid[cid]])

    def get_activities(self, after: str | None = None, activity_types: str | None = None) -> list[dict]:
        return [dict(a) for a in self.activities]

    # ---- orders ---------------------------------------------------------------------------------------------------
    def submit_order(self, payload: dict) -> dict:
        cid = payload["client_order_id"]
        self.sent.append(dict(payload))
        if cid in self.by_cid:
            raise DuplicateClientOrderId(422, "client_order_id must be unique", 40010001)
        if self.reject_next:
            msg, self.reject_next = self.reject_next, None
            raise AlpacaError(403, msg)
        sym, side, qty = payload["symbol"], payload["side"], int(payload["qty"])
        p = parse_occ(sym)
        if p and side == "sell" and p["type"] == "call" and payload.get("position_intent") == "sell_to_open":
            held_short = sum(-q for s, q in self.positions.items() if (pp := parse_occ(s)) and pp["type"] == "call" and q < 0)
            if self.positions.get("SPY", 0) < 100 * (held_short + qty):
                raise AlpacaError(403, "insufficient underlying qty available for covered call")
        oid = f"o{next(self._ids):06d}"
        o = {"id": oid, "client_order_id": cid, "symbol": sym, "side": side, "qty": str(qty), "status": "new",
             "filled_qty": "0", "filled_avg_price": None, "limit_price": payload["limit_price"],
             "position_intent": payload.get("position_intent")}
        self.orders[oid], self.by_cid[cid] = o, oid
        bid, ask, _ = self._price(sym)
        lim = float(payload["limit_price"])
        mid = (ask + bid) / 2
        crosses = lim >= mid if side == "buy" else lim <= mid   # paper fills at or inside the quote
        if crosses:
            q = qty if self.fill_fraction >= 1 else int(qty * self.fill_fraction)
            if q:
                self._fill(o, q, lim)
        if self.lose_response_once:
            self.lose_response_once = False
            raise AlpacaError(0, "network error: TimeoutError")
        return dict(o)

    def _fill(self, o: dict, q: int, price: float, foreign: bool = False) -> None:
        sign = 1 if o["side"] == "buy" else -1
        m = 100 if parse_occ(o["symbol"]) else 1
        self.cash -= sign * q * price * m
        self.positions[o["symbol"]] = self.positions.get(o["symbol"], 0) + sign * q
        if not self.positions[o["symbol"]]:
            del self.positions[o["symbol"]]
        self.avg[o["symbol"]] = price
        done = int(o["filled_qty"]) + q
        prev = float(o["filled_avg_price"] or 0)
        o["filled_avg_price"] = f"{(prev * int(o['filled_qty']) + price * q) / done:.4f}"
        o["filled_qty"] = str(done)
        o["status"] = "filled" if done >= int(o["qty"]) else "partially_filled"
        side = o["side"] if o["side"] == "buy" or not parse_occ(o["symbol"]) else "sell"
        self.activities.append({"id": f"{self.now_str()}::{next(self._ids)}", "activity_type": "FILL", "type": "fill",
                                "transaction_time": self.now_str(), "price": str(price), "qty": str(q), "side": side,
                                "symbol": o["symbol"], "order_id": o["id"], "cum_qty": str(done)})

    def fill_rest(self, cid: str) -> None:
        """A partially filled order fills the rest (later, between runs)."""
        o = self.orders[self.by_cid[cid]]
        bid, ask, _ = self._price(o["symbol"])
        self._fill(o, int(o["qty"]) - int(o["filled_qty"]), ask if o["side"] == "buy" else bid)

    def cancel_order(self, order_id: str) -> None:
        o = self.orders.get(order_id)
        if o and o["status"] in ("new", "partially_filled"):
            o["status"] = "canceled"

    # ---- things that happen to the account without us ------------------------------------------------------------
    def _act(self, typ: str, **kw) -> None:
        self.activities.append({"id": f"{self.now_str()}::{next(self._ids)}", "activity_type": typ,
                                "date": self.today.isoformat(), "created_at": self.now_str(), **kw})

    def expire(self, sym: str) -> None:
        q = self.positions.pop(sym, 0)
        self._act("OPEXP", symbol=sym, qty=str(abs(q)), net_amount="0")

    def assign(self, sym: str, contracts: int) -> None:
        """A short option is assigned: call -> shares delivered at the strike; put -> shares received."""
        p = parse_occ(sym)
        self.positions[sym] = self.positions.get(sym, 0) + contracts
        if not self.positions[sym]:
            del self.positions[sym]
        d = -100 * contracts if p["type"] == "call" else 100 * contracts
        self.positions["SPY"] = self.positions.get("SPY", 0) + d
        self.cash -= d * p["strike"]
        self._act("OPASN", symbol=sym, qty=str(contracts), net_amount="0")
        self._act("OPTRD", symbol="SPY", qty=str(abs(d)), price=str(p["strike"]), net_amount=str(-d * p["strike"]))

    def liquidate(self, sym: str, qty: int, price: float) -> None:
        """Alpaca closes a position on expiry day: a FILL whose order we never sent."""
        long = self.positions.get(sym, 0) > 0
        o = {"id": f"x{next(self._ids)}", "side": "sell" if long else "buy", "symbol": sym, "qty": str(qty),
             "filled_qty": "0", "filled_avg_price": None, "status": "new"}
        self._fill(o, qty, price)

    def reset_account(self, number: str, cash: float, created_at: str = "2026-12-20T10:00:00Z") -> None:
        self.account_number, self.created_at, self.cash = number, created_at, cash
        self.positions, self.avg, self.orders, self.by_cid = {}, {}, {}, {}
        self.activities = [{"id": "reset::jnlc", "activity_type": "JNLC", "date": created_at[:10], "created_at": created_at,
                            "net_amount": str(cash)}]
