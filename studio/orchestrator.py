"""Safety-net loop: reclaim lost jobs, keep channels busy, advance stuck stories, guard the budget."""
from __future__ import annotations

import logging
import time
from datetime import datetime
from typing import Any

import psycopg

from studio import bible, pipeline, queue, refill

log = logging.getLogger("studio.orchestrator")


def sync_channels(conn: psycopg.Connection, channels: dict[str, dict[str, Any]]) -> None:
    """Add channels new to the DB with their yaml `enabled`. Existing rows keep their flag,
    so `studio channel on|off` is not undone by the next tick."""
    for slug, ch in channels.items():
        conn.execute("insert into channels (slug, enabled) values (%s, %s) on conflict do nothing",
                     (slug, bool(ch.get("enabled"))))


def read_topics(channel: dict[str, Any], conn: psycopg.Connection | None = None) -> list[str]:
    """The channel's topic bank: topics.txt lines first, then (with a connection) the topics the
    stack added by itself (studio/refill.py), deduped; in the Up next order when one was set."""
    bank = refill.bank(conn, channel)
    if conn is None:
        return bank
    from studio import cli_floor  # late: cli_floor imports the CLI helpers
    return cli_floor.apply_order(conn, channel, bank)


def fill_channel(conn: psycopg.Connection, channel: dict[str, Any],
                 settings: dict[str, Any], channels: dict[str, dict[str, Any]],
                 notify: Any = None) -> list[int]:
    """Start unused topics until each of the channel's formats (or the channel, without
    `formats:`) has stories_in_flight active stories, within its production limits.
    A channel made from season bibles starts seasons instead (fill_season), never bank topics."""
    from studio.config import channel_view
    if bible.uses_bible(channel):
        fmt = next(iter(channel.get("formats") or {}), None)      # a season runs in the first format
        return fill_season(conn, channel, channel_view(channel, fmt), fmt, settings, channels, notify)
    started: list[int] = []
    for fmt in (list(channel.get("formats") or {}) or [None]):
        started += _fill(conn, channel, channel_view(channel, fmt), fmt, settings, channels)
    return started


def _room(conn: psycopg.Connection, channel: dict[str, Any], view: dict[str, Any], fmt: str | None,
          settings: dict[str, Any]) -> tuple[int, str]:
    """How many stories may start now under the production limits, and why not more.
    No limits set: unlimited (as before limits existed)."""
    per_day = view.get("per_day") if fmt else channel.get("max_per_day")
    per_week = view.get("per_week") if fmt else channel.get("max_per_week")
    install = ((settings or {}).get("limits") or {}).get("max_videos_per_day")
    room, why = 1 << 30, ""
    if per_day or per_week:
        counts = pipeline.produced_counts(conn, channel, fmt)
        if per_day and per_day - counts["today"] < room:
            room, why = per_day - counts["today"], f"{per_day} per day reached"
        if per_week and per_week - counts["week"] < room:
            room, why = per_week - counts["week"], f"{per_week} per week reached"
    if install not in (None, ""):
        left = int(install) - pipeline.started_today(conn)
        if left < room:
            room, why = left, f"install limit of {int(install)} videos per day reached"
    return max(0, room), why


def _adopt_sample(conn: psycopg.Connection, story_id: int, channel: dict[str, Any], view: dict[str, Any],
                  topic: str, settings: dict[str, Any]) -> bool:
    """pipeline.adopt_sample, never failing the start: a sample that can't be used is written fresh."""
    try:
        from studio import topics
        if topics.kept_sample(channel, topic) is None:
            return False
        from studio.providers import make_storage
        return pipeline.adopt_sample(conn, story_id, channel, view, topic, make_storage(settings))
    except Exception:                      # noqa: BLE001 - the script stage writes one instead
        log.exception("story %s: the setup sample could not be used", story_id)
        return False


