"""Posting slots: a channel posts at fixed local times (e.g. 10:30, 14:00, 17:00) and a ready
video takes the next free one within `days_ahead` days."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any, Iterable
from zoneinfo import ZoneInfo


def parse_time(value: Any) -> time:
    """'10:30', '9:05' or the int YAML 1.1 makes of an unquoted 10:30 (sexagesimal: 630)."""
    if isinstance(value, bool):
        raise ValueError(f"bad slot time {value!r}")
    if isinstance(value, int):
        h, m = divmod(value, 60)
    else:
        try:
            h, m = (int(p) for p in str(value).strip().split(":"))
        except ValueError:
            raise ValueError(f"bad slot time {value!r}: use HH:MM") from None
    if not (0 <= h < 24 and 0 <= m < 60):
        raise ValueError(f"bad slot time {value!r}: use HH:MM")
    return time(h, m)


DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


def posts_on(day: date, conf: dict[str, Any]) -> bool:
    """Does the channel post on this (local) day? publish.days absent or empty: every day."""
    days = conf.get("days")
    if not days:
        return True
    return DAYS[day.weekday()] in {str(d).strip().lower()[:3] for d in days}


def _day_slots(day: date, times: Iterable[time], tz: ZoneInfo, conf: dict[str, Any] | None = None) -> list[datetime]:
    if conf is not None and not posts_on(day, conf):
        return []
    return [datetime.combine(day, t, tzinfo=tz) for t in times]


def candidate_slots(now: datetime, conf: dict[str, Any]) -> list[datetime]:
    """Slots after now + lead_minutes and at most days_ahead days from now, earliest first, on the
    days in publish.days only (absent: every day)."""
    tz = ZoneInfo(conf["timezone"])
    times = sorted(parse_time(t) for t in conf["slots"])
    start = now + timedelta(minutes=float(conf.get("lead_minutes", 15)))
    end = now + timedelta(days=float(conf.get("days_ahead", 7)))
    local = now.astimezone(tz).date()
    out: list[datetime] = []
    for d in range(int(conf.get("days_ahead", 7)) + 2):
        out += [s for s in _day_slots(local + timedelta(days=d), times, tz, conf) if start <= s <= end]
    return sorted(out)


def window_reopens(now: datetime, conf: dict[str, Any]) -> datetime:
    """When every slot in the window is taken: the moment the next slot beyond it enters the window."""
    tz = ZoneInfo(conf["timezone"])
    times = sorted(parse_time(t) for t in conf["slots"])
    days = float(conf.get("days_ahead", 7))
    end = now + timedelta(days=days)
    local = end.astimezone(tz).date()
    for d in range(9):                     # publish.days may skip up to six days in a row
        for s in _day_slots(local + timedelta(days=d), times, tz, conf):
            if s > end:
                return s - timedelta(days=days)
    return now + timedelta(hours=1)
