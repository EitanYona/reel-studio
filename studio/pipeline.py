"""Which stage comes next for a story, and moving the story there."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import psycopg

from studio.config import live_limits
from studio import queue

log = logging.getLogger("studio.pipeline")

# The artifact kind a stage produces, when it differs from the stage name.
ARTIFACT_KIND = {"render": "video"}


def artifact_kind(entry: dict[str, Any]) -> str:
    return entry.get("artifact") or ARTIFACT_KIND.get(entry["stage"], entry["stage"])


def stage_entry(channel: dict[str, Any], stage: str) -> dict[str, Any]:
    for entry in channel["pipeline"]:
        if entry["stage"] == stage:
            return entry
    raise KeyError(f"channel {channel.get('slug')}: no stage {stage!r} in pipeline")


def _newer(art: dict[str, Any], prev: dict[str, Any]) -> bool:
    return art["created_at"] > prev["created_at"]


def next_stage(story: dict[str, Any], artifacts: dict[str, dict[str, Any]],
               channel: dict[str, Any]) -> tuple[str, str]:
    """Pure: returns (stage | 'done' | 'parked', detail).

    A stage is done when its artifact exists and is newer than the previous stage's artifact.
    A done stage with on_fail and meta.passed == False sends the story back to the on_fail stage,
    at most review.max_rounds times (a round = one rewrite = on_fail artifact version - 1).
    """
    default_rounds = int(channel.get("review", {}).get("max_rounds", 2))
    prev = None
    for entry in channel["pipeline"]:
        stage, art = entry["stage"], artifacts.get(artifact_kind(entry))
        if art is None:
            return stage, "missing"
        if prev is not None and not _newer(art, prev):
            return stage, "stale"
        if entry.get("on_fail") and (art.get("meta") or {}).get("passed") is False:
            target = stage_entry(channel, entry["on_fail"])
            max_rounds = int(entry.get("max_rounds", default_rounds))
            rounds = int(artifacts[artifact_kind(target)]["version"]) - 1
            if rounds < max_rounds:
                return target["stage"], f"{stage} failed, rewrite {rounds + 1}/{max_rounds}"
            return "parked", f"{stage} failed after {rounds} rewrite(s)"
        prev = art
    return "done", "all stages done"


# ---------- DB side ----------

def add_story(conn: psycopg.Connection, channel: str, topic: str, *, format: str | None = None,
              series_id: int | None = None, episode: int | None = None,
              meta: dict[str, Any] | None = None) -> int:
    from psycopg.types.json import Jsonb
    return conn.execute("insert into stories (channel, topic, format, series_id, episode, meta)"
                        " values (%s, %s, %s, %s, %s, %s) returning id",
                        (channel, topic, format, series_id, episode, Jsonb(meta or {}))).fetchone()["id"]


def is_preview(story: dict[str, Any]) -> bool:
    return bool((story.get("meta") or {}).get("preview"))


def is_script_only(story: dict[str, Any]) -> bool:
    """A script preview of a waiting idea (dashboard "Write the script"): a preview story that runs
    only the writing steps, so someone can read and check the script before the idea is made."""
    return bool((story.get("meta") or {}).get("script_only"))


def writing_steps(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """The pipeline's leading llm steps (outline, script, review): what a script preview runs."""
    out = []
    for e in entries:
        if e["role"] != "llm":
            break
        out.append(e)
    return out


SCRIPT_ONLY_SQL = "coalesce((meta->>'script_only')::boolean, false)"


def adopt_script(conn: psycopg.Connection, story_id: int, channel: str, topic: str,
                 fmt: str | None) -> int | None:
    """A story of an idea whose script was previewed starts from that script and its review (the
    artifact rows point at the same stored files), so what was read and checked is what gets made.
    Returns the preview story's id, or None when there is none."""
    row = conn.execute(f"select id from stories where channel = %s and lower(topic) = lower(%s)"
                       f" and format is not distinct from %s and status = 'done' and {SCRIPT_ONLY_SQL}"
                       f" order by id desc limit 1", (channel, topic, fmt)).fetchone()
    if row is None:
        return None
    conn.execute("insert into artifacts (story_id, kind, key_prefix, files, meta, version, created_at)"
                 " select %s, kind, key_prefix, files, meta, version, created_at from artifacts"
                 " where story_id = %s on conflict (story_id, kind) do nothing", (story_id, row["id"]))
    return row["id"]


