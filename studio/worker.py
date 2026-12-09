"""Workers: claim a job, run its stage, save artifacts, advance the story."""
from __future__ import annotations

import logging
import os
import socket
import tempfile
import threading
import time
import traceback
from pathlib import Path
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from studio import db, pipeline, queue
from studio.contracts import Defer, LLMResult, ProviderError, StageContext
from studio.stages import HANDLERS

log = logging.getLogger("studio.worker")
WORKER_APP = "studio-worker-"          # + role: application_name of a worker's listening connection


def _lazy_render(**kwargs):
    from studio.render.reel import render_reel
    return render_reel(**kwargs)


def build_providers(settings: dict[str, Any], role: str) -> dict[str, Any]:
    """Only what the role needs, so a tts worker never needs an LLM key."""
    from studio.notify import make_notify
    from studio.providers import make_agent, make_llm, make_publisher, make_storage, make_tts
    return {"storage": make_storage(settings),
            "llm": make_llm(settings) if role == "llm" else None,
            "tts": make_tts(settings) if role == "tts" else None,
            "agent": make_agent(settings) if role == "agent" else None,
            "publisher": make_publisher(settings) if role == "publish" else None,
            "render": _lazy_render,
            "notify": make_notify(settings)}


def _handler(channel: dict[str, Any], stage: str):
    if channel.get("planner") == "serial":
        from studio.serial_run import run_job
        return run_job
    return HANDLERS[stage]


class _Heartbeat:
    """Keeps a running job's locked_at fresh, so only a dead worker's job counts as stale
    (agent jobs can run for hours). Uses its own connection; a no-op without database_url."""

    def __init__(self, settings: dict[str, Any], job_id: int, every: float = 60.0):
        self.settings, self.job_id, self.every = settings, job_id, every
        self.stop = threading.Event()
        self.thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        try:
            conn = db.connect(self.settings)
        except Exception:  # noqa: BLE001 - no heartbeat is not fatal
            return
        with conn:
            while not self.stop.wait(self.every):
                conn.execute("update jobs set locked_at = now() where id = %s and status = 'running'",
                             (self.job_id,))

    def __enter__(self):
        if self.settings.get("database_url"):
            self.thread.start()
        return self

    def __exit__(self, *exc):
        self.stop.set()


def _artifact_io(conn: psycopg.Connection, story_id: int, job_id: int, storage, workdir: Path,
                 settings: dict[str, Any], stage: str | None = None, channel: str | None = None):
    def load_artifact(kind: str):
        row = conn.execute("select * from artifacts where story_id = %s and kind = %s",
                           (story_id, kind)).fetchone()
        if row is None:
            return None
        local = workdir / "in" / kind
        local.mkdir(parents=True, exist_ok=True)
        files = {}
        for name in row["files"]:
            storage.get(row["key_prefix"] + name, local / name)
            files[name] = local / name
        return row["meta"], files

    def save_artifact(kind: str, files: dict[str, Path], meta: dict[str, Any]) -> None:
        row = conn.execute("select version from artifacts where story_id = %s and kind = %s",
                           (story_id, kind)).fetchone()
        version = (row["version"] + 1) if row else 1
        prefix = f"stories/{story_id}/{kind}/{version}/"
        for name, path in files.items():       # upload first, then point the row at it
            storage.put(prefix + name, Path(path))
        conn.execute(
            """insert into artifacts (story_id, kind, key_prefix, files, meta, version, created_at)
               values (%s, %s, %s, %s, %s, %s, clock_timestamp())
               on conflict (story_id, kind) do update set
                 key_prefix = excluded.key_prefix, files = excluded.files, meta = excluded.meta,
                 version = artifacts.version + 1, created_at = clock_timestamp()""",
            (story_id, kind, prefix, Jsonb(list(files)), Jsonb(meta), version))

    def spawn_episodes(outline: dict[str, Any]) -> list[int]:
        """Episode 1 becomes the series root; queue a story for each later episode (idempotent)."""
        root = conn.execute("update stories set series_id = id, episode = 1 where id = %s returning *",
                            (story_id,)).fetchone()
        if pipeline.is_preview(root):          # a preview shows episode 1 only
            return []
        have = {r["episode"] for r in conn.execute("select episode from stories where series_id = %s",
                                                   (story_id,))}
        made = []
        for n, ep in enumerate(outline.get("episodes", [])[1:], start=2):
            if n in have:
                continue
            title = f"{outline.get('series_title') or root['topic']}, episode {n}: {ep.get('title', '')}"
            made.append(pipeline.add_story(conn, root["channel"], title[:300], format=root.get("format"),
                                           series_id=story_id, episode=n, meta={"outline": outline}))
        return made

    def add_cost(result: LLMResult) -> None:
        from studio import ledger
        provider = settings.get("llm", {}).get("provider", "llm")
        if ledger.kind_of(result) == "agent":
            from studio.providers import agent_provider
            provider = agent_provider(settings)
            # an agent on an API key reports no plan usage: its dollars are real
            if settings.get("llm", {}).get("provider") == "anthropic" and not result.plan:
                provider = "anthropic"
        ledger.insert(conn, result, provider=provider, stage=stage, channel=channel,
                      story_id=story_id, job_id=job_id)

    return load_artifact, save_artifact, add_cost, spawn_episodes