def _fill(conn: psycopg.Connection, channel: dict[str, Any], view: dict[str, Any], fmt: str | None,
          settings: dict[str, Any], channels: dict[str, dict[str, Any]]) -> list[int]:
    slug = channel["slug"]
    name = f"{slug}/{fmt}" if fmt else slug
    active = conn.execute(f"select count(*) as n from stories where {pipeline.COUNTED} and status = 'active'"
                          f"{BOOKED}", (slug, fmt)).fetchone()["n"]
    want = int(view.get("stories_in_flight", 1)) - active
    if want <= 0:
        return []
    room, why = _room(conn, channel, view, fmt, settings)
    if room < want:
        if room <= 0:
            log.debug("channel %s: %s, nothing new starts", name, why)
            return []
        want = room
    used = {r["topic"] for r in conn.execute(f"select topic from stories where {pipeline.COUNTED}", (slug, fmt))}
    started = []
    for topic in read_topics(channel, conn):
        if len(started) >= want:
            break
        if topic in used:
            continue
        story_id = pipeline.add_story(conn, slug, topic, format=fmt)
        used.add(topic)
        started.append(story_id)
        log.info("channel %s: started story %s: %s", name, story_id, topic)
        if (src := pipeline.adopt_script(conn, story_id, slug, topic, fmt)) is not None:
            log.info("story %s: uses the script previewed in story %s", story_id, src)
        elif _adopt_sample(conn, story_id, channel, view, topic, settings):
            log.info("story %s: starts from the sample approved in setup", story_id)
        pipeline.advance(conn, story_id, channels, settings)
    if len(started) < want:
        log.info("channel %s: out of topics (the refill adds more)", name)
    return started


SEASON_KEY = "(meta->>'season')::int"
# a booked video waiting for its posting time (studio/scheduler.py), or a finished one held until the
# channel has an account (stages.publish), is no longer in flight
BOOKED = (" and not exists (select 1 from posts p where p.story_id = stories.id)"
          " and not coalesce((stories.meta->>'no_account_held')::boolean, false)")


def _notice_once(conn: psycopg.Connection, slug: str, season: int, kind: str) -> bool:
    """True the first time (channel, season, kind) is noted; False every later time."""
    return conn.execute("insert into season_notices (channel, season, kind) values (%s, %s, %s)"
                        " on conflict do nothing returning season", (slug, season, kind)).fetchone() is not None


def _season_ended(conn: psycopg.Connection, slug: str, season: int) -> tuple[bool, int, int]:
    """(started and nothing of it is active, done count, failed/parked count) for one season."""
    rows = conn.execute(f"select status from stories where channel = %s and meta ? 'season'"
                        f" and {SEASON_KEY} = %s and not coalesce((meta->>'preview')::boolean, false)",
                        (slug, season)).fetchall()
    if not rows:
        return False, 0, 0
    statuses = [r["status"] for r in rows]
    return ("active" not in statuses, statuses.count("done"),
            sum(1 for s in statuses if s in ("failed", "parked")))


def fill_season(conn: psycopg.Connection, channel: dict[str, Any], view: dict[str, Any], fmt: str | None,
                settings: dict[str, Any], channels: dict[str, dict[str, Any]], notify: Any = None) -> list[int]:
    """A series channel made season by season (studio/bible.py). When the newest approved season
    has no story yet and every earlier season's stories have ended, start one story for it
    (topic "Season N: <title>", meta.season = N); its outline stage spawns the episodes from the
    bible. The topic bank is never used here: it holds ideas for future seasons.
    Nothing to make: notify once that the season is finished (the next one is drafted with
    `season draft --continue`) or that a newer bible waits for approval."""
    slug = channel["slug"]
    numbers = bible.seasons(channel)
    latest = bible.latest_approved(channel)
    newest = numbers[-1] if numbers else None
    if latest is not None:
        n = int(latest["season"])
        started_n = conn.execute(f"select 1 from stories where channel = %s and meta ? 'season' and {SEASON_KEY} = %s"
                                 " and not coalesce((meta->>'preview')::boolean, false) limit 1",
                                 (slug, n)).fetchone() is not None
        if not started_n:
            return _start_season(conn, channel, view, fmt, settings, channels, latest)
        ended, done, failed = _season_ended(conn, slug, n)
        if not ended:
            return []
        if newest is not None and newest > n:
            _awaiting(conn, slug, newest, notify)
        elif notify and _notice_once(conn, slug, n, "finished"):
            extra = f" ({failed} episode(s) failed or parked)" if failed else ""
            notify("problem", f"🏁 channel {slug}: season {n} \"{latest.get('title', '')}\" is finished"
                              f"{extra}. Write the next one with: ./studio.sh season draft {slug} --continue")
        return []
    if newest is not None:
        _awaiting(conn, slug, newest, notify)
    return []


