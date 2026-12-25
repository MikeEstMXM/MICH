"""The nightly contract-price job: `uv run --frozen python -m mich_futures.prices` (from histdata/futures). Nothing is scheduled here.

Two sources split the markets (`split.py`): **Yahoo's group** (the markets where Yahoo carries the most active contract and every recent shared
close is identical) is updated from Yahoo each session; **FinzData's group** (the rest) from FinzData, whose free key allows about 120 calls a day.

  1 roots     FinzData's market list: which markets trade today (a root whose newest bar is old has ended). Kept in finzdata/roots.json.
  2 groups    which market is in which group, from the bars we hold (split.py); which contract of each is the most active
  3 yahoo     the main run only: the latest bars of the live contracts of the Yahoo group (yahoo/daily.py: no discovery walk, no full history)
  4 fetch     FinzData, one call per market, the last days only. In this order: the FinzData group, then Yahoo-group markets that did not get
              the session from Yahoo (a doubtful bar, Yahoo down), then Yahoo-group markets in rotation (agreement evidence, far expiries).
              A failed market is skipped, a rate limit stops the fetching; what arrived is published even if it is few
  5 merge     into finzdata/contract_bars.parquet (bars are never deleted; preliminary bars are replaced, final ones corrected)
  6 resolve   FinzData wins; Yahoo supplies what FinzData does not have where the two agree (resolve.py)
  7 build     board + one detail document per market, serialised in memory first (board.py); the nightly refresh of Yahoo's front-month series
  8 write     prices/front/<SYM>.json, prices/<version>/<SYM>.json, prices/audit.json, then prices/board.json LAST, then the status file
              (the finzdata store is written right after the merge: validated bars are kept even if a later step fails)

`--topup` (the hourly job between two nightly runs): no call while the status file holds a block; the market list is the stored one; the
markets not current (see `currency`: a market is current when EITHER source gave it the newest session) are asked first, then the Yahoo group
in rotation, at most TOPUP_CALLS of them, a single try each, stopping at the first 429; then the same merge, build and write. No Yahoo call.

Exit code 0 = outputs are current (state ok or warn), 1 = failed; a failed run leaves the last good files untouched.
A main run inside a FinzData block still takes Yahoo's bars and publishes (warn); it is only `Skipped` when it has no market list at all.
Only one run at a time (`futures_prices.lock`; a second exits 0 and says so). Re-running on the same data changes no file.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import logging
import logging.handlers
import math
import os
import re
import shutil
import sys
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pyarrow.parquet as pq

from .. import config
from ..atomic import write_bytes
from ..definitions import HEADLINE_SYMBOLS
from . import board as boardlib
from . import finz as finzlib
from . import resolve as resolvelib
from . import split as splitlib
from . import store as storelib

log = logging.getLogger("mich_futures.prices")
MAX_WARNINGS = 30
LIVE_DAYS = 10             # a vendor root whose newest bar is more than this behind the newest root has ended
MAX_FAILED_SHARE = 0.5     # more of the markets we asked failing than this share = the vendor is broken: a failed run (nothing is published)
MAX_ERROR_STREAK = 5       # this many markets in a row failing (not a rate limit): the vendor is down, stop
STALE_DAYS = 5
FETCH_BUDGET_S = 600       # the fetching stops after this long (the scheduled unit has its own timeout); what is missing keeps its last bars
MAIN_DEADLINE_S = 24 * 60  # a main run shapes its steps to end inside this (the wrapper's `timeout` was 25 min before the Yahoo update was added);
DEADLINE_ENV = "MICH_FUTURES_MAIN_DEADLINE_S"       # raise it, with the timeouts, to give Yahoo's refresh its full 22 minutes (histdata/futures/docs/topup-timer.md)
RESERVE_AFTER_DAILY_S = 360    # what the steps after Yahoo's daily update (FinzData's calls, the front series, the build) are allowed to need
RESERVE_AFTER_FRONT_S = 90
GAP_SESSIONS = 10          # missing sessions are looked for in the newest ten only
KEEP_VERSIONS = 3
FRONT_SCHEMA = 1
TOPUP_CALLS = 5            # the free key earns about this many calls an hour: an hourly top-up never asks for more
TOPUP_PER_DAY = 2          # a market is asked this often in one UTC day at most (the main run counts): one whose exchange was shut stays "not current"
CURRENT_KEYS = ("markets_live", "markets_current", "markets_not_current", "not_current_finz_only", "newest_session", "groups")
CARRY = ("last_date", "markets", "roots_fetched", "finz_blocked_until_utc")
REFETCH_DAYS = 7           # a night asks only for the last week of a market we already hold (the newest two sessions change; a full window is 30 days)
_VERSION_DIR = re.compile(r"^[0-9a-f]{16}$")


class Skipped(Exception):
    """A main run that cannot ask the vendor (a standing block, or a 429 on its first call): not a failure. Nothing is published and the
    last status block stays; only `note` is put into it. The message is the note."""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _read_json(path: Path) -> dict:
    try:
        d = json.loads(path.read_text())
    except (OSError, ValueError):
        return {}
    return d if isinstance(d, dict) else {}


def _dump(doc: dict) -> bytes:
    return (json.dumps(doc, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode()


def live_roots(roots: list[dict]) -> list[str]:
    """Markets that trade: newest bar within LIVE_DAYS of the newest root's."""
    dated = []
    for r in roots:
        try:
            dated.append((str(r["root"]), date.fromisoformat(str(r["last_date"])[:10])))
        except (KeyError, TypeError, ValueError):
            continue                                        # a listing without a root or a usable date is not a market we can fetch
    if not dated:
        return []
    newest = max(d for _, d in dated)
    return [root for root, d in dated if (newest - d).days <= LIVE_DAYS]


