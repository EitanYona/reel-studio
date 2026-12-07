"""Our own posting schedule (docs/plans/scheduler-build.md).

A finished video is *booked*: a `posts` row with a time (`scheduled`) or, for a channel set to
"Hold for me" (`publish.auto: false`), without one (`ready`). It stays ours until its publish job
hands it to the publisher `publish.handoff_minutes` before its time (`handed`). Until then the
`post` commands can move, book, unschedule or fill it; each change is one transaction with a row in
`changes` (who did it, before and after), which is the log and the Undo.

Everything here takes plain values and a connection, so the CLI, the dashboard and tests share it."""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.json import Jsonb

from studio import slots

CHANGEABLE = ("ready", "scheduled")
ACTORS = ("you", "claude", "auto")
MAX_DAYS = 60                        # a post can be moved this far ahead at most


class SchedulerError(Exception):
    """A change that can't be made. `candidates`: posts or times to choose from instead."""

    def __init__(self, message: str, hint: str = "", candidates: list[Any] | None = None):
        super().__init__(message)
        self.hint, self.candidates = hint, candidates or []


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def handoff(conf: dict[str, Any]) -> timedelta:
    return timedelta(minutes=float(conf.get("handoff_minutes", 10)))


def _tz(conf: dict[str, Any]) -> ZoneInfo:
    return ZoneInfo(conf.get("timezone") or "UTC")


def _snap(row: dict[str, Any]) -> dict[str, Any]:
    return {"status": row["status"], "slot_at": row["slot_at"].isoformat() if row.get("slot_at") else None}


def log_change(conn: psycopg.Connection, post_id: int, by: str, action: str,
               before: dict[str, Any] | None, after: dict[str, Any] | None) -> int:
    return conn.execute("insert into changes (by, post_id, action, before, after) values (%s, %s, %s, %s, %s)"
                        " returning id", (by, post_id, action, Jsonb(before) if before else None,
                                          Jsonb(after) if after else None)).fetchone()["id"]


def wake(conn: psycopg.Connection, story_id: int) -> None:
    """The story's waiting publish job looks again now (its post moved, was booked or unscheduled)."""
    conn.execute("update jobs set run_after = now() where story_id = %s and stage = 'publish'"
                 " and status = 'queued'", (story_id,))


# ---------- slots ----------

def taken(conn: psycopg.Connection, channel: str) -> set[datetime]:
    return {r["slot_at"] for r in conn.execute(
        "select slot_at from posts where channel = %s and slot_at is not null", (channel,))}


def free_slots(conn: psycopg.Connection, channel: str, conf: dict[str, Any], now: datetime | None = None,
               *, after: datetime | None = None, before: datetime | None = None,
               day: date | None = None, limit: int | None = None) -> list[datetime]:
    """The channel's posting times in its booking window (or on `day`) with nothing booked,
    earliest first. `after`/`before` bound them (a series episode stays between its neighbours)."""
    now = now or now_utc()
    tz = _tz(conf)
    if day is not None:
        lead = now + timedelta(minutes=float(conf.get("lead_minutes", 15)))
        cands = [s for s in (datetime.combine(day, t, tzinfo=tz) for t in
                             sorted(slots.parse_time(x) for x in conf["slots"])) if s >= lead]
    else:
        cands = slots.candidate_slots(now, conf)
    busy = taken(conn, channel)
    out = [s for s in cands if s not in busy and (after is None or s > after) and (before is None or s < before)]
    return out[:limit] if limit else out


def _episode_bounds(conn: psycopg.Connection, story: dict[str, Any]) -> tuple[datetime | None, datetime | None]:
    """A series episode posts after the previous episode and before the next one (when booked)."""
    if not story.get("series_id") or not story.get("episode"):
        return None, None
    rows = conn.execute(
        "select s.episode, p.slot_at from stories s join posts p on p.story_id = s.id"
        " where s.series_id = %s and s.episode in (%s, %s) and p.slot_at is not null",
        (story["series_id"], int(story["episode"]) - 1, int(story["episode"]) + 1)).fetchall()
    prev = next((r["slot_at"] for r in rows if r["episode"] == int(story["episode"]) - 1), None)
    nxt = next((r["slot_at"] for r in rows if r["episode"] == int(story["episode"]) + 1), None)
    return prev, nxt


def book(conn: psycopg.Connection, story: dict[str, Any], conf: dict[str, Any], provider: str,
         title: str | None = None, now: datetime | None = None) -> dict[str, Any] | None:
    """The story's post: the one it has, else a new one. `publish.auto: false` books it without a
    time (`ready`). Otherwise the next free slot (after the previous episode's, for a series).
    None when every slot in the window is taken (the caller waits)."""
    row = conn.execute("select * from posts where story_id = %s", (story["id"],)).fetchone()
    if row:
        return row
    if conf.get("auto", True) is False:
        row = conn.execute("insert into posts (story_id, channel, slot_at, provider, status, title)"
                           " values (%s, %s, null, %s, 'ready', %s) on conflict do nothing returning *",
                           (story["id"], story["channel"], provider, title)).fetchone()
        if row:
            log_change(conn, row["id"], "auto", "book", None, _snap(row))
        return row or conn.execute("select * from posts where story_id = %s", (story["id"],)).fetchone()
    after, _ = _episode_bounds(conn, story)
    for slot in free_slots(conn, story["channel"], conf, now, after=after):
        row = conn.execute("insert into posts (story_id, channel, slot_at, provider, status, title)"
                           " values (%s, %s, %s, %s, 'scheduled', %s) on conflict do nothing returning *",
                           (story["id"], story["channel"], slot, provider, title)).fetchone()
        if row:
            log_change(conn, row["id"], "auto", "book", None, _snap(row))
            return row
        if conn.execute("select 1 from posts where story_id = %s", (story["id"],)).fetchone():
            return conn.execute("select * from posts where story_id = %s", (story["id"],)).fetchone()
    return None


