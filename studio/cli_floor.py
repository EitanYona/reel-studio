"""The Factory floor commands: what needs you, every video, the Up next order, the review gate,
stopping a video, the spend limit and saved calendar views (docs/dashboard.md).

  needs list                         every case that needs a person, with the commands that fix it
  video list [--stage] [--channel] [--since]
  topics move <slug> <idea> --to N   the Up next order (1 = made next)
  story approve|redo|stop|retry <id>
  budget set [--daily USD|off] [--plan-percent N|off] [--channel slug]
  budget report [--days N] [--channel slug] [--server-usd-per-day USD]
  view save|list|delete

The dashboard calls the same functions (studio/dashboard/server.py)."""
from __future__ import annotations

import argparse
import json
import re
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import psycopg
from psycopg.types.json import Jsonb

from studio import config, needs, pipeline
from studio.cli_common import CliError, Out, rel

STAGES = ("idea", "making", "needs_you", "ready", "scheduled", "live", "stopped")
SHORT = {"youtube": "YT", "instagram": "IG", "instagram-standalone": "IG", "facebook": "FB", "tiktok": "TT",
         "x": "X", "threads": "TH", "linkedin": "IN", "bluesky": "BS"}


def _ctx(args) -> tuple[dict[str, Any], dict[str, dict[str, Any]], psycopg.Connection]:
    from studio import db
    settings = config.load_settings(args.config)
    return settings, config.load_channels(settings), db.connect(settings)


# ---------- Up next ----------

def ordered_ideas(conn: psycopg.Connection, channel: dict[str, Any], fmt: str | None = None) -> list[dict[str, Any]]:
    """The waiting ideas of a line in the order they get made: the order a person gave (`topics move`)
    first, then the rest in bank order. Each: {topic, source: rocco | you, position}."""
    from studio import refill
    if fmt is None and channel.get("formats"):
        fmt = next(iter(channel["formats"]))
    ideas = refill.unused(conn, channel, fmt)
    pos = {r["k"]: r["position"] for r in conn.execute(
        "select lower(topic) as k, position from topic_order where channel = %s", (channel["slug"],))}
    users = {r["k"] for r in conn.execute(
        "select lower(topic) as k from channel_topics where channel = %s and source = 'user'", (channel["slug"],))}
    ranked = sorted(enumerate(ideas), key=lambda x: (pos.get(x[1].lower(), 1 << 30), x[0]))
    return [{"topic": t, "source": "you" if t.lower() in users else "rocco", "position": n + 1}
            for n, (_, t) in enumerate(ranked)]


def apply_order(conn: psycopg.Connection, channel: dict[str, Any], topics: list[str]) -> list[str]:
    """`topics` ordered as Up next shows them (for the orchestrator's pick)."""
    pos = {r["k"]: r["position"] for r in conn.execute(
        "select lower(topic) as k, position from topic_order where channel = %s", (channel["slug"],))}
    if not pos:
        return topics
    return [t for _, t in sorted(enumerate(topics), key=lambda x: (pos.get(x[1].lower(), 1 << 30), x[0]))]


def _find_idea(ideas: list[dict[str, Any]], idea: str) -> dict[str, Any]:
    if re.fullmatch(r"#?\d{1,4}", idea.strip()):
        n = int(idea.strip("# "))
        if 1 <= n <= len(ideas):
            return ideas[n - 1]
    key = idea.strip().lower()
    exact = [i for i in ideas if i["topic"].lower() == key]
    if exact:
        return exact[0]
    words = key.split()
    hits = [i for i in ideas if all(w in i["topic"].lower() for w in words)]
    if len(hits) == 1:
        return hits[0]
    if not hits:
        raise CliError(f"no waiting idea matches {idea!r}", "./studio.sh topics list <slug>")
    raise CliError(f"{len(hits)} ideas match {idea!r}", "use more words or its number in the order")