def _asked_today(tried: dict[str, dict], root: str, today: date) -> int:
    t = tried.get(root, {})
    return t.get("n", 1) if t.get("date") == today.isoformat() else 0


def _mark(tried: dict[str, dict], root: str, today: date, failed: bool, topup: bool) -> None:
    """Remember that this market was asked today. `n` (asks that day) is only written from the second one on."""
    n = _asked_today(tried, root, today) + 1 if topup else 1
    tried[root] = {"date": today.isoformat(), "failed": failed, **({"n": n} if n > 1 else {})}


def currency(newest: dict[str, str], universe: list[str]) -> tuple[list[str], list[str], str]:
    """(current, not current, newest session) from the stored bars alone. `newest`: market -> the newest bar date it will be shown with, from
    EITHER source (`board.headlines`: the date of its most active contract's last bar, FinzData's or a Yahoo bar that is used).
    A market is current when it holds a bar and its newest bar date is >= the newest bar date over ALL stored markets. So: a market
    never held (no bar) is not current; one that has ended is not in `universe` (the vendor's live list) and is neither; and when the
    first markets get a new session (from Yahoo or from FinzData) the others are not current until their bars arrive."""
    top = max(newest.values(), default="")
    cur = sorted(s for s in universe if newest.get(s) and newest[s] >= top)
    return cur, sorted(set(universe) - set(cur)), top


def start_for(newest: str | None) -> str | None:
    """From which day to ask for a market we already hold (None = its whole 30-day window)."""
    return (date.fromisoformat(newest) - timedelta(days=REFETCH_DAYS)).isoformat() if newest else None


def session_gaps(fresh_by_root: dict[str, list[dict]]) -> dict[str, list[str]]:
    """Per market: sessions most markets traded in the vendor window but this one has no bar for (a holiday of one exchange shows
    here too; that is information, not an error)."""
    dates_by = {r: {b["date"] for b in bars} for r, bars in fresh_by_root.items() if bars}
    if len(dates_by) < 5:
        return {}
    count: dict[str, int] = {}
    for ds in dates_by.values():
        for d in ds:
            count[d] = count.get(d, 0) + 1
    expected = {d for d, n in count.items() if n >= 0.3 * len(dates_by)}
    expected = set(sorted(expected)[-GAP_SESSIONS:])
    gaps = {}
    for r, ds in dates_by.items():
        first = min(ds)
        miss = sorted(d for d in expected if d > first and d not in ds)
        if miss:
            gaps[r] = miss
    return gaps


def main_deadline() -> float:
    """Seconds a main run may take, from the start of the price step (the environment can raise it; nonsense falls back)."""
    try:
        v = float(os.environ.get(DEADLINE_ENV, MAIN_DEADLINE_S))
    except ValueError:
        return float(MAIN_DEADLINE_S)
    return v if v > 0 else float(MAIN_DEADLINE_S)


def yahoo_daily(group: list[str], active: dict[str, str], budget_s: float | None = None) -> dict:
    """The daily update of the Yahoo group (yahoo/daily.py: gentle, the live contracts' latest bars only). Never raises."""
    from ..yahoo import daily as ydaily
    try:
        return ydaily.run(group, active, **({"budget_s": min(ydaily.BUDGET_S, budget_s)} if budget_s is not None else {}))
    except Exception as e:                                   # Yahoo must never break the nightly job
        return {"calls": 0, "error": f"{e.__class__.__name__}: {e}"[:200]}


def yahoo_front(symbols: list[str], budget_s: float | None = None) -> dict:
    """The nightly refresh of Yahoo's front-month series for these markets (yahoo/run.py refresh_front). Never raises."""
    from ..yahoo import run as yrun
    try:
        return yrun.refresh_front(only=symbols, **({"budget_s": min(yrun.FRONT_BUDGET_S, budget_s)} if budget_s is not None else {}))
    except Exception as e:                                   # the front series are a bonus: the job goes on with the ones it holds
        return {"calls": 0, "error": f"{e.__class__.__name__}: {e}"[:200]}


def load_front(yahoo_dir: Path, ystatus: dict[str, str]) -> dict[str, tuple[list[str], list[float]]]:
    """Market -> (dates ascending, closes) of Yahoo's front-month series: no `partial` bar (a frozen morning snapshot), one close per date,
    nothing for a market whose mapping is a `mismatch` (ESG: another level). Empty when Yahoo history was never saved."""
    try:
        rows = pq.read_table(yahoo_dir / "front_bars.parquet", columns=["our_symbol", "kind", "date", "close", "flag"]).to_pylist()
    except FileNotFoundError:
        return {}
    by: dict[str, dict[str, float]] = {}
    for r in rows:
        c = r["close"]
        if (r["kind"] != "front" or "partial" in (r["flag"] or "").split(",") or ystatus.get(r["our_symbol"]) == "mismatch"
                or c is None or not math.isfinite(c)):
            continue
        by.setdefault(r["our_symbol"], {})[r["date"]] = c
    return {s: (sorted(d), [d[x] for x in sorted(d)]) for s, d in by.items()}


