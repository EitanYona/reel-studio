"""`studio post ...`: see and change the posting schedule (studio/scheduler.py).

Every write command takes --dry-run (show the change, make none) and --by (who asked: you, or
claude when the user's Claude Code runs it), and records the change, so `post changes` lists it and
`post undo` can put it back."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from studio import config, pipeline, scheduler
from studio.cli_common import CliError, Out

WRITES = ("move", "book", "unschedule", "fill", "now", "undo", "add", "swap", "shift", "retry", "skip", "duplicate",
          "delete", "platforms", "settings")
PLATS = ("youtube", "instagram", "facebook", "tiktok")
MEDIA = ("frames", "cover", "caption", "send", "platforms", "settings", "preview", "duplicate")      # the post's video artifact: cover frames and captions


def _ctx(args) -> tuple[Any, dict[str, dict[str, Any]]]:
    from studio import db
    settings = config.load_settings(args.config)
    return db.connect(settings), config.load_channels(settings)


def _conf(channels: dict[str, dict[str, Any]], row: dict[str, Any]) -> dict[str, Any]:
    view = pipeline.story_channel(channels, {"channel": row["channel"], "format": row.get("format")})
    conf = (view or {}).get("publish") or {}
    if not conf.get("slots"):
        raise CliError(f"channel {row['channel']} has no posting times (publish.slots)",
                       "./studio.sh channel show " + row["channel"])
    return conf


def _fail(out: Out, e: scheduler.SchedulerError) -> CliError:
    if e.candidates:
        out.set(candidates=e.candidates)
        for c in e.candidates:
            out.say(f"  {c if isinstance(c, str) else _line(c)}")
    return CliError(str(e), e.hint)


def _line(r: dict[str, Any]) -> str:
    when = r.get("local") or r.get("slot_at") or "no time"
    return f"#{r['id']:<5} {when:<18} {r['status']:<10} {r['channel']:<16} {r.get('title') or ''}"


def _tz(channels, row) -> ZoneInfo:
    try:
        return ZoneInfo(_conf(channels, row).get("timezone") or "UTC")
    except CliError:
        return ZoneInfo("UTC")


def _say_change(out: Out, res: dict[str, Any], verb: str) -> None:
    if res.get("unchanged"):
        out.say(f"post #{res['post']} ({res['title']}): nothing to change")
        return
    after = res.get("local") or res["after"].get("slot_at") or "no time (Ready)"
    pre = "would " if res.get("dry_run") else ""
    out.say(f"{pre}{verb} #{res['post']} {res['title']}: {after}"
            + (f"  (undo: ./studio.sh post undo {res['change']})" if res.get("change") else ""))
    if res.get("synced"):
        out.say("  changed on the platform too: " + ", ".join(
            c["platform"] + (" (public now)" if not c.get("publish_at") else "") for c in res["synced"]))
    for w in res.get("warnings", []):
        out.warn(w)


def _resync(args) -> scheduler.Resync:
    """Ask the platforms that hold a handed Direct Connect post for its new time (scheduler.held)."""
    def go(row: dict[str, Any], at: datetime) -> dict[str, Any]:
        from studio.providers import make_publisher
        pub = make_publisher(config.load_settings(args.config))
        if not hasattr(pub, "resync"):
            raise scheduler.SchedulerError(
                f"post #{row['id']} was handed through Direct Connect, but the publisher is not direct now",
                "set PUBLISH_PROVIDER=direct again, or change the post on the platform")
        return pub.resync(row["id"], at)
    return go


def cmd_post(args, out: Out) -> int:
    conn, channels = _ctx(args)
    try:
        return _run(args, out, conn, channels)
    except scheduler.SchedulerError as e:
        raise _fail(out, e) from None
    finally:
        conn.close()


def _run(args, out: Out, conn, channels) -> int:
    c = args.post_cmd
    by = getattr(args, "by", "you")
    dry = bool(getattr(args, "dry_run", False))
    if c == "list":
        return _list(args, out, conn, channels)
    if c == "changes":
        rows = [dict(r) for r in conn.execute(
            "select c.id, c.at, c.by, c.action, c.post_id, c.before, c.after, c.undone,"
            " coalesce(p.title, s.topic) as title from changes c left join posts p on p.id = c.post_id"
            " left join stories s on s.id = p.story_id order by c.id desc limit %s", (args.limit,))]
        out.set(changes=rows)
        for r in rows:
            slot = (r["after"] or {}).get("slot_at") or "no time"
            out.say(f"{r['id']:<6} {r['at']:%d %b %H:%M}  {r['by']:<6} {r['action']:<10} #{r['post_id']} "
                    f"{r['title'] or ''} -> {slot}{'  (undone)' if r['undone'] else ''}")
        return 0
    if c == "undo":
        res = scheduler.undo(conn, args.change_id, by=by, dry_run=dry, resync=_resync(args))
        out.set(**res)
        _say_change(out, res, "put back")
        return 0
    if c == "add":
        if str(args.to).strip().lower() == "now" and not args.yes and not dry:
            raise CliError(f"this hands story {args.story}'s video to the publisher within a minute",
                           "run again with --yes (or --dry-run to only see it)")
        settings = config.load_settings(args.config)
        res = add_post(conn, settings, channels, args.story, args.to, by=by, dry_run=dry, channel=args.channel)
        out.set(**res)
        pre = "would book" if res.get("dry_run") else "booked"
        out.say(f"{pre} story {res['story']} {res['title']}: {res['local']}"
                + (f" as post #{res['post']}" if res.get("post") else ""))
        for w in res.get("warnings", []):
            out.warn(w)
        return 0
    if c == "fill":
        where, params = "p.status = 'ready'", []
        if args.channel:
            where += " and p.channel = %s"
            params.append(args.channel)
        rows = [dict(r) for r in conn.execute(
            f"select {scheduler.POST_COLS} from posts p join stories s on s.id = p.story_id where {where}"
            " order by p.created_at", params)]
        confs = {r["id"]: _conf(channels, r) for r in rows}
        res = scheduler.fill(conn, rows, confs, by=by, dry_run=dry)
        out.set(**res)
        for b in res["booked"]:
            _say_change(out, b, "booked")
        for n in res["no_time"]:
            out.say(f"no free time for #{n['id']} {n['title']}")
        if not rows:
            out.say("nothing is waiting for a time")
        return 0

    if c == "shift":
        return _shift(args, out, conn, channels, by, dry)
    if c == "swap":
        a = scheduler.resolve(conn, args.post, args.channel)
        b = scheduler.resolve(conn, args.other, args.channel)
        res = scheduler.swap(conn, a, b, {r["id"]: _conf(channels, r) for r in (a, b)}, by=by, dry_run=dry)
        out.set(**res)
        for m in res["moves"]:
            _say_change(out, m, "swapped")
        return 0

    row = scheduler.resolve(conn, args.post, getattr(args, "channel", None))
    tz = _tz(channels, row)
    if c == "retry":
        res = scheduler.retry(conn, row, _conf(channels, row), args.to, by=by, dry_run=dry, platform=args.platform)
        out.set(**res)
        _say_change(out, res, "sending again")
        out.say("  to: " + ", ".join(f"{p} (it said: {res['errors'][p] or 'no reason'})" for p in res["platforms"]))
        return 0
    if c == "delete":
        return _delete(args, out, conn, row, dry)
    if c == "skip":
        res = scheduler.skip(conn, row, args.platform, by=by, dry_run=dry)
        out.set(**res)
        out.say(f"{'would stop' if dry else 'stopped'} trying {args.platform} for #{row['id']} {row['title']}")
        return 0
    if c in MEDIA:
        from studio.providers import make_storage
        settings = config.load_settings(args.config)
        storage = make_storage(settings)
        if c == "frames":
            res = frames(conn, storage, row, args.count)
            out.set(post=row["id"], **res)
            for f in res["frames"]:
                out.say(f"{f['t']:>6.1f}s  {f['key']}")
            return 0
        if c == "cover":
            if bool(args.frame is not None) == bool(args.file):
                raise CliError("give one of --frame SECONDS or --file PATH")
            res = set_cover(conn, storage, row, frame_s=args.frame, file=args.file, by=by)
            out.set(post=row["id"], **res)
            out.say(f"cover of #{row['id']}: {'frame at ' + format(args.frame, '.1f') + ' s' if args.frame is not None else args.file}"
                    " (TikTok takes the frame time only)")
            return 0
        if c in ("platforms", "settings", "preview", "duplicate"):
            return _edit(args, out, conn, settings, channels, storage, row, by, dry)
        if c == "send":
            from studio import release
            release.need_open(conn, row)
            res = {"synced": _sync(conn, settings, channels, storage, row)}
            out.set(post=row["id"], **res)
            out.say(f"#{row['id']}: " + ("sent" if res["synced"] else "no platform has it yet: nothing to send"))
            for ln in release_lines(res["synced"]):
                out.say(ln)
            return 0
        res = set_caption(conn, storage, row, args.text, platform=args.platform)
        res["synced"] = {} if args.no_send else _sync(conn, settings, channels, storage, row)
        out.set(post=row["id"], **res)
        out.say(f"caption of #{row['id']}{' for ' + args.platform if args.platform else ''} saved")
        for ln in release_lines(res["synced"]):
            out.say(ln)
        return 0
    if c == "show":
        hist = [dict(r) for r in conn.execute(
            "select id, at, by, action, before, after, undone from changes where post_id = %s order by id",
            (row["id"],))]
        s = scheduler.summary(row, tz)
        s.update(provider=row["provider"], ref=row["ref"], handed_at=row["posted_at"],
                 platforms=[p.get("platform") for p in (_conf(channels, row).get("platforms") or [])],
                 history=hist)
        s.update(_details(conn, args, channels, row))
        out.set(post=s)
        out.say(_line(s))
        if s.get("locked"):
            out.say(f"  locked: {s['locked']}")
        out.say(f"  posts to: {', '.join(s['platforms']) or 'nothing'}; publisher: {row['provider']}"
                + (f", ref {row['ref']}" if row["ref"] else ""))
        for h in hist:
            out.say(f"  {h['at']:%d %b %H:%M} {h['by']} {h['action']} -> "
                    f"{(h['after'] or {}).get('slot_at') or 'no time'}{' (undone)' if h['undone'] else ''}")
        return 0
    if c in ("move", "book"):
        if c == "book" and row["status"] != "ready":
            raise CliError(f"post #{row['id']} already has a time ({row['status']})", "use post move")
        if c == "move" and not args.to:
            raise CliError("say where: --to WHEN", 'e.g. --to "sat 10:30", --to sat, --to next')
        res = scheduler.move(conn, row, _conf(channels, row), args.to or "next", by=by, dry_run=dry,
                             resync=_resync(args))
        out.set(**res)
        _say_change(out, res, "moved" if c == "move" else "booked")
        return 0
    if c == "unschedule":
        res = scheduler.unschedule(conn, row, by=by, dry_run=dry)
        out.set(**res)
        _say_change(out, res, "unscheduled")
        return 0
    if c == "now":
        if not args.yes and not dry:
            raise CliError(f"this hands #{row['id']} ({row['title']}) to the publisher within a minute",
                           "run again with --yes (or --dry-run to only see it)")
        res = scheduler.post_now(conn, row, by=by, dry_run=dry, resync=_resync(args))
        res["local"] = datetime.fromisoformat(res["after"]["slot_at"]).astimezone(tz).strftime("%a %d %b %H:%M")
        out.set(**res)
        _say_change(out, res, "posting")
        return 0
    raise CliError(f"unknown post command {c}")


def _script_title(conn, settings: dict[str, Any], story_id: int) -> str | None:
    """The title in the story's script.json, as the publish stage uses it; None when unreadable."""
    import tempfile
    art = conn.execute("select key_prefix from artifacts where story_id = %s and files ? 'script.json'"
                       " order by created_at desc limit 1", (story_id,)).fetchone()
    if art is None:
        return None
    try:
        from studio.providers import make_storage
        with tempfile.TemporaryDirectory() as tmp:
            data = json.loads(_local(make_storage(settings), art["key_prefix"] + "script.json", Path(tmp)).read_text())
        return (str(data.get("title") or "").strip() or None) if isinstance(data, dict) else None
    except Exception:  # noqa: BLE001 - the post falls back to the story's topic
        return None


