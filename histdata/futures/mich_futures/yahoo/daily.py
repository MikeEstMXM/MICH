"""The daily Yahoo update for the Yahoo group (`prices/split.py`): the latest bars of the contracts we already know are live, nothing else.

  1 refresh     for every market of the group, every live contract in the catalogue (status `found`, a bar within LIVE_SLACK_DAYS of the newest
                one): ask for the last DAILY_DAYS days only (never later than three days before our newest bar, so a pause leaves no hole). Each
                market's most active contract first, across all markets; then the rest, the stalest first. No contract is looked for, no history
                is fetched again: that is what made the old backup take 95 minutes.
  2 discover    now and then: for a few markets whose last look is DISCOVER_EVERY_DAYS old, ask for the contracts the market should have by the
                pattern of the year before (see `candidates`) and we do not hold yet. A new contract is fetched in full once.

Same gentleness as `python -m mich_futures.yahoo`: one request at a time, a pause, an honest User-Agent; after repeated 429 answers it stops and
what is saved stays. Never fatal for the nightly job (the caller catches everything). Saves the per-symbol files at once, the catalogue every
few symbols and the combined files at the end (`yahoo/store.py`); the verification file `markets.json` is the full run's, not touched here.
"""
from __future__ import annotations

import fcntl
import logging
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from .. import config
from ..definitions import HEADLINE_SYMBOLS
from . import contracts, markets
from .client import Client, RateLimited, YahooError
from .parse import NY
from .run import MISSING_RECHECK_DAYS, OUTAGE_BACKOFF, OUTAGE_ERRORS, Job, _parse_stamp, yahoo_dir
from .store import Store

log = logging.getLogger("mich_futures.yahoo")
DAILY_DAYS = 5               # how far back a daily request starts
REFRESH_HOURS = 16           # a contract fetched more recently than this is not asked again (a second run the same morning only finishes the first)
LIVE_SLACK_DAYS = 10         # a contract whose newest bar is more than this behind the newest bar of the group has expired or stopped
MAX_CALLS = 900              # one request per live contract (649 in the group on 2026-12-23) with room to grow; the budget below stops it first
BUDGET_S = 1320              # seconds the refresh may take (22 min: 651 live contracts at about 1.6 s each take 17); the scheduled unit has its own timeout
DISCOVER_EVERY_DAYS = 14
DISCOVER_MAX_CALLS = 60      # per run; the markets are looked at in turn, the one looked at longest ago first
CATALOGUE_KEY = "discovered"


def _today(now: datetime) -> date:
    return now.astimezone(NY).date()


def live_symbols(cat: dict, our: str, newest: str) -> list[tuple[str, dict]]:
    """(yahoo symbol, catalogue entry) of the contracts of `our` that are live: found, with bars, the newest within LIVE_SLACK_DAYS of `newest`."""
    cut = (date.fromisoformat(newest) - timedelta(days=LIVE_SLACK_DAYS)).isoformat()
    return [(sym, e) for sym, e in cat["symbols"].items()
            if e.get("our_symbol") == our and e.get("kind") == "contract" and e.get("status") == "found" and e.get("bars")
            and (e.get("last_date") or "") >= cut]


def plan(cat: dict, group: list[str], active: dict[str, str]) -> list[tuple[str, str]]:
    """[(our symbol, yahoo symbol)] in the order they are asked: every market's most active contract first, then the rest, the stalest first."""
    newest = max((e.get("last_date") or "" for e in cat["symbols"].values() if e.get("our_symbol") in group and e.get("kind") == "contract"), default="")
    if not newest:
        return []
    head = {s: i for i, s in enumerate(HEADLINE_SYMBOLS)}
    rows = []
    for our in group:
        if our not in markets.YAHOO:
            continue
        for sym, e in live_symbols(cat, our, newest):
            rows.append((e.get("expiry_month") != active.get(our), e.get("last_date") or "", head.get(our, len(head)), our, sym))
    rows.sort()
    return [(our, sym) for *_, our, sym in rows]


