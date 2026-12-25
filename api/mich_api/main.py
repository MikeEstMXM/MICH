"""The HTTP surface. The public routes are GET only and read-only: no endpoint writes anything or returns bulk bar data.

The private /api/options/* routes (Cloudflare Access JWT checked here on every request) are the only ones that accept POST or DELETE:
the paper-trading commands and the composer. The list and the rules are in api/mich_api/CLAUDE.md."""
from __future__ import annotations

import json
import logging
import re
import threading
from urllib.parse import urlparse
import time
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse, Response
from starlette.exceptions import HTTPException as StarletteHTTPException

from mich_composer import spec as sp_spec
from mich_composer.builtins import is_builtin

from . import service as svc
from .access import HEADER as ACCESS_HEADER, AuthError, Verifier
from .catalog import load_catalog
from .composer import MAX_BODY as COMPOSER_MAX_BODY, Composer, WorkerClient
from .config import Settings
from .errors import ApiError, bad
from .indexes import IndexData
from .options import OptionsStore
from .futures import FuturesStore
from .paper import MAX_BODY, PaperBridge, parse_reinit, parse_start, parse_stop
from .ratelimit import InFlight, RateLimiter, client_ip
from .search import SearchIndex
from .store import BarStore

log = logging.getLogger("mich.api")
DRIVE_EVERY_S = 5.0

# The only state-changing routes: the private paper-trading commands (each one checks the Access JWT and the owner's email).
PAPER_POSTS = frozenset({"/api/options/paper/start", "/api/options/paper/stop", "/api/options/paper/reinit"})
# ... and the composer's: run, preview and saving a strategy (POST), deleting one (DELETE). Same checks: Access JWT + owner, JSON, same site.
COMPOSER_POSTS = frozenset({"/api/options/preview", "/api/options/run", "/api/options/strategies"})
COMPOSER_DELETE = re.compile(r"/api/options/strategies/MINE_[0-9A-F]{8}")