def adopt_sample(conn: psycopg.Connection, story_id: int, channel: dict[str, Any], view: dict[str, Any],
                 topic: str, storage) -> bool:
    """A new story of the topic whose sample the creator approved in setup starts from that sample: its
    outline (when the pipeline has one) and script are saved as the story's artifacts, so the next stage
    is the review. Used once. False when there is no such sample or the pipeline doesn't fit it."""
    import json
    import tempfile
    from pathlib import Path

    from psycopg.types.json import Jsonb

    from studio import topics
    kept = topics.kept_sample(channel, topic)
    if kept is None:
        return False
    entries = view.get("pipeline") or []
    lead = writing_steps(entries)
    kinds = [artifact_kind(e) for e in lead]
    want = {"script": kept["script"]}
    if kept.get("outline"):
        want["outline"] = kept["outline"]
    first = [k for k in kinds if k in ("outline", "script")]
    if "script" not in first or any(k not in want for k in first) or kinds[:len(first)] != first:
        return False                       # an outline the sample lacks, no script stage, or another step first
    with tempfile.TemporaryDirectory() as tmp:
        for kind in first:                 # in pipeline order: each newer than the one before
            name = f"{kind}.json"
            local = Path(tmp) / name
            local.write_text(json.dumps(want[kind], ensure_ascii=False, indent=1))
            prefix = f"stories/{story_id}/{kind}/1/"
            storage.put(prefix + name, local)
            meta = ({"title": want[kind].get("title"), "lines": len(want[kind].get("lines") or []),
                     "rewrite": False, "from_sample": True} if kind == "script"
                    else {"series_title": want[kind].get("series_title"), "from_sample": True})
            conn.execute("insert into artifacts (story_id, kind, key_prefix, files, meta, version, created_at)"
                         " values (%s, %s, %s, %s, %s, 1, clock_timestamp())"
                         " on conflict (story_id, kind) do nothing",
                         (story_id, kind, prefix, Jsonb([name]), Jsonb(meta)))
    topics.sample_used(channel, story_id)
    return True


def story_channel(channels: dict[str, dict[str, Any]], story: dict[str, Any]) -> dict[str, Any] | None:
    """The config this story runs with: its channel's view for the story's format. A preview story
    gets the view without publish stages, so it cannot post whichever process runs it.
    None when the channel or format is no longer in the config."""
    from studio.config import channel_view
    channel = channels.get(story["channel"])
    if channel is None:
        return None
    fmt = story.get("format")
    if fmt is None and channel.get("formats"):
        fmt = next(iter(channel["formats"]))       # made without a format: the channel's first
    try:
        view = channel_view(channel, fmt)
    except ValueError:
        return None
    if is_preview(story) and view.get("pipeline"):
        view = dict(view, pipeline=[e for e in view["pipeline"]
                                    if e["role"] != "publish" and e.get("handler", e["stage"]) != "publish"])
    if is_script_only(story) and view.get("pipeline"):
        view = dict(view, pipeline=writing_steps(view["pipeline"]))
    return view


# Stories that count for limits, topics in use and stories in flight: one (channel, format), no previews.
COUNTED = ("channel = %s and format is not distinct from %s"
           " and not coalesce((meta->>'preview')::boolean, false)"
           " and not coalesce((meta->>'manual')::boolean, false)")          # added by hand: never uses the pace


def local_midnight(tz: str) -> datetime:
    from zoneinfo import ZoneInfo
    return datetime.now(ZoneInfo(tz)).replace(hour=0, minute=0, second=0, microsecond=0)