def move_idea(conn: psycopg.Connection, channel: dict[str, Any], idea: str, to: int) -> list[str]:
    from studio import bible
    if bible.uses_bible(channel) or channel.get("planner") == "serial":
        raise CliError("a series keeps its episode order", "episodes are made in the season's order")
    ideas = ordered_ideas(conn, channel)
    item = _find_idea(ideas, idea)
    order = [i["topic"] for i in ideas if i is not item]
    order.insert(max(0, min(int(to) - 1, len(order))), item["topic"])
    with conn.transaction():
        conn.execute("delete from topic_order where channel = %s", (channel["slug"],))
        for n, t in enumerate(order):
            conn.execute("insert into topic_order (channel, topic, position) values (%s, %s, %s)",
                         (channel["slug"], t, n + 1))
    return order


def add_idea(conn: psycopg.Connection, channel: dict[str, Any], text: str, to: int | None = None) -> str:
    """An idea a person adds from the page: it goes in the database bank (channels/ is read-only in
    the stack), tagged as theirs."""
    from studio import refill, topics
    idea = topics.clean(text)
    if not idea:
        raise CliError("the idea is empty")
    if any(t.lower() == idea.lower() for t in refill.bank(conn, channel, with_cancelled=True)):
        raise CliError(f"already in the bank: {idea}")
    conn.execute("insert into channel_topics (channel, topic, source) values (%s, %s, 'user')"
                 " on conflict do nothing", (channel["slug"], idea))
    if to:
        move_idea(conn, channel, idea, to)
    return idea


# ---------- videos ----------

def _stage(r: dict[str, Any], now: datetime) -> str:
    meta = r.get("meta") or {}
    if meta.get("stopped"):
        return "stopped"
    if r["status"] in ("failed", "parked") or r.get("held"):
        return "needs_you"
    ps = r.get("post_status")
    if ps == "handed":
        return "live" if r["slot_at"] and r["slot_at"] <= now else "scheduled"
    if ps == "scheduled":
        return "scheduled"
    if ps == "ready" or r.get("video") or r["status"] == "done":
        return "ready"
    return "making"


def platforms_of(channels: dict[str, dict[str, Any]], story: dict[str, Any]) -> list[str]:
    view = pipeline.story_channel(channels, story) or {}
    return [SHORT.get(str(p.get("platform")), str(p.get("platform"))[:2].upper())
            for p in ((view.get("publish") or {}).get("platforms") or []) if isinstance(p, dict)]


def videos(conn: psycopg.Connection, channels: dict[str, dict[str, Any]], *, stage: str | None = None,
           channel: str | None = None, since: datetime | None = None, now: datetime | None = None,
           limit: int = 500) -> list[dict[str, Any]]:
    """Every video (not previews), newest first: {id, title, channel, stage, post_time, post_status,
    post_id, goes_to, length_s, cost, created_at}."""
    now = now or datetime.now(timezone.utc)
    where, params = ["not coalesce((s.meta->>'preview')::boolean, false)"], []
    if channel:
        where.append("s.channel = %s")
        params.append(channel)
    if since:
        where.append("(s.created_at >= %s or p.slot_at >= %s)")
        params += [since, since]
    rows = [dict(r) for r in conn.execute(
        "select s.id, s.channel, s.format, s.topic, s.status, s.stage, s.meta, s.created_at, s.episode,"
        " p.id as post_id, p.slot_at, p.status as post_status, p.title as post_title,"
        " (select a.meta->>'title' from artifacts a where a.story_id = s.id and a.files ? 'script.json'"
        "  order by a.id desc limit 1) as script_title,"
        " (select a.meta from artifacts a where a.story_id = s.id and a.files ? 'final.mp4' limit 1) as vmeta,"
        " exists (select 1 from artifacts a where a.story_id = s.id and a.files ? 'final.mp4') as video,"
        " (select coalesce(sum(c.usd), 0) from costs c where c.story_id = s.id) as cost"
        f" from stories s left join posts p on p.story_id = s.id where {' and '.join(where)}"
        " order by coalesce(p.slot_at, s.created_at) desc, s.id desc limit %s", (*params, limit))]
    out = []
    for r in rows:
        ch = pipeline.story_channel(channels, r)
        r["held"] = needs.held_for_review(r, ch, r["video"])
        st = _stage(r, now)
        if stage and st not in stage.split(","):
            continue
        secs = (r["vmeta"] or {}).get("seconds") or (r["vmeta"] or {}).get("duration")
        out.append({"id": r["id"], "title": r["post_title"] or r["script_title"] or r["topic"],
                    "channel": r["channel"], "format": r["format"], "episode": r["episode"], "stage": st,
                    "post_id": r["post_id"], "post_status": r["post_status"],
                    "post_time": r["slot_at"].isoformat() if r["slot_at"] else None,
                    "goes_to": platforms_of(channels, r),
                    "length_s": round(float(secs), 1) if secs else None,
                    "cost": round(float(r["cost"]), 4), "created_at": r["created_at"].isoformat()})
    return out


