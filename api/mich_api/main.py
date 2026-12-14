"""The public, read-only HTTP surface. GET only; no endpoint writes anything or returns bulk bar data."""
from __future__ import annotations

import logging
import threading
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from . import service as svc
from .access import HEADER as ACCESS_HEADER, AuthError, Verifier
from .catalog import load_catalog
from .config import Settings
from .errors import ApiError, bad
from .indexes import IndexData
from .options import OptionsStore
from .ratelimit import InFlight, RateLimiter, client_ip
from .search import SearchIndex
from .store import BarStore

log = logging.getLogger("mich.api")


def create_app(settings: Settings | None = None, access_verifier: Verifier | None = None) -> FastAPI:
    cfg = settings or Settings()
    state: dict = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        t = time.monotonic()
        cat, version = load_catalog(cfg.data_dir, cfg.cache_dir, cfg.duckdb_memory_limit)
        indexes = IndexData.load(cfg.index_dir)
        if indexes.signature:  # a new membership file must not be served from results cached under the old one
            version = f"{version}-{indexes.signature}"
        state["service"] = svc.SimService(cfg, cat, BarStore(cfg), version, indexes)
        state["search"] = SearchIndex(cat)
        state["slots"] = state["service"].slots
        log.info("catalogue ready: %d securities, %s..%s, %.1fs", len(cat.securities), cat.first_session,
                 cat.last_session, time.monotonic() - t)
        yield
        state["service"].store.close()

    app = FastAPI(title="MICH Sim API", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    app.state.runtime = state
    app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=4)
    run_limiter = RateLimiter(cfg.run_rate_burst, cfg.run_rate_per_min)
    light_limiter = RateLimiter(cfg.light_rate_burst, cfg.light_rate_per_min)
    in_flight = InFlight(1)
    verifier = access_verifier or (Verifier(cfg.access) if cfg.access else None)
    options = OptionsStore(cfg.options_dir)

    def who(request: Request) -> str:
        return client_ip(request.headers, request.client.host if request.client else None)

    def limit(request: Request, limiter: RateLimiter) -> None:
        wait = limiter.check(who(request))
        if wait:
            log.warning("rate limited %s %s", who(request), request.url.path)
            raise ApiError(429, "rate_limited", "Too many requests. Wait a moment and try again.",
                           headers={"Retry-After": str(wait)}, extra={"retry_after": wait})

    @app.middleware("http")
    async def guard(request: Request, call_next):
        if len(request.url.query) > svc.MAX_QUERY_LEN:
            resp = JSONResponse(ApiError(414, "too_long", "query string too long").body(), status_code=414)
        elif request.method not in ("GET", "HEAD"):
            resp = JSONResponse(ApiError(405, "method_not_allowed", "read-only API").body(), status_code=405,
                                headers={"Allow": "GET, HEAD"})
        else:
            resp = await call_next(request)
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("Referrer-Policy", "no-referrer")
        return resp

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, e: ApiError):
        return JSONResponse(e.body(), status_code=e.status, headers={**e.headers, "Cache-Control": "no-store"})

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, e: StarletteHTTPException):
        code = {404: "not_found", 405: "method_not_allowed"}.get(e.status_code, "error")
        return JSONResponse(ApiError(e.status_code, code, "not found" if e.status_code == 404 else str(e.detail)).body(),
                            status_code=e.status_code, headers={"Cache-Control": "no-store"})

    @app.exception_handler(RequestValidationError)
    async def _validation(_: Request, e: RequestValidationError):
        return JSONResponse(bad("invalid_request", "invalid request").body(), status_code=422)

    @app.exception_handler(Exception)
    async def _unexpected(_: Request, e: Exception):
        log.exception("unhandled error")
        return JSONResponse(ApiError(500, "internal_error", "Something went wrong on our side.").body(), status_code=500)

    def _single(request: Request) -> dict[str, str]:
        """Query parameters as a dict; a repeated name is an error (one meaning per request, whoever parses it)."""
        out: dict[str, str] = {}
        for k, v in request.query_params.multi_items():
            if k in out:
                raise bad("duplicate_parameter", f"'{k}' given more than once", k)
            out[k] = v
        return out

    # -- routes ----------------------------------------------------------------------------------------------------
    @app.get("/healthz")
    def healthz():
        cat = state["service"].cat
        return {"status": "ok", "securities": len(cat.securities), "last_session": cat.last_session.isoformat()}

    @app.get("/api/meta")
    def meta(request: Request):
        limit(request, light_limiter)
        s: svc.SimService = state["service"]
        c = s.cat
        return JSONResponse({
            "first_session": c.first_session.isoformat(), "last_session": c.last_session.isoformat(),
            "sessions": len(c.sessions), "securities": len(c.securities), "data_version": s.version,
            "periods": list(svc.PERIODS),
            "indexes": [{"id": i, "label": s.indexes.label(i), **s.indexes.info.get(i, {})} for i in s.indexes.ids],
            "limits": {"max_holdings": cfg.max_holdings, "min_amount": svc.MIN_AMOUNT, "max_amount": svc.MAX_AMOUNT,
                       "max_bps": svc.MAX_BPS, "compute_timeout_s": cfg.compute_timeout_s},
            "defaults": {"amount": 10000, "strategy": "hold", "benchmark": "QQQ", "fee_bps": 0, "slippage_bps": 5,
                         "fill": "open", "period": "5Y"},
            "strategies": svc.strategies_list(),
        }, headers={"Cache-Control": "public, max-age=300"})

    @app.get("/api/range")
    def range_(request: Request):
        limit(request, light_limiter)
        q = _single(request)
        extra = set(q) - {"from", "to", "p"}
        if extra:
            raise bad("unknown_parameter", f"unknown parameter '{sorted(extra)[0]}'", sorted(extra)[0])
        d0, d1, i0, i1 = svc.resolve_range(state["service"].cat, q.get("from"), q.get("to"), q.get("p"))
        return JSONResponse({"from": d0.isoformat(), "to": d1.isoformat(), "sessions": i1 - i0 + 1},
                            headers={"Cache-Control": "public, max-age=300"})

    @app.get("/api/symbols")
    def symbols(request: Request):
        limit(request, light_limiter)
        q = _single(request)
        extra = set(q) - {"q", "limit"}
        if extra:
            raise bad("unknown_parameter", f"unknown parameter '{sorted(extra)[0]}'", sorted(extra)[0])
        if "q" not in q:
            raise bad("missing_query", "q is required", "q")
        try:
            n = int(q.get("limit", "12"))
        except ValueError:
            raise bad("invalid_number", "limit must be a whole number", "limit") from None
        if not 1 <= n <= 25:
            raise bad("out_of_range", "limit must be between 1 and 25", "limit")
        total, found = state["search"].search(q["q"], n)
        iso = lambda d: d.isoformat() if d else None  # noqa: E731
        return JSONResponse({"total": total, "results": [{
            "id": s.id, "symbol": s.symbol, "name": s.name, "type": s.security_type,
            "first_trade": iso(s.first_trade), "last_trade": iso(s.last_trade), "delisted": s.delisted,
            "delist_date": iso(s.delist_date), "successor_symbol": s.successor_symbol,
            "lives": s.lives_for_symbol, "data_gaps": s.missing_sessions, "indexes": state["service"].indexes.tags(s),
        } for s in found]}, headers={"Cache-Control": "public, max-age=300"})

    @app.get("/api/securities")
    def securities(request: Request):
        """Look up what the app already knows by id (used to restore a shared link). At most 50 ids."""
        limit(request, light_limiter)
        q = _single(request)
        extra = set(q) - {"ids"}
        if extra:
            raise bad("unknown_parameter", f"unknown parameter '{sorted(extra)[0]}'", sorted(extra)[0])
        ids = [i for i in q.get("ids", "").split(",") if i]
        if not ids or len(ids) > cfg.max_holdings:
            raise bad("invalid_ids", f"ids must list 1 to {cfg.max_holdings} symbols", "ids")
        cat = state["service"].cat
        iso = lambda d: d.isoformat() if d else None  # noqa: E731
        out = []
        for raw in ids:
            if not svc.ID_RE.match(raw):
                raise bad("invalid_symbol", f"'{raw[:24]}' is not a valid symbol", "ids")
            found = [cat.securities[raw]] if raw in cat.securities else [cat.securities[i] for i in cat.by_symbol.get(raw, [])]
            out.append({"query": raw, "matches": [{
                "id": s.id, "symbol": s.symbol, "name": s.name, "type": s.security_type, "first_trade": iso(s.first_trade),
                "last_trade": iso(s.last_trade), "delisted": s.delisted, "delist_date": iso(s.delist_date),
                "successor_symbol": s.successor_symbol, "lives": s.lives_for_symbol, "data_gaps": s.missing_sessions,
                "bad_prices": s.bad_prices, "indexes": state["service"].indexes.tags(s)} for s in found]})
        return JSONResponse({"results": out}, headers={"Cache-Control": "public, max-age=300"})

    @app.get("/api/backtest")
    def backtest(request: Request):
        t0 = time.monotonic()
        limit(request, run_limiter)
        req = svc.parse_run(request.query_params.multi_items(), cfg)
        me = who(request)
        if not in_flight.enter(me):  # one computing run per visitor
            raise ApiError(429, "rate_limited", "Your previous run is still going. Wait for it to finish.",
                           headers={"Retry-After": "2"}, extra={"retry_after": 2})
        try:
            body = state["service"].run(req, t0)
        finally:
            in_flight.leave(me)
        return JSONResponse(body, headers={"Cache-Control": "public, max-age=300"})

    # -- private options section: Cloudflare Access JWT on every request, then read-only files ----------------------
    private = {"Cache-Control": "private, no-store"}

    def signed_in(request: Request) -> str:
        """The caller's email, or 401 / 403 / 503. Fails closed: with no Access settings nothing is served."""
        limit(request, light_limiter)
        if verifier is None:
            raise ApiError(503, "options_unavailable", "The options section is not configured.")
        try:
            return verifier.authorise(request.headers.get(ACCESS_HEADER))
        except AuthError as e:
            code, msg = {401: ("unauthorized", "Sign in required."), 403: ("forbidden", "This account is not allowed."),
                         503: ("auth_unavailable", "Sign-in cannot be checked right now.")}[e.status]
            raise ApiError(e.status, code, msg) from None

    @app.get("/api/options/meta")
    def options_meta(request: Request):
        signed_in(request)
        extra = set(_single(request))
        if extra:
            raise bad("unknown_parameter", f"unknown parameter '{sorted(extra)[0]}'", sorted(extra)[0])
        return JSONResponse(options.meta(), headers=private)

    @app.get("/api/options/result")
    def options_result(request: Request):
        signed_in(request)
        q = _single(request)
        extra = set(q) - {"strategy", "period"}
        if extra:
            raise bad("unknown_parameter", f"unknown parameter '{sorted(extra)[0]}'", sorted(extra)[0])
        return Response(options.result(q.get("strategy"), q.get("period")), media_type="application/json", headers=private)

    return app