def produced_counts(conn: psycopg.Connection, channel: dict[str, Any], fmt: str | None) -> dict[str, int]:
    """Stories started for (channel, format): today (since midnight in the format's publish
    time zone) and in the last 7 days. Previews do not count."""
    from studio.config import channel_view
    view = channel_view(channel, fmt)
    midnight = local_midnight((view.get("publish") or {}).get("timezone") or "UTC")
    row = conn.execute(
        f"select count(*) filter (where created_at >= %s) as today,"
        f" count(*) filter (where created_at >= now() - interval '7 days') as week"
        f" from stories where {COUNTED}", (midnight, channel["slug"], fmt)).fetchone()
    return {"today": int(row["today"]), "week": int(row["week"])}


def started_today(conn: psycopg.Connection) -> int:
    """Stories started since local midnight across the install (limits.max_videos_per_day)."""
    midnight = datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0)
    return int(conn.execute("select count(*) as n from stories where created_at >= %s"
                            " and not coalesce((meta->>'preview')::boolean, false)",
                            (midnight,)).fetchone()["n"])


def load_artifacts(conn: psycopg.Connection, story_id: int) -> dict[str, dict[str, Any]]:
    rows = conn.execute("select * from artifacts where story_id = %s", (story_id,)).fetchall()
    return {r["kind"]: r for r in rows}


# rows of provider claude-code ran on a Claude subscription: no money charged, so no dollar limit
_PAID = " and c.kind in ('llm', 'agent') and c.provider is distinct from 'claude-code'"


def cost_today(conn: psycopg.Connection) -> float:
    """Claude API spend today (stories or not); voice and subscription use are not limited."""
    row = conn.execute("select coalesce(sum(c.usd), 0) as usd from costs c"
                       " where c.created_at >= current_date" + _PAID).fetchone()
    return float(row["usd"])


def channel_cost_today(conn: psycopg.Connection, channel: str) -> float:
    """Claude API spend today on this channel: its stories, and its calls with no story (research, ideas)."""
    row = conn.execute("select coalesce(sum(c.usd), 0) as usd from costs c left join stories s on s.id = c.story_id"
                       " where coalesce(s.channel, c.channel) = %s and c.created_at >= current_date" + _PAID,
                       (channel,)).fetchone()
    return float(row["usd"])


PLAN_WINDOWS = {"five_hour": "5-hour", "seven_day": "weekly"}


def plan_usage(conn: psycopg.Connection) -> dict[str, dict[str, Any]]:
    """The newest subscription usage of each window that has not reset yet: {window: {used, resets_at}}.
    A window past its reset is dropped, so a hold never outlives it."""
    now = datetime.now().timestamp()
    seen: dict[str, dict[str, Any]] = {}
    for row in conn.execute("select plan from costs where plan is not null"
                            " and created_at >= now() - interval '8 days' order by id desc limit 200"):
        for name, w in row["plan"].items():
            seen.setdefault(name, w)
    return {n: {"used": float(w["used"]), "resets_at": datetime.fromtimestamp(float(w["resets_at"])).astimezone()}
            for n, w in seen.items() if float(w["resets_at"]) > now}


def over_plan(conn: psycopg.Connection, settings: dict[str, Any] | None) -> tuple[str, datetime] | None:
    """(why, until when) once the subscription is used up to limits.plan_usage_percent, else None."""
    stop = live_limits(settings).get("plan_usage_percent")
    if stop in (None, ""):
        return None
    over = [(n, w) for n, w in plan_usage(conn).items() if w["used"] * 100 >= float(stop)]
    if not over:
        return None
    name, w = max(over, key=lambda x: x[1]["resets_at"])
    return (f"Claude plan usage {w['used'] * 100:.0f}% of the {PLAN_WINDOWS.get(name, name)} window"
            f" (stop at {float(stop):g}%)", w["resets_at"])