def _track(event: str, job: dict[str, Any], story: dict[str, Any] | None,
           channel: dict[str, Any] | None, began: float, **extra: Any) -> None:
    """Anonymous pipeline event (docs/telemetry.md): stage names and counts, never topics or text."""
    from studio import telemetry
    meta = (story or {}).get("meta") or {}
    telemetry.capture(event, {
        "stage": job.get("stage"), "role": job.get("role"), "attempt": job.get("attempts"),
        "format": (story or {}).get("format"), "planner": (channel or {}).get("planner"),
        "kind": "preview" if isinstance(meta, dict) and meta.get("preview") else "channel",
        "seconds": round(time.monotonic() - began, 1), **extra})


def _cpu_seconds() -> float:
    """CPU time of this process and of the children it waited for (ffmpeg, the claude CLI and
    what they started). Work done in other containers (the Kokoro server) is not in it."""
    import resource
    me, kids = resource.getrusage(resource.RUSAGE_SELF), resource.getrusage(resource.RUSAGE_CHILDREN)
    return me.ru_utime + me.ru_stime + kids.ru_utime + kids.ru_stime


def _save_cpu(conn: psycopg.Connection, job_id: int, cpu0: float) -> None:
    try:
        conn.execute("update jobs set cpu_seconds = coalesce(cpu_seconds, 0) + %s where id = %s",
                     (round(_cpu_seconds() - cpu0, 2), job_id))
    except Exception:  # noqa: BLE001 - a missing column (old database) never fails a job
        log.debug("could not save the CPU time of job %s", job_id, exc_info=True)