def candidates(cat: dict, our: str, now: datetime) -> list[str]:
    """Yahoo symbols worth asking for that the catalogue does not settle. A contract of year y in month m is expected when the market had
    one in month m of year y - 1 (the exchange lists the same months year after year; far years list fewer, and the horizon moves up as the
    near contracts expire): so from the year of the furthest contract we hold up to the year after it, the months of the year before that we
    do not hold. Never one found, gone or expired, never a month already past, never one found missing within MISSING_RECHECK_DAYS."""
    m = markets.YAHOO[our]
    seen = ("found", "gone", "expired")
    known: dict[int, set[int]] = {}
    for e in cat["symbols"].values():
        if e.get("our_symbol") == our and e.get("kind") == "contract" and e.get("status") in seen and e.get("expiry_month"):
            known.setdefault(int(e["expiry_month"][:4]), set()).add(int(e["expiry_month"][5:]))
    if not known:
        return []                       # nothing known yet: the full run (`python -m mich_futures.yahoo`) finds the first ones
    today = _today(now)
    this = today.strftime("%Y-%m")
    out = []
    for y in range(max(today.year, min(known) + 1), max(known) + 2):
        for mo in sorted(known.get(y - 1, ())):
            sym = contracts.yahoo_symbol(m.root, mo, y, m.suffix)
            if contracts.expiry_month(sym) < this:
                continue
            e = cat["symbols"].get(sym)
            if e and e.get("status") in seen:
                continue
            if e and e.get("status") == "missing":
                checked = _parse_stamp(e.get("checked_utc"))
                if checked and (now - checked) < timedelta(days=MISSING_RECHECK_DAYS):
                    continue
            out.append(sym)
    return out


def run(group: list[str], active: dict[str, str], root: Path | None = None, client: Client | None = None, now: datetime | None = None,
        max_calls: int = MAX_CALLS, budget_s: float = BUDGET_S, pause: float = 1.2, clock=time.monotonic, discover: bool = True) -> dict:
    """Returns {calls, contracts, markets, failed, stopped, discovered, new_contracts, seconds, warnings}. `failed`: markets with a request
    that failed (not a 404). `stopped`: why the refresh ended early, or None. `group`: our symbols; `active`: market -> contract month of
    its most active contract."""
    t0 = clock()
    root, now = root or yahoo_dir(), now or datetime.now(timezone.utc)
    sdir = config.status_dir()
    sdir.mkdir(parents=True, exist_ok=True)
    out = {"calls": 0, "contracts": 0, "markets": len(group), "failed": [], "stopped": None, "discovered": 0, "new_contracts": 0, "warnings": []}
    with open(sdir / "futures_yahoo.lock", "w") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            out["stopped"] = "another Yahoo futures run is going"
            return out
        store = Store(root)
        job = Job(store, client or Client(pause=pause, backoff=OUTAGE_BACKOFF), now, REFRESH_HOURS, max_calls, since_days=DAILY_DAYS)
        job.max_errors = OUTAGE_ERRORS
        failed: set[str] = set()
        try:
            for our, sym in plan(job.cat, group, active):
                if not job.budget_left():
                    out["stopped"] = f"call cap of {max_calls}"
                    break
                if clock() - t0 > budget_s:
                    out["stopped"] = f"time budget of {budget_s:.0f}s"
                    break
                if not job._due(sym, None):
                    continue
                out["contracts"] += 1
                if job.fetch(our, sym, markets.YAHOO[our].root) == "error":
                    failed.add(our)
            if discover and not out["stopped"]:
                _discover(job, group, _today(now), out, t0, budget_s, clock, max_calls)
        except RateLimited as e:
            out["stopped"] = f"rate limited ({e})"[:200]
        except YahooError as e:
            out["stopped"] = str(e)[:200]
        finally:
            job.flush()
            if job.client.calls:
                store.build_combined()                  # also after an unexpected error: the per-symbol files are already written
        out["calls"] = job.client.calls
        out["failed"] = sorted(failed)
        out["warnings"] = job.warnings[:5]
    out["seconds"] = round(clock() - t0, 1)
    return out


def _discover(job: Job, group: list[str], today: date, out: dict, t0: float, budget_s: float, clock, max_calls: int) -> None:
    seen = job.cat.setdefault(CATALOGUE_KEY, {})
    due = sorted((s for s in group if s in markets.YAHOO and seen.get(s, "") <= (today - timedelta(days=DISCOVER_EVERY_DAYS)).isoformat()),
                 key=lambda s: (seen.get(s, ""), s))
    start = job.client.calls
    for our in due:
        done = True
        for sym in candidates(job.cat, our, job.now):
            if job.client.calls - start >= DISCOVER_MAX_CALLS or not job.budget_left() or clock() - t0 > budget_s:
                done = False
                break
            if job.fetch(our, sym, markets.YAHOO[our].root) == "found":
                out["new_contracts"] += 1
        if not done:
            break
        seen[our] = today.isoformat()
        job.dirty = True
        out["discovered"] += 1