def add_post(conn, settings: dict[str, Any], channels: dict[str, dict[str, Any]], story_ref: str, when: str = "next",
             *, by: str = "you", dry_run: bool = False, channel: str | None = None) -> dict[str, Any]:
    """`post add`: book a finished video that never got a post (a look test, or one made while the
    channel had no publisher or no platforms), then queue its publish job (scheduler.add)."""
    import re
    m = re.fullmatch(r"(?:story:)?#?(\d+)", str(story_ref).strip())
    if not m:
        raise CliError("say which story: its id (12 or story:12)", "./studio.sh video list shows them")
    story = scheduler.get_story(conn, int(m.group(1)))
    if story is None:
        raise CliError(f"no story {m.group(1)}", "./studio.sh video list shows them")
    story = dict(story)
    if channel and story["channel"] != channel:
        raise CliError(f"story {story['id']} is in {story['channel']}, not {channel}")
    provider = str((settings.get("publish") or {}).get("provider") or "")
    if provider in ("", "none"):
        raise CliError("publishing is off (PUBLISH_PROVIDER=none), so nothing can post it",
                       "connect accounts: ./studio.sh account connect youtube (Direct Connect)")
    meta = {k: v for k, v in (story.get("meta") or {}).items() if k != "preview"}
    view = pipeline.story_channel(channels, {**story, "meta": meta})
    if view is None:
        raise CliError(f"channel {story['channel']} (format {story.get('format')}) is not in the config")
    if not any(e.get("role") == "publish" for e in view.get("pipeline") or []):
        raise CliError(f"channel {story['channel']} has no publish step in its pipeline")
    res = scheduler.add(conn, story, view.get("publish") or {}, provider, when or "next",
                        title=_script_title(conn, settings, story["id"]), by=by, dry_run=dry_run)
    if not dry_run:
        res["stage"] = pipeline.advance(conn, story["id"], channels, settings)
    return res