# ---------- finding a post, reading a time ----------

POST_COLS = ("p.id, p.story_id, p.channel, p.slot_at, p.status, p.provider, p.ref, p.posted_at,"
             " p.detail, p.updated_at, coalesce(p.title, s.topic) as title, s.topic, s.format,"
             " s.series_id, s.episode, s.status as story_status")


def get(conn: psycopg.Connection, post_id: int) -> dict[str, Any] | None:
    return conn.execute(f"select {POST_COLS} from posts p join stories s on s.id = p.story_id"
                        " where p.id = %s", (post_id,)).fetchone()


def get_story(conn: psycopg.Connection, story_id: int) -> dict[str, Any] | None:
    return conn.execute("select * from stories where id = %s", (story_id,)).fetchone()


def resolve(conn: psycopg.Connection, ref: str, channel: str | None = None) -> dict[str, Any]:
    """A post by id (`12`, `#12`), story id (`story:7`) or words of its title. One match or
    SchedulerError (with the matches as candidates when there are several)."""
    ref = str(ref).strip()
    m = re.fullmatch(r"#?(\d+)", ref)
    if m:
        row = get(conn, int(m.group(1)))
        if row is None:
            raise SchedulerError(f"no post {ref}", "./studio.sh post list shows them")
        return row
    m = re.fullmatch(r"story:(\d+)", ref)
    if m:
        row = conn.execute(f"select {POST_COLS} from posts p join stories s on s.id = p.story_id"
                           " where p.story_id = %s", (int(m.group(1)),)).fetchone()
        if row is None:
            raise SchedulerError(f"story {m.group(1)} has no post yet",
                                 "it is booked when its video is finished; a finished one that never got a post:"
                                 f" ./studio.sh post add {m.group(1)}")
        return row
    words = [w for w in re.split(r"\W+", ref.lower()) if w]
    if not words:
        raise SchedulerError("say which post: an id or words from its title")
    where = " and ".join(["lower(coalesce(p.title, s.topic)) like %s"] * len(words))
    params: list[Any] = [f"%{w}%" for w in words]
    if channel:
        where += " and p.channel = %s"
        params.append(channel)
    rows = conn.execute(f"select {POST_COLS} from posts p join stories s on s.id = p.story_id where {where}"
                        " order by (p.status in ('ready', 'scheduled')) desc, p.slot_at nulls first limit 20",
                        params).fetchall()
    live = [r for r in rows if r["status"] in CHANGEABLE]
    pick = live if len(live) >= 1 else rows
    if len(pick) == 1:
        return pick[0]
    if not pick:
        raise SchedulerError(f"no post matches {ref!r}", "./studio.sh post list shows them")
    raise SchedulerError(f"{len(pick)} posts match {ref!r}", "use the post id",
                         [summary(r) for r in pick])


DAY_NAMES = {name: i for i, names in enumerate(
    [("mon", "monday"), ("tue", "tues", "tuesday"), ("wed", "wednesday"), ("thu", "thur", "thurs", "thursday"),
     ("fri", "friday"), ("sat", "saturday"), ("sun", "sunday")]) for name in names}


def parse_when(text: str, conf: dict[str, Any], now: datetime | None = None) -> tuple[str, Any]:
    """`next` → ("next", None); a day without a time → ("day", date); a day and time →
    ("at", aware datetime, in the channel's time zone unless an offset is given).
    Days: YYYY-MM-DD, today, tomorrow, mon..sun (the next one, today included). Times: HH:MM.
    A bare time that has passed today means tomorrow."""
    now = now or now_utc()
    tz = _tz(conf)
    raw = " ".join(str(text).strip().split())
    t = raw.lower()
    if t in ("next", "next free", "asap"):
        return "next", None
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}[t ]\d{1,2}:\d{2}.*", t):
        try:
            dt = datetime.fromisoformat(raw.replace(" ", "T", 1))
        except ValueError:
            raise SchedulerError(f"can't read the time {text!r}") from None
        return "at", dt if dt.tzinfo else dt.replace(tzinfo=tz)
    m = re.fullmatch(r"(?:(?P<day>\d{4}-\d{2}-\d{2}|[a-z]+))?\s*(?:at\s*)?(?P<time>\d{1,2}:\d{2})?", t)
    if not m or not (m.group("day") or m.group("time")):
        raise SchedulerError(f"can't read the time {text!r}",
                             'use "2026-12-12 10:30", "sat 10:30", "tomorrow 14:00", "sat" or "next"')
    word, hhmm = m.group("day"), m.group("time")
    today = now.astimezone(tz).date()
    if word in (None, "today"):
        day = today
    elif word == "tomorrow":
        day = today + timedelta(days=1)
    elif re.fullmatch(r"\d{4}-\d{2}-\d{2}", word):
        try:
            day = date.fromisoformat(word)
        except ValueError:
            raise SchedulerError(f"can't read the date {word!r}") from None
    elif word in DAY_NAMES:
        day = today + timedelta(days=(DAY_NAMES[word] - today.weekday()) % 7)
    else:
        raise SchedulerError(f"can't read the day {word!r}", "a date (2026-12-12), today, tomorrow or mon..sun")
    if hhmm is None:
        return "day", day
    try:
        clock = slots.parse_time(hhmm)
    except ValueError as e:
        raise SchedulerError(str(e)) from None
    at = datetime.combine(day, clock, tzinfo=tz)
    if word is None and at <= now:
        at += timedelta(days=1)
    return "at", at