# ---------- the review gate and stopping ----------

def _story(conn: psycopg.Connection, story_id: int) -> dict[str, Any]:
    row = conn.execute("select * from stories where id = %s", (story_id,)).fetchone()
    if row is None:
        raise CliError(f"no story {story_id}", "./studio.sh video list")
    return dict(row)


def _set_meta(conn: psycopg.Connection, story_id: int, **kw: Any) -> None:
    conn.execute("update stories set meta = meta || %s, updated_at = now() where id = %s", (Jsonb(kw), story_id))


def approve(conn: psycopg.Connection, channels: dict[str, dict[str, Any]], story_id: int) -> dict[str, Any]:
    s = _story(conn, story_id)
    if s["status"] != "active":
        raise CliError(f"story {story_id} is {s['status']}, nothing to approve")
    if (s["meta"] or {}).get("approved"):
        return {"story_id": story_id, "approved": True, "unchanged": True}
    _set_meta(conn, story_id, approved=True, approved_at=datetime.now(timezone.utc).isoformat())
    conn.execute("update jobs set run_after = now() where story_id = %s and status = 'queued'", (story_id,))
    return {"story_id": story_id, "approved": True}


def redo(conn: psycopg.Connection, channels: dict[str, dict[str, Any]], settings: dict[str, Any],
         story_id: int, notes: str) -> dict[str, Any]:
    """Make the video again from its script, with the person's notes for the writer."""
    s = _story(conn, story_id)
    if s["status"] == "done" or (s["meta"] or {}).get("stopped"):
        raise CliError(f"story {story_id} is {'stopped' if s['status'] != 'done' else 'done'}; it can't be redone")
    if conn.execute("select 1 from posts where story_id = %s and status not in ('ready', 'scheduled')",
                    (story_id,)).fetchone():
        raise CliError(f"story {story_id} was already handed to the publisher")
    ch = pipeline.story_channel(channels, s)
    if ch is None or not ch.get("pipeline"):
        raise CliError(f"channel {s['channel']} is not in the config")
    names = [e["stage"] for e in ch["pipeline"]]
    start = next((i for i, e in enumerate(ch["pipeline"]) if e.get("handler", e["stage"]) == "script"), 0)
    kinds = [pipeline.artifact_kind(e) for e in ch["pipeline"][start:]]
    with conn.transaction():
        conn.execute("update jobs set status = 'failed', finished_at = now(), last_error = 'redo asked by you'"
                     " where story_id = %s and status in ('queued', 'running')", (story_id,))
        conn.execute("delete from posts where story_id = %s and status in ('ready', 'scheduled')", (story_id,))
        conn.execute("delete from artifacts where story_id = %s and kind = any(%s)", (story_id, kinds))
        conn.execute("update stories set status = 'active', note = null, meta = (meta - 'approved') || %s,"
                     " updated_at = now() where id = %s",
                     (Jsonb({"redo_notes": [notes.strip()] if notes.strip() else []}), story_id))
    stage = pipeline.advance(conn, story_id, channels, settings)
    return {"story_id": story_id, "from": names[start], "next": stage}