def process_job(conn: psycopg.Connection, job: dict[str, Any], settings: dict[str, Any],
                channels: dict[str, dict[str, Any]], providers: dict[str, Any]) -> bool:
    """Run one claimed job. Returns True when the stage succeeded."""
    story = conn.execute("select * from stories where id = %s", (job["story_id"],)).fetchone()
    notify = providers.get("notify")
    began = time.monotonic()
    cpu0 = _cpu_seconds()
    channel = None
    try:
        channel = pipeline.story_channel(channels, story)
        if channel is None:      # removed from the config (or not loading): wait, as advance does
            from datetime import datetime, timedelta, timezone
            raise Defer(datetime.now(timezone.utc) + timedelta(minutes=10),
                        f"channel {story['channel']} (format {story.get('format')}) is not in the config")
        serial = channel.get("planner") == "serial"
        entry = {} if serial else pipeline.stage_entry(channel, job["stage"])
        handler = _handler(channel, entry.get("handler") or job["stage"])
        if job["role"] in ("llm", "agent"):    # budget is enforced right before any LLM/agent work
            why = pipeline.over_budget(conn, settings, channel)
            if why:
                raise Defer(pipeline.hold_until(conn, settings), why)
        with tempfile.TemporaryDirectory(prefix=f"studio-{job['id']}-") as tmp, \
                _Heartbeat(settings, job["id"]):
            workdir = Path(tmp)
            load, save, cost, spawn = _artifact_io(conn, story["id"], job["id"], providers["storage"],
                                            workdir, settings, stage=job["stage"], channel=story["channel"])
            ctx = StageContext(story=story, channel=channel, settings=settings, workdir=workdir,
                               llm=providers.get("llm"), tts=providers.get("tts"),
                               storage=providers["storage"], render=providers.get("render"),
                               publisher=providers.get("publisher"), stage=entry,
                               load_artifact=load, save_artifact=save, add_cost=cost,
                               notify=notify, conn=conn, spawn_episodes=spawn,
                               extra={"job": job, "agent": providers.get("agent")})
            handler(ctx)
    except Defer as d:
        queue.defer(conn, job["id"], d.until, d.reason)
        log.info("job %s (%s story %s) waits until %s: %s",
                 job["id"], job["stage"], job["story_id"], d.until, d.reason)
        return False
    except Exception as exc:  # noqa: BLE001 - every failure is recorded on the job
        retryable = exc.retryable if isinstance(exc, ProviderError) else True
        status = queue.fail(conn, job["id"], traceback.format_exc(), retryable)
        _track("pipeline_stage_failed", job, story, channel, began,
               final=status == "failed", error_type=type(exc).__name__)
        log.warning("job %s (%s story %s) failed, now %s: %s",
                    job["id"], job["stage"], job["story_id"], status, exc)
        if status == "failed":
            conn.execute("update stories set status = 'failed', note = %s, updated_at = now()"
                         " where id = %s", (f"{job['stage']}: {exc}"[:500], job["story_id"]))
            if notify:
                notify("problem", f"❌ story #{job['story_id']} failed at {job['stage']}: {str(exc)[:300]}"
                                  f"\n{story['topic'] if story else ''}")
        return False
    finally:
        _save_cpu(conn, job["id"], cpu0)
    queue.complete(conn, job["id"])
    log.info("job %s done: %s for story %s", job["id"], job["stage"], job["story_id"])
    _track("pipeline_stage_completed", job, story, channel, began)
    if job["role"] == "publish" or job["stage"] == "publish":
        _track("video_published", job, story, channel, began,
               platforms=sorted({str(p.get("platform")) for p in ((channel or {}).get("publish") or {}).get("platforms") or []
                                  if isinstance(p, dict)}))
    try:
        pipeline.advance(conn, job["story_id"], channels, settings, notify=notify)
        after = conn.execute("select status from stories where id = %s", (job["story_id"],)).fetchone()
        if story and after and story["status"] != "done" and after["status"] == "done":
            _track("video_created", job, story, channel, began)
        for row in conn.execute(   # episodes an outline just queued start right away
                "select s.id from stories s where s.series_id = %s and s.id <> s.series_id and s.status = 'active'"
                " and not exists (select 1 from jobs j where j.story_id = s.id)", (job["story_id"],)).fetchall():
            pipeline.advance(conn, row["id"], channels, settings, notify=notify)
    except Exception:  # the orchestrator retries advancing on its next tick
        log.exception("advance after job %s failed", job["id"])
    return True