def held_front(pdir: Path) -> dict[str, tuple[list[str], list[float]]]:
    """What prices/front/ holds now (used when Yahoo's own file cannot be read: the files served stay as they are)."""
    out = {}
    for p in (pdir / "front").glob("*.json"):
        d = _read_json(p)
        if d.get("dates") and len(d["dates"]) == len(d.get("close", ())):
            out[p.stem] = (d["dates"], d["close"])
    return out


def front_bytes(sym: str, dates: list[str], close: list[float]) -> bytes:
    return boardlib.dumps({"schema": FRONT_SCHEMA, "symbol": sym, "dates": dates, "close": close})


def yahoo_status(yahoo_dir: Path) -> dict[str, str]:
    """Our symbol -> the mapping check of its Yahoo root (confirmed|weak|mismatch|unchecked|no_data); {} when Yahoo history was never saved."""
    ver = _read_json(yahoo_dir / "markets.json").get("verification", {})
    return {s: v.get("status", "") for s, v in ver.items() if isinstance(v, dict)} if isinstance(ver, dict) else {}


def load_yahoo(yahoo_dir: Path) -> tuple[list[dict], dict[str, str]]:
    """(contract bars, our symbol -> mapping check status). Empty when Yahoo history was never saved."""
    try:
        rows = pq.read_table(yahoo_dir / "contract_bars.parquet").to_pylist()
    except (OSError, ValueError):
        rows = []
    return rows, yahoo_status(yahoo_dir)


def _note_currency(st: dict, live: list[str], cur: list[str], not_cur: list[str], top: str, groups: splitlib.Groups) -> None:
    """Into the status file: how many of the live markets hold the newest session (from either source), which do not (by name), and the
    split (`groups`: how many in each, and why a market is in FinzData's)."""
    reasons: dict[str, int] = {}
    for v in groups.verdicts.values():
        reasons[v.reason] = reasons.get(v.reason, 0) + 1
    st.update({"markets_live": len(live), "markets_current": len(cur), "markets_not_current": not_cur, "newest_session": top,
               "not_current_finz_only": [s for s in not_cur if groups.of(s) == splitlib.FINZ],
               "groups": {"yahoo": len(groups.yahoo), "finzdata": len(groups.finz), "reasons": dict(sorted(reasons.items()))}})


class Standing:
    """What we hold, resolved: the two groups, each market's most active contract, which markets are current and which Yahoo bars wait."""

    def __init__(self, res, groups, active, newest, cur, not_cur, top, withheld):
        self.res, self.groups, self.active, self.newest = res, groups, active, newest
        self.cur, self.not_cur, self.top, self.withheld = cur, not_cur, top, withheld


def standing(stored: dict, yrows: list[dict], ystatus: dict[str, str], live: list[str]) -> Standing:
    """Groups and currency from the bars held (no I/O). Pass one resolves with the Yahoo bars that look usable, to find each market's most
    active contract and decide the groups; pass two (only when a market's Yahoo bars disagree with FinzData's) stops those markets leading."""
    status = ystatus if yrows else None
    withheld = resolvelib.doubtful_newest(yrows)
    res = resolvelib.resolve(stored, yrows, status, hold=resolvelib.Hold(withheld=withheld))
    heads = boardlib.headlines(res)
    active = {sym: month for sym, (month, _) in heads.items() if month}
    from ..yahoo import markets as ymarkets
    groups = splitlib.decide(live, stored, yrows, ystatus, active, set(ymarkets.YAHOO))
    bad = groups.disagreeing()
    if bad:
        res = resolvelib.resolve(stored, yrows, status, hold=resolvelib.Hold(withheld=withheld, no_lead=bad))
        heads = boardlib.headlines(res)
    newest = {sym: d for sym, (_, d) in heads.items()}
    cur, not_cur, top = currency(newest, live)
    return Standing(res, groups, active, newest, cur, not_cur, top, withheld)


def _standing(st: dict, stored: dict, yrows: list[dict], ystatus: dict[str, str], live: list[str]) -> Standing:
    """`standing`, and if the Yahoo files turn out to be unusable (a broken file, rows of another shape) the same without them, with a warning:
    Yahoo history is a bonus, a broken file must never stop the FinzData prices."""
    try:
        return standing(stored, yrows, ystatus, live)
    except Exception as e:
        note = f"Yahoo history not used ({e.__class__.__name__}: {e})"[:200]
        if note not in st["warnings"]:
            st["warnings"].append(note)
        return standing(stored, [], {}, live)