def stop(conn: psycopg.Connection, story_id: int, dry_run: bool = False, taken_back: bool = False) -> dict[str, Any]:
    """Stop making a video: its jobs end, a booked time is freed, the idea is not made again.
    taken_back: a handed post the platforms gave back first (studio/release.py) goes too."""
    s = _story(conn, story_id)
    spent = float(conn.execute("select coalesce(sum(usd), 0) as usd from costs where story_id = %s",
                               (story_id,)).fetchone()["usd"])
    post = conn.execute("select * from posts where story_id = %s", (story_id,)).fetchone()
    if post and post["status"] not in ("ready", "scheduled") and not taken_back:
        raise CliError(f"story {story_id} was already handed to the publisher", "delete it on the platform")
    res = {"story_id": story_id, "topic": s["topic"], "spent_usd": round(spent, 4), "freed_post": post["id"] if post else None}
    if dry_run or (s["meta"] or {}).get("stopped"):
        return dict(res, dry_run=dry_run, unchanged=not dry_run)
    with conn.transaction():
        conn.execute("update jobs set status = 'failed', finished_at = now(), last_error = 'stopped by you'"
                     " where story_id = %s and status in ('queued', 'running')", (story_id,))
        if post:
            conn.execute("delete from posts where id = %s", (post["id"],))
        conn.execute("update stories set status = 'failed', note = 'Stopped by you', updated_at = now(),"
                     " meta = meta || %s where id = %s",
                     (Jsonb({"stopped": True, "stopped_at": datetime.now(timezone.utc).isoformat()}), story_id))
    return res


def retry(conn: psycopg.Connection, channels: dict[str, dict[str, Any]], settings: dict[str, Any],
          story_id: int) -> dict[str, Any]:
    s = _story(conn, story_id)
    if s["status"] == "parked":
        raise CliError(f"story {story_id} was parked by its review", "redo it with notes: ./studio.sh story redo")
    if s["status"] != "failed" or (s["meta"] or {}).get("stopped"):
        raise CliError(f"story {story_id} is {'stopped' if (s['meta'] or {}).get('stopped') else s['status']}"
                       ", only a failed one can be tried again")
    conn.execute("update stories set status = 'active', note = null, updated_at = now() where id = %s", (story_id,))
    return {"story_id": story_id, "next": pipeline.advance(conn, story_id, channels, settings)}


# ---------- budget ----------

def set_yaml_key(text: str, section: str, key: str, value: str) -> str:
    """`section: {key: value}` set in YAML text, the rest left as written (comments too)."""
    lines = text.splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    empty = next((i for i, l in enumerate(lines) if re.match(rf"^{section}:\s*\{{\s*\}}\s*(#.*)?$", l)), None)
    if empty is not None:                                       # `limits: {}` as yaml.safe_dump writes it
        lines[empty] = f"{section}:\n"
    start = next((i for i, l in enumerate(lines) if re.match(rf"^{section}:\s*(#.*)?$", l)), None)
    if start is None:
        inline = next((i for i, l in enumerate(lines) if re.match(rf"^{section}:\s*\{{", l)), None)
        if inline is not None:
            raise ValueError(f"{section}: is written inline; set {section}.{key} by hand")
        return "".join(lines) + f"{section}:\n  {key}: {value}\n"
    end = start + 1
    while end < len(lines) and (not lines[end].strip() or lines[end][:1] in (" ", "\t")):
        end += 1
    indent = "  "
    for i in range(start + 1, end):
        m = re.match(r"^(\s+)(\w+):(.*)$", lines[i].rstrip("\n"))
        if m:
            indent = m.group(1)
            if m.group(2) == key:
                comment = re.search(r"\s+#.*$", m.group(3))
                lines[i] = f"{indent}{key}: {value}{comment.group(0) if comment else ''}\n"
                return "".join(lines)
    lines.insert(start + 1, f"{indent}{key}: {value}\n")
    return "".join(lines)


def _limit(value: Any, name: str, most: float | None = None) -> str:
    """A limit as YAML text: a number from 0, or `off` (null: no limit)."""
    if str(value).strip().lower() == "off":
        return "null"
    try:
        n = float(value)
    except ValueError:
        raise CliError(f"{name} takes a number or `off`, not {value!r}") from None
    if not (n >= 0 and n < float("inf")) or (most is not None and n > most):
        raise CliError(f"{name} must be from 0 to {most:g}" if most else f"{name} can't be below 0")
    return f"{n:g}"


