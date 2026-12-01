"""Postgres-only job queue: SKIP LOCKED claims, LISTEN/NOTIFY wake-ups."""
from __future__ import annotations

from datetime import datetime
from typing import Any

import psycopg


def _channel(role: str) -> str:
    return f"jobs_{role}"


def enqueue(conn: psycopg.Connection, story_id: int, stage: str, role: str,
            run_after: datetime | None = None, max_attempts: int | None = None) -> int | None:
    """Queue a job. A second open job for the same story stage is a no-op (returns None)."""
    row = conn.execute(
        "insert into jobs (story_id, stage, role, run_after, max_attempts)"
        " values (%s, %s, %s, coalesce(%s, now()), coalesce(%s, 3))"
        " on conflict do nothing returning id",
        (story_id, stage, role, run_after, max_attempts)).fetchone()
    conn.execute("select pg_notify(%s, %s)", (_channel(role), str(story_id)))
    return row["id"] if row else None


def claim(conn: psycopg.Connection, role: str, worker_id: str) -> dict[str, Any] | None:
    return conn.execute(
        """update jobs set status = 'running', locked_by = %s, locked_at = now(),
                  attempts = attempts + 1
           where id = (select id from jobs
                       where status = 'queued' and role = %s and run_after <= now()
                       order by run_after, id
                       for update skip locked limit 1)
           returning *""", (worker_id, role)).fetchone()


def complete(conn: psycopg.Connection, job_id: int) -> None:
    conn.execute("update jobs set status = 'done', finished_at = now(), last_error = null"
                 " where id = %s and status = 'running'", (job_id,))


def fail(conn: psycopg.Connection, job_id: int, error: str, retryable: bool = True,
         backoff_seconds: float = 30) -> str | None:
    """Retry with exponential backoff until max_attempts, then failed. Returns the new status."""
    row = conn.execute(
        """update jobs set
             status = case when %(retry)s and attempts < max_attempts then 'queued' else 'failed' end::text,
             run_after = now() + %(base)s * power(2, greatest(attempts - 1, 0)) * interval '1 second',
             finished_at = case when %(retry)s and attempts < max_attempts then null else now() end,
             locked_by = null, locked_at = null, last_error = %(error)s
           where id = %(id)s and status = 'running'
           returning status""",
        {"retry": retryable, "base": backoff_seconds, "error": error, "id": job_id}).fetchone()
    return row["status"] if row else None


def defer(conn: psycopg.Connection, job_id: int, until: datetime, reason: str) -> None:
    """Back to the queue until `until`, giving back the attempt the claim used."""
    conn.execute("update jobs set status = 'queued', run_after = %s, attempts = greatest(attempts - 1, 0),"
                 " locked_by = null, locked_at = null, last_error = %s"
                 " where id = %s and status = 'running'", (until, f"waiting: {reason}", job_id))


def reclaim_stale(conn: psycopg.Connection, timeout_minutes: float) -> list[dict[str, Any]]:
    """Running jobs locked longer than the timeout go back to the queue (or fail when out of attempts)."""
    return conn.execute(
        """update jobs set
             status = case when attempts < max_attempts then 'queued' else 'failed' end::text,
             finished_at = case when attempts < max_attempts then null else now() end,
             locked_by = null, locked_at = null,
             last_error = coalesce(last_error || E'\\n', '') || 'timed out (worker lost)'
           where status = 'running' and locked_at < now() - %s * interval '1 minute'
           returning id, story_id, status""", (timeout_minutes,)).fetchall()


def listen(conn: psycopg.Connection, role: str) -> None:
    conn.execute(f'listen "{_channel(role)}"')


def wait(conn: psycopg.Connection, role: str, timeout: float) -> bool:
    """Block until a job for this role is announced or timeout. True when woken by NOTIFY."""
    listen(conn, role)
    for _ in conn.notifies(timeout=timeout, stop_after=1):
        return True
    return False