def _read_yahoo(st: dict, ydir: Path) -> tuple[list[dict], dict[str, str]]:
    """(Yahoo contract bars, mapping checks); empty, with a warning, when the files cannot be read: Yahoo is a bonus, FinzData's prices go on."""
    try:
        return load_yahoo(ydir)
    except Exception as e:
        st["warnings"].append(f"Yahoo history not used ({e.__class__.__name__}: {e})"[:200])
        return [], {}


def _sentiment() -> dict | None:
    d = _read_json(config.out_dir() / "sentiment.json")
    return d if d.get("markets") else None


MAX_BLOCK_S = 24 * 3600
REVISED_SHARE = 0.02        # more than this share of the bars we already hold as final changing in one night is a glitch, not corrections
MIN_REVISIONS = 20


def _stamp(d: datetime) -> str:
    return d.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _blocked_until(seconds: int | None, now: datetime) -> str:
    return _stamp(now + timedelta(seconds=min(max(int(seconds or 3600), 1), MAX_BLOCK_S)))


def _still_blocked(value, now: datetime) -> str | None:
    """The block stamp if it is in the future; None if there is none, it has passed, or it is not a stamp we can read."""
    if not isinstance(value, str):
        return None
    try:
        until = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if until.tzinfo is None:
        until = until.replace(tzinfo=timezone.utc)
    return value if until > now else None


def _remember_block(status_path: Path, until: str) -> None:
    """Write the block into the status file the moment it is learned (a killed run must not forget it); touches nothing else."""
    d = _read_json(status_path)
    d["finz_blocked_until_utc"] = until
    status_path.parent.mkdir(parents=True, exist_ok=True)
    write_bytes(status_path, _dump(d))


def _merge_status(status_path: Path, keys: dict, drop: tuple = ()) -> None:
    """Put these keys into the status file, remove the `drop` keys, and touch nothing else (no change, no write)."""
    d = _read_json(status_path)
    d.update(keys)
    for k in drop:
        d.pop(k, None)
    write_bytes(status_path, _dump(d))


def _topup_client() -> finzlib.Client:
    return finzlib.Client(tries=1)         # the hourly top-up never asks twice: a 429 or an error is the answer