def _awaiting(conn: psycopg.Connection, slug: str, season: int, notify: Any) -> None:
    if notify and _notice_once(conn, slug, season, "awaiting_approval"):
        notify("problem", f"📖 channel {slug}: the bible of season {season} waits for approval; no episode"
                          f" is made until it is approved: ./studio.sh season approve {slug}")


def _start_season(conn: psycopg.Connection, channel: dict[str, Any], view: dict[str, Any], fmt: str | None,
                  settings: dict[str, Any], channels: dict[str, dict[str, Any]],
                  season: dict[str, Any]) -> list[int]:
    slug, n = channel["slug"], int(season["season"])
    busy = conn.execute(f"select count(*) as n from stories where channel = %s and meta ? 'season'"
                        f" and {SEASON_KEY} < %s and status = 'active'{BOOKED}", (slug, n)).fetchone()["n"]
    if busy:
        log.debug("channel %s: season %s waits for the previous season's episodes", slug, n)
        return []
    active = conn.execute(f"select count(*) as n from stories where {pipeline.COUNTED} and status = 'active'"
                          f"{BOOKED}", (slug, fmt)).fetchone()["n"]
    if active >= max(1, int(view.get("stories_in_flight", 1))):
        return []
    room, why = _room(conn, channel, view, fmt, settings)
    if room <= 0:
        log.debug("channel %s: %s, season %s waits", slug, why, n)
        return []
    if not bible.episodes(season):
        log.warning("channel %s: season %s has no episodes in its bible", slug, n)
        return []
    story_id = pipeline.add_story(conn, slug, f"Season {n}: {season.get('title') or ''}".strip()[:300],
                                  format=fmt, meta={"season": n})
    log.info("channel %s: started season %s (story %s)", slug, n, story_id)
    pipeline.advance(conn, story_id, channels, settings)
    return [story_id]


def _hold_llm_jobs(conn: psycopg.Connection, why: str, t: datetime, channel: str | None = None) -> None:
    """Queued LLM and agent jobs (of one channel, or all) wait until `t`."""
    moved = conn.execute(
        "update jobs j set run_after = %s, last_error = %s from stories s where s.id = j.story_id"
        " and j.status = 'queued' and j.role in ('llm', 'agent') and j.run_after < %s"
        " and (%s::text is null or s.channel = %s) returning j.id",
        (t, f"waiting: {why}", t, channel, channel)).fetchall()
    if moved:
        log.warning("%s: %d llm/agent job(s) wait until %s", why, len(moved), t)


def _release_held(conn: psycopg.Connection, settings: dict[str, Any],
                  channels: dict[str, dict[str, Any]]) -> None:
    """Jobs a limit held run again as soon as it no longer applies (raised, removed or reset)."""
    held = conn.execute(
        "select j.id, s.channel from jobs j join stories s on s.id = j.story_id where j.status = 'queued'"
        " and j.role in ('llm', 'agent') and j.run_after > now()"
        " and (j.last_error like 'waiting:%%daily budget%%' or j.last_error like 'waiting: Claude plan usage%%')",
        ()).fetchall()
    for job in held:
        if job["channel"] in channels and not pipeline.over_budget(conn, settings, channels[job["channel"]]):
            conn.execute("update jobs set run_after = now(), last_error = null where id = %s", (job["id"],))