def _list(args, out: Out, conn, channels) -> int:
    now = datetime.now(timezone.utc)
    where, params = ["1=1"], []
    if args.channel:
        if args.channel not in channels:
            raise CliError(f"unknown channel: {args.channel}", f"channels: {', '.join(channels) or 'none'}")
        where.append("p.channel = %s")
        params.append(args.channel)
    if args.status:
        where.append("p.status = any(%s)")
        params.append(args.status.split(","))
    if getattr(args, "at", None):
        at = _day_bound(args.at, channels, args.channel)
        where.append("p.slot_at = %s")
        params.append(at)
        args.since = args.since or args.at
    lo = _day_bound(args.since, channels, args.channel) if args.since else now - timedelta(days=1)
    hi = _day_bound(args.until, channels, args.channel, end=True) if args.until else None
    where.append("(p.slot_at is null or p.slot_at >= %s)")
    params.append(lo)
    if hi:
        where.append("(p.slot_at is null or p.slot_at < %s)")
        params.append(hi)
    rows = [dict(r) for r in conn.execute(
        f"select {scheduler.POST_COLS} from posts p join stories s on s.id = p.story_id"
        f" where {' and '.join(where)} order by p.slot_at nulls first, p.id limit %s", (*params, args.limit))]
    posts = [scheduler.summary(r, _tz(channels, r)) for r in rows]
    out.set(posts=posts)
    free: list[dict[str, Any]] = []
    if args.free:
        for slug in ([args.channel] if args.channel else sorted(channels)):
            r = {"channel": slug, "format": None}
            try:
                conf = _conf(channels, r)
            except CliError:
                continue
            tz = ZoneInfo(conf.get("timezone") or "UTC")
            for s in scheduler.free_slots(conn, slug, conf, now):
                if hi is None or s < hi:
                    free.append({"channel": slug, "slot_at": s.isoformat(), "local": s.astimezone(tz).strftime("%a %d %b %H:%M")})
        out.set(free=free)
    for p in posts:
        out.say(_line(p))
    for f in free:
        out.say(f"{'free':<6} {f['local']:<18} {'':<10} {f['channel']}")
    if not posts and not free:
        out.say("no posts in that range")
    return 0


# ---------- cover and caption (stored next to the video artifact) ----------

def video_artifact(conn, story_id: int) -> dict[str, Any]:
    art = conn.execute("select * from artifacts where story_id = %s and files ? 'final.mp4' order by id desc limit 1",
                       (story_id,)).fetchone()
    if art is None:
        raise CliError(f"story {story_id} has no finished video yet")
    return dict(art)


def _needs_sync(conn, row: dict[str, Any]) -> bool:
    from studio import release
    return release.needs_sync(conn, row)


