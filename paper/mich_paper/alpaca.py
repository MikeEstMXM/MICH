"""A small Alpaca REST client: paper trading API + market data, standard library only.

* Paper only: the base URL is checked against the one paper host (config.assert_paper_url), live-looking key ids are refused.
* Timeouts on every call. GETs retry on network errors, 429 and 5xx with backoff. An order POST is retried only with the
  same client_order_id; HTTP 422 / code 40010001 ("client_order_id must be unique") means "already sent" and is raised
  as DuplicateClientOrderId so the caller fetches the order by that id instead of sending a new one.
* `transport` is injectable (tests): a callable (method, url, headers, body_bytes, timeout) -> (status, body_bytes).
"""
from __future__ import annotations

import json
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable

from .config import DATA_BASE_URL, PAPER_BASE_URL, ConfigError, assert_paper_url

DUPLICATE_CODE = 40010001


class AlpacaError(RuntimeError):
    def __init__(self, status: int, message: str, code: int | None = None, body: Any = None):
        super().__init__(f"alpaca {status}: {message}")
        self.status, self.code, self.body = status, code, body


class DuplicateClientOrderId(AlpacaError):
    pass


class NotFound(AlpacaError):
    pass


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # the key headers must never be re-sent to wherever a redirect points
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _urllib_transport(method: str, url: str, headers: dict, body: bytes | None, timeout: float) -> tuple[int, bytes]:
    req = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _OPENER.open(req, timeout=timeout) as r:  # https URLs only, checked by the caller
            return r.status, r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.read()


# ---- OCC symbols --------------------------------------------------------------------------------------------------
_OCC = re.compile(r"^([A-Z]{1,6})(\d{6})([CP])(\d{8})$")


def parse_occ(symbol: str) -> dict | None:
    """'SPY261231C00725000' -> {root, expiration 'YYYY-MM-DD', type 'call', strike 725.0}; None for a stock symbol."""
    m = _OCC.match(symbol.replace(" ", ""))
    if not m:
        return None
    root, ymd, cp, strike = m.groups()
    return {"root": root, "expiration": f"20{ymd[:2]}-{ymd[2:4]}-{ymd[4:6]}",
            "type": "call" if cp == "C" else "put", "strike": int(strike) / 1000.0}


def is_option(symbol: str) -> bool:
    return parse_occ(symbol) is not None


def to_padded(symbol: str) -> str:
    """Alpaca's compact OCC symbol -> citronix's 21 character padded one ('SPY   261231C00725000')."""
    m = _OCC.match(symbol.replace(" ", ""))
    if not m:
        raise ValueError(f"not an OCC option symbol: {symbol!r}")
    root, ymd, cp, strike = m.groups()
    return f"{root:<6}{ymd}{cp}{strike}"


def to_compact(symbol: str) -> str:
    return re.sub(r"\s+", "", str(symbol).strip())


