"""`studio channel ...`, `looks ...`, `topics ...`, `preview` and `export`."""
from __future__ import annotations

import argparse
import os
import re
import shutil
from pathlib import Path
from typing import Any

from studio import config
from studio.cli_common import CliError, Out, rel

FORMATS = ("shorts", "long")
PLATFORMS = ("youtube", "tiktok", "instagram", "facebook", "x", "linkedin", "threads", "pinterest")
DEFAULT_PLATFORMS = {"shorts": ["youtube", "tiktok", "instagram", "facebook"], "long": ["youtube"],
                     "series": ["youtube", "tiktok", "instagram", "facebook"]}
EPISODES = (2, 12)                 # --episodes for --format series (channelgen.EPISODES)


def _settings(args) -> dict[str, Any]:
    return config.load_settings(args.config)


def _channel(settings: dict[str, Any], slug: str) -> tuple[dict[str, Any], dict[str, dict[str, Any]]]:
    channels = config.load_channels(settings)
    if slug not in channels:
        raise CliError(f"unknown channel: {slug}",
                       f"channels: {', '.join(channels) or 'none'}; create one with ./studio.sh channel create")
    return channels[slug], channels


def _formats_of(ch: dict[str, Any]) -> dict[str, Any]:
    return ch.get("formats") or {}


def _view(ch: dict[str, Any], fmt: str | None) -> dict[str, Any]:
    fn = getattr(config, "channel_view", None)
    return fn(ch, fmt) if fn and fmt else ch


def _connect(settings: dict[str, Any]):
    from studio import db
    os.environ.setdefault("PGCONNECT_TIMEOUT", "3")
    return db.connect(settings)


# ---------- channel ----------

def _platforms(raw: str | None, default: list[str], flag: str) -> list[str]:
    if raw is None:
        return list(default)
    names = [p.strip().lower() for p in raw.split(",") if p.strip()]
    bad = [p for p in names if p not in PLATFORMS]
    if bad or not names:
        raise CliError(f"{flag}: unknown platform(s) {', '.join(bad) or '(none given)'}",
                       f"choose from {', '.join(PLATFORMS)}")
    return names


def build_formats(args) -> dict[str, dict[str, Any]]:
    """The formats answer for channelgen; --format series gives {"series": {...}} (a serial channel)."""
    for n, flag in ((args.per_day, "--per-day"), (args.per_week, "--per-week")):
        if n is not None and not 1 <= n <= 50:
            raise CliError(f"{flag} must be between 1 and 50")
    episodes = getattr(args, "episodes", None)
    if args.format == "series":
        for value, flag in ((args.per_week, "--per-week"), (args.long_platforms, "--long-platforms")):
            if value is not None:
                raise CliError(f"{flag} is not used with --format series",
                               "--per-day sets the episodes posted per day")
        if episodes is not None and not EPISODES[0] <= episodes <= EPISODES[1]:
            raise CliError(f"--episodes must be between {EPISODES[0]} and {EPISODES[1]}")
        return {"series": {"episodes": episodes if episodes is not None else 4,
                           "per_day": args.per_day if args.per_day is not None else 1,
                           "platforms": _platforms(args.platforms, DEFAULT_PLATFORMS["series"], "--platforms")}}
    if episodes is not None:
        raise CliError("--episodes is only for --format series")
    kinds = list(FORMATS) if args.format == "both" else [args.format]
    out: dict[str, dict[str, Any]] = {}
    for kind in kinds:
        block: dict[str, Any] = {}
        if kind == "shorts":
            block["per_day"] = args.per_day if args.per_day is not None else 3
            if args.per_week is not None and args.format == "shorts":
                block["per_week"] = args.per_week
            raw = args.platforms
        else:
            block["per_week"] = args.per_week if args.per_week is not None else 2
            if args.per_day is not None and args.format == "long":
                block["per_day"] = args.per_day
            raw = args.long_platforms if args.long_platforms is not None else (
                args.platforms if args.format == "long" else None)
        block["platforms"] = _platforms(raw, DEFAULT_PLATFORMS[kind],
                                        "--platforms" if raw is args.platforms else "--long-platforms")
        out[kind] = block
    return out