def tick(conn: psycopg.Connection, settings: dict[str, Any],
         channels: dict[str, dict[str, Any]], notify: Any = None) -> None:
    timeout = float(settings.get("workers", {}).get("job_timeout_minutes", 30))
    for job in queue.reclaim_stale(conn, timeout):
        log.warning("job %s (story %s) timed out, now %s", job["id"], job["story_id"], job["status"])
        if job["status"] == "failed":
            conn.execute("update stories set status = 'failed', note = 'job timed out', updated_at = now()"
                         " where id = %s and status = 'active'", (job["story_id"],))
            if notify:
                notify("problem", f"❌ story #{job['story_id']} failed: job {job['id']} timed out (worker lost)")

    _release_held(conn, settings, channels)
    why = pipeline.over_budget(conn, settings)
    if why:
        _hold_llm_jobs(conn, why, pipeline.hold_until(conn, settings))
    for slug, channel in channels.items():
        why = pipeline.over_dollars(conn, {}, channel)
        if why:
            _hold_llm_jobs(conn, why, pipeline.tomorrow(), slug)

    sync_channels(conn, channels)
    enabled = {r["slug"] for r in conn.execute("select slug from channels where enabled")}
    for slug, channel in channels.items():
        if slug in enabled:
            fill_channel(conn, channel, settings, channels, notify)
    try:                                  # starts background refills, never waits for one
        refill.check(conn, settings, channels, enabled, notify)
    except Exception:
        log.exception("topic refill check failed")
    try:                                  # every hour, in the background: views, likes, followers
        from studio import analytics
        analytics.maybe_collect(conn, settings)
    except Exception:
        log.exception("analytics check failed")

    stuck = conn.execute(
        """select s.id from stories s where s.status = 'active' and not exists
             (select 1 from jobs j where j.story_id = s.id and j.status in ('queued', 'running'))""")
    for row in stuck.fetchall():
        try:
            pipeline.advance(conn, row["id"], channels, settings, notify=notify)
        except Exception:
            log.exception("advance story %s failed", row["id"])


HEARTBEAT_SECONDS = 24 * 3600


def _heartbeat(conn: psycopg.Connection, channels: dict[str, dict[str, Any]], first: bool) -> None:
    """Anonymous counts (docs/telemetry.md): how many channels, how many on, videos made so far."""
    from studio import telemetry
    done = on = None
    try:
        done = conn.execute("select count(*) as n from stories where status = 'done'").fetchone()["n"]
        on = conn.execute("select count(*) as n from channels where enabled").fetchone()["n"]
    except Exception:  # noqa: BLE001 - counts are optional
        pass
    telemetry.capture("studio_started" if first else "studio_active", {
        "channels": len(channels), "channels_on": on, "videos_done": done,
        "formats": sorted({str(f) for c in channels.values() for f in (c.get("formats") or {})})})


def run_orchestrator(conn: psycopg.Connection, settings: dict[str, Any],
                     channels: dict[str, dict[str, Any]], once: bool = False) -> None:
    """The loop. When not `once`, channels are reloaded from disk every tick, so channel and
    topic edits need no restart (a channel that fails to load keeps its last good config)."""
    from studio.config import reload_channels
    from studio.notify import make_notify
    every = float(settings.get("orchestrator", {}).get("tick_seconds", 60))
    notify = make_notify(settings)
    if not once:
        from studio import health
        health.start(settings)
    beat = 0.0
    while True:
        if not once and settings.get("channels_dir"):
            channels = reload_channels(settings, channels, log)
        if not once and time.monotonic() - beat > HEARTBEAT_SECONDS:
            _heartbeat(conn, channels, first=beat == 0.0)
            beat = time.monotonic()
        try:
            tick(conn, settings, channels, notify)
        except Exception:
            if once:
                raise
            log.exception("orchestrator tick failed")
        if once:
            refill.wait(float(settings.get("workers", {}).get("job_timeout_minutes", 30)) * 60)
            return
        time.sleep(every)
