"""Keep every enabled channel's topic bank full (topics.bank_size unused ideas, default 10).

The bank is topics.txt (lines first) plus the topics the stack added (table channel_topics).
./channels is read-only in the stack, so a refill writes nothing there: research younger than
three days is reused (the database first, then research.md); older, the niche is researched
again in memory and the result kept in channel_research. Ideas come from topics.propose().

The orchestrator tick only checks counts and starts a refill in a background thread with its
own database connection (one per channel at a time), so a slow LLM never holds up the tick.
A failed refill waits an hour before the next try; a channel left with no unused topic after a
failure gets one "problem" notice a day.
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Any

import psycopg

from studio import pipeline, topics

log = logging.getLogger("studio.refill")

BANK_SIZE = 10
RESEARCH_MAX_AGE = timedelta(days=3)
COOLDOWN = timedelta(hours=1)
ROUNDS = 3                    # propose calls per refill when the LLM repeats known topics
PROPOSE_MAX = 20              # topics.propose() asks for at most this many at once

_lock = threading.Lock()
_running: dict[str, threading.Thread] = {}


def bank_size(settings: dict[str, Any], channel: dict[str, Any]) -> int:
    """Channel `topic_bank:`, else studio.yaml `topics.bank_size`, else 10. 0 = no refill."""
    raw = channel.get("topic_bank")
    where = f"channel {channel.get('slug')}: topic_bank"
    if raw in (None, ""):
        raw = ((settings or {}).get("topics") or {}).get("bank_size")
        where = "studio.yaml: topics.bank_size"
    if raw in (None, ""):
        return BANK_SIZE
    if isinstance(raw, bool) or not str(raw).strip().isdigit():
        raise ValueError(f"{where} must be a whole number of at least 0, not {raw!r}")
    return int(raw)


def db_topics(conn: psycopg.Connection, slug: str) -> list[str]:
    return [r["topic"] for r in conn.execute(
        "select topic from channel_topics where channel = %s order by id", (slug,))]


def bank(conn: psycopg.Connection | None, channel: dict[str, Any], with_cancelled: bool = False) -> list[str]:
    """topics.txt lines first, then the topics the stack added, in order, deduped
    case-insensitively, without the ideas a person cancelled. Without a connection: the file only."""
    out = topics.read(channel)
    if conn is None:
        return out
    seen = {topics._key(t) for t in out}
    for t in db_topics(conn, channel["slug"]):
        if topics._key(t) not in seen:
            seen.add(topics._key(t))
            out.append(t)
    if with_cancelled:
        return out
    gone = {topics._key(t) for t in cancelled(conn, channel["slug"])}
    return [t for t in out if topics._key(t) not in gone]


def cancelled(conn: psycopg.Connection, slug: str) -> list[str]:
    """Ideas a person cancelled, oldest first ([] before migration 007 ran)."""
    try:
        return [r["topic"] for r in conn.execute(
            "select topic from cancelled_topics where channel = %s order by id", (slug,))]
    except psycopg.errors.UndefinedTable:
        return []


def cancel(conn: psycopg.Connection, channel: dict[str, Any], topic: str) -> str:
    """Leave an idea out of the bank for good (until restore). Returns the idea as the bank spells it.
    ValueError when it is not in the bank or a video of it was already started."""
    key = topics._key(topic)
    found = next((t for t in bank(conn, channel, with_cancelled=True) if topics._key(t) == key), None)
    if found is None:
        raise ValueError(f"not in the topic bank of {channel['slug']}: {topic}")
    if conn.execute("select 1 from stories where channel = %s and lower(topic) = lower(%s)"
                    " and not coalesce((meta->>'preview')::boolean, false) limit 1",
                    (channel["slug"], found)).fetchone():
        raise ValueError(f"a video of this idea was already started: {found}")
    conn.execute("insert into cancelled_topics (channel, topic) values (%s, %s) on conflict do nothing",
                 (channel["slug"], found))
    return found


def script_previews(conn: psycopg.Connection, slug: str, fmt: str | None) -> dict[str, dict[str, Any]]:
    """The latest script preview of each idea, keyed by the idea in lower case:
    {"id", "state": writing | ready | failed}."""
    rows = conn.execute(f"select distinct on (lower(topic)) id, topic, status from stories"
                        f" where channel = %s and format is not distinct from %s and {pipeline.SCRIPT_ONLY_SQL}"
                        f" order by lower(topic), id desc", (slug, fmt)).fetchall()
    word = {"active": "writing", "done": "ready"}
    return {r["topic"].lower(): {"id": r["id"], "state": word.get(r["status"], "failed")} for r in rows}


def write_script(conn: psycopg.Connection, channels: dict[str, dict[str, Any]], settings: dict[str, Any],
                 channel: dict[str, Any], topic: str, fmt: str | None) -> dict[str, Any]:
    """Write the script of a waiting idea now, without making the video (one script preview story that
    runs the writing steps on the stack's workers). When the idea later starts, its video uses this
    script (pipeline.adopt_script). Returns {"story_id", "state"}; one already written or being
    written is returned as it is. ValueError when the idea is not in the bank."""
    from studio import bible
    slug = channel["slug"]
    if channel.get("planner") == "serial" or bible.uses_bible(channel):
        raise ValueError("series episodes are written from the season, not from the idea bank")
    if fmt not in (channel.get("formats") or {None: None}):
        raise ValueError(f"channel {slug} has no format {fmt}")
    key = topics._key(topic)
    found = next((t for t in bank(conn, channel) if topics._key(t) == key), None)
    if found is None:
        raise ValueError(f"not a waiting idea of {slug}: {topic}")
    have = script_previews(conn, slug, fmt).get(found.lower())
    if have and have["state"] in ("writing", "ready"):
        return {"story_id": have["id"], "state": have["state"]}
    story_id = pipeline.add_story(conn, slug, found, format=fmt, meta={"preview": True, "script_only": True})
    pipeline.advance(conn, story_id, channels, settings)
    log.info("channel %s: writing a script preview of %s (story %s)", slug, found, story_id)
    return {"story_id": story_id, "state": "writing"}


def restore(conn: psycopg.Connection, channel: dict[str, Any], topic: str) -> str:
    """Bring a cancelled idea back into the bank. ValueError when it was not cancelled."""
    row = conn.execute("delete from cancelled_topics where channel = %s and lower(topic) = lower(%s)"
                       " returning topic", (channel["slug"], topics.clean(topic))).fetchone()
    if not row:
        raise ValueError(f"not a cancelled idea of {channel['slug']}: {topic}")
    return row["topic"]


def unused(conn: psycopg.Connection, channel: dict[str, Any], fmt: str | None) -> list[str]:
    """Bank topics with no story yet for (channel, format); previews don't count."""
    used = {r["topic"] for r in conn.execute(f"select topic from stories where {pipeline.COUNTED}",
                                             (channel["slug"], fmt))}
    return [t for t in bank(conn, channel) if t not in used]


def fewest_unused(conn: psycopg.Connection, channel: dict[str, Any]) -> int:
    """The fewest unused topics across the channel's formats (a series: premises)."""
    return min(len(unused(conn, channel, f)) for f in (list(channel.get("formats") or {}) or [None]))


def _age_ok(when: datetime) -> bool:
    return datetime.now(timezone.utc) - when <= RESEARCH_MAX_AGE


def recent_research(conn: psycopg.Connection, channel: dict[str, Any]) -> str | None:
    """Research text at most three days old: the database's latest, else research.md."""
    row = conn.execute("select * from channel_research where channel = %s order by created_at desc limit 1",
                       (channel["slug"],)).fetchone()
    if row and _age_ok(row["created_at"]):
        return topics.research_text(channel, row, row["created_at"].date().isoformat())
    p = topics.research_path(channel)
    if p.is_file() and _age_ok(datetime.fromtimestamp(p.stat().st_mtime, timezone.utc)):
        return topics.read_research(channel) or None
    return None


def store_research(conn: psycopg.Connection, slug: str, r: dict[str, Any]) -> None:
    from psycopg.types.json import Jsonb
    conn.execute("insert into channel_research (channel, brief, trending, sources, web)"
                 " values (%s, %s, %s, %s, %s)",
                 (slug, r.get("brief") or "", Jsonb(r.get("trending") or []), Jsonb(r.get("sources") or []),
                  bool(r.get("web"))))


def refill(conn: psycopg.Connection, settings: dict[str, Any], channel: dict[str, Any],
           llm: Any = None) -> list[dict[str, str]]:
    """Add just enough ideas to bring the fewest unused topics up to the bank size.
    Returns the ideas added. Raises when it could add none (the caller records the failure)."""
    slug = channel["slug"]
    missing = bank_size(settings, channel) - fewest_unused(conn, channel)
    if missing <= 0:
        return []
    if llm is None:
        from studio import ledger
        from studio.providers import make_llm
        llm = ledger.recorded(make_llm(settings), settings, "refill", channel)
    brief = recent_research(conn, channel)
    if brief is None:
        r = topics.research(settings, channel, llm, write=False)
        store_research(conn, slug, r)
        brief = topics.research_text(channel, r, datetime.now(timezone.utc).date().isoformat())
    used = [r["topic"] for r in conn.execute("select distinct topic from stories where channel = %s", (slug,))]
    avoid = bank(conn, channel, with_cancelled=True) + used     # a cancelled idea is not suggested again
    added: list[dict[str, str]] = []
    for _ in range(ROUNDS):
        want = missing - len(added)
        if want <= 0:
            break
        for idea in topics.propose(settings, channel, min(want, PROPOSE_MAX), avoid=avoid, llm=llm, brief=brief):
            avoid.append(idea["topic"])
            if len(added) >= missing:
                break
            row = conn.execute("insert into channel_topics (channel, topic, why, source) values (%s, %s, %s, 'auto')"
                               " on conflict do nothing returning id", (slug, idea["topic"], idea["why"])).fetchone()
            if row:
                added.append(idea)
    if not added:
        raise RuntimeError("the LLM proposed no new topics")
    if len(added) < missing:
        log.warning("channel %s: refill added %d of %d topics", slug, len(added), missing)
    conn.execute("insert into topic_refills (channel, ok_at) values (%s, now()) on conflict (channel)"
                 " do update set ok_at = now(), failed_at = null, error = null", (slug,))
    log.info("channel %s: added %d topic(s) to the bank", slug, len(added))
    return added


def record_failure(conn: psycopg.Connection, slug: str, error: str) -> None:
    conn.execute("insert into topic_refills (channel, failed_at, error) values (%s, now(), %s)"
                 " on conflict (channel) do update set failed_at = now(), error = excluded.error",
                 (slug, error[:500]))


def _run(settings: dict[str, Any], channel: dict[str, Any], connect: Any) -> None:
    slug = channel["slug"]
    try:
        conn = connect()
    except Exception:
        log.exception("channel %s: topic refill could not connect to the database", slug)
        return
    try:
        refill(conn, settings, channel)
    except Exception as exc:  # noqa: BLE001 - logged, retried after the cooldown
        log.exception("channel %s: topic refill failed (next try in an hour)", slug)
        try:
            record_failure(conn, slug, f"{type(exc).__name__}: {exc}")
        except Exception:
            log.exception("channel %s: could not record the refill failure", slug)
    finally:
        conn.close()


def running(slug: str) -> bool:
    with _lock:
        t = _running.get(slug)
        return bool(t and t.is_alive())


def start(settings: dict[str, Any], channel: dict[str, Any], connect: Any) -> threading.Thread | None:
    """Start a background refill for the channel unless one is already running."""
    slug = channel["slug"]
    with _lock:
        t = _running.get(slug)
        if t and t.is_alive():
            return None
        t = threading.Thread(target=_run, args=(settings, channel, connect), name=f"refill-{slug}", daemon=True)
        _running[slug] = t
        t.start()
        return t


def wait(timeout: float = 30.0) -> None:
    """Wait for the running refills (tests, shutdown)."""
    with _lock:
        threads = list(_running.values())
    for t in threads:
        t.join(timeout)


def check(conn: psycopg.Connection, settings: dict[str, Any], channels: dict[str, dict[str, Any]],
          enabled: set[str], notify: Any = None) -> list[str]:
    """Called by every orchestrator tick: start refills for enabled channels short of topics and
    send the daily problem notice. Returns the slugs a refill was started for. Needs
    settings.database_url (the refill thread opens its own connection)."""
    url = (settings or {}).get("database_url")
    started = []
    for slug in sorted(enabled & set(channels)):
        channel = channels[slug]
        try:
            size = bank_size(settings, channel)
        except ValueError as exc:
            log.warning("%s; no topic refill", exc)
            continue
        if size <= 0:
            continue
        left = fewest_unused(conn, channel)
        state = conn.execute(
            "select failed_at is not null as failed, failed_at > now() - %s as cooling,"
            " notified_on is distinct from current_date as may_notify, error"
            " from topic_refills where channel = %s", (COOLDOWN, slug)).fetchone()
        if left == 0 and state and state["failed"] and state["may_notify"] and notify:
            conn.execute("update topic_refills set notified_on = current_date where channel = %s", (slug,))
            notify("problem", f"⚠️ channel {slug} is out of topics and the automatic refill failed: "
                              f"{(state['error'] or '')[:200]}. Add topics: ./studio.sh topics add {slug} ...")
        if left >= size or (state and state["cooling"]) or running(slug):
            continue
        if not url:
            log.debug("channel %s: %d unused topic(s), no database_url for a refill", slug, left)
            continue
        if start(settings, channel, lambda: _connect(url)):
            log.info("channel %s: %d unused topic(s), refilling to %d", slug, left, size)
            started.append(slug)
    return started


def _connect(url: str) -> psycopg.Connection:
    from studio import db
    return db.connect(url)