def run(today: date | None = None, dry_run: bool = False, make_client=None, daily=yahoo_daily, only: list[str] | None = None,
        use_backup: bool = True, budget_s: float = FETCH_BUDGET_S, clock=time.monotonic, now: datetime | None = None,
        topup: bool = False, front=yahoo_front) -> int:
    t0 = time.time()
    today = today or datetime.now(timezone.utc).date()
    make_client = make_client or (_topup_client if topup else finzlib.Client)
    fdir, pdir, sdir = config.finz_dir(), config.prices_dir(), config.status_dir()
    status_path = sdir / "futures_prices.json"
    sdir.mkdir(parents=True, exist_ok=True)               # a dry run takes the lock too: two callers on one key are a burst
    lock = open(sdir / "futures_prices.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("another futures price run is going; exiting")
        lock.close()
        return 0
    prev = _read_json(status_path)
    st = {"state": "ok", "warnings": [], "errors": [], "last_success_utc": prev.get("last_success_utc"),
          **{k: prev[k] for k in CARRY if k in prev}}
    try:
        if topup:
            blocked = _still_blocked(prev.get("finz_blocked_until_utc"), now or datetime.now(timezone.utc))
            if blocked:                                   # before anything else, and without a call (not even the market list)
                print(f"MICH futures prices top-up: blocked until {blocked}; no call")
                return 0
        quiet = False
        try:
            quiet = _job(st, today, dry_run, fdir, pdir, make_client, daily, only, use_backup, budget_s, clock, now, status_path, topup, front)
        except Skipped as e:                              # like a quiet top-up: exit 0, the last good status block and files stay
            note = f"main run skipped: {e}; last good data kept"
            if not dry_run:                               # not `finished_utc`: no run finished, so the watch's age check still sees the last real one
                _merge_status(status_path, {"note": f"{_now()} {note}"})
            line = f"MICH futures prices WARN: {note}"
            log.info(line)
            print(line)
            return 0
        except Exception as e:
            st["state"] = "failed"
            st["errors"].append(f"{e.__class__.__name__}: {e}")
        if quiet:                                         # a top-up with nothing to ask or nothing new: only the currency of the markets is noted
            if not dry_run:
                _merge_status(status_path, {k: st[k] for k in CURRENT_KEYS if k in st}, drop=("note",))      # a top-up that got this far ran: an old skip note is stale
            line = f"MICH futures prices top-up: {st.get('topup_note')}; calls={st.get('calls', 0)}"
            log.info(line)
            print(line)
            return 0
        if st["state"] != "failed":
            st["state"] = "warn" if st["warnings"] else "ok"
            st["last_success_utc"] = _now()
        st["warnings"] = st["warnings"][:MAX_WARNINGS]
        st["finished_utc"] = _now()
        st["duration_s"] = round(time.time() - t0, 1)
        if not dry_run:
            write_bytes(status_path, _dump(st))
        line = (f"MICH futures prices {st['state'].upper()}: last_date={st.get('last_date')} markets={st.get('markets')} "
                f"fetched={st.get('roots_fetched')}/{st.get('roots_targeted')} calls={st.get('calls')} new_bars={st.get('new_bars')} "
                f"warnings={len(st['warnings'])} errors={len(st['errors'])} in {st['duration_s']}s")
        log.info(line)
        print(line)
        for e in st["errors"]:
            print("  error:", e)
        return 1 if st["state"] == "failed" else 0
    finally:
        if lock:
            lock.close()


def _job(st: dict, today: date, dry_run: bool, fdir: Path, pdir: Path, make_client, daily, only, use_backup: bool, budget_s: float, clock,
         now_fixed: datetime | None, status_path: Path, topup: bool = False, front=None) -> bool:
    """Groups, Yahoo, fetch, merge, build, write. Returns True when a top-up had nothing to ask or got nothing new (nothing published)."""
    def now() -> datetime:
        return now_fixed or datetime.now(timezone.utc)

    def block(e: finzlib.FinzLimit) -> None:
        until = _blocked_until(e.retry_after, now())
        st["finz_blocked_until_utc"] = until
        _remember_block(status_path, until)

    deadline = time.monotonic() + main_deadline()

    def left(reserve: float) -> float:
        return max(30.0, deadline - time.monotonic() - reserve)         # at least half a minute: a step that gets none would only fail

    sentiment = _sentiment()
    held = [m["symbol"] for m in sentiment["markets"]] if sentiment else []
    blocked = _still_blocked(st.get("finz_blocked_until_utc"), now())     # a top-up never gets here with one (run() read the block first)
    st["finz_blocked_until_utc"] = blocked
    st["mode"] = "topup" if topup else "main"
    stored = storelib.load(fdir / "contract_bars.parquet")
    root_newest: dict[str, str] = {}
    for (sym, _, d) in stored:
        if d > root_newest.get(sym, ""):
            root_newest[sym] = d
    tried = {k: v for k, v in _read_json(fdir / "fetch_state.json").get("markets", {}).items() if isinstance(v, dict)}
    ydir = config.out_dir() / "yahoo"
    yrows, ystatus_all = _read_yahoo(st, ydir)
    # the market list: a top-up reads the one the last main run stored (asking for it again would cost one of the hour's calls); a main run
    # asks for it, and falls back to the stored one when FinzData will not answer (Yahoo's group is still worth publishing)
    stored_roots = [r for r in _read_json(fdir / "roots.json").get("roots", []) if isinstance(r, dict) and r.get("root")]
    client = None                         # the FinzData client of this run (its calls are counted); `can_ask` = it may be used for the markets
    can_ask = True
    vendor_down = ""                    # the vendor's error when it would not give the market list
    raw_roots = None
    if topup:
        if not stored_roots:
            st["topup_note"] = "no stored market list yet (the main run comes first)"
            return True
        roots = stored_roots
    else:
        if blocked:
            if not stored_roots:
                raise Skipped(f"FinzData blocked this key until {blocked} and no market list is stored yet; not calling it (a call during a block starts a new one)")
            st["warnings"].append(f"FinzData is blocked until {blocked}: no call to it (a call during a block starts a new one)")
            roots, can_ask = stored_roots, False
        else:
            client = make_client()
            try:
                raw_roots = client.roots()
            except finzlib.FinzLimit as e:
                block(e)
                if not stored_roots:
                    raise Skipped(f"FinzData rate limited the first call; blocked until {st['finz_blocked_until_utc']}") from e
                st["warnings"].append(f"FinzData rate limited the market list; blocked until {st['finz_blocked_until_utc']}: no more calls to it")
                roots, can_ask = stored_roots, False
            except finzlib.FinzError as e:                  # the vendor is down: Yahoo's group is still worth publishing, if there is a list to work from
                if not stored_roots:
                    raise
                st["warnings"].append(f"FinzData market list: {e}; no more calls to it tonight")
                roots, can_ask, vendor_down = stored_roots, False, str(e)
            else:
                roots = [r for r in raw_roots if isinstance(r, dict) and r.get("root")]
                if not roots:
                    raise finzlib.FinzError("FinzData lists no markets")
    live = live_roots(roots)
    sd = _standing(st, stored, yrows, ystatus_all, live)
    prev_markets = st.get("markets")
    unserved = sorted(s for s in held if s not in live)
    if unserved and not topup:
        st["warnings"].append("no live FinzData market for: " + ",".join(unserved))
    new_markets = sorted(set(live) - set(held)) if held else []
    if new_markets and not topup:
        st["warnings"].append("FinzData markets we did not hold, added: " + ",".join(new_markets))

    yahoo_calls = 0
    yahoo_trouble = False                 # the daily update stopped early (an outage, a rate limit): the front refresh would meet the same
    # yahoo: the group's latest bars (main run only: Yahoo's own pace is slow and every call to it is a request to an unofficial service)
    if not topup and daily and use_backup and not dry_run:
        group = [s for s in sd.groups.yahoo if not only or s in only]
        if group:
            info = daily(group, sd.active, **({"budget_s": left(RESERVE_AFTER_DAILY_S)} if daily is yahoo_daily else {}))
            st["yahoo_daily"] = {k: v for k, v in info.items() if k != "warnings"}
            if info.get("error") or info.get("stopped") or info.get("failed"):
                st["warnings"].append("Yahoo daily update: " + (info.get("error") or info.get("stopped") or "failed for " + ",".join(info["failed"][:10])) +
                                      "; those markets wait for FinzData")
            yahoo_calls = info.get("calls") or 0
            yahoo_trouble = bool(info.get("error") or info.get("stopped"))
            if yahoo_calls:
                yrows, ystatus_all = _read_yahoo(st, ydir)
                sd = _standing(st, stored, yrows, ystatus_all, live)

    # who is asked
    fin_only = sd.groups.finz
    if topup:
        today_s = today.isoformat()
        pool = [s for s in sd.not_cur if (not only or s in only) and _asked_today(tried, s, today) < TOPUP_PER_DAY]
        spare = [s for s in sd.cur if sd.groups.of(s) == splitlib.YAHOO and (not only or s in only) and _asked_today(tried, s, today) == 0]
        targets = splitlib.call_order(pool, sd.groups, root_newest, tried, today_s)[:TOPUP_CALLS]
        targets += splitlib.rotation(spare, root_newest, tried)[:TOPUP_CALLS - len(targets)]
        _note_currency(st, live, sd.cur, sd.not_cur, sd.top, sd.groups)
        if not targets:
            st["topup_note"] = (f"{len(sd.cur)} of {len(live)} markets are current ({sd.top}); nothing left to ask today" if sd.not_cur
                                else f"all {len(sd.cur)} markets are current ({sd.top}); every Yahoo-group market has been re-checked today")
            return True
        client = make_client()
    else:
        wanted = [s for s in live if not only or s in only]
        asked_first = [s for s in wanted if s in fin_only or s in sd.not_cur]          # FinzData's group even when current: it is how a new session is found
        targets = splitlib.call_order(asked_first, sd.groups, root_newest, tried)
        targets += splitlib.rotation([s for s in wanted if s not in asked_first], root_newest, tried)
        if not can_ask:
            targets = []                                                                 # blocked: Yahoo's bars are all there is tonight

    # fetch
    fresh_by_root: dict[str, list[dict]] = {}
    failed: list[str] = []
    not_fetched: list[str] = []
    streak = 0
    dropped_notes: list[str] = []
    t_fetch = clock()
    if not topup:
        budget_s = min(budget_s, left(RESERVE_AFTER_FRONT_S + 60))
    for i, root in enumerate(targets):
        if clock() - t_fetch > budget_s:
            not_fetched = targets[i:]
            st["warnings"].append(f"time budget of {budget_s}s used up after {i} markets; the rest keep their last bars")
            break
        try:
            raw = client.daily(root, start_for(root_newest.get(root)))
            _mark(tried, root, today, False, topup)
        except finzlib.FinzLimit as e:
            block(e)
            not_fetched = targets[i:]
            st["warnings"].append(f"rate limited after {i} markets ({e}); the rest keep their last bars")
            break
        except finzlib.FinzError as e:
            failed.append(root)
            _mark(tried, root, today, True, topup)
            streak += 1
            st["warnings"].append(f"{root}: {e}")
            if streak >= MAX_ERROR_STREAK:
                not_fetched = targets[i + 1:]
                st["warnings"].append(f"{MAX_ERROR_STREAK} markets failed in a row; stopped")
                break
            continue
        streak = 0
        bars, notes = finzlib.parse_rows(root, raw, today)
        dropped_notes.extend(notes)
        if bars:
            fresh_by_root[root] = bars
        else:
            failed.append(root)
            _mark(tried, root, today, True, topup)
    if dropped_notes:
        st["warnings"].append(f"{len(dropped_notes)} markets had rows left out: " + "; ".join(dropped_notes[:3]) + (" ..." if len(dropped_notes) > 3 else ""))
    fetched = len(fresh_by_root)
    if not dry_run and targets:           # bookkeeping only: which market was asked when, and whether it failed (so a failing one goes to the back)
        fdir.mkdir(parents=True, exist_ok=True)
        write_bytes(fdir / "fetch_state.json", _dump({"schema": 1, "markets": tried}))
    st.update({"roots_targeted": len(targets), "roots_fetched": fetched, "calls": client.calls if client else 0,
               "calls_remaining": client.remaining if client else None, "rows_fetched": sum(len(b) for b in fresh_by_root.values())})
    attempted = fetched + len(failed)
    if topup and not fetched and not failed:      # the first call was refused: the block is remembered, there is nothing to publish
        st["topup_note"] = "rate limited at once" if st.get("finz_blocked_until_utc") else "nothing came back"
        return True
    if vendor_down and not yahoo_calls:
        raise finzlib.FinzError(f"{vendor_down}; Yahoo brought nothing either; refusing to publish")
    if not topup and not fetched and not failed and st.get("finz_blocked_until_utc") and not yahoo_calls:
        # FinzData would not be asked and Yahoo brought nothing: nothing is new, nothing to publish, and it is not a failure
        if blocked:
            raise Skipped(f"FinzData blocked this key until {blocked}; not calling it (a call during a block starts a new one)")
        raise Skipped(f"FinzData rate limited the {'first call' if raw_roots is None else 'first market'}; blocked until {st['finz_blocked_until_utc']}")
    if attempted and (not fetched or len(failed) > MAX_FAILED_SHARE * attempted):   # a rate limit is not suspicious (what arrived is good); errors are
        if not (yahoo_calls and not topup):
            raise finzlib.FinzError(f"only {fetched} of {attempted} markets answered usably; refusing to publish")
        st["warnings"].append(f"FinzData: only {fetched} of {attempted} markets answered usably; nothing of it stored, Yahoo's group published")
        fresh_by_root, fetched = {}, 0
    fresh = [b for bars in fresh_by_root.values() for b in bars]
    merged, ms = stored, storelib.MergeStats()
    if fresh:
        behind_stored = sorted(r for r, bars in fresh_by_root.items() if r in root_newest and max(b["date"] for b in bars) < root_newest[r])
        if behind_stored and len(behind_stored) * 2 > fetched:
            raise finzlib.FinzError(f"the vendor's newest bars of {len(behind_stored)} of {fetched} markets are older than the ones we hold "
                                    f"({','.join(behind_stored[:5])}...); refusing")
        if behind_stored:
            st["warnings"].append("newest vendor bar older than ours for: " + ",".join(behind_stored[:10]))
        merged, ms = storelib.merge(stored, fresh)
        overlap = sum(1 for b in fresh if storelib.key_of(b) in stored)
        if ms.revised > max(MIN_REVISIONS, REVISED_SHARE * overlap):
            raise finzlib.FinzError(f"the vendor changed {ms.revised} of {overlap} bars we already hold as final; that looks like a glitch, nothing stored "
                                    f"(e.g. {'; '.join(ms.revisions[:3])})")
    st.update({"new_bars": ms.new, "replaced_bars": ms.replaced, "finalised_bars": ms.finalised, "revised_bars": ms.revised})
    if not stored and prev_markets:
        st["warnings"].append("the FinzData store was empty or missing; starting again with the vendor's last 30 days")
    changed: list[str] = []
    store_bytes = storelib.to_bytes(merged)
    if not dry_run:                       # validated bars are kept even if the build below fails: the vendor's window is only 30 days
        fdir.mkdir(parents=True, exist_ok=True)
        if write_bytes(fdir / "contract_bars.parquet", store_bytes):
            changed.append("finzdata/contract_bars.parquet")
        if raw_roots is not None and write_bytes(fdir / "roots.json", _dump({"schema": 1, "roots": sorted(roots, key=lambda r: r["root"])})):
            changed.append("finzdata/roots.json")                                  # a top-up, or a main run that could not ask, only read the list
    if ms.revised:
        st["warnings"].append(f"{ms.revised} final bars corrected by the vendor, e.g. " + "; ".join(ms.revisions[:3]))
    if ms.ignored:
        st["warnings"].append(f"{ms.ignored} preliminary answers ignored for bars we hold as final")
    per_day: dict[str, int] = {}
    for bars in fresh_by_root.values():
        for d in {b["date"] for b in bars}:
            per_day[d] = per_day.get(d, 0) + 1
    days = sorted(per_day)
    if len(days) > 1 and per_day[days[-1]] < 0.7 * per_day[days[-2]]:
        st["warnings"].append(f"newest session {days[-1]} has {per_day[days[-1]]} markets, {days[-2]} had {per_day[days[-2]]}")
    gaps = session_gaps(fresh_by_root)
    st["session_gaps"] = {k: v for k, v in sorted(gaps.items())[:20]}

    # what is held now, from both sources
    if fresh:
        sd = _standing(st, merged, yrows, ystatus_all, live)
    _note_currency(st, live, sd.cur, sd.not_cur, sd.top, sd.groups)
    st["behind"] = sd.not_cur
    st["yahoo_waiting"] = sorted({s for s, _ in sd.withheld if s in sd.groups.yahoo})       # Yahoo-group markets with a doubtful bar on their newest session

    # Yahoo's front-month series: refreshed here, before the build (the detail documents carry the last date); never fatal
    symbols = [s for s in held if not only or s in only]
    if front and symbols and use_backup and not dry_run and not topup and not yahoo_trouble:
        info = front(symbols, **({"budget_s": left(RESERVE_AFTER_FRONT_S)} if front is yahoo_front else {}))
        st["yahoo_front"] = {k: v for k, v in info.items() if k != "warnings"}
        if info.get("error") or info.get("stopped"):
            st["warnings"].append(f"Yahoo front series refresh stopped ({info.get('error') or info.get('stopped')}); the series held are used")

    # build
    res = sd.res
    try:
        series = load_front(ydir, ystatus_all)
    except Exception as e:                        # the files already served stay
        st["warnings"].append(f"Yahoo front series not read ({e.__class__.__name__}: {e})"[:200])
        series = held_front(pdir)
    out = boardlib.build(res, sentiment, {s: {"first": d[0], "last": d[-1]} for s, (d, _) in series.items() if d})
    if not out.board["markets"]:
        raise finzlib.FinzError("no market has a live contract; refusing to publish")
    board_bytes = boardlib.dumps(out.board)
    detail_bytes = {s: boardlib.dumps(d) for s, d in out.details.items()}
    front_docs = {s: front_bytes(s, *series[s]) for s in out.details if s in series and series[s][0]}
    version = out.board["version"]
    single = sorted(s for s in out.details if len(res.sources.get(s, ())) < 2)
    audit = {"schema": 1, "version": version, "conflict_count": res.conflict_count, "conflicts": res.conflicts,
             "yahoo_rejected": res.yahoo_rejected, "yahoo_markets_skipped": res.yahoo_markets_skipped, "duplicate_months": res.duplicate_months,
             "groups": sd.groups.summary(), "yahoo_waiting": st["yahoo_waiting"],
             "sources": {s: sorted(v) for s, v in sorted(res.sources.items()) if s in out.details},
             "no_live_contract": out.skipped, "ended": out.ended, "unserved": unserved}
    audit_bytes = _dump(audit)
    lag = (today - date.fromisoformat(out.board["as_of"])).days
    if lag > STALE_DAYS:
        st["warnings"].append(f"newest price is {out.board['as_of']}, {lag} days behind today")
    if res.conflict_count:
        st["warnings"].append(f"{res.conflict_count} closes differ between FinzData and Yahoo by more than {resolvelib.AGREE_REL:.1%} (FinzData used)")
    if res.duplicate_months:
        st["warnings"].append("more than one contract in a month: " + ", ".join(f"{d['symbol']} {d['expiry_month']} {'/'.join(d['codes'])}" for d in res.duplicate_months[:5]))
    if res.yahoo_rejected:
        st["warnings"].append(f"Yahoo history left out for {len(res.yahoo_rejected)} contracts that do not agree with FinzData or cannot be compared")
    if out.skipped:
        st["warnings"].append("no live contract: " + ",".join(out.skipped))
    if out.ended:
        st["warnings"].append("ended (not on the board): " + ",".join(out.ended))
    if not dry_run:
        vdir = pdir / version
        n_front = sum(write_bytes(pdir / "front" / f"{s}.json", b) for s, b in front_docs.items())      # before the board, like the details
        if n_front:
            changed.append(f"prices/front/ ({n_front} files)")
        n_new = sum(write_bytes(vdir / f"{s}.json", b) for s, b in detail_bytes.items())
        if n_new:
            changed.append(f"prices/{version}/ ({n_new} files)")
        if write_bytes(pdir / "audit.json", audit_bytes):
            changed.append("prices/audit.json")
        if write_bytes(pdir / "board.json", board_bytes):          # last: a reader never sees the board before its detail files
            changed.append("prices/board.json")
        for p in (pdir / "front").glob("*.json"):                  # a market that lost its series: the file goes after the board that said so
            if p.stem not in front_docs:
                p.unlink()
                changed.append(f"prices/front/{p.name} removed")
        _prune(pdir, keep=version)
    sizes = sorted(len(b) for b in detail_bytes.values())
    st.update({"last_date": out.board["as_of"], "markets": len(out.board["markets"]), "version": version, "files_changed": changed,
               "conflicts": res.conflict_count, "single_source": len(single), "dry_run": dry_run,
               "bytes": {"board": len(board_bytes), "detail_total": sum(sizes), "detail_largest": sizes[-1], "detail_median": sizes[len(sizes) // 2],
                         "store": len(store_bytes)}})
    return False


def _prune(pdir: Path, keep: str) -> None:
    """Keep the version just written and the newest KEEP_VERSIONS - 1 others (a reader may still hold the previous board)."""
    dirs = sorted((p for p in pdir.iterdir() if p.is_dir() and _VERSION_DIR.match(p.name)), key=lambda p: p.stat().st_mtime, reverse=True)
    keepers = {keep} | {p.name for p in dirs[:KEEP_VERSIONS]}
    for p in dirs:
        if p.name not in keepers:
            shutil.rmtree(p, ignore_errors=True)


def _iso_date(text: str) -> date:
    try:
        return date.fromisoformat(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a date (YYYY-MM-DD): {text}") from None


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="mich_futures.prices", description=__doc__.split("\n")[0])
    ap.add_argument("--dry-run", action="store_true", help="fetch and build, write nothing (no files, log or lock)")
    ap.add_argument("--today", type=_iso_date, help="pretend it is this date (YYYY-MM-DD)")
    ap.add_argument("--markets", help="comma-separated codes: fetch only these (the board is still built from everything stored)")
    ap.add_argument("--no-backup", action="store_true", help="never call Yahoo (no daily update of its group, no front-series refresh)")
    ap.add_argument("--topup", action="store_true", help=f"the hourly top-up: at most {TOPUP_CALLS} FinzData calls, none while blocked or when every market is current")
    a = ap.parse_args(argv)
    if not a.dry_run:
        logdir = config.out_dir() / "logs"
        logdir.mkdir(parents=True, exist_ok=True)
        h = logging.handlers.RotatingFileHandler(logdir / "futures_prices.log", maxBytes=1_000_000, backupCount=3)
        h.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        log.addHandler(h)
        log.setLevel(logging.INFO)
    only = [s.strip() for s in a.markets.split(",")] if a.markets else None
    return run(a.today, a.dry_run, only=only, use_backup=not a.no_backup, topup=a.topup)


if __name__ == "__main__":
    sys.exit(main())