def _sync(conn, settings, channels, storage, row: dict[str, Any]) -> dict[str, Any]:
    """After a change: send it to the platforms that already have the post (studio/release.py)."""
    from studio import release
    return release.sync(conn, settings, channels, storage, row)


def release_lines(res: dict[str, Any]) -> list[str]:
    from studio import release
    return release.say(res or {})


def _need_editable(row: dict[str, Any], conn=None, cover_conn=None) -> None:
    """The cover: before handoff only. The caption (conn given): until it is live (studio/release.py)."""
    if conn is not None:
        from studio import release
        release.need_open(conn, row)
    elif row["status"] == "handed" or (cover_conn is not None and _needs_sync(cover_conn, row)):
        raise CliError(f"post #{row['id']} was already uploaded, so its cover is fixed", "change it on the platform")


def _local(storage, key: str, tmp: Path) -> Path:
    local = getattr(storage, "_path", None)
    if local is not None:
        return local(key)
    dest = tmp / Path(key).name
    storage.get(key, dest)
    return dest


def _ffmpeg_frame(video: Path, t: float, dest: Path, width: int | None = None) -> None:
    import subprocess
    cmd = ["ffmpeg", "-v", "error", "-y", "-ss", f"{max(0.0, t):.2f}", "-i", str(video), "-frames:v", "1", "-q:v", "3"]
    if width:
        cmd += ["-vf", f"scale={width}:-2"]
    r = subprocess.run(cmd + [str(dest)], capture_output=True, text=True, timeout=120)
    if r.returncode != 0 or not dest.is_file():
        raise CliError(f"ffmpeg could not take the frame at {t:.1f} s: {(r.stderr or '').strip()[-200:]}")


def _duration(art: dict[str, Any], video: Path) -> float:
    meta = art.get("meta") or {}
    secs = meta.get("seconds") or meta.get("duration")
    if secs:
        return float(secs)
    import subprocess
    r = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                       capture_output=True, text=True, timeout=60)
    try:
        return float(r.stdout.strip())
    except ValueError:
        raise CliError("can't read the video's length (ffprobe)") from None


def _set_files(conn, art: dict[str, Any], *names: str) -> None:
    files = list(art.get("files") or [])
    for n in names:
        if n not in files:
            files.append(n)
    from psycopg.types.json import Jsonb
    conn.execute("update artifacts set files = %s where id = %s", (Jsonb(files), art["id"]))
    art["files"] = files


def frames(conn, storage, row: dict[str, Any], count: int = 6) -> dict[str, Any]:
    """Candidate cover frames, evenly spread over the video, kept in storage next to it (frames/<t>.jpg)."""
    import tempfile
    count = max(1, min(int(count), 12))
    art = video_artifact(conn, row["story_id"])
    with tempfile.TemporaryDirectory(prefix="studio-frames-") as tmp:
        video = _local(storage, art["key_prefix"] + "final.mp4", Path(tmp))
        dur = _duration(art, video)
        out = []
        for i in range(count):
            t = round(dur * (i + 0.5) / count, 1)
            name = f"frames/{t:.1f}.jpg"
            key = art["key_prefix"] + name
            if not storage.exists(key):
                dest = Path(tmp) / f"f{i}.jpg"
                _ffmpeg_frame(video, t, dest, width=360)
                storage.put(key, dest)
            out.append({"t": t, "key": key, "url": f"/media/{row['story_id']}/{name}"})
    cover = _cover_meta(storage, art)
    return {"frames": out, "duration_s": dur, "cover": cover}


def _cover_meta(storage, art: dict[str, Any]) -> dict[str, Any]:
    if "cover.json" not in (art.get("files") or []):
        return {"source": "render"}
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        try:
            return json.loads(_local(storage, art["key_prefix"] + "cover.json", Path(tmp)).read_text())
        except (OSError, ValueError):
            return {"source": "render"}


def set_cover(conn, storage, row: dict[str, Any], *, frame_s: float | None = None, file: str | None = None,
              by: str = "you") -> dict[str, Any]:
    """The cover the publisher uploads (YouTube, Instagram, Facebook): a frame of the video or an image.
    The render's own cover is kept as cover.render.jpg; cover.json says what was chosen. TikTok takes
    a frame time only (frame_s)."""
    import tempfile
    _need_editable(row, cover_conn=conn)
    art = video_artifact(conn, row["story_id"])
    pre = art["key_prefix"]
    with tempfile.TemporaryDirectory(prefix="studio-cover-") as tmp:
        tmpd = Path(tmp)
        if "cover.jpg" in (art.get("files") or []) and "cover.render.jpg" not in art["files"] \
                and storage.exists(pre + "cover.jpg"):
            keep = tmpd / "render.jpg"
            storage.get(pre + "cover.jpg", keep)
            storage.put(pre + "cover.render.jpg", keep)
            _set_files(conn, art, "cover.render.jpg")
        dest = tmpd / "cover.jpg"
        if frame_s is not None:
            video = _local(storage, pre + "final.mp4", tmpd)
            dur = _duration(art, video)
            if not 0 <= frame_s <= dur:
                raise CliError(f"the video is {dur:.1f} s long; pick a time inside it")
            _ffmpeg_frame(video, frame_s, dest)
            meta = {"source": "frame", "frame_s": round(float(frame_s), 2), "by": by}
        else:
            src = Path(str(file)).expanduser()
            if not src.is_file():
                raise CliError(f"no such file: {file}")
            import subprocess
            r = subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(src), "-frames:v", "1", "-q:v", "3", str(dest)],
                               capture_output=True, text=True, timeout=60)
            if r.returncode != 0 or not dest.is_file():
                raise CliError(f"that file is not an image ffmpeg can read: {(r.stderr or '').strip()[-200:]}")
            meta = {"source": "file", "name": src.name, "by": by}
        storage.put(pre + "cover.jpg", dest)
        (tmpd / "cover.json").write_text(json.dumps(meta))
        storage.put(pre + "cover.json", tmpd / "cover.json")
    _set_files(conn, art, "cover.jpg", "cover.json")
    return {"cover": meta, "note": "TikTok takes a frame of the video only" if meta["source"] == "file" else None}