def summary(r: dict[str, Any], tz: ZoneInfo | None = None) -> dict[str, Any]:
    slot = r.get("slot_at")
    out = {"id": r["id"], "story_id": r["story_id"], "channel": r["channel"], "title": r.get("title"),
           "status": r["status"], "slot_at": slot.isoformat() if slot else None}
    if slot and tz:
        out["local"] = slot.astimezone(tz).strftime("%a %d %b %H:%M")
    if r.get("episode"):
        out["episode"] = r["episode"]
    return out


# ---------- changes ----------

def _need_changeable(row: dict[str, Any]) -> None:
    if row["status"] == "handed":
        raise SchedulerError(f"post {row['id']} ({row['title']}) was already handed to the publisher",
                             "change it on the platform now")
    if row["status"] not in CHANGEABLE:
        raise SchedulerError(f"post {row['id']} is {row['status']} and can't be changed")


# ---------- a handed post a platform still holds (Direct Connect) ----------

Resync = Callable[[dict[str, Any], datetime], dict[str, Any]]


def held(conn: psycopg.Connection, row: dict[str, Any], now: datetime | None = None) -> list[str]:
    """The platforms that still hold a handed `direct` post for its time (YouTube publishAt, a
    scheduled Facebook Reel): the post can still move there. [] for every other post."""
    if row["status"] != "handed" or row.get("provider") != "direct" or not row.get("slot_at"):
        return []
    if row["slot_at"] <= (now or now_utc()):
        return []
    if conn.execute("select to_regclass('post_targets') as t").fetchone()["t"] is None:
        return []
    return [r["platform"] for r in conn.execute(
        "select platform from post_targets where post_id = %s and ((status = 'scheduled'"
        " and settings->>'publish_at' is not null) or (status = 'queued' and remote_id is null))"
        " order by id", (row["id"],))]   # not uploaded yet: it goes at the post's time (2026-12-07)


def _need_movable(conn: psycopg.Connection, row: dict[str, Any], now: datetime) -> list[str]:
    """[] for a post that is still ours; the platforms holding it for a handed one that can follow;
    else SchedulerError saying why it can't change."""
    if row["status"] != "handed":
        _need_changeable(row)
        return []
    plats = held(conn, row, now)
    if plats:
        return plats
    if row.get("provider") == "direct":
        raise SchedulerError(f"post {row['id']} ({row['title']}) was already handed to the platforms and"
                             " none of them holds it for a time any more (it is out, or on its way)",
                             "change or delete it on the platform")
    _need_changeable(row)
    return []


def _resync_handed(conn: psycopg.Connection, row: dict[str, Any], at: datetime, plats: list[str], by: str,
                   action: str, dry_run: bool, resync: Resync | None) -> dict[str, Any]:
    """Ask the platforms holding a handed post for the new time first; the post's time here
    changes only when at least one of them took it. A platform that refused is a warning."""
    names = ", ".join(plats)
    if dry_run:
        res = _apply(conn, row, "handed", at, by, action, True)
        res["platforms"] = plats
        res["warnings"] = [f"{names} already hold{'s' if len(plats) == 1 else ''} this post: they are asked "
                           "for the new time"]
        return res
    if resync is None:
        raise SchedulerError(f"post {row['id']} was handed to {names}, and this command can't reach the publisher",
                             "run it with ./studio.sh, where the publisher's accounts are")
    out = resync(row, at)
    changed, kept = out.get("changed") or [], out.get("kept") or []
    if not changed:
        why = "; ".join(f"{k['platform']}: {k['reason']}" for k in kept) or "no platform answered"
        raise SchedulerError(f"post {row['id']} was not changed: {why}",
                             "its time here stays as it was; change it on the platform")
    res = _apply(conn, row, "handed", at, by, action, False)
    res["platforms"] = [c["platform"] for c in changed]
    res["synced"] = changed
    if kept:
        res["warnings"] = [f"{k['platform']} kept the old time: {k['reason']}" for k in kept]
        res["kept"] = kept
    return res