def cmd_channel_create(args, out: Out) -> int:
    if not config.SLUG.match(args.slug):
        raise CliError(f"bad channel slug {args.slug!r}", "lowercase letters, digits and '-', at most 40")
    for flag, v in (("--niche", args.niche), ("--audience", args.audience)):
        if not v.strip():
            raise CliError(f"{flag} must not be empty")
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    try:
        ZoneInfo(args.timezone)
    except (ZoneInfoNotFoundError, ValueError):
        raise CliError(f"unknown time zone {args.timezone!r}", "e.g. UTC, Europe/London, America/New_York") from None
    if not re.fullmatch(r"[a-z]{2}(-[A-Za-z]{2,4})?", args.language):
        raise CliError(f"bad --language {args.language!r}", "a language code such as en, de or pt-BR")
    formats = build_formats(args)
    from studio import looks
    if args.look not in looks.LOOKS:
        raise CliError(f"unknown look {args.look!r}", f"looks: {', '.join(looks.LOOKS)} (./studio.sh looks list)")
    from studio import channelgen
    settings = _settings(args)
    existed = (Path(settings["channels_dir"]) / args.slug / "channel.yaml").is_file()
    from studio import skills
    skill = (args.skill or "").strip() or None
    if skill and args.no_skill:
        raise CliError("--skill and --no-skill together", "pick one")
    if args.skill_from and not skill:
        raise CliError("--skill-from needs --skill")
    try:
        dest = channelgen.create_channel(settings, args.slug, niche=args.niche.strip(),
                                         audience=args.audience.strip(), formats=formats, look=args.look,
                                         name=args.name, language=args.language, timezone=args.timezone,
                                         update=args.update, skill_source=skill, skill_from=args.skill_from,
                                         no_skill=args.no_skill, idea=args.idea)
    except skills.SkillError as e:
        raise CliError(str(e), e.hint) from None
    look = config.load_channel(dest / "channel.yaml").get("look")
    uses = isinstance(look, dict) and look.get("skill")
    out.set(channel=args.slug, path=rel(dest), formats=formats, existed=existed, enabled=False,
            skill=({"path": rel(dest / look["skill"]), "source": look.get("source"),
                    "name": skills.skill_name(dest / look["skill"])} if uses else None))
    verb = "updated" if existed and args.update else ("already set up" if existed else "created")
    out.say(f"{verb} {rel(dest)} (off): {', '.join(f'{k} {v}' for k, v in formats.items())}")
    if uses:
        out.say(f"videos are made by the skill {skills.skill_name(dest / look['skill'])!r}"
                f" ({rel(dest / look['skill'])}, from {look.get('source')}) on agent workers;"
                " ./studio.sh up starts them")
    nxt = [f"./studio.sh topics generate {args.slug} --count 20",
           f"./studio.sh preview {args.slug}", f"./studio.sh channel on {args.slug}"]
    out.set(next=nxt)
    out.say("next: " + "; then ".join(nxt))
    return 0


def _summary(ch: dict[str, Any]) -> dict[str, Any]:
    def block(view: dict[str, Any], fb: dict[str, Any]) -> dict[str, Any]:
        video, pub = view.get("video") or {}, view.get("publish") or {}
        return {"per_day": fb.get("per_day", view.get("max_per_day")),
                "per_week": fb.get("per_week", view.get("max_per_week")),
                "slots": pub.get("slots"), "timezone": pub.get("timezone"),
                "platforms": [p.get("platform") for p in pub.get("platforms") or []],
                "video": f"{video.get('width')}x{video.get('height')}",
                "max_seconds": video.get("max_seconds")}
    fmts = _formats_of(ch)
    return {"slug": ch["slug"], "name": ch.get("name"), "niche": ch.get("niche"),
            "audience": ch.get("audience"), "look": ch.get("look"), "language": ch.get("language"),
            "enabled_in_yaml": bool(ch.get("enabled")), "planner": ch.get("planner") or "pipeline",
            "series_episodes": (ch.get("series") or {}).get("episodes"),
            "formats": ({f: block(_view(ch, f), fmts[f] or {}) for f in fmts} if fmts
                        else {"default": block(ch, {})})}


