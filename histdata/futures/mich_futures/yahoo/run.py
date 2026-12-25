"""Save Yahoo's futures history: `uv run --frozen python -m mich_futures.yahoo` (from histdata/futures). Nothing is scheduled here.

  per market we hold that Yahoo carries (markets.py):
    1 front     `ROOT=F` from its first bar: the front-month series, not roll-adjusted
    2 contracts every listed expiry (`ROOT<month><yy>.<EXCH>`), found by asking for each code (contracts.Discovery), full history
  (--verify-only skips both steps and only redoes what follows)
  then: verify the mapping against our own series (verify.py), rebuild the combined files, write markets.json and the status file.

Resumable: the catalogue (catalogue.json) records every symbol tried. A re-run skips what was fetched within --refresh-hours, never
asks again for a missing contract that has already expired, and asks again for a missing future one after 7 days (new listings).
Gentle: one request at a time with a pause; after repeated 429 answers it stops and leaves everything saved so far.
Exit code 0 = finished or stopped by --max-calls (state ok|warn|partial), 1 = failed or rate limited.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import logging
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pyarrow.parquet as pq

from .. import config
from ..atomic import write_bytes
from ..definitions import HEADLINE_SYMBOLS
from . import contracts, markets
from .client import Client, RateLimited, YahooError
from .parse import PARSE_ERRORS
from .parse import NY, parse_chart
from .store import Store
from . import verify as verifylib

log = logging.getLogger("mich_futures.yahoo")
MISSING_RECHECK_DAYS = 7
GONE_AFTER_DAYS = 14          # a found contract that answers 404 and has had no new bar for this long is gone for good
MAX_CONSECUTIVE_ERRORS = 5    # this many failing requests in a row (not 404s) and the run stops: Yahoo is blocking or down
SAVE_EVERY = 10
FRONT_DAYS = 10               # the nightly front refresh asks for this many days back (it must cover a long weekend plus a missed night or two)
FRONT_MAX_CALLS = 100         # one request per market that has a front series on Yahoo (86 are mapped, 71 have one; a missing one is asked again after 7 days)
FRONT_BUDGET_S = 900
OUTAGE_BACKOFF = (15, 45)     # the nightly jobs wait this long (seconds) after a failing request, not the full run's 30/90/240: a Yahoo that is down costs a minute per request
OUTAGE_ERRORS = 3             # and give up after this many failing requests in a row


def yahoo_dir() -> Path:
    return config.out_dir() / "yahoo"


def _now_utc() -> datetime:
    return datetime.now(timezone.utc)


def _stamp(now: datetime) -> str:
    return now.strftime("%Y-%m-%dT%H:%M:%SZ")


def held_symbols() -> list[str]:
    """The markets we hold: the symbols of sentiment.json (falls back to the symbols in bars.parquet)."""
    try:
        d = json.loads((config.out_dir() / "sentiment.json").read_text())
        return [m["symbol"] for m in d["markets"]]
    except (OSError, ValueError, KeyError):
        try:
            return sorted({r["symbol"] for r in pq.read_table(config.out_dir() / "bars.parquet", columns=["symbol"]).to_pylist()})
        except OSError:
            return list(markets.YAHOO)


def order(symbols: list[str]) -> list[str]:
    head = [s for s in HEADLINE_SYMBOLS if s in symbols]
    return head + [s for s in symbols if s not in head]


def v1_bars() -> dict[str, dict[str, tuple[float, float]]]:
    out: dict[str, dict[str, tuple[float, float]]] = {}
    try:
        t = pq.read_table(config.out_dir() / "bars.parquet", columns=["symbol", "date", "close", "g"])
    except OSError:
        return out
    for r in t.to_pylist():
        out.setdefault(r["symbol"], {})[r["date"]] = (r["close"], r["g"])
    return out


class Job:
    def __init__(self, store: Store, client: Client, now: datetime, refresh_hours: float, max_calls: int | None, back_years: int = 0,
                 since_days: int | None = None):
        self.store, self.client, self.now = store, client, now
        self.since_days = since_days          # a symbol we already hold is asked only for this many days back (None = its whole history)
        self.today = now.astimezone(NY).date()
        self.refresh = timedelta(hours=refresh_hours)
        self.max_calls = max_calls
        self.back_years = back_years
        self.cat = store.load_catalogue()
        self.since_save = 0
        self.stopped_early = False
        self.dirty = False
        self.errors = 0
        self.consecutive_errors = 0
        self.max_errors = MAX_CONSECUTIVE_ERRORS      # the nightly jobs lower it: a Yahoo that is down must not eat the night
        self.warnings: list[str] = []

    # ---- helpers
    def entry(self, symbol: str) -> dict:
        return self.cat["symbols"].get(symbol, {})

    def budget_left(self) -> bool:
        return self.max_calls is None or self.client.calls < self.max_calls

    def _due(self, symbol: str, expiry: str | None) -> bool:
        """Does this symbol need a request now?"""
        e = self.entry(symbol)
        if not e:
            return True
        checked = _parse_stamp(e.get("checked_utc"))
        age = (self.now - checked) if checked else None
        status = e.get("status")
        if status == "found":
            return age is None or age >= self.refresh
        if status in ("gone", "expired"):
            return False
        if status == "missing":
            if expiry and expiry < self.today.strftime("%Y-%m"):
                return False                     # expired and gone from Yahoo: nothing to wait for
            return age is None or age >= timedelta(days=MISSING_RECHECK_DAYS)
        return True                              # error: try again

    def _since(self, prev: dict) -> int:
        """Where a request starts (epoch seconds): 0 for the whole history, or `since_days` back for a symbol we hold, and never later than
        a few days before its newest bar, so a long pause between runs leaves no hole."""
        if not (self.since_days and prev.get("bars")):
            return 0
        start = self.now - timedelta(days=self.since_days)
        try:
            start = min(start, datetime.fromisoformat(prev["last_date"]).replace(tzinfo=timezone.utc) - timedelta(days=3))
        except (KeyError, TypeError, ValueError):
            pass
        return int(start.timestamp())

    def fetch(self, our: str, symbol: str, root: str) -> str:
        """Fetch one symbol, store its bars, update the catalogue. Returns found|missing|gone|error."""
        prev = self.entry(symbol)
        front = contracts.is_front(symbol)
        payload, parsed, status, err = None, None, "error", None
        try:
            since = self._since(prev)
            payload = self.client.chart(symbol, since, int(self.now.timestamp()) + 86400)
            if payload:
                parsed = parse_chart(payload, root, self.now)
            status = "found" if payload else self._after_404(symbol, prev, front)
        except (YahooError, *PARSE_ERRORS) as e:
            err = f"{symbol}: {e.__class__.__name__}: {e}"[:200]
            log.warning("%s", err)
        e = dict(prev)
        e.update({"our_symbol": our, "kind": "front" if front else "contract", "checked_utc": _stamp(self.now)})
        if not front:
            e["expiry_month"] = contracts.expiry_month(symbol)
        if status == "error":
            # an error never costs a symbol its earlier status; it is asked again on the next run
            e["status"] = prev.get("status") or "error"
            e["last_error"] = err
            self.errors += 1
            self.consecutive_errors += 1
            self.warnings.append(err or symbol)
            if prev.get("checked_utc"):
                e["checked_utc"] = prev["checked_utc"]
        else:
            e["status"] = status
            e.pop("last_error", None)
            self.consecutive_errors = 0
        if parsed is not None:
            rows, _ = self.store.save(our, symbol, parsed.bars)
            e.update({"fetched_utc": _stamp(self.now), "bars": len(rows), "first_date": rows[0]["date"] if rows else None,
                      "last_date": rows[-1]["date"] if rows else None, "dropped": parsed.dropped,
                      "flags": count_flags(rows), "name": parsed.meta.get("longName") or parsed.meta.get("shortName"),
                      "currency": parsed.meta.get("currency"), "exchange": parsed.meta.get("exchangeName"),
                      "first_trade_date": _first_trade(parsed.meta)})
        if e != prev:
            self.dirty = True
        self.cat["symbols"][symbol] = e
        self.since_save += 1
        if self.since_save >= SAVE_EVERY:
            self.flush()
        if self.consecutive_errors >= self.max_errors:
            raise YahooError(f"{self.consecutive_errors} failing requests in a row; stopping the run")
        return status

    def _after_404(self, symbol: str, prev: dict, front: bool) -> str:
        """What a 404 means. A front series never goes away; a contract that was found is gone once it has expired or has had no new
        bar for GONE_AFTER_DAYS; before that a lone 404 is treated as a blip (it stays found and is asked again)."""
        if prev.get("status") not in ("found", "gone"):
            return "missing"
        if prev.get("status") == "gone":
            return "gone"
        if front:
            return "found"
        last = prev.get("last_date")
        stale = last is not None and (self.today - date.fromisoformat(last)).days >= GONE_AFTER_DAYS
        expired = contracts.expiry_month(symbol) < self.today.strftime("%Y-%m")
        return "gone" if (stale or expired) else "found"

    def flush(self) -> None:
        if self.dirty:
            self.cat["updated_utc"] = _stamp(self.now)       # only when something changed: a run that learns nothing rewrites nothing
            self.dirty = False
        self.store.save_catalogue(self.cat)
        self.since_save = 0

    # ---- one market
    def market(self, our: str) -> None:
        m = markets.YAHOO[our]
        if m.front:
            sym = f"{m.root}=F"
            if self._due(sym, None):
                if not self.budget_left():
                    self.stopped_early = True
                    return
                self.fetch(our, sym, m.root)
        disc = contracts.Discovery(m.root, m.suffix, self.today, first_year=self.today.year - self.back_years)
        while (sym := disc.next_symbol()) is not None:
            expiry = contracts.expiry_month(sym)
            if self._due(sym, expiry):
                if not self.budget_left():
                    self.stopped_early = True
                    return
                status = self.fetch(our, sym, m.root)
                disc.report(status == "found")
            else:
                disc.report(self.entry(sym).get("status") in ("found", "gone", "expired"))
        self.flush()

    def front(self, our: str) -> bool:
        """The front series of one market only (no contracts). Returns True when a request was made."""
        sym = f"{markets.YAHOO[our].root}=F"
        if not self._due(sym, None):
            return False
        self.fetch(our, sym, markets.YAHOO[our].root)
        return True


def _parse_stamp(s: str | None) -> datetime | None:
    if not s:
        return None
    try:
        return datetime.strptime(s, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _first_trade(meta: dict) -> str | None:
    t = meta.get("firstTradeDate")
    return datetime.fromtimestamp(t, timezone.utc).strftime("%Y-%m-%d") if isinstance(t, (int, float)) else None


def count_flags(rows: list[dict]) -> dict[str, int]:
    out: dict[str, int] = {}
    for r in rows:
        for f in filter(None, r["flag"].split(",")):
            out[f] = out.get(f, 0) + 1
    return out


def summarise(cat: dict, held: list[str]) -> dict:
    """Per market: the front series and the contracts saved."""
    per: dict[str, dict] = {}
    for sym, e in cat["symbols"].items():
        our = e.get("our_symbol")
        if our not in held or e.get("status") not in ("found", "gone", "expired") or not e.get("bars"):
            continue
        p = per.setdefault(our, {"front": None, "contracts": []})
        item = {"symbol": sym, "first": e["first_date"], "last": e["last_date"], "bars": e["bars"], "flags": e.get("flags") or {}}
        if e["kind"] == "front":
            p["front"] = item
        else:
            item["expiry_month"] = e["expiry_month"]
            p["contracts"].append(item)
    for p in per.values():
        p["contracts"].sort(key=lambda c: c["expiry_month"])
    return per


def load_series(store: Store, cat: dict, our: str) -> tuple[dict[str, float] | None, dict[str, dict[str, float]]]:
    front, conts = None, {}
    for sym, e in cat["symbols"].items():
        if e.get("our_symbol") != our or not e.get("bars"):
            continue
        series = {r["date"]: r["close"] for r in store.load(sym)}
        if e["kind"] == "front":
            front = series
        else:
            conts[sym] = series
    return front, conts


def verify_all(store: Store, cat: dict, held: list[str]) -> dict:
    ours = v1_bars()
    out = {}
    for our in held:
        m = markets.YAHOO.get(our)
        if m is None:
            continue
        front, conts = load_series(store, cat, our)
        if not front and not conts:
            out[our] = {"root": m.root, "suffix": m.suffix, "status": "no_data"}
            continue
        a = verifylib.assess(our, front, conts, ours)
        a.update({"root": m.root, "suffix": m.suffix})
        out[our] = {k: (round(v, 4) if isinstance(v, float) else v) for k, v in a.items()}
    return out


def run(root: Path | None = None, only: list[str] | None = None, max_calls: int | None = None, refresh_hours: float = 20.0,
        pause: float = 1.2, client: Client | None = None, now: datetime | None = None, fetch: bool = True,
        back_years: int = 0) -> int:
    t0 = time.time()
    root = root or yahoo_dir()
    now = now or _now_utc()
    sdir = config.status_dir()
    sdir.mkdir(parents=True, exist_ok=True)
    lock = open(sdir / "futures_yahoo.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another Yahoo futures run is going; exiting")
        return 0
    store = Store(root)
    held = held_symbols()
    todo = [s for s in order(held) if s in markets.YAHOO and (not only or s in only)]
    job = Job(store, client or Client(pause=pause), now, refresh_hours, max_calls, back_years)
    state, errors = "ok", []
    try:
        for our in (todo if fetch else []):
            if not job.budget_left():
                job.stopped_early = True
                break
            log.info("%s", our)
            job.market(our)
            if job.stopped_early:
                break
    except (RateLimited, YahooError) as e:
        state, errors = "failed", [str(e)]
    except Exception as e:                                  # anything unexpected: say so in the status file, keep what is saved
        log.exception("unexpected failure")
        state, errors = "failed", [f"{e.__class__.__name__}: {e}"[:300]]
    finally:
        job.flush()
    if state != "failed":
        store.reflag_all()                    # flag rules may have changed since the files were written
    counts = store.build_combined()
    per = summarise(job.cat, held)
    ver = verify_all(store, job.cat, held)
    missing = sorted(s for s in held if s not in markets.YAHOO)
    doc = {"schema": 1, "markets": per, "verification": ver,
           "not_on_yahoo": {s: markets.NOT_ON_YAHOO.get(s, "no Yahoo root known") for s in missing}}
    write_bytes(root / "markets.json", (json.dumps(doc, indent=1, sort_keys=True) + "\n").encode())
    if job.stopped_early and state == "ok":
        state = "partial"
    elif job.errors and state == "ok":
        state = "warn"
        errors = job.warnings[:20]
    bad = sorted(s for s, v in ver.items() if v["status"] in ("mismatch", "weak"))
    status = {"state": state, "finished_utc": _stamp(_now_utc()), "markets_done": len(per), "markets_targeted": len(todo),
              "calls": job.client.calls, "rows": counts, "weak_or_mismatch": bad, "errors": errors,
              "duration_s": round(time.time() - t0, 1)}
    write_bytes(sdir / "futures_yahoo.json", (json.dumps(status, indent=1) + "\n").encode())
    print(json.dumps(status))
    return 1 if state == "failed" else 0


def refresh_front(only: list[str] | None = None, max_calls: int = FRONT_MAX_CALLS, budget_s: float = FRONT_BUDGET_S, root: Path | None = None,
                  client: Client | None = None, now: datetime | None = None, pause: float = 1.2, clock=time.monotonic) -> dict:
    """The nightly refresh of the front series only: the last FRONT_DAYS days of `ROOT=F` for each held market that has one, merged into
    what is stored (a bar is never lost), one request at a time. Stops at the call cap, the time budget, a rate limit (the client has
    already backed off) or a streak of failures; what was saved stays. Writes the per-symbol files, the catalogue and front_bars.parquet,
    nothing else (markets.json and the status file are the full run's). Returns {calls, markets, stopped, warnings}."""
    root, now = root or yahoo_dir(), now or _now_utc()
    sdir = config.status_dir()
    sdir.mkdir(parents=True, exist_ok=True)
    with open(sdir / "futures_yahoo.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return {"calls": 0, "markets": 0, "stopped": "another Yahoo futures run is going", "warnings": []}
        store = Store(root)
        job = Job(store, client or Client(pause=pause, backoff=OUTAGE_BACKOFF), now, 20.0, max_calls, since_days=FRONT_DAYS)
        job.max_errors = OUTAGE_ERRORS
        head = {s: i for i, s in enumerate(HEADLINE_SYMBOLS)}
        todo = [s for s in held_symbols() if s in markets.YAHOO and markets.YAHOO[s].front and (not only or s in only)]
        # the least recently checked first, so a night that stops early carries on where it stopped
        todo.sort(key=lambda s: (job.entry(f"{markets.YAHOO[s].root}=F").get("checked_utc") or "", head.get(s, len(head)), s))
        stopped, t0 = None, clock()
        try:
            for our in todo:
                if not job.budget_left():
                    stopped = f"call cap of {max_calls}"
                    break
                if clock() - t0 > budget_s:
                    stopped = f"time budget of {budget_s}s"
                    break
                job.front(our)
        except RateLimited as e:
            stopped = f"rate limited ({e})"[:200]
        except YahooError as e:
            stopped = str(e)[:200]
        finally:
            job.flush()
        if job.client.calls:
            store.build_combined()
    return {"calls": job.client.calls, "markets": len(todo), "stopped": stopped, "warnings": job.warnings[:5]}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mich_futures.yahoo", description=__doc__.split("\n")[0])
    ap.add_argument("--markets", help="comma-separated codes of ours (default: every held market Yahoo carries)")
    ap.add_argument("--max-calls", type=int, help="stop after this many requests (resume later)")
    ap.add_argument("--refresh-hours", type=float, default=20.0, help="skip a symbol fetched more recently than this")
    ap.add_argument("--back-years", type=int, default=0, help="also ask for contracts of this many earlier years (expired ones Yahoo may still hold)")
    ap.add_argument("--verify-only", action="store_true", help="no requests: rebuild the combined files, markets.json and the status from what is saved")
    ap.add_argument("--pause", type=float, default=1.2, help="seconds between requests")
    a = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(message)s", stream=sys.stderr)
    only = [s.strip() for s in a.markets.split(",")] if a.markets else None
    return run(only=only, max_calls=a.max_calls, refresh_hours=a.refresh_hours, pause=a.pause, fetch=not a.verify_only,
               back_years=a.back_years)