def set_budget(config_path: str, settings: dict[str, Any], channels: dict[str, dict[str, Any]],
               daily: float | str | None = None, channel: str | None = None,
               plan_percent: float | str | None = None) -> dict[str, Any]:
    if daily is None and plan_percent is None:
        raise CliError("nothing to set", "--daily USD (API key) or --plan-percent N (Claude subscription)")
    if channel and plan_percent is not None:
        raise CliError("--plan-percent is for the whole account, not one channel")
    changes: list[tuple[str, str]] = []
    if daily is not None:
        changes.append(("daily_usd" if channel else "daily_budget_usd", _limit(daily, "--daily")))
    if plan_percent is not None:
        changes.append(("plan_usage_percent", _limit(plan_percent, "--plan-percent", 100)))
    if channel:
        if channel not in channels:
            raise CliError(f"unknown channel: {channel}", f"channels: {', '.join(channels) or 'none'}")
        file = Path(channels[channel]["dir"]) / "channel.yaml"
        section = "budget"
    else:
        file = Path(config_path)
        section = "limits"
    old = file.read_text()
    new = old
    for key, value in changes:
        new = set_yaml_key(new, section, key, value)
    if new != old:
        try:
            file.write_text(new)
        except OSError as e:
            raise CliError(f"cannot write {rel(file)}: {e.strerror or e}",
                           "the stack's copy is read-only; run ./studio.sh budget set in a terminal") from None
    set_to = {k: None if v == "null" else float(v) for k, v in changes}
    return {"daily_usd": set_to.get("daily_usd", set_to.get("daily_budget_usd")),
            "plan_percent": set_to.get("plan_usage_percent"), "set": set_to, "channel": channel, "file": rel(file)}


# ---------- saved views and page state ----------

def view_save(conn: psycopg.Connection, name: str, filters: Any, page: str = "calendar") -> dict[str, Any]:
    if isinstance(filters, str):
        try:
            filters = json.loads(filters)
        except ValueError as e:
            raise CliError(f"--filters is not JSON: {e}") from None
    if not isinstance(filters, dict):
        raise CliError("--filters must be a JSON object", '--filters \'{"status": ["failed"]}\'')
    name = " ".join(str(name).split())[:60]
    if not name:
        raise CliError("a view needs a name")
    conn.execute("insert into saved_views (name, page, filters) values (%s, %s, %s) on conflict (name)"
                 " do update set page = excluded.page, filters = excluded.filters", (name, page, Jsonb(filters)))
    return {"name": name, "page": page, "filters": filters}


def view_list(conn: psycopg.Connection) -> list[dict[str, Any]]:
    return [{"name": r["name"], "page": r["page"], "filters": r["filters"]} for r in conn.execute(
        "select name, page, filters from saved_views order by created_at, name")]


def view_delete(conn: psycopg.Connection, name: str) -> bool:
    return conn.execute("delete from saved_views where name = %s returning name", (name,)).fetchone() is not None


def ui_get(conn: psycopg.Connection) -> dict[str, Any]:
    return {r["key"]: r["value"] for r in conn.execute("select key, value from ui_state")}


def ui_set(conn: psycopg.Connection, key: str, value: Any) -> None:
    if not re.fullmatch(r"[a-z_]{1,40}", key or ""):
        raise CliError("bad key")
    conn.execute("insert into ui_state (key, value) values (%s, %s) on conflict (key)"
                 " do update set value = excluded.value, updated_at = now()", (key, Jsonb(value)))


def dismiss(conn: psycopg.Connection, key: str, days: int = 1) -> None:
    gone = needs.dismissed(conn)
    gone[key] = (datetime.now().date() + timedelta(days=days)).isoformat()
    ui_set(conn, "needs_dismissed", gone)


# ---------- commands ----------