def cmd_channel_show(args, out: Out) -> int:
    from studio import topics
    settings = _settings(args)
    ch, _ = _channel(settings, args.slug)
    summary = _summary(ch)
    bank = topics.read(ch)
    summary["topics"] = {"file": rel(topics.path(ch)), "count": len(bank)}
    out.set(channel=summary)
    try:
        conn = _connect(settings)
    except Exception as exc:  # noqa: BLE001 - no database here (plain transport): config only
        out.set(database=False)
        out.say(f"(no database: {str(exc).splitlines()[0][:80]}; showing config only)")
        conn = None
    if conn is not None:
        from studio import pipeline
        counts = {}
        for f in (list(_formats_of(ch)) or [None]):
            fn = getattr(pipeline, "produced_counts", None)
            if fn:
                counts[f or "default"] = fn(conn, ch, f)
        row = conn.execute("select enabled from channels where slug = %s", (ch["slug"],)).fetchone()
        from studio import refill
        auto = refill.db_topics(conn, ch["slug"])
        summary["topics"]["auto"] = len(auto)
        try:
            summary["topics"]["bank_size"] = refill.bank_size(settings, ch)
        except ValueError:
            summary["topics"]["bank_size"] = None
        out.set(channel=summary, database=True, produced_counts=counts, enabled=bool(row and row["enabled"]),
                unused_topics={f or "default": len(unused_topics(conn, ch, f))
                               for f in (list(_formats_of(ch)) or [None])})
    lk = summary["look"]
    shown = (f"skill {lk.get('skill')}/ from {lk.get('source')} (colors {lk.get('colors') or '-'})"
             if isinstance(lk, dict) else (lk or "-"))
    out.say(f"{summary['slug']}: {summary['name']}  niche: {summary['niche'] or '-'}  look: {shown}")
    auto = summary["topics"].get("auto")
    out.say(f"  audience: {summary['audience'] or '-'}  topics: {len(bank)} in {summary['topics']['file']}"
            + (f" + {auto} added by the stack (refill to {summary['topics']['bank_size']} unused)"
               if auto is not None else ""))
    if "unused_topics" in out.data:
        out.say("  unused topics: " + ", ".join(f"{f} {n}" for f, n in out.data["unused_topics"].items()))
    if summary["series_episodes"]:
        out.say(f"  series: {summary['series_episodes']} episodes per premise, posted in order")
    for f, b in summary["formats"].items():
        out.say(f"  {f:<8} {b['video']} max {b['max_seconds']}s  per day {b['per_day'] or '-'}"
                f"  per week {b['per_week'] or '-'}  slots {', '.join(b['slots'] or [])}"
                f"  -> {', '.join(b['platforms']) or 'no platforms'}")
    if "produced_counts" in out.data:
        out.say(f"  enabled: {'on' if out.data['enabled'] else 'off'}; produced "
                + "; ".join(f"{f}: today {c['today']}, week {c['week']}" for f, c in out.data["produced_counts"].items()))
    return 0


def cmd_channel(args, out: Out) -> int:
    """Legacy actions: list, on, off, new, templates."""
    settings = _settings(args)
    action = args.channel_cmd
    if action == "templates":
        names = config.list_templates(settings)
        out.set(templates=names)
        for name in names:
            out.say(f"  {name}")
        return 0
    if action == "new":
        dest = config.new_channel(settings, args.slug, args.template, args.dir)
        out.set(channel=args.slug, path=rel(dest))
        out.say(f"created {dest} from template {args.template} (off).\n"
                f"Edit its channel.yaml, prompts and topics.txt, then: studio channel on {args.slug}")
        return 0
    from studio import db
    from studio.orchestrator import sync_channels
    channels = config.load_channels(settings)
    conn = db.connect(settings)
    sync_channels(conn, channels)
    if action == "list":
        rows = [{"slug": r["slug"], "enabled": r["enabled"], "in_config": r["slug"] in channels}
                for r in conn.execute("select slug, enabled from channels order by slug")]
        out.set(channels=rows)
        for r in rows:
            where = "" if r["in_config"] else "  (not in config)"
            out.say(f"  {r['slug']:<16} {'on' if r['enabled'] else 'off'}{where}")
        return 0
    if args.slug not in channels:
        raise CliError(f"unknown channel: {args.slug}", "see ./studio.sh channel list")
    conn.execute("update channels set enabled = %s, updated_at = now() where slug = %s",
                 (action == "on", args.slug))
    out.set(channel=args.slug, enabled=action == "on")
    out.say(f"{args.slug}: {action}")
    return 0


# ---------- looks ----------