def captions(conn, storage, row: dict[str, Any]) -> dict[str, Any]:
    """{"text": the shared caption (post.txt), "platforms": {platform: own caption}}."""
    import tempfile
    art = video_artifact(conn, row["story_id"])
    out: dict[str, Any] = {"text": "", "platforms": {}}
    with tempfile.TemporaryDirectory() as tmp:
        for name, key in (("post.txt", "text"), ("captions.json", "platforms")):
            if name in (art.get("files") or []):
                try:
                    raw = _local(storage, art["key_prefix"] + name, Path(tmp)).read_text()
                    out[key] = raw.strip() if key == "text" else json.loads(raw)
                except (OSError, ValueError):
                    pass
    return out


def set_caption(conn, storage, row: dict[str, Any], text: str, platform: str | None = None) -> dict[str, Any]:
    """The shared caption is the video's post.txt (what the publisher sends); a platform's own caption
    goes in captions.json next to it ({platform: text}; empty text removes it)."""
    import tempfile
    _need_editable(row, conn)
    art = video_artifact(conn, row["story_id"])
    text = (text or "").strip()
    if len(text) > 5000:
        raise CliError("a caption can be at most 5000 characters")
    cur = captions(conn, storage, row)
    with tempfile.TemporaryDirectory() as tmp:
        if platform:
            plats = dict(cur["platforms"])
            if text:
                plats[platform] = text
            else:
                plats.pop(platform, None)
            f = Path(tmp) / "captions.json"
            f.write_text(json.dumps(plats, ensure_ascii=False))
            storage.put(art["key_prefix"] + "captions.json", f)
            _set_files(conn, art, "captions.json")
            cur["platforms"] = plats
        else:
            if not text:
                raise CliError("the caption is empty")
            f = Path(tmp) / "post.txt"
            f.write_text(text + "\n")
            storage.put(art["key_prefix"] + "post.txt", f)
            _set_files(conn, art, "post.txt")
            cur["text"] = text
    return {"caption": cur}


def _day_bound(text: str, channels, channel: str | None, end: bool = False) -> datetime:
    conf = {"timezone": "UTC", "slots": ["00:00"]}
    if channel and channel in channels:
        conf = (pipeline.story_channel(channels, {"channel": channel}) or {}).get("publish") or conf
    kind, v = scheduler.parse_when(text, conf)
    if kind == "at":
        return v
    if kind == "day":
        day = datetime.combine(v, datetime.min.time(), tzinfo=ZoneInfo(conf.get("timezone") or "UTC"))
        return day + timedelta(days=1) if end else day
    raise CliError(f"--since/--until need a day or time, not {text!r}")