def _target(conn: psycopg.Connection, row: dict[str, Any], conf: dict[str, Any], when: str,
            now: datetime) -> tuple[datetime, list[str]]:
    """The new time for a post, checked: free, ahead, inside the episode order."""
    warnings: list[str] = []
    after, before = _episode_bounds(conn, row)
    kind, value = parse_when(when, conf, now)
    tz = _tz(conf)
    if kind == "next":
        free = free_slots(conn, row["channel"], conf, now, after=after, before=before, limit=1)
        if not free:
            raise SchedulerError("no free posting time in the booking window",
                                 "give a time with --to, or add posting times to the channel")
        return free[0], warnings
    if kind == "day":
        free = free_slots(conn, row["channel"], conf, now, day=value, after=after, before=before)
        if not free:
            raise SchedulerError(f"{row['channel']} has no free posting time on {value:%a %d %b}",
                                 "pick another day or give a time",
                                 [s.isoformat() for s in free_slots(conn, row["channel"], conf, now,
                                                                    after=after, before=before, limit=3)])
        return free[0], warnings
    at: datetime = value
    lead = now + timedelta(minutes=float(conf.get("lead_minutes", 15)))
    if at < lead:
        raise SchedulerError(f"{at.astimezone(tz):%a %d %b %H:%M} is too soon or has passed",
                             f"pick a time at least {int(float(conf.get('lead_minutes', 15)))} minutes ahead")
    if at > now + timedelta(days=MAX_DAYS):
        raise SchedulerError(f"that is more than {MAX_DAYS} days ahead")
    if after and at <= after:
        raise SchedulerError(f"episode {row['episode']} can't go out before episode {row['episode'] - 1}"
                             f" ({after.astimezone(tz):%a %d %b %H:%M})", "pick a later time")
    if before and at >= before:
        raise SchedulerError(f"episode {row['episode']} can't go out after episode {row['episode'] + 1}"
                             f" ({before.astimezone(tz):%a %d %b %H:%M})", "move that one first")
    clash = conn.execute(f"select {POST_COLS} from posts p join stories s on s.id = p.story_id"
                         " where p.channel = %s and p.slot_at = %s and p.id <> %s",
                         (row["channel"], at, row["id"])).fetchone()
    if clash:
        raise SchedulerError(f"{at.astimezone(tz):%a %d %b %H:%M} is taken by post {clash['id']} ({clash['title']})",
                             "pick one of the free times",
                             [s.isoformat() for s in free_slots(conn, row["channel"], conf, now,
                                                                after=after, before=before, limit=3)])
    if at.astimezone(tz).time().replace(second=0, microsecond=0) not in {slots.parse_time(x) for x in conf["slots"]}:
        warnings.append(f"{at.astimezone(tz):%H:%M} is not one of {row['channel']}'s posting times")
    return at, warnings


def _apply(conn: psycopg.Connection, row: dict[str, Any], status: str, slot: datetime | None,
           by: str, action: str, dry_run: bool) -> dict[str, Any]:
    before = _snap(row)
    after = {"status": status, "slot_at": slot.isoformat() if slot else None}
    if dry_run:
        return {"post": row["id"], "title": row["title"], "before": before, "after": after, "dry_run": True}
    with conn.transaction():
        cur = conn.execute("update posts set status = %s, slot_at = %s, updated_at = now()"
                           " where id = %s and status = %s and slot_at is not distinct from %s returning id",
                           (status, slot, row["id"], row["status"], row["slot_at"])).fetchone()
        if cur is None:
            raise SchedulerError(f"post {row['id']} changed while this ran", "look again: ./studio.sh post show")
        change = log_change(conn, row["id"], by, action, before, after)
        wake(conn, row["story_id"])
    return {"post": row["id"], "title": row["title"], "before": before, "after": after, "change": change}


def _check_by(by: str) -> None:
    if by not in ACTORS:
        raise SchedulerError(f"--by must be one of {', '.join(ACTORS)}")


def move(conn: psycopg.Connection, row: dict[str, Any], conf: dict[str, Any], when: str, *,
         by: str = "you", dry_run: bool = False, now: datetime | None = None,
         resync: Resync | None = None) -> dict[str, Any]:
    """Give a ready or scheduled post a new time (a `ready` one becomes `scheduled`). A handed
    post that a platform still holds for its time (held()) moves there too, through `resync`."""
    _check_by(by)
    now = now or now_utc()
    plats = _need_movable(conn, row, now)
    at, warnings = _target(conn, row, conf, when, now)
    if row["slot_at"] == at and row["status"] in ("scheduled", "handed"):
        return {"post": row["id"], "title": row["title"], "unchanged": True, "after": _snap(row)}
    try:
        if plats:
            res = _resync_handed(conn, row, at, plats, by, "move", dry_run, resync)
        else:
            res = _apply(conn, row, "scheduled", at, by, "move" if row["status"] == "scheduled" else "book", dry_run)
    except psycopg.errors.UniqueViolation:
        raise SchedulerError("that time was just taken", "try again") from None
    res["local"] = at.astimezone(_tz(conf)).strftime("%a %d %b %H:%M")
    if warnings:
        res["warnings"] = warnings + res.get("warnings", [])
    return res