def cmd_video_add(args, out: Out) -> int:
    from studio import manual
    from studio.providers import make_storage
    settings, channels, conn = _ctx(args)
    try:
        res = manual.add_video(conn, settings, channels, make_storage(settings), args.slug, Path(args.file),
                               title=args.title, caption=args.caption, fmt=args.fmt,
                               when=None if args.ready else args.at, by=args.by, dry_run=args.dry_run)
    finally:
        conn.close()
    out.set(**res)
    shape = f"{res['seconds']:.0f} s, {res['width']}x{res['height']}"
    if res.get("dry_run"):
        out.say(f"would add \"{res['title']}\" to {res['channel']} ({shape})")
    elif res.get("post"):
        out.say(f"added \"{res['title']}\" ({shape}) as post #{res['post']} at {res.get('local')}")
    else:
        out.say(f"added \"{res['title']}\" ({shape}) as story {res['story']}, Ready with no time"
                f" (book it: ./studio.sh post add {res['story']} --to next)")
    for w in res.get("warnings") or []:
        out.warn(w)
    return 0


def cmd_floor(args, out: Out) -> int:
    settings, channels, conn = _ctx(args)
    try:
        return _run(args, out, settings, channels, conn)
    finally:
        conn.close()


def _run(args, out: Out, settings, channels, conn) -> int:
    c = args.floor_cmd
    if c == "needs":
        items = needs.needs(conn, settings, channels)
        out.set(needs=items)
        for n in items:
            out.say(f"{n['tag']:<12} {n['title']}: {n['what']}")
            for a in n["actions"]:
                if a.get("command"):
                    out.say(f"    {a['label']}: {a['command']}")
        if not items:
            out.say("Nothing needs you.")
        return 0
    if c == "videos":
        since = None
        if args.since:
            since = datetime.fromisoformat(args.since) if "T" in args.since or ":" in args.since \
                else datetime.fromisoformat(args.since + "T00:00:00")
            since = since if since.tzinfo else since.replace(tzinfo=timezone.utc)
        if args.channel and args.channel not in channels:
            raise CliError(f"unknown channel: {args.channel}")
        rows = videos(conn, channels, stage=args.stage, channel=args.channel, since=since)
        out.set(videos=rows)
        for v in rows:
            out.say(f"{v['id']:<6} {v['stage']:<10} {(v['post_time'] or '-')[:16]:<17} {v['channel']:<14} {v['title']}")
        return 0
    if c == "topics_move":
        ch = channels.get(args.slug)
        if ch is None:
            raise CliError(f"unknown channel: {args.slug}")
        order = move_idea(conn, ch, args.idea, args.to)
        out.set(channel=args.slug, order=order)
        for n, t in enumerate(order[:10], 1):
            out.say(f"{n:>3}. {t}")
        return 0
    if c in ("approve", "redo", "stop", "retry"):
        if c == "approve":
            res = approve(conn, channels, args.id)
            out.say(f"story {args.id}: approved; it is booked next")
        elif c == "redo":
            res = redo(conn, channels, settings, args.id, args.notes or "")
            out.say(f"story {args.id}: made again from {res['from']}")
        elif c == "stop":
            res = stop(conn, args.id, dry_run=args.dry_run)
            out.say(f"{'would stop' if args.dry_run else 'stopped'} story {args.id}; ${res['spent_usd']:.2f} was spent on it")
        else:
            res = retry(conn, channels, settings, args.id)
            out.say(f"story {args.id}: trying again at {res['next']}")
        out.set(**res)
        return 0
    if c == "budget":
        res = set_budget(args.config, settings, channels, args.daily, args.channel, args.plan_percent)
        out.set(**res)
        for key, value in res.pop("set").items():
            what = "stop at this much of your Claude plan" if key == "plan_usage_percent" else \
                f"daily API limit {'for ' + args.channel if args.channel else 'for all lines'}"
            shown = "off" if value is None else f"{value:g}%" if key == "plan_usage_percent" else f"${value:g}"
            out.say(f"{what}: {shown} ({res['file']})")
        return 0
    if c == "budget_report":
        from studio import ledger
        res = ledger.report(conn, args.days, args.channel, args.server_usd_per_day)
        out.set(**res)
        made, per = res["videos_finished"], res["per_finished_video"]
        out.say(f"last {res['days']} days{' on ' + args.channel if args.channel else ''}: ${res['total_usd']:.2f} spent"
                f" (${res['no_story_usd']:.2f} of it outside videos: research, ideas, bibles)"
                + (f", server ${res['server_usd']:.2f}" if res["server_usd"] else ""))
        if made:
            out.say(f"{made} videos finished: ${res['all_in_per_video']:.3f} each, all in"
                    f" (${per['mean']:.3f} recorded on the video itself, median ${per['median']:.3f}, max ${per['max']:.3f})")
        else:
            out.say("no video finished in that time")
        for r in res["by_stage"]:
            what = f"{r['characters']} characters" if r["kind"] == "tts" else (
                f"{r['input_tokens']} in ({r['cache_read_tokens']} cache read, {r['cache_write_tokens']} cache write),"
                f" {r['output_tokens']} out")
            out.say(f"  {r['kind']:<6}{r['stage']:<12}{r['calls']:>5} calls  ${r['usd']:>8.3f}  {what}")
        for r in res["compute"]:
            out.say(f"  cpu   {r['role']:<12}{r['jobs']:>5} jobs   {r['cpu_seconds']:>8.0f} CPU s  {r['wall_seconds']:>8.0f} s")
        return 0
    if c == "view_save":
        res = view_save(conn, args.name, args.filters, args.page)
        out.set(view=res)
        out.say(f"saved view {res['name']}")
        return 0
    if c == "view_list":
        rows = view_list(conn)
        out.set(views=rows)
        for v in rows:
            out.say(f"{v['name']:<24} {v['page']:<9} {json.dumps(v['filters'])}")
        return 0
    if c == "view_delete":
        if not view_delete(conn, args.name):
            raise CliError(f"no view named {args.name!r}", "./studio.sh view list")
        out.set(deleted=args.name)
        out.say(f"deleted view {args.name}")
        return 0
    raise CliError(f"unknown command {c}")