def add_parsers(sub, leaf) -> None:
    po = sub.add_parser("post", help="See and change the posting schedule")
    psub = po.add_subparsers(dest="post_cmd", required=True,
                             metavar="{list,show,preview,move,swap,shift,book,add,unschedule,fill,now,retry,skip,duplicate,delete,platforms,settings,frames,cover,caption,changes,undo}")
    ref_help = 'which post: its id (12 or #12), story:<id>, or words from its title ("day on venus")'
    when_help = ('when, in the channel\'s time zone: "2026-12-12 10:30", "sat 10:30", "tomorrow 14:00", '
                 '"sat" (its first free posting time) or "next" (the next free one)')

    def writes(p) -> None:
        p.add_argument("--dry-run", action="store_true", help="show what would change and change nothing")
        p.add_argument("--by", choices=list(scheduler.ACTORS[:2]), default="you",
                       help="who asked (claude when Claude Code runs it); recorded in post changes")

    p = leaf(psub, "list", cmd_post, "Posts in time order, with --free the empty posting times too",
             "From a day ago on by default. Statuses: ready (finished, no time), scheduled (has a time, can "
             "still change), handed (given to the publisher). --json: {posts: [...], free: [...]}.")
    p.add_argument("--channel", help="only this channel")
    p.add_argument("--status", help="comma list: ready, scheduled, handed")
    p.add_argument("--since", help="from this day or time (default: a day ago)")
    p.add_argument("--until", help="up to this day (included) or time")
    p.add_argument("--free", action="store_true", help="also list the free posting times")
    p.add_argument("--limit", type=int, default=100, help="at most this many posts (default 100)")
    p.add_argument("--at", help='only the posts at this time, every channel ("thu 18:00"): a crowded hour')
    p = leaf(psub, "show", cmd_post, "One post: time, status, platforms and its history", "")
    p.add_argument("post", help=ref_help)
    p.add_argument("--channel", help="look only in this channel")
    p = leaf(psub, "move", cmd_post, "Give a post a new time",
             "Refuses a time another post holds (and lists free ones), a time too soon, and a series "
             "episode before the previous one. A Ready post gets the time too. A post already handed to "
             "Direct Connect moves on the platforms that still hold it for its time (YouTube, Facebook); "
             "when none can, nothing changes and it says why.")
    p.add_argument("post", help=ref_help)
    p.add_argument("--to", required=True, help=when_help)
    p.add_argument("--channel", help="look only in this channel")
    writes(p)
    p = leaf(psub, "book", cmd_post, "Give a Ready post (finished, no time) a time",
             "Default: the channel's next free posting time.")
    p.add_argument("post", help=ref_help)
    p.add_argument("--to", help=when_help + " (default next)")
    p.add_argument("--channel", help="look only in this channel")
    writes(p)
    p = leaf(psub, "add", cmd_post, "Post a finished video that never got a post (a look test, or one made "
             "while publishing was off)",
             "For a preview (look test) or a story whose publish step found no publisher or no platforms. "
             "It books the video (default: the next free posting time) and queues its publish step. "
             "--to now posts it within a minute (needs --yes).")
    p.add_argument("story", help="which story: its id (12 or story:12)")
    p.add_argument("--to", default="next", help=when_help + ', or "now" (default next)')
    p.add_argument("--yes", action="store_true", help="really post it now (with --to now)")
    p.add_argument("--channel", help="the story must be in this channel")
    writes(p)
    p = leaf(psub, "unschedule", cmd_post, "Take a post's time away; it waits under Ready",
             "The video is kept. Book it again with post book, or post fill.")
    p.add_argument("post", help=ref_help)
    p.add_argument("--channel", help="look only in this channel")
    writes(p)
    p = leaf(psub, "fill", cmd_post, "Book every Ready post into the next free posting times", "")
    p.add_argument("--channel", help="only this channel")
    writes(p)
    p = leaf(psub, "now", cmd_post, "Hand a post to the publisher within a minute (needs --yes)",
             "A post already handed to Direct Connect and held for later by a platform is made public there "
             "now (YouTube); a platform that can't (Facebook needs 10 minutes) is named and keeps its time.")
    p.add_argument("post", help=ref_help)
    p.add_argument("--yes", action="store_true", help="really post it now")
    p.add_argument("--channel", help="look only in this channel")
    writes(p)
    p = leaf(psub, "frames", cmd_post, "Take candidate cover frames from a post's video (kept next to it)",
             "Evenly spread over the video; prints each frame's time and storage key.")
    p.add_argument("post", help=ref_help)
    p.add_argument("--count", type=int, default=6, help="how many (default 6, at most 12)")
    p.add_argument("--channel", help="look only in this channel")
    p = leaf(psub, "cover", cmd_post, "Choose a post's cover: a frame of the video or your own image",
             "Used on YouTube, Instagram and Facebook; TikTok takes the frame time only. The render's cover is kept.")
    p.add_argument("post", help=ref_help)
    p.add_argument("--frame", type=float, help="the second of the video to use")
    p.add_argument("--file", help="an image file to use instead")
    p.add_argument("--channel", help="look only in this channel")
    p.add_argument("--by", choices=list(scheduler.ACTORS[:2]), default="you", help="who asked")
    p = leaf(psub, "caption", cmd_post, "Change a post's caption, for every platform or one",
             "Without --platform it replaces the shared caption (post.txt); with it, that platform's own text "
             "(empty text removes it).")
    p.add_argument("post", help=ref_help)
    p.add_argument("--text", required=True, help="the caption")
    p.add_argument("--platform", choices=["youtube", "instagram", "facebook", "tiktok"], help="only this platform")
    p.add_argument("--channel", help="look only in this channel")
    p.add_argument("--no-send", action="store_true",
                   help="save it here only; an uploaded post gets it with the next change or post send")
    p = leaf(psub, "send", cmd_post, "Send an uploaded post's current caption, title and settings to its platforms",
             "For edits saved with --no-send (the dashboard saves as you type and sends when you leave the field). "
             "Until it is live.")
    p.add_argument("post", help=ref_help)
    p.add_argument("--channel", help="look only in this channel")
    p = leaf(psub, "preview", cmd_post, "What each platform will get: title, caption, settings, cover, time", "")
    p.add_argument("post", help=ref_help)
    p.add_argument("--platform", choices=list(PLATS), help="only this platform")
    p.add_argument("--channel", help="look only in this channel")
    p = leaf(psub, "swap", cmd_post, "Two scheduled posts trade times",
             "Any two channels. Checked like move (too soon, series order, taken). Undo: swap them again.")
    p.add_argument("post", help=ref_help)
    p.add_argument("other", help="the other post")
    p.add_argument("--channel", help="look only in this channel")
    writes(p)
    p = leaf(psub, "shift", cmd_post, "Move every scheduled post of a day by an amount (all or none)",
             'E.g. --day thu --amount +2h. Handed posts stay and are listed. --after 12:00 shifts only the afternoon.')
    p.add_argument("--day", required=True, help="which day: thu, tomorrow, 2026-12-10")
    p.add_argument("--amount", required=True, help='how much: "+2h", "-30m", "1h30m", "1d"')
    p.add_argument("--after", help="only posts at or after this time of that day (HH:MM)")
    p.add_argument("--channel", help="only this channel")
    writes(p)
    p = leaf(psub, "retry", cmd_post, "Send a post again to the platforms that refused it",
             "Direct Connect. The platforms that took it keep it. Default time: its own if still ahead, else a "
             "minute from now. A video every platform refused has no post any more: story retry.")
    p.add_argument("post", help=ref_help)
    p.add_argument("--to", help=when_help + ', or "now"')
    p.add_argument("--platform", choices=list(PLATS), help="only this platform")
    p.add_argument("--channel", help="look only in this channel")
    writes(p)
    p = leaf(psub, "skip", cmd_post, "Stop trying a platform that refused a post (the others keep it)", "")
    p.add_argument("post", help=ref_help)
    p.add_argument("--platform", required=True, choices=list(PLATS), help="the platform to give up on")
    p.add_argument("--channel", help="look only in this channel")
    writes(p)
    p = leaf(psub, "duplicate", cmd_post, "Copy a post's video, caption and settings into a new post",
             "Works on any post, live ones too. The copy is booked (default: the next free time) and posts on its own.")
    p.add_argument("post", help=ref_help)
    p.add_argument("--to", default="next", help=when_help + ' (default next)')
    p.add_argument("--channel", help="look only in this channel")
    writes(p)
    p = leaf(psub, "delete", cmd_post, "Delete a post that isn't live yet (its video stops; needs --yes)",
             "Frees its time. A handed post is deleted on the platform. One platform only: post platforms --remove.")
    p.add_argument("post", help=ref_help)
    p.add_argument("--yes", action="store_true", help="really delete it")
    p.add_argument("--channel", help="look only in this channel")
    writes(p)
    p = leaf(psub, "platforms", cmd_post, "Which of the channel's platforms a post goes to",
             "Without flags it prints them. Until it is live; after the upload --add is refused (post duplicate instead).")
    p.add_argument("post", help=ref_help)
    p.add_argument("--add", help="comma list to add")
    p.add_argument("--remove", help="comma list to drop")
    p.add_argument("--only", help="comma list: exactly these")
    p.add_argument("--channel", help="look only in this channel")
    writes(p)
    p = leaf(psub, "settings", cmd_post, "A post's own settings per platform (YouTube title, privacy, tags; TikTok privacy, comments)",
             "Without --platform it prints them. Empty text removes one (--title \"\"). Until it is live: sent to each platform that has it (TikTok: not once sent). "
             "YouTube: --title --privacy public|unlisted|private --tags a,b --made-for-kids on|off. "
             "TikTok: --privacy everyone|friends|followers|only-me --comments --duet --stitch on|off. Facebook: --title.")
    p.add_argument("post", help=ref_help)
    p.add_argument("--platform", choices=["youtube", "tiktok", "facebook", "instagram"], help="which platform")
    p.add_argument("--no-send", action="store_true", help="save it here only (post send sends it)")
    p.add_argument("--title")
    p.add_argument("--privacy")
    p.add_argument("--tags", help="comma list")
    p.add_argument("--made-for-kids", dest="made_for_kids", help="on or off")
    p.add_argument("--comments", help="on or off")
    p.add_argument("--duet", help="on or off")
    p.add_argument("--stitch", help="on or off")
    p.add_argument("--clear", action="store_true", help="drop this platform's own settings first")
    p.add_argument("--channel", help="look only in this channel")
    writes(p)
    p = leaf(psub, "changes", cmd_post, "The schedule's change log, newest first",
             "Who changed what (you, claude or auto) and the id post undo takes.")
    p.add_argument("--limit", type=int, default=20, help="how many (default 20)")
    p = leaf(psub, "undo", cmd_post, "Put a post back where a change found it",
             "Only while nothing changed the post since and the old time is still ahead and free.")
    p.add_argument("change_id", type=int, help="a change id from post changes")
    writes(p)