def unschedule(conn: psycopg.Connection, row: dict[str, Any], *, by: str = "you",
               dry_run: bool = False) -> dict[str, Any]:
    """Back to Ready, without a time. The video is kept."""
    _check_by(by)
    _need_changeable(row)
    if row["status"] == "ready":
        return {"post": row["id"], "title": row["title"], "unchanged": True, "after": _snap(row)}
    return _apply(conn, row, "ready", None, by, "unschedule", dry_run)


def _soon(conn: psycopg.Connection, row: dict[str, Any], now: datetime) -> datetime:
    """A minute from now, or the first free minute after it in the channel."""
    at = now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    while conn.execute("select 1 from posts where channel = %s and slot_at = %s and id <> %s",
                       (row["channel"], at, row["id"])).fetchone():
        at += timedelta(minutes=1)
    return at


def post_now(conn: psycopg.Connection, row: dict[str, Any], *, by: str = "you",
             dry_run: bool = False, now: datetime | None = None, resync: Resync | None = None) -> dict[str, Any]:
    """Hand the post to the publisher at once: its time becomes a minute from now. A handed post
    that a platform still holds for later (held()) is made public there now, through `resync`."""
    _check_by(by)
    now = now or now_utc()
    plats = _need_movable(conn, row, now)
    at = _soon(conn, row, now)
    if plats:
        return _resync_handed(conn, row, at, plats, by, "now", dry_run, resync)
    return _apply(conn, row, "scheduled", at, by, "now", dry_run)


def add(conn: psycopg.Connection, story: dict[str, Any], conf: dict[str, Any], provider: str, when: str = "next", *,
        title: str | None = None, by: str = "you", dry_run: bool = False,
        now: datetime | None = None) -> dict[str, Any]:
    """A post for a finished video that never got one: a preview (look test) or a story whose
    publish stage ran with no publisher or no platforms (its publish artifact says posted: false).
    `when`: "now" (a minute from now) or anything move() takes. One transaction: the story stops
    being a preview (meta.was_preview), the posted:false artifact goes, the post is booked
    (`scheduled`, logged as a book) and the story goes back to its publish stage. The caller then
    runs pipeline.advance, which queues the publish job."""
    _check_by(by)
    now = now or now_utc()
    sid = story["id"]
    have = conn.execute("select id, status from posts where story_id = %s", (sid,)).fetchone()
    if have:
        raise SchedulerError(f"story {sid} already has post {have['id']} ({have['status']})",
                             f"./studio.sh post move {have['id']} --to WHEN")
    if story["status"] == "active":
        raise SchedulerError(f"story {sid} is still being made",
                             "post it once the test is finished" if (story.get("meta") or {}).get("preview")
                             else "it is booked by itself when its video is finished")
    if story["status"] != "done":
        raise SchedulerError(f"story {sid} is {story['status']}, not finished",
                             f"./studio.sh story retry {sid} first")
    if not conn.execute("select 1 from artifacts where story_id = %s and files ? 'final.mp4'", (sid,)).fetchone():
        raise SchedulerError(f"story {sid} has no finished video")
    if conn.execute("select 1 from artifacts where story_id = %s and (meta->>'posted')::boolean", (sid,)).fetchone():
        raise SchedulerError(f"story {sid} was already posted")
    if not conf.get("platforms"):
        raise SchedulerError(f"channel {story['channel']} posts nowhere (no platforms in publish:)",
                             f"connect one first: ./studio.sh account assign ... or ./studio.sh channel show {story['channel']}")
    if not conf.get("slots") and str(when).strip().lower() != "now":
        raise SchedulerError(f"channel {story['channel']} has no posting times (publish.slots)", 'use --to now')
    row = {"id": -1, "story_id": sid, "channel": story["channel"], "title": title or story["topic"],
           "status": "ready", "slot_at": None, "series_id": story.get("series_id"), "episode": story.get("episode")}
    warnings: list[str] = []
    if str(when).strip().lower() == "now":
        at = _soon(conn, row, now)
    else:
        at, warnings = _target(conn, row, conf, when, now)
    meta = dict(story.get("meta") or {})
    preview = bool(meta.get("preview"))
    if preview:
        warnings.append("a look test" + (f" cut to about {meta['preview_seconds']:g} s" if meta.get("preview_seconds")
                                         else "") + ": it is posted as it is")
    after = {"status": "scheduled", "slot_at": at.isoformat()}
    res: dict[str, Any] = {"story": sid, "title": row["title"], "before": None, "after": after,
                           "was_preview": preview, "local": at.astimezone(_tz(conf)).strftime("%a %d %b %H:%M")}
    if warnings:
        res["warnings"] = warnings
    if dry_run:
        return {**res, "dry_run": True}
    if preview:
        meta.pop("preview", None)
        meta["was_preview"] = True
    try:
        with conn.transaction():
            conn.execute("update stories set meta = %s, status = 'active', stage = 'publish',"
                         " note = 'posting: booked by post add', updated_at = now() where id = %s",
                         (Jsonb(meta), sid))
            conn.execute("delete from artifacts where story_id = %s and (meta->>'posted')::boolean is false", (sid,))
            post = conn.execute("insert into posts (story_id, channel, slot_at, provider, status, title)"
                                " values (%s, %s, %s, %s, 'scheduled', %s) returning *",
                                (sid, story["channel"], at, provider, title)).fetchone()
            change = log_change(conn, post["id"], by, "book", None, _snap(post))
    except psycopg.errors.UniqueViolation:
        raise SchedulerError("that time was just taken, or the story got a post meanwhile", "try again") from None
    return {**res, "post": post["id"], "change": change}