def _subparsers(parser: argparse.ArgumentParser) -> Any:
    return next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))


def add_parsers(sub, leaf) -> None:
    def cmd(p, name):
        p.set_defaults(floor_cmd=name, fn=cmd_floor)
        return p

    nd = sub.add_parser("needs", help="What needs you now, each with the commands that fix it")
    nsub = nd.add_subparsers(dest="needs_cmd", required=True, metavar="{list}")
    cmd(leaf(nsub, "list", cmd_floor, "Every case that needs a person (signed out, failed, held, limits, ideas)",
             "One item per case: kind, title, what happened and actions (each a ./studio.sh command)."), "needs")

    vd = sub.add_parser("video", help="Every video, like the dashboard's Table; add your own")
    vsub = vd.add_subparsers(dest="video_cmd", required=True, metavar="{list,add}")
    p = leaf(vsub, "add", cmd_video_add, "Add a video you made yourself to a channel; it is booked like any other",
             "The file becomes a finished video of the channel (it never counts toward the channel's pace) and "
             "takes the next free posting time, or --at a time, or --ready to keep it without one. "
             "Wrong shape or length is a warning, not a refusal.")
    p.add_argument("slug", help="channel")
    p.add_argument("--file", required=True, help="the video (.mp4, .mov, .m4v or .webm, 1 GB at most)")
    p.add_argument("--title", required=True, help="its title (YouTube title, the name in the dashboard)")
    p.add_argument("--caption", default="", help="the caption every platform gets (a platform's own: post caption)")
    p.add_argument("--format", dest="fmt", choices=("shorts", "long"), help="for a channel that makes both")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--at", default="next", help='when: next (default), now, or a time like "sat 10:30"')
    g.add_argument("--ready", action="store_true", help="keep it Ready, with no time")
    p.add_argument("--by", default="you", choices=("you", "claude"), help="who asked")
    p.add_argument("--dry-run", action="store_true", help="only check the file and say what it would do")
    p = cmd(leaf(vsub, "list", cmd_floor, "Every video: title, channel, stage, post time, goes to, length, cost",
                 "Newest first. Previews are left out."), "videos")
    p.add_argument("--stage", help="comma list: " + ", ".join(STAGES[1:]))
    p.add_argument("--channel", help="only this channel")
    p.add_argument("--since", help="made or posting since this day (YYYY-MM-DD) or time")

    tsub = _subparsers(sub.choices["topics"])
    p = cmd(leaf(tsub, "move", cmd_floor, "Change the Up next order: put an idea at place N (1 = made next)",
                 "The idea is its text, words from it, or its place in the order."), "topics_move")
    p.add_argument("slug", help="channel")
    p.add_argument("idea", help="the idea, words from it, or its number in the order")
    p.add_argument("--to", type=int, required=True, help="its new place, 1 = next")
    tsub.metavar = "{" + ",".join(tsub.choices) + "}"

    ssub = _subparsers(sub.choices["story"])
    p = cmd(leaf(ssub, "approve", cmd_floor, "Approve a video held for review; it gets booked",
                 "For channels with review.human: true."), "approve")
    p.add_argument("id", type=int, help="story id")
    p = cmd(leaf(ssub, "redo", cmd_floor, "Make a video again from its script, with notes for the writer", ""), "redo")
    p.add_argument("id", type=int, help="story id")
    p.add_argument("--notes", default="", help="what should change")
    p = cmd(leaf(ssub, "stop", cmd_floor, "Stop making a video (says what was spent); a booked time is freed",
                 "The idea is not made again."), "stop")
    p.add_argument("id", type=int, help="story id")
    p.add_argument("--dry-run", action="store_true", help="only say what it would stop and what was spent")
    p = cmd(leaf(ssub, "retry", cmd_floor, "Try a failed video again from the step that failed", ""), "retry")
    p.add_argument("id", type=int, help="story id")
    ssub.metavar = "{" + ",".join(ssub.choices) + "}"

    bd = sub.add_parser("budget", help="When video making stops: API dollars a day, or plan usage")
    bsub = bd.add_subparsers(dest="budget_cmd", required=True, metavar="{set,report}")
    p = cmd(leaf(bsub, "set", cmd_floor, "Set when making videos stops (API dollars, or Claude plan usage)",
                 "API key: --daily writes limits.daily_budget_usd in studio.yaml, or budget.daily_usd in a channel's"
                 " channel.yaml. Claude subscription: --plan-percent writes limits.plan_usage_percent (no dollar"
                 " limit applies there). `off` removes a limit. Held work resumes within a minute."),
            "budget")
    p.add_argument("--daily", help="API key: US dollars a day, or off")
    p.add_argument("--plan-percent", help="subscription: stop at this percent of your plan's usage, or off")
    p.add_argument("--channel", help="only this channel")
    p = cmd(leaf(bsub, "report", cmd_floor, "What was spent, and what one finished video costs all in",
                 "Every paid call (Claude, voice) by stage, the CPU time per step, and the cost per finished video:"
                 " everything spent in the window, plus the server, divided by the videos finished (docs/costs.md)."),
            "budget_report")
    p.add_argument("--days", type=int, default=7, help="how many days back (default 7)")
    p.add_argument("--channel", help="only this channel")
    p.add_argument("--server-usd-per-day", type=float, default=0.0, help="what the machine costs a day, to add it")

    vw = sub.add_parser("view", help="Saved views of the publishing calendar")
    wsub = vw.add_subparsers(dest="view_cmd", required=True, metavar="{save,list,delete}")
    p = cmd(leaf(wsub, "save", cmd_floor, "Save (or replace) a named view", ""), "view_save")
    p.add_argument("name", help="view name")
    p.add_argument("--filters", required=True, help='JSON, e.g. \'{"channel": ["space-facts"], "status": ["failed"]}\'')
    p.add_argument("--page", default="calendar", choices=["calendar", "table"], help="which page (default calendar)")
    cmd(leaf(wsub, "list", cmd_floor, "Saved views", ""), "view_list")
    p = cmd(leaf(wsub, "delete", cmd_floor, "Delete a saved view", ""), "view_delete")
    p.add_argument("name", help="view name")
