"""Each video's status, worked out from the tables on every request. Nothing is stored.

Buckets (docs/dashboard.md):
  upnext       a topic in the channel's topic file with no story yet
  production   an active story without a finished video
  ready        a finished video with no scheduled post (waiting for a slot, or publishing is off)
  scheduled    a post Postiz accepted whose slot is ahead, nothing published yet
  live         a post published on at least one platform (or, without a Postiz answer, its slot passed)
  attention    parked or failed stories, failed or late posts, stalled queues, channels out of topics
"""
from __future__ import annotations

import json
import tempfile
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import psycopg

from studio import bible, pipeline
from studio.config import channel_view

RECENT = timedelta(days=7)          # parked, failed and unposted videos older than this drop off
LIVE_WINDOW = timedelta(hours=24)   # "Live" shows posts of the last 24 hours
LATE = timedelta(minutes=15)        # queued in Postiz this long after its slot: late
STALLED = timedelta(minutes=10)     # jobs ready this long with no worker taking them: stalled
TOPICS_SHOWN = 10
ACTIVITY_WINDOW = timedelta(hours=24)   # the factory log: job events of the last day
ACTIVITY_SHOWN = 40

PLATFORMS = {"instagram": "IG", "instagram-standalone": "IG", "facebook": "FB", "tiktok": "TT",
             "youtube": "YT", "x": "X", "linkedin": "IN", "linkedin-page": "IN", "threads": "TH",
             "pinterest": "PI", "bluesky": "BS", "reddit": "RD"}
PLATFORM_NAMES = {"IG": "Instagram", "FB": "Facebook", "TT": "TikTok", "YT": "YouTube", "X": "X",
                  "IN": "LinkedIn", "TH": "Threads", "PI": "Pinterest", "BS": "Bluesky", "RD": "Reddit"}
ROLE_NAMES = {"llm": "Script & review", "tts": "Voice", "render": "Render", "publish": "Publish",
              "agent": "Agent"}


# ---------- script.json, read once per version ----------

class Scripts:
    """script.json of each story, cached by (story, version): titles and captions."""

    def __init__(self, storage: Any):
        self.storage = storage
        self._cache: dict[tuple[int, int], dict[str, Any]] = {}
        self._lock = threading.Lock()

    def get(self, art: dict[str, Any] | None) -> dict[str, Any]:
        if not art or "script.json" not in (art.get("files") or []):
            return {}
        key = (int(art["story_id"]), int(art["version"]))
        with self._lock:
            if key in self._cache:
                return self._cache[key]
        try:
            data = json.loads(read_text(self.storage, art["key_prefix"] + "script.json"))
            data = data if isinstance(data, dict) else {}
        except Exception:  # noqa: BLE001 - a missing or broken script just shows the topic
            data = {}
        with self._lock:
            self._cache[key] = data
        return data


DEMO = "demo"   # the sample channel shipped in channels/demo