def fill(conn: psycopg.Connection, rows: list[dict[str, Any]], confs: dict[str, dict[str, Any]], *,
         by: str = "you", dry_run: bool = False, now: datetime | None = None) -> dict[str, Any]:
    """Every ready post into the next free time of its channel, oldest first."""
    _check_by(by)
    now = now or now_utc()
    done, left = [], []
    planned: dict[str, set[datetime]] = {}
    for row in rows:
        conf = confs[row["id"]]
        after, before = _episode_bounds(conn, row)
        free = [s for s in free_slots(conn, row["channel"], conf, now, after=after, before=before)
                if s not in planned.setdefault(row["channel"], set())]
        if not free:
            left.append(summary(row))
            continue
        planned[row["channel"]].add(free[0])
        res = _apply(conn, row, "scheduled", free[0], by, "book", dry_run)
        res["local"] = free[0].astimezone(_tz(conf)).strftime("%a %d %b %H:%M")
        done.append(res)
    return {"booked": done, "no_time": left}


def undo(conn: psycopg.Connection, change_id: int, *, by: str = "you", dry_run: bool = False,
         resync: Resync | None = None) -> dict[str, Any]:
    """Put a post back where `change_id` found it, if nothing changed it since."""
    _check_by(by)
    ch = conn.execute("select * from changes where id = %s", (change_id,)).fetchone()
    if ch is None:
        raise SchedulerError(f"no change {change_id}", "./studio.sh post changes lists them")
    if ch["undone"]:
        raise SchedulerError(f"change {change_id} was already undone")
    if ch["action"] == "swap":
        raise SchedulerError(f"change {change_id} was a swap", "swap the two posts again: ./studio.sh post swap A B")
    if ch["action"] == "retry":
        raise SchedulerError(f"change {change_id} sent a failed post again and can't be undone",
                             "move or unschedule the post instead")
    if not ch["before"] or ch["post_id"] is None:
        raise SchedulerError(f"change {change_id} can't be undone (it created the post)",
                             "unschedule the post instead")
    row = get(conn, ch["post_id"])
    if row is None:
        raise SchedulerError("that post no longer exists")
    plats = _need_movable(conn, row, now_utc())
    if _snap(row) != ch["after"]:
        raise SchedulerError(f"post {row['id']} changed again after change {change_id}",
                             "undo the later change first (./studio.sh post changes)")
    b = ch["before"]
    slot = datetime.fromisoformat(b["slot_at"]) if b.get("slot_at") else None
    if slot and slot < now_utc():
        raise SchedulerError("the old time has passed", "move the post to a new time instead")
    if slot and conn.execute("select 1 from posts where channel = %s and slot_at = %s and id <> %s",
                             (row["channel"], slot, row["id"])).fetchone():
        raise SchedulerError("the old time is taken by another post now")
    if plats:
        if not slot or b["status"] != "handed":
            raise SchedulerError(f"change {change_id} can't be undone: the post was handed to {', '.join(plats)} since",
                                 "move the post instead")
        res = _resync_handed(conn, row, slot, plats, by, "undo", dry_run, resync)
    else:
        res = _apply(conn, row, b["status"], slot, by, "undo", dry_run)
    if not dry_run:
        conn.execute("update changes set undone = true where id = %s", (change_id,))
    return res


# ---------- swap, shift and retry (owner note 2026-12-06: every calendar action is a command) ----------

def _lead(conf: dict[str, Any], now: datetime) -> datetime:
    return now + timedelta(minutes=float(conf.get("lead_minutes", 15)))


def _fits(conn: psycopg.Connection, row: dict[str, Any], at: datetime, conf: dict[str, Any], now: datetime,
          moving: dict[int, datetime]) -> str | None:
    """Why `row` can't take `at` while the posts in `moving` (id -> new time) move too; None if it can."""
    tz = _tz(conf)
    if at < _lead(conf, now):
        return f"{at.astimezone(tz):%a %d %b %H:%M} is too soon or has passed"
    if at > now + timedelta(days=MAX_DAYS):
        return f"{at.astimezone(tz):%a %d %b} is more than {MAX_DAYS} days ahead"
    after, before = _episode_bounds(conn, row)
    if row.get("series_id") and row.get("episode"):
        for r in conn.execute("select p.id, s.episode from posts p join stories s on s.id = p.story_id"
                              " where s.series_id = %s and s.episode in (%s, %s) and p.id = any(%s)",
                              (row["series_id"], int(row["episode"]) - 1, int(row["episode"]) + 1, list(moving))):
            if r["episode"] < row["episode"]:
                after = moving[r["id"]]
            else:
                before = moving[r["id"]]
    if after and at <= after:
        return f"episode {row['episode']} can't go out before episode {row['episode'] - 1}"
    if before and at >= before:
        return f"episode {row['episode']} can't go out after episode {row['episode'] + 1}"
    clash = conn.execute("select p.id, coalesce(p.title, s.topic) as title from posts p join stories s on s.id = p.story_id"
                         " where p.channel = %s and p.slot_at = %s and not (p.id = any(%s))",
                         (row["channel"], at, list(moving))).fetchone()
    if clash or any(i != row["id"] and t == at and conn.execute(
            "select 1 from posts where id = %s and channel = %s", (i, row["channel"])).fetchone() for i, t in moving.items()):
        return f"{at.astimezone(tz):%a %d %b %H:%M} is taken" + (f" by post {clash['id']} ({clash['title']})" if clash else "")
    return None