def cmd_looks(args, out: Out) -> int:
    from studio import looks
    if args.looks_cmd == "list":
        items = [{"name": n, "description": v.get("description", ""), "accent": v.get("accent"),
                  "palette": v.get("palette")} for n, v in looks.LOOKS.items()]
        out.set(looks=items)
        for it in items:
            out.say(f"  {it['name']:<10} {it['description']}")
        return 0
    names = args.names or None
    bad = [n for n in names or [] if n not in looks.LOOKS]
    if bad:
        raise CliError(f"unknown look(s): {', '.join(bad)}", f"looks: {', '.join(looks.LOOKS)}")
    dest = Path(args.out)
    dest.mkdir(parents=True, exist_ok=True)
    paths = looks.render_samples(dest, names, "landscape" if args.landscape else "portrait")
    shown = [rel(p) for p in paths]
    out.set(files=shown)
    for p in shown:
        out.say(p)
    return 0


# ---------- topics ----------

def unused_topics(conn, ch: dict[str, Any], fmt: str | None) -> list[str]:
    """Topics of the bank (topics.txt, then the ones the stack added) with no story yet for
    (channel, format); preview stories don't count (the orchestrator picks the same way)."""
    from studio import refill
    return refill.unused(conn, ch, fmt)


def _auto_topics(settings: dict[str, Any], ch: dict[str, Any]) -> list[dict[str, Any]] | None:
    """Topics the stack's refill added to the database, or None without a database."""
    try:
        conn = _connect(settings)
    except Exception:  # noqa: BLE001 - no database here (plain transport): the file only
        return None
    try:
        return [{"topic": r["topic"], "why": r["why"], "source": r["source"],
                 "added": r["created_at"].isoformat()}
                for r in conn.execute("select topic, why, source, created_at from channel_topics"
                                      " where channel = %s order by id", (ch["slug"],))]
    except Exception:  # noqa: BLE001 - database not migrated yet
        return None
    finally:
        conn.close()


def cmd_topics(args, out: Out) -> int:
    from studio import topics
    settings = _settings(args)
    ch, _ = _channel(settings, args.channel)
    if args.topics_cmd == "list":
        items = topics.read(ch)
        out.set(channel=ch["slug"], file=rel(topics.path(ch)), topics=items, count=len(items))
        for t in items:
            out.say(t)
        auto = _auto_topics(settings, ch)
        if auto is not None:
            out.set(auto=auto)
            if auto:
                out.say(f"# added by the stack (topic refill, not in {rel(topics.path(ch))}):")
            for t in auto:
                out.say(t["topic"])
        return 0
    if args.topics_cmd == "research":
        r = topics.research(settings, ch)
        out.set(channel=ch["slug"], file=rel(topics.research_path(ch)), web=r["web"], sources=r["sources"],
                brief=r["brief"], trending=r["trending"])
        out.say(f"wrote {rel(topics.research_path(ch))} ({'web research' if r['web'] else 'no web access'}, "
                f"{len(r['sources'])} source(s))")
        for t in r["trending"]:                 # setup.sh shows the first lines of this shape
            out.say(f"trend: {t['what']} ({t['when']})")
        out.say(r["brief"])
        return 0
    if args.topics_cmd == "propose":
        if args.fresh:
            topics.research(settings, ch)
        ideas = topics.propose(settings, ch, args.count, args.avoid or [])
        added = topics.add(ch, [i["topic"] for i in ideas]) if args.add else []
        out.set(channel=ch["slug"], ideas=ideas, research=rel(topics.research_path(ch)), added=added)
        for n, i in enumerate(ideas, 1):            # setup.sh reads these two line shapes
            out.say(f"{n}. {i['topic']}")
            out.say(f"   why: {i['why']}")
        return 0
    if args.topics_cmd == "sample":
        topic = " ".join(args.topic).strip()
        if not topic:
            raise CliError("give the topic to write the sample for")
        result = topics.sample(settings, ch, topic)
        text = topics.sample_text(topic, result)
        path = topics.path(ch).parent / topics.SAMPLE_FILE
        path.write_text(text)
        out.set(channel=ch["slug"], file=rel(path), **result)
        out.say(text.rstrip())
        return 0
    if args.topics_cmd == "add":
        new = topics.add(ch, args.topics)
    else:
        if not 1 <= args.count <= 100:
            raise CliError("--count must be between 1 and 100")
        new = topics.add(ch, topics.generate(settings, ch, args.count))
    out.set(channel=ch["slug"], file=rel(topics.path(ch)), added=new, total=len(topics.read(ch)))
    out.say(f"added {len(new)} topic(s) to {rel(topics.path(ch))} ({len(topics.read(ch))} in total)")
    for t in new:
        out.say(f"  + {t}")
    return 0