def shown(conn: psycopg.Connection, channels: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The channels the dashboard lists: the shipped demo only once someone uses it (it is on, or has
    made videos), so a new studio shows its own channels and not a sample nobody made."""
    demo = channels.get(DEMO)
    if demo is None:
        return channels
    row = conn.execute("select enabled from channels where slug = %s", (DEMO,)).fetchone()
    on = bool(row["enabled"]) if row else bool(demo.get("enabled"))
    if on or conn.execute("select 1 from stories where channel = %s limit 1", (DEMO,)).fetchone():
        return channels
    return {s: c for s, c in channels.items() if s != DEMO}


def read_text(storage: Any, key: str) -> str:
    local = getattr(storage, "_path", None)
    if local is not None:
        return local(key).read_text()
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "f"
        storage.get(key, path)
        return path.read_text()


# ---------- helpers ----------

def _iso(when: datetime | None) -> str | None:
    return when.isoformat() if when else None


def _secs(start: datetime | None, end: datetime | None) -> int | None:
    return max(0, round((end - start).total_seconds())) if start and end else None


def platform_label(identifier: str | None) -> str:
    ident = (identifier or "").lower()
    if ident in PLATFORMS:
        return PLATFORMS[ident]
    for key, label in PLATFORMS.items():
        if ident.startswith(key):
            return label
    return (ident[:2] or "?").upper()


def _stages(channel: dict[str, Any] | None, fmt: str | None) -> list[str]:
    if not channel:
        return []
    try:
        view = channel_view(channel, fmt)
    except ValueError:
        view = channel
    return [e["stage"] for e in view.get("pipeline") or [] if isinstance(e, dict) and e.get("stage")]


def _video_art(arts: dict[str, dict[str, Any]]) -> dict[str, Any] | None:
    for art in arts.values():
        if "final.mp4" in (art.get("files") or []):
            return art
    return None


def _job_state(job: dict[str, Any] | None) -> dict[str, Any]:
    if not job:
        return {"status": "none"}
    err = (job.get("last_error") or "").strip()
    out = {"status": job["status"], "stage": job["stage"], "role": job["role"],
           "attempt": job["attempts"], "max_attempts": job["max_attempts"],
           "since": _iso(job.get("locked_at") if job["status"] == "running" else job.get("created_at")),
           "run_after": _iso(job.get("run_after")), "reason": None}
    if job["status"] == "queued" and err.startswith("waiting:"):
        out.update(status="waiting", reason=err[len("waiting:"):].strip())
    elif job["status"] == "queued" and job["attempts"] and err:
        out.update(status="retrying", reason=err.splitlines()[-1][:200])
    return out


def _platforms(post: dict[str, Any], snap: dict[str, Any]) -> list[dict[str, Any]]:
    states, postiz_ok = snap.get("posts") or {}, bool(snap.get("ok"))
    # Postiz's list only proves a post is gone when it covers the slot and was read after the
    # post was scheduled; otherwise an unseen id is just not checked yet (next refresh).
    rng, checked, slot, sent = snap.get("range"), snap.get("checked"), post.get("slot_at"), post.get("posted_at")
    covered = ((rng is None or slot is None or rng[0] <= slot <= rng[1])
               and (checked is None or sent is None or sent <= checked))
    detail = post.get("detail") or {}
    ids = [i for i in str(post.get("ref") or "").split(",") if i and i != "None"]
    integs = detail.get("integrations") or []
    out = []
    for n, pid in enumerate(ids):
        integ = integs[n] if n < len(integs) and isinstance(integs[n], dict) else {}
        seen = states.get(pid)
        ident = (seen or {}).get("platform") or integ.get("platform")
        label = platform_label(ident)
        if seen:
            state, error, url = seen["state"], seen.get("error"), seen.get("url")
        elif postiz_ok and covered:
            state, error, url = "missing", "Postiz has no post with this id (deleted there?)", None
        else:
            state, error, url = "unknown", None, None
        out.append({"label": label, "name": PLATFORM_NAMES.get(label, ident or label), "post_id": pid,
                    "state": state, "error": error, "url": url})
    if not ids and post.get("slot_at"):
        out = [{"label": platform_label(i.get("platform")), "name": i.get("name") or i.get("platform"),
                "post_id": None, "state": "unknown", "error": None, "url": None} for i in integs]
    return out


def _booked(ch: dict[str, Any] | None, story: dict[str, Any]) -> list[dict[str, Any]]:
    """A booked post not handed to the publisher yet: the channel's platforms, all still to come."""
    try:
        view = channel_view(ch, story.get("format")) if ch else None
    except ValueError:
        view = ch
    return [{"label": platform_label(p.get("platform")), "name": PLATFORM_NAMES.get(platform_label(p.get("platform")),
             p.get("platform")), "post_id": None, "state": "queued", "error": None, "url": None}
            for p in ((view or {}).get("publish") or {}).get("platforms") or []]


# ---------- the overview ----------

def overview(conn: psycopg.Connection, settings: dict[str, Any], channels: dict[str, dict[str, Any]],
             scripts: Scripts, postiz: Any, now: datetime | None = None,
             kokoro: dict[str, Any] | None = None) -> dict[str, Any]:
    now = now or datetime.now(timezone.utc)
    rows = [dict(r) for r in conn.execute(
        "select s.id, s.channel, s.format, s.topic, s.status, s.stage, s.note, s.episode, s.series_id,"
        " s.created_at, s.updated_at, p.slot_at, p.ref, p.detail, p.posted_at, p.status as post_status"
        " from stories s left join posts p on p.story_id = s.id"
        " where not coalesce((s.meta->>'preview')::boolean, false)"
        " and not coalesce((s.meta->>'stopped')::boolean, false)"
        " and (s.status = 'active' or s.updated_at > %s or p.slot_at > %s)"
        " order by s.id", (now - RECENT, now - RECENT))]
    ids = [r["id"] for r in rows]
    arts: dict[int, dict[str, dict[str, Any]]] = {}
    jobs: dict[int, dict[str, Any]] = {}
    costs: dict[int, float] = {}
    if ids:
        for a in conn.execute("select story_id, kind, key_prefix, files, meta, version, created_at"
                              " from artifacts where story_id = any(%s)", (ids,)):
            arts.setdefault(a["story_id"], {})[a["kind"]] = dict(a)
        for j in conn.execute("select distinct on (story_id) * from jobs where story_id = any(%s)"
                              " and status in ('queued', 'running') order by story_id, id desc", (ids,)):
            jobs[j["story_id"]] = dict(j)
        for c in conn.execute("select story_id, sum(usd) as usd from costs where story_id = any(%s)"
                              " group by story_id", (ids,)):
            costs[c["story_id"]] = float(c["usd"])

    slots = [r["slot_at"] for r in rows if r["ref"] and r["slot_at"]]
    snap = postiz.snapshot(min(slots), max(slots)) if slots else postiz.snapshot(None, None)
    postiz_ok = bool(snap["ok"])

    out: dict[str, list[dict[str, Any]]] = {k: [] for k in
                                            ("attention", "production", "ready", "scheduled", "live")}
    for r in rows:
        ch = channels.get(r["channel"])
        a = arts.get(r["id"], {})
        script = scripts.get(next((x for x in a.values() if "script.json" in (x.get("files") or [])), None))
        video = _video_art(a)
        base = {"id": r["id"], "channel": r["channel"], "channel_name": (ch or {}).get("name") or r["channel"],
                "format": r["format"], "episode": r["episode"], "topic": r["topic"],
                "title": (script.get("title") or "").strip() or r["topic"],
                "cover": f"/media/{r['id']}/cover.jpg" if video and "cover.jpg" in (video.get("files") or []) else None,
                "cost": round(costs.get(r["id"], 0.0), 4)}

        if r["status"] in ("parked", "failed"):
            out["attention"].append(dict(base, kind=r["status"], reason=r["note"] or "", stage=r["stage"],
                                         when=_iso(r["updated_at"])))
            continue

        if r["ref"]:
            plats = _platforms(r, snap)
            item = dict(base, slot_at=_iso(r["slot_at"]), platforms=plats)
            published = any(p["state"] == "published" for p in plats)
            pending = any(p["state"] in ("queued", "unknown", "draft") for p in plats)
            passed = r["slot_at"] <= now
            if published or (passed and not postiz_ok and pending):
                if r["slot_at"] >= now - LIVE_WINDOW:
                    out["live"].append(item)
            elif pending or not plats:
                out["scheduled"].append(item)     # also just past its slot, while Postiz posts it
            for p in plats:
                if p["state"] == "failed":
                    out["attention"].append(dict(base, kind="post_failed", platform=p["name"],
                                                 reason=p["error"] or "Postiz marked the post as failed.",
                                                 when=_iso(r["slot_at"])))
                elif p["state"] == "missing":
                    out["attention"].append(dict(base, kind="post_missing", platform=p["name"],
                                                 reason=p["error"], when=_iso(r["slot_at"])))
                elif p["state"] == "queued" and r["slot_at"] < now - LATE:
                    out["attention"].append(dict(base, kind="post_late", platform=p["name"],
                                                 reason="Its slot has passed and Postiz has not posted it yet.",
                                                 when=_iso(r["slot_at"])))
            continue

        if r["post_status"] == "scheduled" and r["slot_at"]:     # booked, still ours (studio/scheduler.py)
            out["scheduled"].append(dict(base, slot_at=_iso(r["slot_at"]), platforms=_booked(ch, r), booked=True))
            continue

        job = _job_state(jobs.get(r["id"]))
        if video is not None:
            pub = a.get("publish") or {}
            meta = pub.get("meta") or {}
            if r["status"] == "done":
                reason = meta.get("reason") or "Publishing is off (PUBLISH_PROVIDER=none)"
                out["ready"].append(dict(base, finished=_iso(video["created_at"]), slot_at=None,
                                         waiting=f"Not posted: {reason}", can_post=not r["post_status"]))
            else:
                waiting = (f"Slot reserved {r['slot_at'].isoformat()}" if r["slot_at"] else
                           job.get("reason") or "Taking the next free slot")
                out["ready"].append(dict(base, finished=_iso(video["created_at"]),
                                         slot_at=_iso(r["slot_at"]), waiting=waiting, job=job))
            continue

        if r["status"] == "active":
            stages = _stages(ch, r["format"])
            stage = job.get("stage") or r["stage"]
            review = a.get("review")
            out["production"].append(dict(base, stages=stages, stage=stage, slot_at=_iso(r["slot_at"]),
                                          stage_index=stages.index(stage) if stage in stages else 0,
                                          job=job, started=_iso(r["created_at"]),
                                          review_round=int(review["version"]) + 1
                                          if review and stage == "review" else None,
                                          review_max=((ch or {}).get("review") or {}).get("max_rounds")))

    out["scheduled"].sort(key=lambda x: x["slot_at"])
    out["live"].sort(key=lambda x: x["slot_at"], reverse=True)
    out["ready"].sort(key=lambda x: x["finished"] or "")

    # on/off is the database flag (`studio channel on|off`); the yaml value only seeds a new row
    flags = {r["slug"]: r["enabled"] for r in conn.execute("select slug, enabled from channels")}
    on = {s: bool(flags.get(s, c.get("enabled"))) for s, c in channels.items()}
    upnext, topic_warnings = _upnext(conn, settings, channels, on)
    out["attention"] += topic_warnings
    services, stalled = _services(conn, settings, now, snap, kokoro)
    out["attention"] += stalled

    titles = {v["id"]: v["title"] for k in ("production", "ready", "scheduled", "live", "attention")
              for v in out[k] if v.get("id")}
    budget = (settings.get("limits") or {}).get("daily_budget_usd")
    return {
        "now": now.isoformat(),
        "channels": _channel_cards(conn, channels, on, upnext, now),
        "activity": _activity(conn, channels, now, titles),
        "spend": {"today": round(pipeline.cost_today(conn), 4),
                  "budget": float(budget) if budget not in (None, "") else None},
        "postiz": {k: snap[k] for k in ("enabled", "ok", "checked_at", "error")},
        "services": services,
        "upnext": upnext,
        **out,
    }


# ---------- per channel ----------

def _channel_cards(conn: psycopg.Connection, channels: dict[str, dict[str, Any]], on: dict[str, bool],
                   upnext: list[dict[str, Any]], now: datetime) -> list[dict[str, Any]]:
    """One summary per channel for the channel bins and tracks: pace and how many started today,
    posting slots and platforms, topics left or the current season, and the last 7 days' spend."""
    spend = {r["channel"]: float(r["usd"]) for r in conn.execute(
        "select s.channel, sum(c.usd) as usd from costs c join stories s on s.id = c.story_id"
        " where c.created_at > %s group by s.channel", (now - RECENT,))}
    cards = []
    for slug, ch in channels.items():
        formats = []
        for fmt in (list(ch.get("formats") or {}) or [None]):
            try:
                view = channel_view(ch, fmt)
            except ValueError:
                continue
            pub = view.get("publish") or {}
            try:
                made = pipeline.produced_counts(conn, ch, fmt)
            except Exception:  # noqa: BLE001 - a bad time zone must not blank the page
                made = {"today": 0, "week": 0}
            formats.append({
                "format": fmt, "per_day": view.get("per_day") if fmt else ch.get("max_per_day"),
                "per_week": view.get("per_week") if fmt else ch.get("max_per_week"),
                "made_today": made["today"], "made_week": made["week"],
                "slots": [str(x) for x in pub.get("slots") or []],
                "platforms": [PLATFORM_NAMES.get(PLATFORMS.get(str(p.get("platform"))), str(p.get("platform")))
                              for p in pub.get("platforms") or [] if isinstance(p, dict)]})
        look = ch.get("look") if isinstance(ch.get("look"), dict) else {}
        source = look.get("source") or ""
        series = bible.uses_bible(ch)
        cards.append({
            "slug": slug, "name": ch.get("name") or slug, "enabled": on[slug],
            "niche": ch.get("niche"), "kind": "series" if series else "videos",
            "look": look.get("colors") or (ch.get("look") if isinstance(ch.get("look"), str) else None),
            "skill": Path(str(source)).name if source else look.get("skill"),
            "formats": formats,
            "stages": _stages(ch, formats[0]["format"] if formats else None),
            "topics_left": None if series else sum(g["left"] for g in upnext if g["channel"] == slug),
            "season": _season(conn, ch, now) if series else None,
            "spend_week": round(spend.get(slug, 0.0), 4)})
    return cards


def _season(conn: psycopg.Connection, ch: dict[str, Any], now: datetime) -> dict[str, Any] | None:
    """The approved season the stack is making: every episode with where it is."""
    try:
        b = bible.latest_approved(ch)
        eps = bible.episodes(b) if b else []
    except (OSError, ValueError):
        return None
    if not b:
        return None
    rows = {r["episode"]: r for r in conn.execute(
        "select s.episode, s.status, p.slot_at, p.ref, p.status as post_status,"
        " exists (select 1 from artifacts a where a.story_id = s.id and a.files ? 'final.mp4') as video"
        " from stories s left join posts p on p.story_id = s.id"
        " where s.channel = %s and s.episode is not null and (s.meta->>'season')::int = %s"
        " and not coalesce((s.meta->>'preview')::boolean, false) order by s.id", (ch["slug"], b["season"]))}

    def where(r: dict[str, Any] | None) -> str:
        if not r:
            return "todo"
        if r["status"] in ("parked", "failed"):
            return "attention"
        if r["ref"] or (r["post_status"] == "scheduled" and r["slot_at"]):
            return "posted" if r["ref"] and r["slot_at"] and r["slot_at"] <= now else "scheduled"
        if r["video"] or r["status"] == "done":
            return "ready"
        return "production"
    episodes = [{"n": e["n"], "title": e.get("title") or "", "arc": e.get("arc") or "", "state": where(rows.get(e["n"]))}
                for e in eps]
    return {"n": b["season"], "title": b.get("title") or "", "total": len(episodes),
            "posted": sum(e["state"] == "posted" for e in episodes), "episodes": episodes}


def _activity(conn: psycopg.Connection, channels: dict[str, dict[str, Any]], now: datetime,
              titles: dict[int, str]) -> list[dict[str, Any]]:
    """The factory log: jobs that finished or started in the last day, newest first."""
    since = now - ACTIVITY_WINDOW
    out = []
    for r in conn.execute(
            "select j.story_id, j.stage, j.role, j.status, j.attempts, j.last_error, j.locked_at, j.finished_at,"
            " s.channel, s.topic, s.episode from jobs j join stories s on s.id = j.story_id"
            " where not coalesce((s.meta->>'preview')::boolean, false)"
            " and (j.finished_at > %s or (j.status = 'running' and j.locked_at > %s))"
            " order by coalesce(j.finished_at, j.locked_at) desc limit %s", (since, since, ACTIVITY_SHOWN)):
        at = r["finished_at"] or r["locked_at"]
        took = (r["finished_at"] - r["locked_at"]).total_seconds() if r["finished_at"] and r["locked_at"] else None
        err = (r["last_error"] or "").strip()
        out.append({"at": _iso(at), "id": r["story_id"], "channel": r["channel"],
                    "channel_name": (channels.get(r["channel"]) or {}).get("name") or r["channel"],
                    "title": titles.get(r["story_id"]) or r["topic"], "episode": r["episode"],
                    "stage": r["stage"], "status": r["status"], "attempt": r["attempts"],
                    "seconds": round(took) if took is not None else None,
                    "error": err.splitlines()[-1][:200] if r["status"] == "failed" and err else None})
    return out


def _upnext(conn: psycopg.Connection, settings: dict[str, Any],
            channels: dict[str, dict[str, Any]], on: dict[str, bool]) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    from studio import refill
    from studio.orchestrator import _room, read_topics
    groups, warnings = [], []
    for slug, ch in channels.items():
        if bible.uses_bible(ch):    # made from season bibles: the topic bank never starts anything
            continue
        for fmt in (list(ch.get("formats") or {}) or [None]):
            try:
                view = channel_view(ch, fmt)
            except ValueError:
                continue
            used = {r["topic"] for r in conn.execute(
                f"select topic from stories where {pipeline.COUNTED}", (slug, fmt))}
            topics = [t for t in read_topics(ch, conn) if t not in used]
            active = conn.execute(f"select count(*) as n from stories where {pipeline.COUNTED}"
                                  " and status = 'active'", (slug, fmt)).fetchone()["n"]
            flight = int(view.get("stories_in_flight", 1))
            if not on[slug]:
                why = "Channel is off"
            elif not topics:
                why = "Out of topics"
            elif active >= flight:
                why = f"{active} of {flight} already in production"
            else:
                room, reason = _room(conn, ch, view, fmt, settings)
                over = pipeline.over_budget(conn, settings, ch)
                why = (reason[:1].upper() + reason[1:] if room <= 0 else
                       over[:1].upper() + over[1:] + ", starts tomorrow" if over else
                       "Starts at the orchestrator's next check")
            per_day = view.get("per_day") if fmt else ch.get("max_per_day")
            per_day = int(per_day or len((view.get("publish") or {}).get("slots") or []) or 1)
            name = ch.get("name") or slug
            groups.append({"channel": slug, "channel_name": name, "format": fmt, "enabled": on[slug],
                           "left": len(topics), "days_left": round(len(topics) / per_day, 1),
                           "why": why, "topics": topics[:TOPICS_SHOWN],
                           "cancelled": refill.cancelled(conn, slug)[-TOPICS_SHOWN:],
                           "scripts": refill.script_previews(conn, slug, fmt)})
            if on[slug] and len(topics) < 2 * per_day:
                warnings.append({"id": None, "channel": slug, "channel_name": name, "format": fmt,
                                 "kind": "topics_out" if not topics else "topics_low",
                                 "title": f"{name}: {'out of topics' if not topics else f'{len(topics)} topics left'}",
                                 "reason": ("Nothing new can start. Add topics to the channel's topic file."
                                            if not topics else
                                            f"About {len(topics) / per_day:.1f} days of videos left at {per_day} a day."),
                                 "when": None, "cover": None})
    return groups, warnings


def _services(conn: psycopg.Connection, settings: dict[str, Any], now: datetime, snap: dict[str, Any],
              kokoro: dict[str, Any] | None) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows = {r["role"]: dict(r) for r in conn.execute(
        "select role, count(*) filter (where status = 'running') as running,"
        " count(*) filter (where status = 'queued' and run_after <= now()) as ready,"
        " count(*) filter (where status = 'queued' and run_after > now()) as later,"
        " min(run_after) filter (where status = 'queued' and run_after <= now()) as oldest"
        " from jobs where status in ('queued', 'running') group by role")}
    services, stalled = [], []
    for role, name in ROLE_NAMES.items():
        r = rows.get(role) or {"running": 0, "ready": 0, "later": 0, "oldest": None}
        if role == "agent" and not rows.get(role):
            continue
        state, note = "ok", "idle"
        if r["running"]:
            note = f"{r['running']} running"
        elif r["ready"]:
            note = f"{r['ready']} queued"
        elif r["later"]:
            note = f"{r['later']} waiting"
        if r["ready"] and not r["running"] and r["oldest"] and r["oldest"] < now - STALLED:
            state = "warn"
            mins = int((now - r["oldest"]).total_seconds() // 60)
            stalled.append({"id": None, "kind": "stalled", "channel": None, "channel_name": None,
                            "title": f"No {name.lower()} worker is taking jobs",
                            "reason": f"{r['ready']} job(s) ready for {mins} min and none running. "
                                      f"Is the worker-{role} container up?", "when": None, "cover": None})
        services.append({"name": name, "state": state, "note": note})
    if kokoro is not None:
        services.append({"name": "Kokoro", "state": "ok" if kokoro.get("ok") else "down",
                         "note": "up" if kokoro.get("ok") else (kokoro.get("error") or "not answering")})
    if snap.get("enabled"):
        ok = snap.get("ok")
        services.append({"name": "Postiz", "state": "down" if ok is False else "ok",
                         "note": "up" if ok else "not checked yet (nothing scheduled)" if ok is None
                         else "status unavailable"})
    return services, stalled


# ---------- one video ----------

def video(conn: psycopg.Connection, settings: dict[str, Any], channels: dict[str, dict[str, Any]],
          scripts: Scripts, postiz: Any, story_id: int, now: datetime | None = None) -> dict[str, Any] | None:
    now = now or datetime.now(timezone.utc)
    s = conn.execute("select s.*, p.id as post_id, p.slot_at, p.ref, p.detail, p.posted_at, p.created_at as reserved_at, p.status as post_status"
                     " from stories s left join posts p on p.story_id = s.id where s.id = %s",
                     (story_id,)).fetchone()
    if not s:
        return None
    s = dict(s)
    if (s.get("meta") or {}).get("preview") and not pipeline.is_script_only(s):
        return None                       # previews are left out everywhere, as in overview(); a script preview of an idea opens from Up next
    ch = channels.get(s["channel"])
    arts = {a["kind"]: dict(a) for a in conn.execute(
        "select story_id, kind, key_prefix, files, meta, version, created_at from artifacts"
        " where story_id = %s", (story_id,))}
    script = scripts.get(next((a for a in arts.values() if "script.json" in (a.get("files") or [])), None))
    video_art = _video_art(arts)
    stage_costs = {r["stage"]: float(r["usd"]) for r in conn.execute(
        "select coalesce(j.stage, '?') as stage, sum(c.usd) as usd from costs c left join jobs j on j.id = c.job_id"
        " where c.story_id = %s group by 1", (story_id,))}
    job = _job_state(dict(r) if (r := conn.execute(
        "select * from jobs where story_id = %s and status in ('queued', 'running') order by id desc limit 1",
        (story_id,)).fetchone()) else None)

    # the latest job of each stage: when it was queued, picked up by a worker and finished
    timing = {r["stage"]: dict(r) for r in conn.execute(
        "select distinct on (stage) stage, status, attempts, last_error, created_at, locked_at, finished_at"
        " from jobs where story_id = %s order by stage, id desc", (story_id,))}

    view = ch
    try:
        view = channel_view(ch, s["format"]) if ch else None
    except ValueError:
        pass
    steps = []
    current = job.get("stage") or s["stage"]
    for entry in (view or {}).get("pipeline") or []:
        stage = entry["stage"]
        art = arts.get(pipeline.artifact_kind(entry))
        if s["status"] == "active" and stage == current:
            state = "current"
        elif art:
            state = "done"
        else:
            state = "todo"
        t = timing.get(stage) or {}
        started, finished = t.get("locked_at"), t.get("finished_at")
        if t.get("status") == "queued":
            started = None                 # a retry waits again: the old lock time is not this run's
        steps.append({"stage": stage, "state": state, "at": _iso(art["created_at"]) if art else None,
                      "version": art["version"] if art else None, "meta": (art or {}).get("meta") or {},
                      "cost": round(stage_costs.get(stage, 0.0), 4),
                      "queued_at": _iso(t.get("created_at")), "started_at": _iso(started),
                      "finished_at": _iso(finished) if t.get("status") in ("done", "failed") else None,
                      "wait_s": _secs(t.get("created_at"), started or (now if t.get("status") == "queued" else None)),
                      "run_s": _secs(started, finished if t.get("status") in ("done", "failed") else
                                     (now if t.get("status") == "running" else None)),
                      "attempts": t.get("attempts") or 0, "error": t.get("last_error") or None})

    snap = postiz.snapshot(s["slot_at"], s["slot_at"]) if s["ref"] else postiz.snapshot(None, None)
    plats = _platforms(s, snap) if s["ref"] else []
    if s["status"] in ("parked", "failed"):
        bucket = "attention"
    elif s["ref"]:
        bucket = ("live" if any(p["state"] == "published" for p in plats)
                  or (s["slot_at"] <= now and not snap["ok"]) else
                  "attention" if any(p["state"] in ("failed", "missing") for p in plats) else "scheduled")
    elif s["post_status"] == "scheduled" and s["slot_at"]:
        bucket = "scheduled"
        plats = _booked(ch, s)
    elif video_art is not None:
        bucket = "ready"
    else:
        bucket = "production"
    files = (video_art or {}).get("files") or []
    tags = " ".join("#" + str(t).lstrip("#") for t in script.get("hashtags") or [])
    return {
        "id": s["id"], "channel": s["channel"], "channel_name": (ch or {}).get("name") or s["channel"],
        "format": s["format"], "episode": s["episode"], "topic": s["topic"],
        "title": (script.get("title") or "").strip() or s["topic"],
        "status": s["status"], "note": s["note"], "bucket": bucket, "script_only": pipeline.is_script_only(s),
        "can_post": bucket == "ready" and s["status"] == "done" and not s["post_id"],      # post add
        "post_id": s["post_id"],
        "created_at": _iso(s["created_at"]), "updated_at": _iso(s["updated_at"]),
        "video": f"/media/{s['id']}/final.mp4" if "final.mp4" in files else None,
        "cover": f"/media/{s['id']}/cover.jpg" if "cover.jpg" in files else None,
        "seconds": ((video_art or {}).get("meta") or {}).get("seconds"),
        "caption": ((script.get("caption") or "").strip() + ("\n\n" + tags if tags else "")).strip() or None,
        "slot_at": _iso(s["slot_at"]), "reserved_at": _iso(s.get("reserved_at")), "posted_at": _iso(s["posted_at"]),
        "platforms": plats, "postiz": {k: snap[k] for k in ("enabled", "ok", "checked_at", "error")},
        "steps": steps, "job": job, "cost": round(sum(stage_costs.values()), 4),
        "script": {"hook": script.get("hook"), "lines": [
            {k: str(ln.get(k) or "") for k in ("speaker", "say", "screen")}
            for ln in script.get("lines") or [] if isinstance(ln, dict)]} if script.get("lines") else None,
        "voice": f"/media/{s['id']}/voice.mp3" if any(
            "voice.mp3" in (a.get("files") or []) for a in arts.values()) else None,
    }


def figures(data: dict[str, Any], needs_count: int) -> dict[str, Any]:
    """The top figures of the Factory floor: Autopilot, Made today, Spend today, Needs you."""
    chans = data.get("channels") or []
    fmts = [f for c in chans if c.get("enabled") for f in c.get("formats") or []]
    planned = sum(int(f.get("per_day") or len(f.get("slots") or []) or 0) for f in fmts)
    return {"lines_on": sum(1 for c in chans if c.get("enabled")), "lines": len(chans),
            "made_today": sum(int(f.get("made_today") or 0) for f in fmts), "planned_today": planned,
            "spend_today": (data.get("spend") or {}).get("today", 0.0),
            "budget_today": (data.get("spend") or {}).get("budget"), "needs": needs_count}


def media_key(conn: psycopg.Connection, story_id: int, name: str) -> str | None:
    """Storage key of a finished video's final.mp4 or cover.jpg, or of its voice.mp3, or of a cover
    candidate frame (frames/<t>.jpg, `post frames`); else None."""
    if name.startswith("frames/"):
        a = conn.execute("select key_prefix from artifacts where story_id = %s and files ? 'final.mp4'"
                         " order by id desc limit 1", (story_id,)).fetchone()
        return a["key_prefix"] + name if a else None
    if name not in ("final.mp4", "cover.jpg", "voice.mp3"):
        return None
    for a in conn.execute("select key_prefix, files from artifacts where story_id = %s", (story_id,)):
        files = a["files"] or []
        if name in files and (name == "voice.mp3" or "final.mp4" in files):
            return a["key_prefix"] + name
    return None