class AlpacaClient:
    def __init__(self, key: str, secret: str, *, base_url: str = PAPER_BASE_URL, data_url: str = DATA_BASE_URL,
                 transport: Callable | None = None, sleep: Callable[[float], None] = time.sleep,
                 timeout: float = 15.0, retries: int = 3):
        if not key.startswith("PK") and transport is None:
            raise ConfigError("refusing a key id that does not look like a paper key (paper key ids start with PK)")
        self.base_url = assert_paper_url(base_url) if transport is None else base_url.rstrip("/")
        self.data_url = data_url.rstrip("/")
        if transport is None and self.data_url != DATA_BASE_URL:
            raise ConfigError("refusing a data URL other than data.alpaca.markets")
        self._headers = {"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret, "Accept": "application/json",
                         "User-Agent": "mich-paper-trader/0.1"}
        self._transport = transport or _urllib_transport
        self._sleep = sleep
        self.timeout = timeout
        self.retries = retries

    def __repr__(self) -> str:  # never show the headers
        return f"AlpacaClient({self.base_url})"

    # ---- plumbing -------------------------------------------------------------------------------------------------
    def _call(self, method: str, url: str, *, params: dict | None = None, payload: dict | None = None) -> Any:
        if params:
            url += "?" + urllib.parse.urlencode({k: v for k, v in params.items() if v is not None})
        body = json.dumps(payload).encode() if payload is not None else None
        headers = dict(self._headers)
        if body is not None:
            headers["Content-Type"] = "application/json"
        delay, last, unknown = 0.5, None, False
        for attempt in range(self.retries + 1):
            try:
                status, raw = self._transport(method, url, headers, body, self.timeout)
            except (urllib.error.URLError, socket.timeout, TimeoutError, ConnectionError, OSError) as e:
                last = AlpacaError(0, f"network error: {type(e).__name__}")
                unknown = True
            else:
                if status < 300:
                    return json.loads(raw) if raw.strip() else None
                data = None
                try:
                    data = json.loads(raw)
                except ValueError:
                    pass
                msg = (data or {}).get("message") if isinstance(data, dict) else None
                code = (data or {}).get("code") if isinstance(data, dict) else None
                if status == 404:
                    raise NotFound(status, msg or "not found", code, data)
                if status == 422 and code == DUPLICATE_CODE:
                    raise DuplicateClientOrderId(status, msg or "duplicate client_order_id", code, data)
                if status in (408, 429) or status >= 500:
                    last = AlpacaError(status, msg or "retryable", code, data)
                    unknown = unknown or status == 408 or status >= 500   # the request may have been processed
                else:
                    raise AlpacaError(status, msg or raw[:200].decode("utf-8", "replace"), code, data)
            if attempt < self.retries:
                self._sleep(delay)
                delay = min(delay * 2, 8.0)
        if last is not None and unknown and 0 < last.status < 500:
            # an earlier attempt of this request had an unknown outcome (it may have created the order); a later 429 must not read as a
            # definite refusal, or the caller would stop looking for the order
            raise AlpacaError(0, f"outcome unknown after retries (last answer {last.status})")
        raise last or AlpacaError(0, "failed")

    def _trade(self, method: str, path: str, **kw) -> Any:
        return self._call(method, self.base_url + path, **kw)

    def _data(self, path: str, **params) -> Any:
        return self._call("GET", self.data_url + path, params=params)

    # ---- account --------------------------------------------------------------------------------------------------
    def get_account(self) -> dict:
        return self._trade("GET", "/v2/account")

    def get_clock(self) -> dict:
        return self._trade("GET", "/v2/clock")

    def get_calendar(self, start: str, end: str) -> list[dict]:
        return self._trade("GET", "/v2/calendar", params={"start": start, "end": end}) or []

    def get_positions(self) -> list[dict]:
        return self._trade("GET", "/v2/positions") or []

    def get_open_orders(self) -> list[dict]:
        return self._trade("GET", "/v2/orders", params={"status": "open", "limit": 500, "nested": "false"}) or []

    def get_order(self, order_id: str) -> dict:
        return self._trade("GET", f"/v2/orders/{urllib.parse.quote(order_id, safe='')}")

    def get_order_by_cid(self, cid: str) -> dict:
        return self._trade("GET", "/v2/orders:by_client_order_id", params={"client_order_id": cid})

    def submit_order(self, payload: dict) -> dict:
        """One order. Raises DuplicateClientOrderId when Alpaca already has that client_order_id."""
        if not payload.get("client_order_id"):
            raise ValueError("every order needs a deterministic client_order_id")
        return self._trade("POST", "/v2/orders", payload=payload)

    def cancel_order(self, order_id: str) -> None:
        try:
            self._trade("DELETE", f"/v2/orders/{urllib.parse.quote(order_id, safe='')}")
        except AlpacaError as e:
            if e.status not in (404, 422):  # already filled / cancelled
                raise

    def get_activities(self, after: str | None = None, activity_types: str | None = None) -> list[dict]:
        """All account activities after a timestamp, oldest first (pages of 100 until a short page)."""
        out: list[dict] = []
        token = None
        for _ in range(200):
            page = self._trade("GET", "/v2/account/activities", params={
                "after": after, "activity_types": activity_types, "direction": "asc", "page_size": 100,
                "page_token": token}) or []
            out += page
            if len(page) < 100:
                break
            token = page[-1]["id"]
        return out

    # ---- market data ----------------------------------------------------------------------------------------------
    def get_stock_snapshot(self, symbol: str) -> dict:
        return self._data(f"/v2/stocks/{symbol}/snapshot", feed="iex")

    def get_daily_closes(self, symbol: str, start: str, end: str) -> list[tuple[str, float]]:
        """[(YYYY-MM-DD, close)] oldest first, raw (unadjusted) bars from IEX."""
        out: list[tuple[str, float]] = []
        token = None
        for _ in range(10):
            r = self._data("/v2/stocks/bars", symbols=symbol, timeframe="1Day", start=start, end=end, limit=1000,
                           adjustment="raw", feed="iex", page_token=token, sort="asc")
            out += [(b["t"][:10], float(b["c"])) for b in (r.get("bars") or {}).get(symbol, [])]
            token = r.get("next_page_token")
            if not token:
                break
        return out

    def get_option_chain(self, underlying: str, exp_gte: str, exp_lte: str, strike_gte: float, strike_lte: float) -> dict:
        """{compact OCC symbol: snapshot} for the indicative feed. A few thousand rows, 3 to 5 pages."""
        snaps: dict = {}
        token = None
        for _ in range(30):
            r = self._data(f"/v1beta1/options/snapshots/{underlying}", feed="indicative", limit=1000,
                           expiration_date_gte=exp_gte, expiration_date_lte=exp_lte,
                           strike_price_gte=strike_gte, strike_price_lte=strike_lte, page_token=token)
            snaps.update(r.get("snapshots") or {})
            token = r.get("next_page_token")
            if not token:
                break
        return snaps

    def get_option_snapshots(self, symbols: list[str]) -> dict:
        out: dict = {}
        for i in range(0, len(symbols), 50):
            chunk = symbols[i:i + 50]
            r = self._data("/v1beta1/options/snapshots", symbols=",".join(chunk), feed="indicative")
            out.update(r.get("snapshots") or {})
        return out
