"""Channel tasks: work that belongs to a channel, not to a story.

- `metrics`: read the numbers of published posts at 1h / 24h / 72h / 7d (studio/metrics.py).
- the daily tasks in channel.yaml `daily:` (each optional), once per local day per channel:
  `learn` (studio/learning.py), `trends` (studio/trends.py), `topics_refill` (studio/topics.py).

They live in `channel_tasks`, a second table on the same Postgres queue as story jobs (same claim,
retry, defer and stale-reclaim SQL in studio/queue.py), and run on the existing workers: a worker
takes a story job first and a channel task when it has none. The orchestrator schedules them.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable
from zoneinfo import ZoneInfo

import psycopg
from psycopg.types.json import Jsonb

from studio import queue
from studio.contracts import Defer, LLMResult

log = logging.getLogger("studio.tasks")

DAILY = ("learn", "trends", "topics_refill")      # in the order they run each day
ROLES = {"metrics": "publish", "learn": "llm", "trends": "llm", "topics_refill": "llm"}
# learn reads the numbers a metrics fetch is getting now; refill reads what learn and trends wrote today
WAITS_FOR = {"learn": ("metrics",), "topics_refill": ("learn", "trends")}
DEFAULT_AT = "06:00"


@dataclass
class TaskContext:
    task: dict[str, Any]            # channel_tasks row
    channel: dict[str, Any]         # the channel's config (channel.yaml + slug, dir)
    settings: dict[str, Any]
    conn: psycopg.Connection
    workdir: Path
    storage: Any = None
    llm: Any = None
    notify: Any = None              # (event, text, video=None) -> None, never raises
    now: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    def add_cost(self, result: LLMResult) -> None:
        self.conn.execute(
            "insert into costs (story_id, channel, task_id, provider, model, input_tokens, output_tokens, usd)"
            " values (null, %s, %s, %s, %s, %s, %s, %s)",
            (self.channel["slug"], self.task["id"], (self.settings.get("llm") or {}).get("provider", "llm"),
             result.model, result.input_tokens, result.output_tokens, result.usd))

    def model(self, purpose: str) -> tuple[str, str]:
        """(model, effort) for a judgement task. Quality rule: learning, topic writing and trend
        judgement run on the strongest configured model (llm.models.learn, else write) and never fall
        back to a cheaper one; a budget only defers the task and raises an alert."""
        conf = self.settings.get("llm") or {}
        models, effort = conf.get("models") or {}, conf.get("effort") or {}
        model = models.get(purpose) or models.get("learn") or models.get("write") or "claude-opus-5-5"
        return model, effort.get(purpose) or effort.get("learn") or effort.get("write") or "high"


Handler = Callable[[TaskContext], dict[str, Any] | None]


def handlers() -> dict[str, Handler]:
    from studio import learning, metrics, topics, trends
    return {"metrics": metrics.run_task, "learn": learning.run_task,
            "trends": trends.run_task, "topics_refill": topics.run_refill_task}


# ---------- config ----------

def _bool_or_block(value: Any, where: str) -> dict[str, Any] | None:
    if value in (None, False):
        return None
    if value is True:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"{where}: use true, false or a mapping")
    if value.get("enabled") is False:
        return None
    return {k: v for k, v in value.items() if k != "enabled"}


def _int(value: Any, where: str, lo: int, hi: int) -> int:
    try:
        n = int(value)
    except (TypeError, ValueError):
        raise ValueError(f"{where}: must be a whole number") from None
    if not lo <= n <= hi:
        raise ValueError(f"{where}: must be between {lo} and {hi}")
    return n


def parse_daily(raw: Any, where: str) -> dict[str, Any]:
    """Validate a channel.yaml `daily:` block into {at, learn?, trends?, topics_refill?}.
    Absent tasks are off. Raises ValueError naming the key."""
    if raw in (None, False):
        return {}
    if not isinstance(raw, dict):
        raise ValueError(f"{where}: must be a mapping (at, learn, trends, topics_refill)")
    unknown = sorted(set(raw) - {"at", *DAILY})
    if unknown:
        raise ValueError(f"{where}: unknown key(s) {', '.join(unknown)}; allowed: at, {', '.join(DAILY)}")
    at = str(raw.get("at") or DEFAULT_AT)
    try:
        hh, mm = (int(x) for x in at.split(":"))
        assert 0 <= hh < 24 and 0 <= mm < 60
    except Exception:
        raise ValueError(f"{where}.at: use a local time like \"06:00\"") from None
    out: dict[str, Any] = {"at": f"{hh:02d}:{mm:02d}"}
    learn = _bool_or_block(raw.get("learn"), f"{where}.learn")
    if learn is not None:
        out["learn"] = {"min_new": _int(learn.get("min_new", 1), f"{where}.learn.min_new", 1, 1000)}
    trends = _bool_or_block(raw.get("trends"), f"{where}.trends")
    if trends is not None:
        out["trends"] = {"max_searches": _int(trends.get("max_searches", 5), f"{where}.trends.max_searches", 1, 10),
                         "promote": bool(trends.get("promote", True))}
    refill = _bool_or_block(raw.get("topics_refill"), f"{where}.topics_refill")
    if refill is not None:
        below = _int(refill.get("below", 10), f"{where}.topics_refill.below", 1, 500)
        to = _int(refill.get("to", max(below * 2, 20)), f"{where}.topics_refill.to", 1, 1000)
        if to <= below:
            raise ValueError(f"{where}.topics_refill: to ({to}) must be more than below ({below})")
        out["topics_refill"] = {"below": below, "to": to}
    return out


def channel_tz(channel: dict[str, Any]) -> str:
    return (channel.get("publish") or {}).get("timezone") or "UTC"


def local_day(channel: dict[str, Any], now: datetime) -> str:
    return now.astimezone(ZoneInfo(channel_tz(channel))).date().isoformat()


# ---------- scheduling (the orchestrator calls this every tick) ----------

def add_task(conn: psycopg.Connection, channel: str, task: str, key: str,
             run_after: datetime | None = None, max_attempts: int = 3) -> int | None:
    """Queue a channel task. The same (channel, task, key) twice is a no-op (returns None)."""
    role = ROLES[task]
    row = conn.execute(
        "insert into channel_tasks (channel, task, key, role, run_after, max_attempts)"
        " values (%s, %s, %s, %s, coalesce(%s, now()), %s) on conflict do nothing returning id",
        (channel, task, key, role, run_after, max_attempts)).fetchone()
    if row:
        conn.execute("select pg_notify(%s, %s)", (f"jobs_{role}", f"task:{row['id']}"))
    return row["id"] if row else None


def schedule(conn: psycopg.Connection, channels: dict[str, dict[str, Any]], settings: dict[str, Any],
             now: datetime | None = None) -> list[int]:
    """Queue what is due: each enabled channel's daily tasks once per local day (from `daily.at`),
    and a metrics fetch for any channel with a post at a checkpoint. Idempotent."""
    from studio import metrics
    from studio.providers import make_metrics
    now = now or datetime.now(timezone.utc)
    made: list[int] = []
    try:
        reads_numbers = make_metrics(settings) is not None
    except ValueError:                     # a bad metrics.provider: doctor reports it
        reads_numbers = False
    enabled = {r["slug"] for r in conn.execute("select slug from channels where enabled")}
    for slug, channel in channels.items():
        daily = channel.get("daily") or {}
        if slug in enabled and any(t in daily for t in DAILY):
            tz = ZoneInfo(channel_tz(channel))
            local = now.astimezone(tz)
            hh, mm = (int(x) for x in daily.get("at", DEFAULT_AT).split(":"))
            if (local.hour, local.minute) >= (hh, mm):
                key = local.date().isoformat()
                for task in DAILY:
                    if task in daily:
                        tid = add_task(conn, slug, task, key, run_after=now)
                        if tid:
                            made.append(tid)
                            log.info("channel %s: %s queued for %s", slug, task, key)
        if reads_numbers and metrics.due(conn, slug, now):
            tid = add_task(conn, slug, "metrics", now.astimezone(timezone.utc).strftime("%Y-%m-%dT%H"),
                           run_after=now, max_attempts=4)
            if tid:
                made.append(tid)
    # a daily task still queued from an earlier day is not run late next to today's
    for slug, channel in channels.items():
        conn.execute("update channel_tasks set status = 'skipped', finished_at = now(),"
                     " last_error = coalesce(last_error, '') || ' (skipped: its day is over)'"
                     " where channel = %s and task <> 'metrics' and status = 'queued' and key < %s",
                     (slug, local_day(channel, now)))
    return made


def reclaim_stale(conn: psycopg.Connection, settings: dict[str, Any]) -> list[dict[str, Any]]:
    timeout = float((settings.get("workers") or {}).get("job_timeout_minutes", 30))
    return queue.reclaim_stale(conn, timeout, table="channel_tasks")


# ---------- running (a worker calls this) ----------

def _finish(conn: psycopg.Connection, task_id: int, result: dict[str, Any]) -> None:
    conn.execute("update channel_tasks set status = 'done', finished_at = now(), last_error = null, result = %s"
                 " where id = %s and status = 'running'", (Jsonb(result), task_id))


def process_task(conn: psycopg.Connection, task: dict[str, Any], settings: dict[str, Any],
                 channels: dict[str, dict[str, Any]], providers: dict[str, Any],
                 now: datetime | None = None, run: dict[str, Handler] | None = None) -> bool:
    """Run one claimed channel task. Returns True when it finished (done or skipped)."""
    import tempfile
    import traceback

    from studio import pipeline
    from studio.contracts import ProviderError
    notify = providers.get("notify")
    now = now or datetime.now(timezone.utc)
    channel = channels.get(task["channel"])
    try:
        if channel is None:
            raise Defer(now + timedelta(minutes=10), f"channel {task['channel']} is not in the config")
        if task["task"] != "metrics" and task["key"] < local_day(channel, now):
            conn.execute("update channel_tasks set status = 'skipped', finished_at = now(),"
                         " last_error = 'skipped: its day is over' where id = %s", (task["id"],))
            return True
        for before in WAITS_FOR.get(task["task"], ()):
            open_ = conn.execute("select 1 from channel_tasks where channel = %s and task = %s"
                                 " and (key = %s or task = 'metrics') and status in ('queued', 'running')"
                                 " and run_after < now() + interval '1 hour'",
                                 (task["channel"], before, task["key"])).fetchone()
            if open_:
                raise Defer(now + timedelta(minutes=10), f"waiting for today's {before}")
        if task["role"] == "llm":
            # budgets only raise alerts for the daily tasks: learning runs, on the same model
            why = pipeline.over_budget(conn, settings, channel)
            if why and notify:
                notify("problem", f"⚠️ {channel.get('name', task['channel'])}: {why}; the daily"
                                  f" {task['task']} still runs on the same model (budgets never downgrade it).")
        handler = (run or handlers())[task["task"]]
        from studio.worker import _Heartbeat
        with tempfile.TemporaryDirectory(prefix=f"studio-task-{task['id']}-") as tmp, \
                _Heartbeat(settings, task["id"], table="channel_tasks"):
            ctx = TaskContext(task=task, channel=channel, settings=settings, conn=conn, workdir=Path(tmp),
                              storage=providers.get("storage"), llm=providers.get("llm"), notify=notify,
                              now=now)
            result = handler(ctx) or {}
    except Defer as d:
        queue.defer(conn, task["id"], d.until, d.reason, table="channel_tasks")
        log.info("task %s (%s %s) waits until %s: %s", task["id"], task["task"], task["channel"], d.until, d.reason)
        return False
    except Exception as exc:  # noqa: BLE001 - every failure is recorded on the task
        retryable = exc.retryable if isinstance(exc, ProviderError) else True
        status = queue.fail(conn, task["id"], traceback.format_exc(), retryable, table="channel_tasks")
        log.warning("task %s (%s %s) failed, now %s: %s", task["id"], task["task"], task["channel"], status, exc)
        if status == "failed" and notify and task["task"] != "metrics":
            notify("problem", f"❌ {task['channel']}: daily {task['task']} failed: {str(exc)[:300]}")
        return False
    _finish(conn, task["id"], result)
    log.info("task %s done: %s for %s %s", task["id"], task["task"], task["channel"], result)
    return True