def over_dollars(conn: psycopg.Connection, settings: dict[str, Any] | None,
                 channel: dict[str, Any] | None = None) -> str | None:
    """Why the API dollar budget is used up today, or None. Checks the install's daily budget
    (limits.daily_budget_usd) and, when given, the channel's (budget.daily_usd)."""
    budget = live_limits(settings).get("daily_budget_usd")
    if budget not in (None, "") and cost_today(conn) >= float(budget):
        return f"daily budget ${float(budget):g} reached"
    ch_budget = ((channel or {}).get("budget") or {}).get("daily_usd")
    if ch_budget not in (None, "") and channel_cost_today(conn, channel["slug"]) >= float(ch_budget):
        return f"channel {channel['slug']} daily budget ${float(ch_budget):g} reached"
    return None


def over_budget(conn: psycopg.Connection, settings: dict[str, Any] | None,
                channel: dict[str, Any] | None = None) -> str | None:
    """Why no more Claude work may start now, or None: plan usage, or the dollar budgets."""
    plan = over_plan(conn, settings)
    return plan[0] if plan else over_dollars(conn, settings, channel)


def hold_until(conn: psycopg.Connection, settings: dict[str, Any] | None) -> datetime:
    """When held work may try again: the plan window's reset, or midnight for a dollar budget."""
    plan = over_plan(conn, settings)
    return plan[1] if plan else tomorrow()


def hold(conn: psycopg.Connection, job_id: int | None, why: str) -> None:
    """Mark a queued job as held by a limit, so release_held can find it."""
    if job_id:
        conn.execute("update jobs set last_error = %s where id = %s", (f"waiting: {why}", job_id))


def max_attempts(entry: dict[str, Any], settings: dict[str, Any] | None) -> int | None:
    """Pipeline entry max_attempts, else publish.max_attempts for publish jobs (an outage of the
    posting service should not lose a finished video), else the queue default (3)."""
    if entry.get("max_attempts"):
        return int(entry["max_attempts"])
    if entry["role"] == "publish":
        return int(((settings or {}).get("publish") or {}).get("max_attempts", 8))
    return None


def tomorrow() -> datetime:
    now = datetime.now().astimezone()
    return (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def advance(conn: psycopg.Connection, story_id: int, channels: dict[str, dict[str, Any]],
            settings: dict[str, Any] | None = None, notify: Any = None) -> str:
    """Compute the story's next stage, store it, and queue its job. Returns the stage/status."""
    story = conn.execute("select * from stories where id = %s", (story_id,)).fetchone()
    if story is None or story["status"] != "active":
        return story["status"] if story else "missing"
    channel = story_channel(channels, story)
    if channel is None:
        log.warning("story %s: channel %s (format %s) not in config", story_id, story["channel"],
                    story.get("format"))
        return "active"
    if channel.get("planner") == "serial":
        from studio import serial
        return serial.advance(conn, story, channel, settings)
    stage, detail = next_stage(story, load_artifacts(conn, story_id), channel)
    if stage in ("done", "parked"):
        conn.execute("update stories set status = %s, stage = %s, note = %s, updated_at = now()"
                     " where id = %s", (stage, stage, detail, story_id))
        log.info("story %s: %s (%s)", story_id, stage, detail)
        if stage == "parked" and notify:
            notify("problem", f"⚠️ {channel['name']}: story #{story_id} parked ({detail})\n{story['topic']}")
        return stage
    entry = stage_entry(channel, stage)
    run_after, why = None, None
    if entry["role"] in ("llm", "agent"):
        why = over_budget(conn, settings, channel)
        if why:
            run_after = hold_until(conn, settings)
            log.warning("story %s: %s, %s waits until %s", story_id, why, stage, run_after)
    conn.execute("update stories set stage = %s, note = %s, updated_at = now() where id = %s",
                 (stage, detail, story_id))
    job_id = queue.enqueue(conn, story_id, stage, entry["role"], run_after=run_after,
                           max_attempts=max_attempts(entry, settings))
    if why:
        hold(conn, job_id, why)
    return stage