# ---------- swap, shift, retry, delete, platforms, settings, preview, duplicate (owner note 2026-12-06) ----------

def _shift(args, out: Out, conn, channels, by: str, dry: bool) -> int:
    delta = scheduler.parse_delta(args.amount)
    lo = _day_bound(args.day, channels, args.channel)
    hi = _day_bound(args.day, channels, args.channel, end=True)
    where, params = ["p.slot_at >= %s", "p.slot_at < %s"], [lo, hi]
    if args.channel:
        where.append("p.channel = %s")
        params.append(args.channel)
    if args.after:
        where.append("p.slot_at >= %s")
        params.append(_day_bound(f"{args.day} {args.after}", channels, args.channel))
    rows = [dict(r) for r in conn.execute(f"select {scheduler.POST_COLS} from posts p join stories s on s.id = p.story_id"
                                          f" where {' and '.join(where)} order by p.slot_at", params)]
    res = scheduler.shift(conn, rows, {r["id"]: _conf(channels, r) for r in rows if r["status"] == "scheduled"},
                          delta, by=by, dry_run=dry)
    out.set(**res)
    for m in res["moves"]:
        _say_change(out, m, "shifted")
    for k in res["skipped"]:
        out.say(f"  left: #{k['id']} {k['title']} ({k['why']})")
    return 0


def _delete(args, out: Out, conn, row: dict[str, Any], dry: bool) -> int:
    """The post and its booked time go; the video stops (story stop). Until it is live: taken off the platforms first."""
    from studio import cli_floor, release
    release.need_open(conn, row, "be deleted")
    if not args.yes and not dry:
        raise CliError(f"this deletes post #{row['id']} ({row['title']}) and stops its video"
                       + (", and takes it off the platforms that have it" if release.needs_sync(conn, row) else ""),
                       "run again with --yes (or --dry-run to only see it)")
    taken: dict[str, Any] = {}
    if release.needs_sync(conn, row) and not dry:
        taken = release.remove(conn, config.load_settings(args.config), row)
        if taken.get("kept"):
            for ln in release_lines(taken):
                out.say(ln)
            raise CliError(f"post #{row['id']} is still on " + ", ".join(k["platform"] for k in taken["kept"])
                           + ", so it was not deleted here", "delete it there, then run this again")
    res = cli_floor.stop(conn, row["story_id"], dry_run=dry, taken_back=bool(taken))
    if taken:
        res["taken_off"] = taken.get("removed")
    out.set(post=row["id"], title=row["title"], **res)
    out.say(f"{'would delete' if dry else 'deleted'} #{row['id']} {row['title']}"
            + (f" (it had {row['slot_at']:%a %d %b %H:%M})" if row.get("slot_at") else ""))
    return 0