# ---------- preview / export ----------

def _final_files(conn, story_id: int) -> dict[str, str]:
    found: dict[str, str] = {}
    for r in conn.execute("select key_prefix, files from artifacts where story_id = %s order by created_at",
                          (story_id,)):
        for name in r["files"]:
            if name == "final.mp4":
                found["video"] = r["key_prefix"] + name
            elif name in ("cover.jpg", "cover.png"):
                found["cover"] = r["key_prefix"] + name
    return found


def cmd_preview(args, out: Out) -> int:
    from studio import db
    from studio.worker import drive_story
    settings = _settings(args)
    ch, channels = _channel(settings, args.channel)
    fmts = _formats_of(ch)
    fmt = args.format
    if fmt and fmts and fmt not in fmts:
        raise CliError(f"channel {ch['slug']} has no {fmt} format", f"formats: {', '.join(fmts)}")
    if fmt and not fmts:
        raise CliError(f"channel {ch['slug']} has no formats: block", "drop --format")
    if not fmt and fmts:
        fmt = "shorts" if "shorts" in fmts else next(iter(fmts))
    seconds = args.seconds if args.seconds is not None else (60 if fmt == "long" else None)
    if seconds is not None and seconds < 5:
        raise CliError("--seconds must be at least 5")
    conn = db.connect(settings)
    topic = args.topic
    if not topic:
        left = unused_topics(conn, ch, fmt)
        if not left:
            raise CliError(f"channel {ch['slug']} has no unused topics",
                           f"./studio.sh topics generate {ch['slug']} --count 20, or pass --topic")
        topic = left[0]
    kw: dict[str, Any] = {"publish": False, "preview_seconds": seconds}
    if fmt:
        kw["format"] = fmt
    story = drive_story(conn, settings, channels, ch["slug"], topic, **kw)
    files = _final_files(conn, story["id"])
    out.set(story_id=story["id"], status=story["status"], note=story["note"], channel=ch["slug"],
            format=fmt, topic=topic, seconds=seconds, video_key=files.get("video"),
            cover_key=files.get("cover"))
    out.say(f"story {story['id']}: {story['status']} ({story['note']})")
    if files.get("video"):
        out.say(f"video: {files['video']}")
    if story["status"] != "done":
        raise CliError(f"preview story {story['id']} ended {story['status']}: {story['note']}",
                       f"./studio.sh status (it stopped at {story['stage'] or '-'})")
    return 0


def cmd_export(args, out: Out) -> int:
    from studio import db
    from studio.providers import make_storage
    settings = _settings(args)
    conn = db.connect(settings)
    story = conn.execute("select id, channel, status from stories where id = %s", (args.story_id,)).fetchone()
    if story is None:
        raise CliError(f"no story {args.story_id}", "./studio.sh status lists them")
    files = _final_files(conn, story["id"])
    if "video" not in files:
        raise CliError(f"story {story['id']} has no final.mp4 yet ({story['status']})", "./studio.sh status")
    name = args.name or f"{story['channel']}-{story['id']}"
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,80}", name):
        raise CliError(f"bad --name {name!r}")
    dest = Path(args.out)
    dest.mkdir(parents=True, exist_ok=True)
    storage = make_storage(settings)
    written = []
    for kind, key in sorted(files.items(), key=lambda kv: kv[0] != "video"):
        target = dest / (name + (".mp4" if kind == "video" else Path(key).suffix))
        tmp = target.with_name("." + target.name + ".part")
        storage.get(key, tmp)
        shutil.move(str(tmp), target)
        written.append(str(target))
    out.set(story_id=story["id"], files=written)
    for w in written:
        out.say(f"wrote {w}")
    return 0


