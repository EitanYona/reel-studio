"""Safety-net loop: reclaim lost jobs, keep channels busy, advance stuck stories, guard the budget."""
from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Any

import psycopg

from studio import pipeline, queue

log = logging.getLogger("studio.orchestrator")


def sync_channels(conn: psycopg.Connection, channels: dict[str, dict[str, Any]]) -> None:
    """Add channels new to the DB with their yaml `enabled`. Existing rows keep their flag,
    so `studio channel on|off` is not undone by the next tick."""
    for slug, ch in channels.items():
        conn.execute("insert into channels (slug, enabled) values (%s, %s) on conflict do nothing",
                     (slug, bool(ch.get("enabled"))))


def read_topics(channel: dict[str, Any]) -> list[str]:
    path = Path(channel["dir"]) / channel["topics_file"]
    if not path.exists():
        return []
    return [t.strip() for t in path.read_text().splitlines()
            if t.strip() and not t.strip().startswith("#")]


def fill_channel(conn: psycopg.Connection, channel: dict[str, Any],
                 settings: dict[str, Any], channels: dict[str, dict[str, Any]]) -> list[int]:
    """Start unused topics until each of the channel's formats (or the channel, without
    `formats:`) has stories_in_flight active stories, within its production limits."""
    from studio.config import channel_view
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


def _fill(conn: psycopg.Connection, channel: dict[str, Any], view: dict[str, Any], fmt: str | None,
          settings: dict[str, Any], channels: dict[str, dict[str, Any]]) -> list[int]:
    slug = channel["slug"]
    name = f"{slug}/{fmt}" if fmt else slug
    active = conn.execute(f"select count(*) as n from stories where {pipeline.COUNTED} and status = 'active'",
                          (slug, fmt)).fetchone()["n"]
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
    from studio import topics
    for topic in topics.bank(conn, channel):
        if len(started) >= want:
            break
        if topic in used:
            continue
        story_id = pipeline.add_story(conn, slug, topic, format=fmt)
        used.add(topic)
        started.append(story_id)
        log.info("channel %s: started story %s: %s", name, story_id, topic)
        pipeline.advance(conn, story_id, channels, settings)
    if len(started) < want:
        log.info("channel %s: out of topics", name)
    return started


def _hold_llm_jobs(conn: psycopg.Connection, why: str, channel: str | None = None) -> None:
    """Queued LLM and agent jobs (of one channel, or all) wait until tomorrow."""
    t = pipeline.tomorrow()
    moved = conn.execute(
        "update jobs j set run_after = %s from stories s where s.id = j.story_id and j.status = 'queued'"
        " and j.role in ('llm', 'agent') and j.run_after < %s and (%s::text is null or s.channel = %s)"
        " returning j.id",
        (t, t, channel, channel)).fetchall()
    if moved:
        log.warning("%s: %d llm/agent job(s) wait until tomorrow", why, len(moved))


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

    from studio import tasks
    for task in tasks.reclaim_stale(conn, settings):
        log.warning("channel task %s (%s %s) timed out, now %s", task["id"], task["task"],
                    task["channel"], task["status"])

    why = pipeline.over_budget(conn, settings)
    if why:
        _hold_llm_jobs(conn, why)
    for slug, channel in channels.items():
        why = pipeline.over_budget(conn, {}, channel)
        if why:
            _hold_llm_jobs(conn, why, slug)

    sync_channels(conn, channels)
    try:                                   # daily tasks and metrics fetches (studio/tasks.py)
        tasks.schedule(conn, channels, settings)
    except Exception:
        log.exception("scheduling channel tasks failed")
    enabled = {r["slug"] for r in conn.execute("select slug from channels where enabled")}
    for slug, channel in channels.items():
        if slug in enabled:
            fill_channel(conn, channel, settings, channels)

    stuck = conn.execute(
        """select s.id from stories s where s.status = 'active' and not exists
             (select 1 from jobs j where j.story_id = s.id and j.status in ('queued', 'running'))""")
    for row in stuck.fetchall():
        try:
            pipeline.advance(conn, row["id"], channels, settings, notify=notify)
        except Exception:
            log.exception("advance story %s failed", row["id"])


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
    while True:
        if not once and settings.get("channels_dir"):
            channels = reload_channels(settings, channels, log)
        try:
            tick(conn, settings, channels, notify)
        except Exception:
            if once:
                raise
            log.exception("orchestrator tick failed")
        if once:
            return
        time.sleep(every)
