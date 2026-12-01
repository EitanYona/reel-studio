"""Which stage comes next for a story, and moving the story there."""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone
from typing import Any

import psycopg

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
    max_rounds = int(channel.get("review", {}).get("max_rounds", 2))
    prev = None
    for entry in channel["pipeline"]:
        stage, art = entry["stage"], artifacts.get(artifact_kind(entry))
        if art is None:
            return stage, "missing"
        if prev is not None and not _newer(art, prev):
            return stage, "stale"
        if entry.get("on_fail") and (art.get("meta") or {}).get("passed") is False:
            target = stage_entry(channel, entry["on_fail"])
            rounds = int(artifacts[artifact_kind(target)]["version"]) - 1
            if rounds < max_rounds:
                return target["stage"], f"{stage} failed, rewrite {rounds + 1}/{max_rounds}"
            return "parked", f"{stage} failed after {rounds} rewrite(s)"
        prev = art
    return "done", "all stages done"


# ---------- DB side ----------

def add_story(conn: psycopg.Connection, channel: str, topic: str) -> int:
    return conn.execute("insert into stories (channel, topic) values (%s, %s) returning id",
                        (channel, topic)).fetchone()["id"]


def load_artifacts(conn: psycopg.Connection, story_id: int) -> dict[str, dict[str, Any]]:
    rows = conn.execute("select * from artifacts where story_id = %s", (story_id,)).fetchall()
    return {r["kind"]: r for r in rows}


def cost_today(conn: psycopg.Connection) -> float:
    row = conn.execute("select coalesce(sum(usd), 0) as usd from costs"
                       " where created_at >= current_date").fetchone()
    return float(row["usd"])


def over_budget(conn: psycopg.Connection, settings: dict[str, Any] | None) -> bool:
    budget = ((settings or {}).get("limits") or {}).get("daily_budget_usd")
    return budget is not None and cost_today(conn) >= float(budget)


def tomorrow() -> datetime:
    now = datetime.now().astimezone()
    return (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)


def advance(conn: psycopg.Connection, story_id: int, channels: dict[str, dict[str, Any]],
            settings: dict[str, Any] | None = None) -> str:
    """Compute the story's next stage, store it, and queue its job. Returns the stage/status."""
    story = conn.execute("select * from stories where id = %s", (story_id,)).fetchone()
    if story is None or story["status"] != "active":
        return story["status"] if story else "missing"
    channel = channels.get(story["channel"])
    if channel is None:
        log.warning("story %s: channel %s not in config", story_id, story["channel"])
        return "active"
    if channel.get("planner") == "serial":
        from studio import serial
        return serial.advance(conn, story, channel, settings)
    stage, detail = next_stage(story, load_artifacts(conn, story_id), channel)
    if stage in ("done", "parked"):
        conn.execute("update stories set status = %s, stage = %s, note = %s, updated_at = now()"
                     " where id = %s", (stage, stage, detail, story_id))
        log.info("story %s: %s (%s)", story_id, stage, detail)
        return stage
    role = stage_entry(channel, stage)["role"]
    run_after = None
    if role in ("llm", "agent") and over_budget(conn, settings):
        run_after = tomorrow()
        log.warning("story %s: daily budget reached, %s waits until %s", story_id, stage, run_after)
    conn.execute("update stories set stage = %s, note = %s, updated_at = now() where id = %s",
                 (stage, detail, story_id))
    queue.enqueue(conn, story_id, stage, role, run_after=run_after)
    return stage