def _reslot(conn: psycopg.Connection, plan: list[tuple[dict[str, Any], datetime]], by: str, action: str,
            confs: dict[int, dict[str, Any]]) -> list[dict[str, Any]]:
    """Give several scheduled posts new times in one transaction (each freed first, so they can trade)."""
    out = []
    with conn.transaction():
        for row, _ in plan:
            if conn.execute("update posts set slot_at = null where id = %s and status = 'scheduled'"
                            " and slot_at is not distinct from %s returning id", (row["id"], row["slot_at"])).fetchone() is None:
                raise SchedulerError(f"post {row['id']} changed while this ran", "look again: ./studio.sh post list")
        for row, at in plan:
            conn.execute("update posts set slot_at = %s, updated_at = now() where id = %s", (at, row["id"]))
            after = {"status": "scheduled", "slot_at": at.isoformat()}
            change = log_change(conn, row["id"], by, action, _snap(row), after)
            wake(conn, row["story_id"])
            out.append({"post": row["id"], "title": row["title"], "before": _snap(row), "after": after, "change": change,
                        "local": at.astimezone(_tz(confs[row["id"]])).strftime("%a %d %b %H:%M")})
    return out


def swap(conn: psycopg.Connection, a: dict[str, Any], b: dict[str, Any], confs: dict[int, dict[str, Any]], *,
         by: str = "you", dry_run: bool = False, now: datetime | None = None) -> dict[str, Any]:
    """Two scheduled posts trade times (any channels). Undo: swap them again."""
    _check_by(by)
    now = now or now_utc()
    if a["id"] == b["id"]:
        raise SchedulerError("that is the same post twice")
    for r in (a, b):
        _need_changeable(r)
        if r["status"] != "scheduled":
            raise SchedulerError(f"post {r['id']} ({r['title']}) has no time to trade", "give it one: ./studio.sh post book")
    moving = {a["id"]: b["slot_at"], b["id"]: a["slot_at"]}
    for r, at in ((a, b["slot_at"]), (b, a["slot_at"])):
        why = _fits(conn, r, at, confs[r["id"]], now, moving)
        if why:
            raise SchedulerError(f"post {r['id']} ({r['title']}) can't take that time: {why}")
    plan = [(a, b["slot_at"]), (b, a["slot_at"])]
    if dry_run:
        return {"dry_run": True, "moves": [{"post": r["id"], "title": r["title"], "before": _snap(r),
                                             "after": {"status": "scheduled", "slot_at": at.isoformat()},
                                             "local": at.astimezone(_tz(confs[r["id"]])).strftime("%a %d %b %H:%M")}
                                            for r, at in plan]}
    try:
        return {"moves": _reslot(conn, plan, by, "swap", confs)}
    except psycopg.errors.UniqueViolation:
        raise SchedulerError("one of those times was just taken", "try again") from None


def parse_delta(text: str) -> timedelta:
    """"+2h", "-30m", "1h30m", "1d" -> a timedelta (sign optional, + by default)."""
    t = str(text).strip().lower().replace(" ", "")
    m = re.fullmatch(r"([+-])?(?:(\d+)d)?(?:(\d+)h)?(?:(\d+)m(?:in)?)?", t)
    if not m or not any(m.group(i) for i in (2, 3, 4)):
        raise SchedulerError(f"can't read {text!r} as an amount of time", 'e.g. "+2h", "-30m", "1h30m", "1d"')
    d = timedelta(days=int(m.group(2) or 0), hours=int(m.group(3) or 0), minutes=int(m.group(4) or 0))
    return -d if m.group(1) == "-" else d