def run_worker(role: str, once: bool = False, *, settings: dict[str, Any] | None = None,
               channels: dict[str, dict[str, Any]] | None = None,
               conn: psycopg.Connection | None = None, providers: dict[str, Any] | None = None,
               worker_id: str | None = None) -> bool:
    """Process jobs for a role. once=True handles at most one job; returns whether it ran one."""
    from studio.config import load_channels, load_settings, reload_channels
    settings = settings or load_settings(os.environ.get("STUDIO_CONFIG", "studio.yaml"))
    reload = channels is None and not once    # read from disk: pick up edits before every job
    channels = channels if channels is not None else load_channels(settings)
    conn = conn or db.connect(settings)
    providers = providers or build_providers(settings, role)
    worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{role}"
    if once:
        job = queue.claim(conn, role, worker_id)
        if job is None:
            return False
        process_job(conn, job, settings, channels, providers)
        return True

    from studio import health
    health.start(settings)
    listener = db.connect(settings)
    # named, so `studio doctor` can see which roles have a worker (pg_stat_activity)
    listener.execute("select set_config('application_name', %s, false)", (f"{WORKER_APP}{role}",))
    queue.listen(listener, role)
    poll = float(settings.get("workers", {}).get("poll_seconds", 5))
    log.info("worker %s waiting for %s jobs", worker_id, role)
    while True:
        job = queue.claim(conn, role, worker_id)
        if job:
            if reload:
                channels = reload_channels(settings, channels, log)
            process_job(conn, job, settings, channels, providers)
        else:
            queue.wait(listener, role, poll)


def drive_story(conn: psycopg.Connection, settings: dict[str, Any],
                channels: dict[str, dict[str, Any]], channel: str, topic: str,
                providers: dict[str, Any] | None = None, max_steps: int = 40, *,
                format: str | None = None, publish: bool = True,
                preview_seconds: float | None = None) -> dict[str, Any]:
    """Create a story and run it to done/parked in this process (run-once, preview).

    format: which of the channel's formats (default: its first; None for a channel without
    `formats:`). publish=False makes a preview: the story is marked meta.preview, its view has
    no publish stages (it cannot post, whoever runs it) and it counts for no limits.
    preview_seconds: narrate only the leading script lines that fit in about that many seconds."""
    import time

    from studio.config import channel_view
    from studio.orchestrator import sync_channels
    if channel not in channels:
        raise ValueError(f"no channel {channel!r}; have: {', '.join(channels) or 'none'}")
    formats = channels[channel].get("formats") or {}
    if format is None and formats:
        format = next(iter(formats))
    channel_view(channels[channel], format)        # ValueError for a format the channel lacks
    meta: dict[str, Any] = {}
    if not publish:
        meta["preview"] = True
    if preview_seconds is not None:
        meta["preview_seconds"] = float(preview_seconds)
    sync_channels(conn, channels)
    story_id = pipeline.add_story(conn, channel, topic, format=format, meta=meta)
    pipeline.advance(conn, story_id, channels, settings, notify=(providers or {}).get("notify"))
    built: dict[str, dict[str, Any]] = {}
    for _ in range(max_steps):
        story = conn.execute("select * from stories where id = %s", (story_id,)).fetchone()
        if story["status"] != "active":
            return story
        job = conn.execute("select * from jobs where story_id = %s and status = 'queued'"
                           " and run_after <= now() order by id limit 1", (story_id,)).fetchone()
        if job is None:
            # a worker of the running stack may hold this story's job: wait for it (bounded)
            deadline = time.monotonic() + 60 * float(settings.get("workers", {}).get("job_timeout_minutes", 30))
            while time.monotonic() < deadline and conn.execute(
                    "select 1 from jobs where story_id = %s and status = 'running'", (story_id,)).fetchone():
                time.sleep(2)
            if not conn.execute("select 1 from jobs where story_id = %s and status = 'queued'"
                                " and run_after <= now()", (story_id,)).fetchone() and \
                    conn.execute("select status from stories where id = %s", (story_id,)).fetchone()["status"] == "active":
                break
            continue
        role = job["role"]
        if providers is None and role not in built:
            built[role] = build_providers(settings, role)
        run_worker(role, once=True, settings=settings, channels=channels, conn=conn,
                   providers=providers or built[role], worker_id="run-once")
    story = conn.execute("select * from stories where id = %s", (story_id,)).fetchone()
    if story["status"] == "active":
        story = dict(story, note=(story["note"] or "") + " (stopped: nothing runnable now)")
    return story
