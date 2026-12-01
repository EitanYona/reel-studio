"""Post numbers: read each published post at 1h, 24h, 72h and 7d after its slot.

A checkpoint is due from its time until the next checkpoint's time (7d: until 8 days). While it
has no `post_metrics` row the hourly schedule retries it (an empty fetch = not live yet); once the
next checkpoint is due, the missed one is given up.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from studio.contracts import Metrics, MetricsSource, ProviderError, PublishedPost
from studio.providers import make_metrics

log = logging.getLogger(__name__)

CHECKPOINTS: list[tuple[str, timedelta]] = [
    ("1h", timedelta(hours=1)),
    ("24h", timedelta(hours=24)),
    ("72h", timedelta(hours=72)),
    ("7d", timedelta(days=7)),
]
LAST_UNTIL = timedelta(days=8)   # the 7d checkpoint is tried until then


def checkpoint_at(slot_at: datetime, now: datetime) -> str | None:
    """The checkpoint whose window holds `now`, or None (too early, or past 8 days)."""
    age = now - slot_at
    for i, (name, off) in enumerate(CHECKPOINTS):
        until = CHECKPOINTS[i + 1][1] if i + 1 < len(CHECKPOINTS) else LAST_UNTIL
        if off <= age < until:
            return name
    return None


def due_posts(conn: psycopg.Connection, slug: str, now: datetime) -> list[tuple[dict[str, Any], str]]:
    """(post row + story format, checkpoint) for the channel's posts whose current checkpoint has no row yet."""
    rows = conn.execute(
        "select p.*, s.format,"
        "  coalesce((select array_agg(distinct m.checkpoint) from post_metrics m"
        "            where m.story_id = p.story_id), '{}') as have"
        " from posts p join stories s on s.id = p.story_id"
        " where p.channel = %s and p.ref is not null and p.slot_at <= %s and p.slot_at > %s"
        " order by p.slot_at",
        (slug, now - CHECKPOINTS[0][1], now - LAST_UNTIL)).fetchall()
    out = []
    for row in rows:
        cp = checkpoint_at(row["slot_at"], now)
        if cp and cp not in (row["have"] or []):
            out.append((row, cp))
    return out


def due(conn: psycopg.Connection, slug: str, now: datetime) -> bool:
    return bool(due_posts(conn, slug, now))


def _platforms(channel: dict[str, Any], row: dict[str, Any]) -> list[str]:
    """channel.yaml publish.platforms names for the story's format; else what the publisher recorded."""
    from studio.config import channel_view
    try:
        view = channel_view(channel, row.get("format")) if channel.get("formats") else channel
        names = [str(p.get("platform")) for p in (view.get("publish") or {}).get("platforms") or []
                 if isinstance(p, dict) and p.get("platform")]
    except ValueError:
        names = []
    if names:
        return names
    detail = row.get("detail") or {}
    if detail.get("platforms"):
        return [str(p) for p in detail["platforms"] if p]
    return [str(i.get("platform")) for i in detail.get("integrations") or [] if isinstance(i, dict)]


def _insert(conn: psycopg.Connection, post: PublishedPost, checkpoint: str, items: list[Metrics]) -> int:
    n = 0
    for m in items:
        cur = conn.execute(
            "insert into post_metrics (story_id, channel, platform, checkpoint, views, likes, comments,"
            " shares, saves, avg_watch_seconds, retention, follower_delta, url, raw, fetched_at)"
            " values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)"
            " on conflict (story_id, platform, checkpoint) do nothing",
            (post.story_id, post.channel, m.platform, checkpoint, m.views, m.likes, m.comments, m.shares,
             m.saves, m.avg_watch_seconds, m.retention, m.follower_delta, m.url, Jsonb(m.raw or {}),
             m.fetched_at))
        n += cur.rowcount
    return n


def _source_provider(settings: dict[str, Any]) -> str | None:
    """The posts.provider the metrics source can read: the publisher's name for `auto`; None (any)
    for the fake source."""
    conf = settings.get("metrics") or {}
    if (conf.get("provider") or "auto") == "auto":
        return str((settings.get("publish") or {}).get("provider") or "") or None
    return None


def run_task(ctx: Any) -> dict[str, Any]:
    """The `metrics` channel task: fetch and store the numbers of every due post of the channel."""
    source: MetricsSource | None = make_metrics(ctx.settings)
    if source is None:
        return {"skipped": "no metrics source"}
    if hasattr(source, "now"):
        source.now = ctx.now     # the fake source picks its numbers by post age
    slug = ctx.channel["slug"]
    want = _source_provider(ctx.settings)
    due_list = [(row, cp) for row, cp in due_posts(ctx.conn, slug, ctx.now)
                if want is None or row["provider"] == want]   # a ref from another publisher means nothing here
    rows = errors = 0
    for row, checkpoint in due_list:
        post = PublishedPost(story_id=row["story_id"], channel=slug, provider=row["provider"], ref=row["ref"],
                             detail=row["detail"] or {}, slot_at=row["slot_at"],
                             platforms=_platforms(ctx.channel, row))
        try:
            items = source.fetch_metrics(post)
        except ProviderError as e:
            if e.retryable and len(due_list) == 1:
                raise
            errors += 1
            log.warning("metrics for story %s (%s) failed: %s", post.story_id, checkpoint, e)
            continue
        rows += _insert(ctx.conn, post, checkpoint, items)
    return {"posts": len(due_list), "rows": rows, "errors": errors}