def shift(conn: psycopg.Connection, rows: list[dict[str, Any]], confs: dict[int, dict[str, Any]], delta: timedelta, *,
          by: str = "you", dry_run: bool = False, now: datetime | None = None) -> dict[str, Any]:
    """Move every scheduled post in `rows` by `delta`, all or none. Handed and ready posts are left
    out and listed under `skipped`."""
    _check_by(by)
    now = now or now_utc()
    if not delta:
        raise SchedulerError("shift by how much? 0 changes nothing")
    take = [r for r in rows if r["status"] == "scheduled" and r.get("slot_at")]
    skipped = [{**summary(r), "why": "already handed to the publisher" if r["status"] == "handed" else "has no time"}
               for r in rows if r not in take]
    if not take:
        raise SchedulerError("no scheduled post to shift there", "./studio.sh post list --since DAY --until DAY")
    moving = {r["id"]: r["slot_at"] + delta for r in take}
    problems = [f"post {r['id']} ({r['title']}): {why}" for r in take
                if (why := _fits(conn, r, moving[r["id"]], confs[r["id"]], now, moving))]
    if problems:
        raise SchedulerError("nothing was shifted: " + "; ".join(problems), "shift by another amount, or move those posts first",
                             problems)
    plan = [(r, moving[r["id"]]) for r in take]
    if dry_run:
        return {"dry_run": True, "skipped": skipped, "moves": [
            {"post": r["id"], "title": r["title"], "before": _snap(r), "after": {"status": "scheduled", "slot_at": at.isoformat()},
             "local": at.astimezone(_tz(confs[r["id"]])).strftime("%a %d %b %H:%M")} for r, at in plan]}
    try:
        return {"moves": _reslot(conn, plan, by, "shift", confs), "skipped": skipped}
    except psycopg.errors.UniqueViolation:
        raise SchedulerError("a time was just taken", "try again") from None


def failed_targets(conn: psycopg.Connection, post_id: int, platform: str | None = None) -> list[dict[str, Any]]:
    if conn.execute("select to_regclass('post_targets') as t").fetchone()["t"] is None:
        return []
    return [dict(r) for r in conn.execute("select id, platform, error from post_targets where post_id = %s"
                                          " and status = 'failed' and (%s::text is null or platform = %s) order by id",
                                          (post_id, platform, platform))]


def skip(conn: psycopg.Connection, row: dict[str, Any], platform: str, *, by: str = "you",
         dry_run: bool = False) -> dict[str, Any]:
    """Stop trying a platform that refused the post; the others are untouched."""
    _check_by(by)
    failed = failed_targets(conn, row["id"], platform)
    if not failed:
        raise SchedulerError(f"post {row['id']} ({row['title']}) has not failed on {platform}")
    if not dry_run:
        conn.execute("update post_targets set status = 'skipped', updated_at = now() where post_id = %s"
                     " and status = 'failed' and platform = %s", (row["id"], platform))
    return {"post": row["id"], "title": row["title"], "skipped": platform, **({"dry_run": True} if dry_run else {})}


def retry(conn: psycopg.Connection, row: dict[str, Any], conf: dict[str, Any], when: str | None = None, *,
          by: str = "you", dry_run: bool = False, now: datetime | None = None,
          platform: str | None = None) -> dict[str, Any]:
    """Send a post again to the platforms that refused it (Direct Connect). The others keep what
    they have. Default time: its own if still ahead, else a minute from now."""
    _check_by(by)
    now = now or now_utc()
    failed = failed_targets(conn, row["id"], platform)
    if not failed:
        raise SchedulerError(f"post {row['id']} ({row['title']}) has no platform that failed"
                             + (f" on {platform}" if platform else ""),
                             "a video whose every platform refused has no post any more: ./studio.sh story retry "
                             f"{row['story_id']}" if row["status"] != "handed" else "")
    warnings: list[str] = []
    if when and str(when).strip().lower() != "now":
        at, warnings = _target(conn, row, conf, when, now)
    elif not when and row.get("slot_at") and row["slot_at"] >= _lead(conf, now):
        at = row["slot_at"]
    else:
        at = _soon(conn, row, now)
    after = {"status": "scheduled", "slot_at": at.isoformat()}
    res = {"post": row["id"], "title": row["title"], "before": _snap(row), "after": after,
           "platforms": [f["platform"] for f in failed], "errors": {f["platform"]: f["error"] for f in failed},
           "local": at.astimezone(_tz(conf)).strftime("%a %d %b %H:%M")}
    if warnings:
        res["warnings"] = warnings
    if dry_run:
        return {**res, "dry_run": True}
    with conn.transaction():
        conn.execute("update post_targets set status = 'queued', error = null, retryable = null, attempts = 0,"
                     " run_after = null, remote_id = null, updated_at = now() where post_id = %s and status = 'failed'"
                     " and platform = any(%s)", (row["id"], [f["platform"] for f in failed]))
        conn.execute("update posts set status = 'scheduled', slot_at = %s, updated_at = now() where id = %s", (at, row["id"]))
        res["change"] = log_change(conn, row["id"], by, "retry", _snap(row), after)
        job = conn.execute("select id, status from jobs where story_id = %s and stage = 'publish' order by id desc limit 1",
                           (row["story_id"],)).fetchone()
        if job and job["status"] in ("done", "failed"):
            conn.execute("update jobs set status = 'queued', attempts = 0, run_after = now(), finished_at = null,"
                         " last_error = null, locked_by = null, locked_at = null where id = %s", (job["id"],))
        elif job:
            wake(conn, row["story_id"])
        conn.execute("update stories set status = 'active', updated_at = now() where id = %s and status = 'failed'",
                     (row["story_id"],))
    return res
