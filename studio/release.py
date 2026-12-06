"""After the upload, before it goes live (owner 2026-12-06).

A post handed to the publisher used to be fixed. Like Postiz, which keeps a queued post editable until
its time (text, settings and delete), a post here stays changeable while a platform still holds it:
its caption, title and settings are sent again to every platform that has it, and delete takes it off
each of them. What each platform allows:

  not sent yet (queued)      everything: the next step sends the new text
  YouTube, held (publishAt)  title, description, tags, privacy, made for kids; delete removes the video
  Facebook, held             description and title; delete removes the Reel
  Instagram, container made  caption (a new container is made); delete drops the container
  TikTok, sent               nothing: TikTok has no edit or delete for apps
  Postiz, queued             caption and settings (sent again to Postiz); delete removes it there

Once a post is live, it is changed on the platform itself."""
from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from studio import pipeline
from studio.cli_common import CliError

OURS = ("ready", "scheduled")
SENT_AWAY = ("live", "sent", "failed", "skipped")      # post_targets states nothing can change any more


def _targets(conn, post_id: int) -> list[dict[str, Any]]:
    if conn.execute("select to_regclass('post_targets') as t").fetchone()["t"] is None:
        return []
    return [dict(r) for r in conn.execute("select * from post_targets where post_id = %s order by id", (post_id,))]


def target_can(t: dict[str, Any]) -> tuple[list[str], str | None]:
    """What can still change on one platform: (["caption", "settings", "remove"], why not)."""
    st, plat = t["status"], t["platform"]
    if st == "live":
        return [], f"it is live on {plat}: change it there"
    if st in ("failed", "skipped"):
        return [], None
    if st == "sent" or (plat == "tiktok" and t.get("remote_id")):
        return [], "TikTok has it now and lets apps change nothing: change it in the TikTok app"
    if not t.get("remote_id"):
        return ["caption", "settings", "remove"], None
    if plat == "youtube":
        return ["caption", "settings", "remove"], None
    if plat == "facebook":
        return ["caption", "remove"], None
    if plat == "instagram":
        if st == "processing":       # mid-upload: a new caption waits until Instagram has it
            return ["remove"], "Instagram is still taking the upload: change the caption in a minute"
        return ["caption", "remove"], None
    return [], f"{plat} can't change a post it already has"


def window(conn, row: dict[str, Any], now: datetime | None = None) -> dict[str, Any]:
    """Can this post still change, and where? {"open", "handed", "why", "targets": [{platform, status, can, why}]}."""
    now = now or datetime.now(UTC)
    targets = [{**t, **dict(zip(("can", "why"), target_can(t)))} for t in _targets(conn, row["id"])]
    view = [{k: t[k] for k in ("platform", "status", "can", "why")} for t in targets]
    # uploaded: a platform already has the video. Direct Connect uploads to YouTube hours early while
    # the post stays `scheduled` until Instagram and TikTok go at the minute, so status alone can't say.
    uploaded = row["status"] == "handed" or any(t.get("remote_id") and t["status"] not in SENT_AWAY for t in targets)
    base = {"handed": row["status"] == "handed", "uploaded": uploaded, "targets": view}
    if row["status"] in OURS:
        return {**base, "open": True, "why": None}
    if row["status"] != "handed":
        return {**base, "open": False, "why": f"the post is {row['status']}"}
    if row.get("slot_at") and row["slot_at"] <= now:
        return {**base, "open": False, "why": "it is live: change it on the platform"}
    if row.get("provider") == "direct":
        if any(t["can"] for t in targets):
            return {**base, "open": True, "why": None}
        why = next((t["why"] for t in targets if t["why"]), "every platform has it already")
        return {**base, "open": False, "why": why}
    if any(k in str(row.get("provider") or "").lower() for k in ("postiz", "fake")):
        return {**base, "open": True, "why": None}
    return {**base, "open": False, "why": "handed to the publisher: change it on the platform"}


def need_open(conn, row: dict[str, Any], what: str = "change") -> dict[str, Any]:
    w = window(conn, row)
    if not w["open"]:
        raise CliError(f"post #{row['id']} can't {what} any more: {w['why']}", "change it on the platform now")
    return w


def needs_sync(conn, row: dict[str, Any]) -> bool:
    """Does a change have to be sent to the platforms? (handed, or a platform already has the upload)"""
    return row["status"] == "handed" or any(t.get("remote_id") and t["status"] not in SENT_AWAY
                                            for t in _targets(conn, row["id"]))


def fresh(conn, settings: dict[str, Any], channels: dict[str, dict[str, Any]], storage,
          row: dict[str, Any]) -> tuple[str, str, list[dict[str, Any]]]:
    """(title, caption, platforms) as the publish step would build them now, from the post's current files."""
    from studio import cli_posts, post_edit
    view = pipeline.story_channel(channels, {"channel": row["channel"], "format": row.get("format")}) or {}
    plats = list((view.get("publish") or {}).get("platforms") or [])
    caps = cli_posts.captions(conn, storage, row)
    own = caps.get("platforms") or {}
    out = []
    for p in plats:
        name = str(p.get("platform") or "").lower()
        s = dict(p.get("settings") or {})
        if own.get(name) and not s.get("caption"):
            s["caption"] = own[name]
        out.append({**p, "settings": s})
    data = post_edit.read(conn, storage, row)
    provider = str(row.get("provider") or (settings.get("publish") or {}).get("provider") or "")
    out = post_edit.apply(out, {"platforms": data["platforms"], "settings": data["settings"]}, provider)
    title = cli_posts._script_title(conn, settings, row["story_id"]) or row.get("title") or ""
    return title, caps.get("text") or "", out


def _publisher(settings: dict[str, Any]):
    from studio.providers import make_publisher
    return make_publisher(settings)


def sync(conn, settings: dict[str, Any], channels: dict[str, dict[str, Any]], storage,
         row: dict[str, Any]) -> dict[str, Any]:
    """Send the post's current caption, title and settings to every platform that has it.
    {"changed": [{platform}], "kept": [{platform, reason}]}; {} when nothing was sent yet."""
    from studio import scheduler
    if not needs_sync(conn, row):
        return {}
    pub = _publisher(settings)
    if pub is None or not hasattr(pub, "update"):
        return {"changed": [], "kept": [{"platform": "all", "reason": "this publisher can't change a post it has"}]}
    title, caption, plats = fresh(conn, settings, channels, storage, row)
    res = pub.update(dict(row), title=title, caption=caption, platforms=plats)
    scheduler.wake(conn, row["story_id"])
    return res


def remove(conn, settings: dict[str, Any], row: dict[str, Any], platforms: list[str] | None = None) -> dict[str, Any]:
    """Take the post off the platforms that have it (all, or `platforms`). {"removed": [...], "kept": [...]}."""
    if not needs_sync(conn, row):
        return {"removed": [], "kept": []}
    pub = _publisher(settings)
    if pub is None or not hasattr(pub, "remove"):
        raise CliError("this publisher can't take back a post it has", "delete it on the platform")
    return pub.remove(dict(row), platforms=platforms)


def say(res: dict[str, Any]) -> list[str]:
    """Lines for the terminal: what each platform did with the change."""
    lines = []
    if res.get("changed"):
        lines.append("  changed on: " + ", ".join(c["platform"] for c in res["changed"]))
    if res.get("removed"):
        lines.append("  taken off: " + ", ".join(c["platform"] for c in res["removed"]))
    for k in res.get("kept") or []:
        lines.append(f"  {k['platform']} kept it as it was: {k['reason']}")
    return lines

