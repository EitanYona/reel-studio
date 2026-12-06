"""The publishing calendar's data: posts in a date range, the free posting times, the finished
videos with no time, and one post with everything its side peek shows. Reads only."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import psycopg

from studio import bible, pipeline, scheduler
from studio.cli_floor import SHORT, platforms_of

MAX_DAYS = 62


def _tz(conf: dict[str, Any]) -> ZoneInfo:
    try:
        return ZoneInfo(conf.get("timezone") or "UTC")
    except Exception:  # noqa: BLE001 - a bad zone shows in UTC instead of blanking the page
        return ZoneInfo("UTC")


def _kind(ch: dict[str, Any], fmt: str | None) -> str:
    if bible.uses_bible(ch) or ch.get("planner") == "serial":
        return "series"
    return "long" if fmt and "long" in str(fmt).lower() else "shorts"


def channel_info(channels: dict[str, dict[str, Any]], enabled: dict[str, bool]) -> dict[str, Any]:
    out = {}
    for n, (slug, ch) in enumerate(sorted(channels.items())):
        fmt = next(iter(ch.get("formats") or {}), None)
        view = pipeline.story_channel(channels, {"channel": slug, "format": fmt}) or {}
        pub = view.get("publish") or {}
        out[slug] = {"name": ch.get("name") or slug, "color": n % 8, "enabled": bool(enabled.get(slug)),
                     "timezone": pub.get("timezone") or "UTC", "slots": [str(s) for s in pub.get("slots") or []],
                     "days": pub.get("days"), "auto": pub.get("auto", True) is not False,
                     "type": _kind(ch, fmt),
                     "platforms": [SHORT.get(str(p.get("platform")), str(p.get("platform"))[:2].upper())
                                   for p in pub.get("platforms") or [] if isinstance(p, dict)]}
    return out


def _targets(conn: psycopg.Connection, ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    if not ids or conn.execute("select to_regclass('post_targets') as t").fetchone()["t"] is None:
        return {}
    out: dict[int, list[dict[str, Any]]] = {}
    for r in conn.execute("select post_id, platform, status, url, error from post_targets where post_id = any(%s)"
                          " order by id", (ids,)):
        out.setdefault(r["post_id"], []).append(dict(r))
    return out


def _state(row: dict[str, Any], targets: list[dict[str, Any]], now: datetime) -> str:
    if any(t["status"] == "failed" for t in targets):
        return "failed"
    if any(t["status"] == "waiting_account" for t in targets):
        return "waiting"
    if row["status"] == "ready":
        return "ready"
    if row["status"] == "handed" and row["slot_at"] and row["slot_at"] <= now:
        return "live"
    return "scheduled"


def _item(row: dict[str, Any], channels: dict[str, dict[str, Any]], info: dict[str, Any],
          targets: list[dict[str, Any]], now: datetime) -> dict[str, Any]:
    ch = info.get(row["channel"]) or {"timezone": "UTC", "name": row["channel"]}
    tz = _tz(ch)
    local = row["slot_at"].astimezone(tz) if row["slot_at"] else None
    return {"id": row["id"], "story_id": row["story_id"], "channel": row["channel"], "title": row["title"],
            "status": row["status"], "state": _state(row, targets, now),
            "slot_at": row["slot_at"].isoformat() if row["slot_at"] else None,
            "day": local.date().isoformat() if local else None, "time": local.strftime("%H:%M") if local else None,
            "type": _kind(channels.get(row["channel"]) or {}, row.get("format")), "episode": row.get("episode"),
            "goes_to": platforms_of(channels, row),
            "targets": [{"platform": t["platform"], "status": t["status"], "url": t["url"], "error": t["error"]}
                        for t in targets],
            "source": row.get("source") or "rocco", "can_edit": row["status"] in scheduler.CHANGEABLE,
            "can_move": row["status"] in scheduler.CHANGEABLE or _held(row, targets, now)}


def _held(row: dict[str, Any], targets: list[dict[str, Any]], now: datetime) -> bool:
    """A handed Direct Connect post a platform still holds for its time: it can still move there
    (scheduler.held; `post move` and `post now` ask the platform)."""
    return (row["status"] == "handed" and row.get("provider") == "direct" and bool(row["slot_at"])
            and row["slot_at"] > now and any(t["status"] == "scheduled" for t in targets))


def calendar(conn: psycopg.Connection, channels: dict[str, dict[str, Any]], start: date, end: date,
             now: datetime | None = None) -> dict[str, Any]:
    """Posts with a time from `start` to `end` (days, inclusive, in each channel's zone), the free
    posting times in that range and every post with no time (Ready, no slot)."""
    now = now or datetime.now(timezone.utc)
    if end < start:
        start, end = end, start
    if (end - start).days > MAX_DAYS:
        end = start + timedelta(days=MAX_DAYS)
    lo = datetime.combine(start, time(0), tzinfo=timezone.utc) - timedelta(days=1)
    hi = datetime.combine(end, time(0), tzinfo=timezone.utc) + timedelta(days=2)
    enabled = {r["slug"]: r["enabled"] for r in conn.execute("select slug, enabled from channels")}
    info = channel_info(channels, enabled)
    rows = [dict(r) for r in conn.execute(
        f"select {scheduler.POST_COLS}, s.source from posts p join stories s on s.id = p.story_id"
        " where (p.slot_at >= %s and p.slot_at < %s) or p.status = 'ready' order by p.slot_at nulls first, p.id",
        (lo, hi))]
    targets = _targets(conn, [r["id"] for r in rows])
    posts, ready = [], []
    for r in rows:
        item = _item(r, channels, info, targets.get(r["id"], []), now)
        if r["slot_at"] is None:
            ready.append(item)
        elif start.isoformat() <= item["day"] <= end.isoformat():
            posts.append(item)
    free = []
    for slug in sorted(channels):
        fmt = next(iter(channels[slug].get("formats") or {}), None)
        conf = (pipeline.story_channel(channels, {"channel": slug, "format": fmt}) or {}).get("publish") or {}
        if not conf.get("slots"):
            continue
        tz = _tz(conf)
        try:
            times = scheduler.free_slots(conn, slug, conf, now)
        except Exception:  # noqa: BLE001 - one broken channel config must not blank the calendar
            continue
        for s in times:
            local = s.astimezone(tz)
            if start <= local.date() <= end:
                free.append({"channel": slug, "slot_at": s.isoformat(), "day": local.date().isoformat(),
                             "time": local.strftime("%H:%M")})
    return {"from": start.isoformat(), "to": end.isoformat(), "now": now.isoformat(), "channels": info,
            "posts": posts, "free": free, "ready": ready}


def post_detail(conn: psycopg.Connection, channels: dict[str, dict[str, Any]], post_id: int,
                storage: Any = None, now: datetime | None = None) -> dict[str, Any] | None:
    """One post as the side peek shows it."""
    from studio.cli_posts import _cover_meta, captions
    now = now or datetime.now(timezone.utc)
    row = scheduler.get(conn, post_id)
    if row is None:
        return None
    row = dict(row)
    enabled = {r["slug"]: r["enabled"] for r in conn.execute("select slug, enabled from channels")}
    info = channel_info(channels, enabled)
    targets = _targets(conn, [post_id]).get(post_id, [])
    item = _item(row, channels, info, targets, now)
    ch = channels.get(row["channel"]) or {}
    view = pipeline.story_channel(channels, row) or {}
    conf = view.get("publish") or {}
    tz = _tz(conf)
    story = conn.execute("select * from stories where id = %s", (row["story_id"],)).fetchone()
    art = conn.execute("select * from artifacts where story_id = %s and files ? 'final.mp4' order by id desc limit 1",
                       (row["story_id"],)).fetchone()
    vmeta = dict((art or {}).get("meta") or {})
    item.update(
        channel_name=ch.get("name") or row["channel"], timezone=str(tz),
        local=row["slot_at"].astimezone(tz).strftime("%a %d %b %Y, %H:%M") if row["slot_at"] else None,
        season=(story["meta"] or {}).get("season") if story else None,
        provider=row["provider"], ref=row["ref"],
        platforms=[{"platform": str(p.get("platform")), "short": SHORT.get(str(p.get("platform")), "?"),
                    "name": p.get("name") or p.get("account") or ""}
                   for p in conf.get("platforms") or [] if isinstance(p, dict)],
        video={"seconds": vmeta.get("seconds") or vmeta.get("duration"), "width": vmeta.get("width"),
               "height": vmeta.get("height"), "url": f"/media/{row['story_id']}/final.mp4",
               "cover": f"/media/{row['story_id']}/cover.jpg" if art and "cover.jpg" in (art["files"] or []) else None,
               "made": art["created_at"].isoformat() if art else None},
        stages=[e["stage"] for e in view.get("pipeline") or []],
        history=[{"at": h["at"].isoformat(), "by": h["by"], "action": h["action"], "after": h["after"],
                  "undone": h["undone"], "id": h["id"]} for h in conn.execute(
            "select id, at, by, action, after, undone from changes where post_id = %s order by id", (post_id,))])
    from studio import release
    item["release"] = release.window(conn, row, now)          # uploaded, not live: what can still change
    item["can_change"] = item["release"]["open"]               # caption, settings, platforms, delete
    if item["release"]["uploaded"]:
        item["can_edit"] = False          # cover and unschedule: a platform already holds the video
    item["caption"] = {"text": "", "platforms": {}}
    item["cover_meta"] = {"source": "render"}
    if storage is not None and art is not None:
        try:
            item["caption"] = captions(conn, storage, row)
            item["cover_meta"] = _cover_meta(storage, dict(art))
            from studio import post_edit
            item["own"] = post_edit.read(conn, storage, row)
        except Exception:  # noqa: BLE001 - storage trouble: the rest of the peek still shows
            pass
    if row["status"] in scheduler.CHANGEABLE and conf.get("slots"):
        after, before = scheduler._episode_bounds(conn, row)
        item["next_free"] = [{"slot_at": s.isoformat(), "local": s.astimezone(tz).strftime("%a %d %b · %H:%M")}
                             for s in scheduler.free_slots(conn, row["channel"], conf, now, after=after,
                                                           before=before, limit=3)]
    return item
