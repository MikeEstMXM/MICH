"""Fixed New York times on Alpaca's trading calendar.

decide  10:00 ET   the run that trades. 30 minutes after the open the opening auction is over and SPY option quotes are
                   two-sided and tight; it leaves 5.5 hours to retry before Alpaca's 15:30 ET expiry-day cut-off.
eod     close + 20 min   marks NAV (SPY and options have both closed; SPY options trade to 16:15), books the day's
                   activities, reconciles. On early-close days close is 13:00.
A decide run that did not trade (error, no data, blocked by a mismatch that may clear, refused by a coverage check) is retried every 15 minutes, 3 attempts, none after 15:00 ET. Holidays and weekends have
no calendar row, so nothing is scheduled. A day with no live book costs one account check and nothing else.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

from .alpaca import AlpacaClient
from .config import Settings

ET = ZoneInfo("America/New_York")
RETRY_STATUSES = {"error", "no_data", "open_orders", "aborted", "market_closed", "blocked", "refused", "done_stops_only"}


def _t(hhmm: str) -> time:
    h, m = hhmm.split(":")
    return time(int(h), int(m))


class Calendar:
    def __init__(self, client: AlpacaClient):
        self.client = client
        self._cache: dict[date, tuple[time, time] | None] = {}

    def session(self, day: date) -> tuple[time, time] | None:
        if day not in self._cache:
            rows = self.client.get_calendar(day.isoformat(), (day + timedelta(days=14)).isoformat())
            known = {date.fromisoformat(r["date"]): (_t(r["open"]), _t(r["close"])) for r in rows}
            for i in range(15):
                d = day + timedelta(days=i)
                self._cache[d] = known.get(d)
        return self._cache[day]

    def next_session(self, after: date) -> date | None:
        for i in range(1, 15):
            d = after + timedelta(days=i)
            if self.session(d):
                return d
        return None


class Schedule:
    def __init__(self, cfg: Settings, calendar: Calendar):
        self.cfg, self.cal = cfg, calendar

    def decide_time(self, day: date) -> datetime | None:
        if not self.cal.session(day):
            return None
        return datetime.combine(day, _t(self.cfg.decide_at), ET)

    def latest_decide(self, day: date) -> datetime:
        return datetime.combine(day, _t(self.cfg.latest_decide), ET)

    def eod_time(self, day: date) -> datetime | None:
        s = self.cal.session(day)
        if not s:
            return None
        return datetime.combine(day, s[1], ET) + timedelta(minutes=self.cfg.eod_after_close_min)

    def window_open(self, now: datetime) -> bool:
        """Immediate runs (a Start or Stop pressed during the day) only inside the decide window."""
        d = now.astimezone(ET).date()
        t = self.decide_time(d)
        return bool(t and t <= now <= self.latest_decide(d))

    def next_run(self, now: datetime) -> datetime | None:
        """The next scheduled decide time (for the page: 'next run')."""
        n = now.astimezone(ET)
        d = n.date()
        for i in range(0, 10):
            day = d + timedelta(days=i)
            t = self.decide_time(day)
            if t and t > now:
                return t
        return None