def _edit(args, out: Out, conn, settings, channels, storage, row: dict[str, Any], by: str, dry: bool) -> int:
    from studio import post_edit
    c = args.post_cmd
    conf = _conf(channels, row) if c != "duplicate" else {}
    if c == "preview":
        res = post_edit.preview(conn, storage, row, _conf(channels, row), row["title"], args.platform)
        res["local"] = scheduler.summary(row, _tz(channels, row)).get("local")
        out.set(**res)
        out.say(f"#{row['id']} {row['title']} · {res['local'] or 'no time'} · cover: {res['cover'] or 'from the render'}")
        for p in res["platforms"]:
            out.say(f"\n[{p['platform']}]" + (f" title: {p['title']}" if p["title"] else ""))
            if p["settings"]:
                out.say("  settings: " + ", ".join(f"{k}={v}" for k, v in p["settings"].items()))
            out.say("  caption" + (" (its own)" if p["own_caption"] else "") + ":\n    " + (p["caption"] or "(empty)").replace("\n", "\n    "))
        return 0
    if c == "platforms":
        if dry:
            raise CliError("post platforms has no --dry-run; post preview shows the result")
        parse = lambda v: [x.strip().lower() for x in v.split(",") if x.strip()] if v else None  # noqa: E731
        if not (args.add or args.remove or args.only):
            have = post_edit.read(conn, storage, row)["platforms"]
            res = {"platforms": have or post_edit.channel_platforms(conf), "own": have is not None}
        else:
            before = set(post_edit.read(conn, storage, row)["platforms"] or post_edit.channel_platforms(conf))
            res = post_edit.set_platforms(conn, storage, row, conf, add=parse(args.add), remove=parse(args.remove),
                                          only=parse(args.only))
            gone = sorted(before - set(res["platforms"]))
            if gone and row.get("provider") == "direct" and _needs_sync(conn, row):
                from studio import release
                res["taken_off"] = release.remove(conn, settings, row, platforms=gone)
            res["synced"] = _sync(conn, settings, channels, storage, row)
        out.set(post=row["id"], **res)
        out.say(f"#{row['id']} goes to: {', '.join(res['platforms'])}" + ("" if res["own"] else " (the channel's)"))
        for ln in release_lines(res.get("taken_off") or {}) + release_lines(res.get("synced") or {}):
            out.say(ln)
        return 0
    if c == "settings":
        if dry:
            raise CliError("post settings has no --dry-run; post preview shows the result")
        vals = {"title": args.title, "privacy": args.privacy, "tags": args.tags, "made_for_kids": args.made_for_kids,
                "comments": args.comments, "duet": args.duet, "stitch": args.stitch}
        if not args.platform:
            if any(v is not None for v in vals.values()) or args.clear:
                raise CliError("say which platform: --platform youtube|tiktok|facebook")
            res = {"settings": post_edit.read(conn, storage, row)["settings"]}
            out.set(post=row["id"], **res)
            for p, s in res["settings"].items():
                out.say(f"{p}: " + ", ".join(f"{k}={v}" for k, v in s.items()))
            if not res["settings"]:
                out.say(f"#{row['id']} uses the channel's settings")
            return 0
        res = post_edit.set_settings(conn, storage, row, args.platform, vals, clear=args.clear)
        res["synced"] = {} if args.no_send else _sync(conn, settings, channels, storage, row)
        for ln in release_lines(res["synced"]):
            out.say(ln)
        out.set(post=row["id"], **res)
        out.say(f"#{row['id']} {args.platform}: " + (", ".join(f"{k}={v}" for k, v in res["settings"].items())
                                                    or "the channel's settings"))
        return 0
    # duplicate
    if dry:
        out.set(post=row["id"], dry_run=True, to=args.to)
        out.say(f"would copy #{row['id']} {row['title']} into a new post at {args.to}")
        return 0
    new = post_edit.duplicate(conn, storage, row)
    res = add_post(conn, settings, channels, str(new), args.to, by=by)
    out.set(copy_of=row["id"], **res)
    out.say(f"copied #{row['id']} {row['title']} to post #{res['post']} at {res['local']} (story {new})")
    return 0


def _details(conn, args, channels, row: dict[str, Any]) -> dict[str, Any]:
    """post show's extras: the post's own platforms and settings, its captions, and what is locked."""
    d: dict[str, Any] = {}
    now = datetime.now(timezone.utc)
    from studio import release
    held = scheduler.held(conn, row, now)
    w = release.window(conn, row, now)
    d["release"] = w
    if row["status"] in scheduler.CHANGEABLE:
        d["can"] = ["move", "unschedule", "caption", "cover", "platforms", "settings", "delete", "duplicate", "now"]
    elif w["open"]:
        d["can"] = (["move", "now"] if held else []) + ["caption", "platforms", "settings", "delete", "duplicate"]
        d["locked"] = "uploaded, not live yet: caption, settings and delete still reach the platforms; the cover is fixed"
    elif held:
        d["can"] = ["move", "now", "duplicate"]
        d["locked"] = f"handed; {', '.join(held)} still hold it, so only its time can change"
    else:
        d["can"] = ["duplicate"]
        d["locked"] = w["why"] or "handed to the publisher: change it on the platform"
    failed = scheduler.failed_targets(conn, row["id"])
    if failed:
        d["failed"] = failed
        d["can"].append("retry")
    try:
        from studio import post_edit
        from studio.providers import make_storage
        storage = make_storage(config.load_settings(args.config))
        own = post_edit.read(conn, storage, row)
        d["caption"] = captions(conn, storage, row)
        d["settings"] = own["settings"]
        if own["platforms"] is not None:
            d["platforms"] = own["platforms"]
    except CliError:
        pass
    return d