def create_app(settings: Settings | None = None, access_verifier: Verifier | None = None, composer: Composer | None = None) -> FastAPI:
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
        stop = threading.Event()
        if drive_composer and comp.configured and comp.worker.base:   # the window-matched runs go on without anyone looking at the page
            threading.Thread(target=drive, args=(stop,), name="composer-reconcile", daemon=True).start()
        try:
            yield
        finally:
            stop.set()
        state["service"].store.close()

    app = FastAPI(title="MICH Sim API", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None, redirect_slashes=False)
    app.state.runtime = state
    app.add_middleware(GZipMiddleware, minimum_size=1000, compresslevel=4)
    run_limiter = RateLimiter(cfg.run_rate_burst, cfg.run_rate_per_min)
    light_limiter = RateLimiter(cfg.light_rate_burst, cfg.light_rate_per_min)
    in_flight = InFlight(1)
    verifier = access_verifier or (Verifier(cfg.access) if cfg.access else None)
    options = OptionsStore(cfg.options_dir)
    futures = FuturesStore(cfg.futures_dir)
    paper = PaperBridge(cfg.paper_dir)

    def spot(symbol: str) -> tuple[float, str]:
        """The symbol's latest real close from the bars (the preview's 'today's price'), looked up at most once an hour per symbol."""
        got = state.setdefault("spot", {}).get(symbol)
        if got and time.monotonic() - got[0] < 3600:
            return got[1]
        last = state["service"].store.last_close(symbol, "raw")
        if last is None:
            raise ApiError(503, "price_unavailable", f"{symbol}'s latest price is not in the data.")
        state["spot"][symbol] = (time.monotonic(), (round(last[0], 2), last[1].isoformat()))
        return state["spot"][symbol][1]

    def builtin_keys() -> list[str]:
        return [x["key"] for x in options.meta()["strategies"] if is_builtin(x["key"])]

    comp = composer or Composer(cfg.composer_dir, WorkerClient(cfg.worker_url), lambda: options.meta()["periods"], spot, builtin_keys)
    drive_composer = composer is None   # only the app's own Composer (a test's is driven by the test)

    def drive(stop: threading.Event) -> None:
        """Keep the pre-runs moving every few seconds (`reconcile` is also what any read triggers, at most every 2 s; it is cheap when nothing is open)."""
        while not stop.wait(DRIVE_EVERY_S):
            try:
                comp.reconcile()
            except Exception:  # noqa: BLE001  (a bug must not stop the loop)
                log.exception("composer reconcile")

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
        elif request.method not in ("GET", "HEAD") and not (
                (request.method == "POST" and (request.url.path in PAPER_POSTS or request.url.path in COMPOSER_POSTS))
                or (request.method == "DELETE" and COMPOSER_DELETE.fullmatch(request.url.path))):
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
        meta = options.meta()
        if comp.configured:
            extra = comp.meta_extra()
            meta = {**meta, "strategies": meta["strategies"] + extra["strategies"], "results": meta["results"] + extra["results"],
                    "summary": {p: {**row, **extra["summary"].get(p, {})} for p, row in meta["summary"].items()}, "matched": extra["matched"],
                    "matched_pending": extra["matched_pending"]}
        meta = {**meta, "composer": {"enabled": comp.configured and bool(comp.worker.base), "worker_up": comp.worker.health() is not None,
                                     "date_min": sp_spec.DATA_FIRST, "date_max": sp_spec.DATA_LAST, "symbols": comp.symbols()}}
        return JSONResponse(meta, headers=private)

    @app.get("/api/options/result")
    def options_result(request: Request):
        signed_in(request)
        q = _single(request)
        extra = set(q) - {"strategy", "period"}
        if extra:
            raise bad("unknown_parameter", f"unknown parameter '{sorted(extra)[0]}'", sorted(extra)[0])
        if (q.get("strategy") or "").startswith("MINE_"):
            return Response(comp.result(q.get("strategy"), q.get("period")), media_type="application/json", headers=private)
        return Response(options.result(q.get("strategy"), q.get("period")), media_type="application/json", headers=private)

    def futures_get(request: Request, read, *args) -> Response:
        signed_in(request)
        extra = set(_single(request))
        if extra:
            raise bad("unknown_parameter", f"unknown parameter '{sorted(extra)[0]}'", sorted(extra)[0])
        return Response(read(*args), media_type="application/json", headers=private)

    @app.get("/api/options/futures")
    def options_futures(request: Request):
        return futures_get(request, futures.board)

    @app.get("/api/options/futures/closes")       # before {symbol}: the Trend view's closes
    def options_futures_closes(request: Request):
        return futures_get(request, futures.closes)

    @app.get("/api/options/futures/{symbol}")
    def options_futures_market(symbol: str, request: Request):
        return futures_get(request, futures.detail, symbol)

    @app.get("/api/options/futures/{symbol}/front")
    def options_futures_front(symbol: str, request: Request):
        return futures_get(request, futures.front, symbol)

    # -- paper trading: the API hands commands to the trader (a spool directory) and shows its snapshot. No keys here. ----
    def check_same_site(request: Request) -> None:
        """The Access cookie rides along on cross-site requests, so a state-changing one must come from this site: when the browser says
        where it came from, it must be our host."""
        origin = request.headers.get("origin")
        if origin:
            hosts = {request.headers.get("host"), request.headers.get("x-forwarded-host")} - {None}
            if urlparse(origin).netloc not in hosts:
                raise ApiError(403, "forbidden", "Cross-site request refused.")
        if request.headers.get("sec-fetch-site") == "cross-site":
            raise ApiError(403, "forbidden", "Cross-site request refused.")

    async def json_body(request: Request, max_body: int) -> object:
        """JSON body of a state-changing request. A POST must be application/json (a cross-site page cannot send that without a CORS
        preflight we never allow) and, when the browser says where it came from, from this site."""
        if (request.headers.get("content-type") or "").split(";")[0].strip().lower() != "application/json":
            raise ApiError(415, "unsupported_media_type", "Send application/json.")
        check_same_site(request)
        if (request.headers.get("content-length") or "0").isdigit() and int(request.headers["content-length"]) > max_body:
            raise bad("body_too_large", "the body is too large")
        raw = await request.body()
        if len(raw) > max_body:
            raise bad("body_too_large", "the body is too large")
        try:
            return json.loads(raw or b"{}")
        except ValueError:
            raise bad("invalid_body", "the body is not valid JSON") from None

    async def paper_body(request: Request) -> object:
        return await json_body(request, MAX_BODY)

    def paper_reply(res: dict) -> JSONResponse:
        status = res.get("status")
        if status == "accepted":
            return JSONResponse({"status": "accepted", "message": res.get("message"), **(res.get("result") or {})}, headers=private)
        if status == "refused":
            return JSONResponse({"error": {"code": "refused", "message": res.get("message", "refused")}}, status_code=422, headers=private)
        if status == "pending":
            return JSONResponse({"status": "pending", "message": res.get("message"), "command": res.get("id")}, status_code=202, headers=private)
        return JSONResponse({"error": {"code": "trader_error", "message": res.get("message", "the trader could not do that")}},
                            status_code=502, headers=private)

    @app.get("/api/options/paper")
    def paper_state(request: Request):
        signed_in(request)
        extra = set(_single(request))
        if extra:
            raise bad("unknown_parameter", f"unknown parameter '{sorted(extra)[0]}'", sorted(extra)[0])
        return JSONResponse(paper.state(), headers=private)

    @app.post("/api/options/paper/start")
    async def paper_start(request: Request):
        email = signed_in(request)
        body = await paper_body(request)
        cmd = parse_start(body, paper.live_state())
        return paper_reply(await run_in_threadpool(paper.submit, cmd, email))

    @app.post("/api/options/paper/stop")
    async def paper_stop(request: Request):
        email = signed_in(request)
        body = await paper_body(request)
        cmd = parse_stop(body, paper.live_state())
        return paper_reply(await run_in_threadpool(paper.submit, cmd, email))

    @app.post("/api/options/paper/reinit")
    async def paper_reinit(request: Request):
        email = signed_in(request)
        body = await paper_body(request)
        cmd = parse_reinit(body, paper.live_state())
        return paper_reply(await run_in_threadpool(paper.submit, cmd, email))

    # -- strategy composer: owner only, like the paper routes. Preview and templates need no worker; runs and saves do. ------------
    async def composer_body(request: Request) -> object:
        return await json_body(request, COMPOSER_MAX_BODY)

    @app.get("/api/options/templates")
    def composer_templates(request: Request):
        signed_in(request)
        if set(_single(request)):
            raise bad("unknown_parameter", "this route takes no parameters")
        return JSONResponse(comp.templates(), headers=private)

    @app.post("/api/options/preview")
    async def composer_preview(request: Request):
        signed_in(request)
        body = await composer_body(request)
        spec = body.get("spec") if isinstance(body, dict) and set(body) == {"spec"} else None
        if spec is None:
            raise bad("invalid_body", "the body must be {\"spec\": {...}}")
        return JSONResponse(await run_in_threadpool(comp.preview, spec), headers=private)

    @app.post("/api/options/run")
    async def composer_run(request: Request):
        signed_in(request)
        body = await composer_body(request)
        status, out = await run_in_threadpool(comp.start_run, body)
        return JSONResponse(out, status_code=status, headers=private)

    @app.get("/api/options/run/{job_id}")
    def composer_run_status(request: Request, job_id: str):
        signed_in(request)
        if set(_single(request)):
            raise bad("unknown_parameter", "this route takes no parameters")
        return JSONResponse(comp.get_run(job_id), headers=private)

    @app.get("/api/options/strategies")
    def composer_list(request: Request):
        signed_in(request)
        if set(_single(request)):
            raise bad("unknown_parameter", "this route takes no parameters")
        return JSONResponse(comp.listing(), headers=private)

    @app.post("/api/options/strategies")
    async def composer_save(request: Request):
        signed_in(request)
        body = await composer_body(request)
        status, out = await run_in_threadpool(comp.save, body)
        return JSONResponse(out, status_code=status, headers=private)

    @app.delete("/api/options/strategies/{sid}")
    def composer_delete(request: Request, sid: str):
        signed_in(request)
        check_same_site(request)
        return JSONResponse(comp.delete(sid), headers=private)

    return app