def add_parsers(sub, leaf) -> None:
    ch = sub.add_parser("channel", help="Create, inspect and switch channels")
    csub = ch.add_subparsers(dest="channel_cmd", required=True,
                             metavar="{create,show,list,on,off,new,templates}")
    p = leaf(csub, "create", cmd_channel_create, "Create (or --update) a channel from a niche and audience",
             "Writes channels/<slug>/ from templates/niche: channel.yaml, prompts and an empty topics.txt "
             "(an existing topics.txt is kept). The channel starts off. Same spec again: no change. "
             "--format series makes a serial channel: each topic is a premise that the outline stage "
             "plans as --episodes episodes, posted in order.")
    p.add_argument("slug", help="folder name: lowercase letters, digits and '-'")
    p.add_argument("--niche", required=True, help='what the channel is about, e.g. "surprising space facts"')
    p.add_argument("--audience", required=True, help='who it is for, e.g. "curious teens and adults"')
    p.add_argument("--idea", help="in the creator's words: what the channel should be, what a viewer gets, "
                                   "videos they like (writers and topic ideas follow it)")
    p.add_argument("--name", help="display name (default: from the slug)")
    p.add_argument("--format", choices=["shorts", "long", "both", "series"], default="shorts",
                   help="shorts (1080x1920, under a minute), long (1920x1080, minutes), both, or series "
                        "(1080x1920 episodes of a serial story, posted in order)")
    p.add_argument("--episodes", type=int, help="series only: episodes planned per premise, 2 to 12 (default 4)")
    p.add_argument("--per-day", type=int, help="shorts per day (default 3); series: episodes per day (default 1)")
    p.add_argument("--per-week", type=int, help="long videos per week (default 2)")
    p.add_argument("--platforms", help="comma list for shorts or series (default youtube,tiktok,instagram,facebook)")
    p.add_argument("--long-platforms", help="comma list for long videos (default youtube)")
    p.add_argument("--look", default="midnight", help="built-in look (./studio.sh looks list)")
    p.add_argument("--timezone", default="UTC", help="posting time zone, e.g. Europe/London")
    p.add_argument("--language", default="en", help="language code of the narration")
    p.add_argument("--update", action="store_true", help="rewrite channel.yaml of an existing channel")
    p.add_argument("--skill", metavar="FOLDER_OR_URL",
                   help="make the videos with your own Claude Code skill instead of a built-in look: a folder"
                        " with SKILL.md, or a git URL (URL#subdir picks one skill of several). Copied to"
                        " channels/<slug>/skill/ (replaced with --update); renders run on agent workers")
    p.add_argument("--no-skill", action="store_true", help="with --update: drop the channel's skill, back to the built-in look")
    p.add_argument("--skill-from", help=argparse.SUPPRESS)   # ./studio.sh: where it fetched --skill on the host
    p = leaf(csub, "show", cmd_channel_show, "A channel's config summary (+ produced counts when the DB is reachable)",
             "Formats, limits, slots, platforms, look and topic count. With the database: also the topics "
             "the stack's refill added and the unused topics per format.")
    p.add_argument("slug", help="channel")
    leaf(csub, "list", cmd_channel, "Channels and whether they are on", "Needs the database.")
    p = leaf(csub, "on", cmd_channel, "Switch a channel on (it starts making videos)", "Needs the database.")
    p.add_argument("slug", help="channel")
    p = leaf(csub, "off", cmd_channel, "Switch a channel off", "Needs the database.")
    p.add_argument("slug", help="channel")
    p = leaf(csub, "new", cmd_channel, "Copy a template to a new channel (advanced; see channel create)",
             "Copies templates/<template> to channels/<slug>.")
    p.add_argument("slug", help="new channel folder name")
    p.add_argument("--from", dest="template", required=True, help="template (see `channel templates`)")
    p.add_argument("--dir", help="channels folder (default: channels_dir from studio.yaml)")
    leaf(csub, "templates", cmd_channel, "List channel templates", "Folders in templates/.")

    lk = sub.add_parser("looks", help="Built-in color looks for videos")
    lsub = lk.add_subparsers(dest="looks_cmd", required=True, metavar="{list,preview}")
    leaf(lsub, "list", cmd_looks, "List the built-in looks", "Name, description and colors.")
    p = leaf(lsub, "preview", cmd_looks, "Render one sample title card PNG per look",
             "Writes <out>/<look>.png and prints the paths.")
    p.add_argument("names", nargs="*", help="looks to render (default: all)")
    p.add_argument("--out", default="previews/looks", help="output folder")
    p.add_argument("--landscape", action="store_true", help="1920x1080 instead of 1080x1920")

    tp = sub.add_parser("topics", help="A channel's topic bank (the stack refills it to 10 unused ideas)",
                        description="A channel's topic bank: topics.txt, then the ideas the stack adds by itself. "
                        "The orchestrator keeps every enabled channel at topics.bank_size unused topics (default 10; "
                        "channel.yaml topic_bank:), researching the niche again when its research is over three "
                        "days old. Those ideas live in the database, not in topics.txt.")
    tsub = tp.add_subparsers(dest="topics_cmd", required=True,
                             metavar="{generate,list,add,research,propose,sample}")
    p = leaf(tsub, "generate", cmd_topics, "Ask the LLM for new topics and append them (deduped)",
             "Uses the channel's niche, audience, formats and existing topics. You rarely need it: the "
             "stack keeps every enabled channel at topics.bank_size unused topics by itself (default 10, "
             "channel.yaml topic_bank:), from research at most three days old, and keeps those ideas in "
             "the database (topics list shows them).")
    p.add_argument("channel", help="channel")
    p.add_argument("--count", type=int, default=10, help="how many topics to ask for (1-100)")
    p = leaf(tsub, "list", cmd_topics, "Print a channel's topics",
             "One per line: topics.txt, then (when the database is reachable) the ones the stack's "
             "automatic refill added, under a '#' line. --json has them under `auto`.")
    p.add_argument("channel", help="channel")
    p = leaf(tsub, "add", cmd_topics, "Append topics (case-insensitive dedupe)", "Each argument is one topic.")
    p.add_argument("channel", help="channel")
    p.add_argument("topics", nargs="+", metavar="TOPIC", help="topic text")
    p = leaf(tsub, "research", cmd_topics, "Find what is trending in the channel's niche now; write research.md",
             "Searches the web for the last thirty days (news, Shorts/TikTok/Reels trends, rising searches, "
             "Reddit, coming anniversaries; each with its date and link), plus what works in the niche and "
             "what is overdone. Run it again any time for what is trending then. "
             "Uses WebSearch/WebFetch (Claude subscription) or Anthropic's web search tool (API key); "
             "without web access it writes the brief from Claude's own knowledge. Topic ideas and "
             "`topics generate` read it.")
    p.add_argument("channel", help="channel")
    p = leaf(tsub, "propose", cmd_topics, "Suggest a few topics, each with a reason, from the research",
             "Researches first when the channel has no research.md. Prints the ideas; --add appends them.")
    p.add_argument("channel", help="channel")
    p.add_argument("--count", type=int, default=3, help="how many ideas (1-20)")
    p.add_argument("--avoid", action="append", metavar="TOPIC", help="an idea already shown (repeatable)")
    p.add_argument("--fresh", action="store_true", help="research again first")
    p.add_argument("--add", action="store_true", help="append the ideas to the topic bank")
    p = leaf(tsub, "sample", cmd_topics, "Write a sample script for a topic, as the channel's writer would",
             "Uses the channel's own writer prompt (a series: its outline, then episode one). Prints it and "
             "writes sample-script.md in the channel folder. Nothing is queued, voiced or posted.")
    p.add_argument("channel", help="channel")
    p.add_argument("topic", nargs="+", help="topic text")

    p = leaf(sub, "preview", cmd_preview, "Make one video now without posting it",
             "Runs a story in-process with publishing off (it can't post) and prints the story id, status "
             "and the storage key of final.mp4. Preview stories don't use up topics or limits. "
             "./studio.sh preview also copies it to previews/<channel>-<story>.mp4.")
    p.add_argument("channel", help="channel")
    p.add_argument("--format", choices=list(FORMATS), help="format (default: shorts if the channel has it)")
    p.add_argument("--topic", help="topic (default: the next unused one)")
    p.add_argument("--seconds", type=int, help="cut the script to about this long (default 60 for long, none for shorts)")
    p = leaf(sub, "export", cmd_export, "Copy a story's final.mp4 (and cover) out of storage",
             "Writes <out>/<channel>-<story>.mp4 and the cover next to it.")
    p.add_argument("story_id", type=int, help="story id")
    p.add_argument("--out", required=True, help="destination folder")
    p.add_argument("--name", help="file name without extension (default <channel>-<story>)")
