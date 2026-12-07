"""`studio channel ...`, `looks ...`, `topics ...`, `preview` and `export`."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
from pathlib import Path
from typing import Any

import yaml

from studio import config, voices
from studio.voices import TELLINGS
from studio.cli_common import CliError, Out, rel

FORMATS = ("shorts", "long")
PLATFORMS = ("youtube", "tiktok", "instagram", "facebook", "x", "linkedin", "threads", "pinterest")
DEFAULT_PLATFORMS = {"shorts": ["youtube", "tiktok", "instagram", "facebook"], "long": ["youtube"],
                     "series": ["youtube", "tiktok", "instagram", "facebook"]}
EPISODES = (2, 60)                 # --episodes for --format series (channelgen.EPISODES)
SERIES_EPISODES = 10               # channelgen.SERIES_EPISODES



def _progress(text: str) -> None:
    """One line on stderr, at once: setup shows the latest one under its spinner."""
    print(f"… {text}", file=sys.stderr, flush=True)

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
    telling = getattr(args, "telling", None)
    if args.format == "series":
        for value, flag in ((args.per_week, "--per-week"), (args.long_platforms, "--long-platforms")):
            if value is not None:
                raise CliError(f"{flag} is not used with --format series",
                               "--per-day sets the episodes posted per day")
        if episodes is not None and not EPISODES[0] <= episodes <= EPISODES[1]:
            raise CliError(f"--episodes must be between {EPISODES[0]} and {EPISODES[1]}")
        return {"series": {"episodes": episodes if episodes is not None else SERIES_EPISODES,
                           "per_day": args.per_day if args.per_day is not None else 1,
                           "platforms": _platforms(args.platforms, DEFAULT_PLATFORMS["series"], "--platforms"),
                           **({"telling": telling} if telling else {})}}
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


def _check_voice(settings, names: list[str], language: str) -> None:
    provider = voices.provider(settings)
    for name in names:
        problem = voices.voice_problem(provider, name, language)
        if problem:
            raise CliError(problem, voices.voice_fix(provider))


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
    from studio import channelgen, languages
    settings = _settings(args)
    existed = (Path(settings["channels_dir"]) / args.slug / "channel.yaml").is_file()
    from studio import skills
    skill = (args.skill or "").strip() or None
    style = (args.skill_style or "").strip() or None
    if skill:   # a GitHub Pages address: the repo behind it, and the page's style (unless --skill-style)
        skill, page_style = skills.resolve_pages(skill)
        style = style or page_style
    if style and not re.fullmatch(r"[\w .()-]{1,60}", style):
        raise CliError(f"bad --skill-style {style!r}", "a style name, e.g. scifi-toon")
    if style and not skill and not args.update:
        raise CliError("--skill-style needs --skill")
    if skill and args.no_skill:
        raise CliError("--skill and --no-skill together", "pick one")
    if args.skill_from and not skill:
        raise CliError("--skill-from needs --skill")
    prev = {}
    yaml_file = Path(settings["channels_dir"]) / args.slug / "channel.yaml"
    if existed:
        prev = yaml.safe_load(yaml_file.read_text()) or {}
    old_ending = prev.get("ending") if isinstance(prev.get("ending"), dict) else None
    new_ending = _ending_from_flags(args, old_ending, args.language)
    chosen = (args.voice or "").strip()
    if chosen or not args.voice_later:      # the narrator's language is the rule: its voice must speak it
        kept = str((prev.get("voice") or {}).get("name") or "") if isinstance(prev.get("voice"), dict) else ""
        fallback = channelgen.VOICE["name"] if languages.is_english(args.language) else ""
        _check_voice(settings, [chosen or kept or fallback], args.language)
    site = None
    if getattr(args, "website", None):
        from studio import website as web
        try:
            url = web.check_url(args.website)
        except web.WebsiteError as e:
            raise CliError(f"--website: {e}", e.hint) from None
        old_site = prev.get("website") if isinstance(prev.get("website"), dict) else {}
        site = {"url": url, **({"brief": old_site["brief"]} if old_site.get("url") == url and old_site.get("brief") else {}),
                "promote": not args.no_promote}
    elif getattr(args, "no_promote", False):
        old_site = prev.get("website") if isinstance(prev.get("website"), dict) else None
        if not old_site:
            raise CliError("--no-promote needs --website (or a channel that has one)")
        site = {**old_site, "promote": False}
    try:
        dest = channelgen.create_channel(settings, args.slug, niche=args.niche.strip(),
                                         audience=args.audience.strip(), formats=formats, look=args.look,
                                         name=args.name, language=args.language, timezone=args.timezone,
                                         voice=(args.voice or "").strip() or None, update=args.update, skill_source=skill, skill_from=args.skill_from,
                                         no_skill=args.no_skill, idea=args.idea, skill_style=style,
                                         telling=None if args.format == "series" else getattr(args, "telling", None),
                                         ending=new_ending, website=site)
    except skills.SkillError as e:
        raise CliError(str(e), e.hint) from None
    if existed and languages.code(prev.get("language")) != languages.code(args.language):
        from studio import topics          # the research was for the old language's audience
        (dest / topics.RESEARCH_FILE).unlink(missing_ok=True)
    look = config.load_channel(dest / "channel.yaml").get("look")
    uses = isinstance(look, dict) and look.get("skill")
    from studio import ending
    out.set(ending_lines=ending.default_lines(args.language))
    out.set(channel=args.slug, path=rel(dest), formats=formats, existed=existed, enabled=False,
            skill=({"path": rel(dest / look["skill"]), "source": look.get("source"),
                    "name": skills.skill_name(dest / look["skill"])} if uses else None))
    verb = "updated" if existed and args.update else ("already set up" if existed else "created")
    out.say(f"{verb} {rel(dest)} (off): {', '.join(f'{k} {v}' for k, v in formats.items())}")
    if uses:
        out.say(f"videos are made by the skill {skills.skill_name(dest / look['skill'])!r}"
                f" ({rel(dest / look['skill'])}, from {look.get('source')}) on agent workers;"
                " ./studio.sh up starts them")
    if site and not site.get("brief"):
        out.say(f"website {site['url']} noted; read it with ./studio.sh channel website {args.slug} {site['url']}")
    nxt = ([f"./studio.sh channel website {args.slug} {site['url']}"] if site and not site.get("brief") else []) + [
           f"./studio.sh topics generate {args.slug} --count 20",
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
            "series_bible": bool((ch.get("series") or {}).get("bible")),
            "series_telling": voices.telling(ch) if ch.get("series") else None,
            "telling": voices.telling(ch),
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
        per = "season" if summary.get("series_bible") else "premise"
        told = f", telling: {summary['series_telling']}" if summary.get("series_telling") else ""
        out.say(f"  series: {summary['series_episodes']} episodes per {per}, posted in order{told}")
    if not summary["series_episodes"]:
        out.say(f"  told by: {summary['telling']}")
    for f, b in summary["formats"].items():
        out.say(f"  {f:<8} {b['video']} max {b['max_seconds']}s  per day {b['per_day'] or '-'}"
                f"  per week {b['per_week'] or '-'}  slots {', '.join(b['slots'] or [])}"
                f"  -> {', '.join(b['platforms']) or 'no platforms'}")
    if "produced_counts" in out.data:
        out.say(f"  enabled: {'on' if out.data['enabled'] else 'off'}; produced "
                + "; ".join(f"{f}: today {c['today']}, week {c['week']}" for f, c in out.data["produced_counts"].items()))
    return 0


def set_telling_text(text: str, style: str) -> str:
    """channel.yaml text with the channel's telling set to `style`, the rest left as written.
    A series channel keeps it in its series: block (series.telling); any other channel at the top
    level, just before topics_file: (where `channel create` writes it)."""
    lines = text.splitlines(keepends=True)
    data = yaml.safe_load(text) or {}
    if isinstance(data.get("series"), dict):
        start = next(i for i, l in enumerate(lines) if re.match(r"^series:\s*(#.*)?$", l))
        end = start + 1
        while end < len(lines) and (not lines[end].strip() or lines[end][:1] in (" ", "\t")):
            end += 1
        for i in range(start + 1, end):
            m = re.match(r"^(\s+)telling:.*$", lines[i])
            if m:
                lines[i] = f"{m.group(1)}telling: {style}\n"
                return "".join(lines)
        indent = next((re.match(r"^(\s+)", l).group(1) for l in lines[start + 1:end] if l.strip()), "  ")
        lines.insert(end, f"{indent}telling: {style}\n")
        return "".join(lines)
    for i, l in enumerate(lines):
        if re.match(r"^telling:", l):
            lines[i] = f"telling: {style}\n"
            return "".join(lines)
    at = next((i for i, l in enumerate(lines) if re.match(r"^topics_file:", l)), len(lines))
    if at == len(lines) and lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    lines.insert(at, f"telling: {style}\n")
    return "".join(lines)


def cmd_channel_telling(args, out: Out) -> int:
    """Show or change how a channel's videos are told, leaving everything else in channel.yaml."""
    settings = _settings(args)
    ch, _ = _channel(settings, args.slug)
    file = Path(ch["dir"]) / "channel.yaml"
    before = voices.telling(ch)
    if args.style is None:
        out.set(channel=args.slug, telling=before)
        out.say(f"{args.slug}: told by {before}")
        return 0
    old = file.read_text()
    new = set_telling_text(old, args.style)
    if new != old:
        try:
            file.write_text(new)
        except OSError as e:
            raise CliError(f"cannot write {rel(file)}: {e.strerror or e}",
                           "channels/ is read-only inside the stack; run it as ./studio.sh channel telling"
                           f" {args.slug} {args.style} (it edits the file on your machine)") from None
        try:
            ch = config.load_channel(file)
        except ValueError as e:
            file.write_text(old)
            raise CliError(f"{rel(file)}: {e}") from None
    else:
        ch = config.load_channel(file)
    after = voices.telling(ch)
    overridden = sorted(f for f, b in _formats_of(ch).items()
                        if (b or {}).get("telling") not in (None, args.style))
    out.set(channel=args.slug, telling=args.style, previous=before, changed=new != old,
            overridden_by_format=overridden)
    out.say(f"{args.slug}: told by {args.style}" + ("" if before != args.style else " (no change)"))
    for f in overridden:
        out.warn(f"formats.{f}.telling in {rel(file)} still says {_formats_of(ch)[f]['telling']} for {f}")
    if after != args.style and not overridden:
        out.warn(f"the channel still resolves to {after}")
    if args.style != "narrator":
        out.say("new scripts get a `speaker` on every line, each speaker in their own voice;"
                " ./studio.sh preview " + args.slug + " shows one")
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
    if action == "on":
        ch = channels[args.slug]
        _check_voice(settings, voices.narrator_voices(ch), ch.get("language") or "en")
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


# ---------- channel ending, website, slots, posting, skill-check; skills list ----------

ENDING_KINDS = ("follow", "link", "product", "none")
ENDING_MODES = ("voice+screen", "screen")


def _write_hint(slug: str, cmd: str) -> str:
    return (f"channels/ is read-only inside the stack; run it as ./studio.sh channel {cmd} {slug} ..."
            " (it edits the file on your machine)")


def _edit(ch: dict[str, Any], change, cmd: str) -> tuple[dict[str, Any], bool]:
    from studio import channelgen
    file = Path(ch["dir"]) / "channel.yaml"
    try:
        return channelgen.edit_channel(file, change)
    except ValueError as e:
        if "cannot write" in str(e):
            raise CliError(str(e), _write_hint(ch["slug"], cmd)) from None
        raise CliError(f"{rel(file)}: {e}") from None


def ending_flags(args) -> dict[str, Any]:
    return {"kind": getattr(args, "ending", None), "line": getattr(args, "ending_line", None),
            "mode": getattr(args, "ending_mode", None), "url": getattr(args, "ending_url", None)}


def _ending_from_flags(args, old: dict[str, Any] | None, language: str | None = None) -> dict[str, Any] | None:
    """The ending the flags ask for over `old`, or None when no --ending* flag was given."""
    from studio import ending
    flags = ending_flags(args)
    if all(v is None for v in flags.values()):
        return None
    try:
        return ending.build(flags["kind"], flags["line"], flags["mode"], flags["url"], old, language or "en")
    except ValueError as e:
        raise CliError(str(e).replace("ending.url", "--ending-url").replace("ending.line", "--ending-line"),
                       "e.g. --ending link --ending-url https://example.com/newsletter") from None


def cmd_channel_ending(args, out: Out) -> int:
    """Show or set how every video of a channel ends (channel.yaml ending:)."""
    settings = _settings(args)
    ch, _ = _channel(settings, args.slug)
    old = ch.get("ending")
    new = _ending_from_flags(args, old, ch.get("language"))
    changed = False
    if new is not None:
        def change(data: dict[str, Any]) -> None:
            data["ending"] = new
        ch, changed = _edit(ch, change, "ending")
    e = ch.get("ending") or {"kind": "none", "line": "", "mode": "voice+screen", "url": ""}
    out.set(channel=args.slug, ending=e, changed=changed)
    if e["kind"] == "none":
        out.say(f"{args.slug}: videos end with the story (no ending line)")
    else:
        out.say(f"{args.slug}: every video ends with {e['kind']}: \"{e['line']}\" ({e['mode']})"
                + (f" -> {e['url']}" if e.get("url") else ""))
    return 0


def cmd_channel_website(args, out: Out) -> int:
    """Read the channel's website, write website.md, keep website: in channel.yaml."""
    from studio import website
    settings = _settings(args)
    ch, _ = _channel(settings, args.slug)
    try:
        res = website.read_site(settings, Path(ch["dir"]), args.url, pages=args.pages,
                                language=ch.get("language"), progress=_progress)
    except website.WebsiteError as e:
        raise CliError(str(e), e.hint) from None
    promote = not args.no_promote

    def change(data: dict[str, Any]) -> None:
        data["website"] = {"url": res["url"], "brief": website.BRIEF_FILE, "promote": promote}
    ch, changed = _edit(ch, change, "website")
    out.set(channel=args.slug, url=res["url"], pages_read=res["pages_read"], brief_file=rel(res["brief_file"]),
            promote=promote, summary=res["summary"], suggested_ending=res["suggested_ending"])
    s = res["summary"]
    out.say(f"read {len(res['pages_read'])} page(s) of {res['url']} -> {rel(res['brief_file'])}")
    out.say(f"  I read it as: {s['topic']} · for {s['audience']} · {s['tone']}")
    for p in s["promote"]:
        out.say(f"  promotes: {p}")
    for l in s["links"]:
        out.say(f"  link: {l['label']} {l['url']}")
    e = res["suggested_ending"]
    out.say(f"  suggested ending: {e['kind']} \"{e['line']}\"" + (f" -> {e['url']}" if e['url'] else ""))
    out.say(f"  use it: ./studio.sh channel ending {args.slug} --ending {e['kind']} --ending-line \"{e['line']}\""
            + (f" --ending-url {e['url']}" if e["url"] else ""))
    if not promote:
        out.say("  the writers won't promote it (--no-promote); the brief is kept")
    return 0


def _hhmm_list(values: list[str] | None, flag: str) -> list[str]:
    from studio.slots import parse_time
    out = []
    for raw in values or []:
        for v in str(raw).split(","):
            if v.strip():
                try:
                    out.append(parse_time(v.strip()).strftime("%H:%M"))
                except ValueError:
                    raise CliError(f"{flag}: {v.strip()!r} is not a time", "use HH:MM, e.g. 14:30") from None
    return out


def cmd_channel_slots(args, out: Out) -> int:
    """Show or change a channel's posting times."""
    from studio import channelgen
    settings = _settings(args)
    ch, _ = _channel(settings, args.slug)
    add, remove = _hhmm_list(args.add, "--add"), _hhmm_list(args.remove, "--remove")
    put = _hhmm_list([args.set], "--set") if args.set is not None else None
    if args.set is not None and not put:
        raise CliError("--set needs at least one time", 'e.g. --set "10:30,14:00"')
    fmt = getattr(args, "format", None)
    label = None
    if put is not None or add or remove:
        def change(data: dict[str, Any]) -> None:
            nonlocal label
            label, pub = channelgen.slot_blocks(data, fmt)
            from studio.slots import parse_time
            cur = [parse_time(t).strftime("%H:%M") for t in (pub.get("slots") or [])]
            if not cur and label == "default":
                cur = config._publish_block(data.get("publish"), "channel.yaml")["slots"]
            new = list(put) if put is not None else cur
            new = [t for t in new if t not in remove] + [t for t in add if t not in new]
            missing = [t for t in remove if t not in cur]
            if missing and put is None:
                raise ValueError(f"--remove: {', '.join(missing)} is not a posting time of this channel")
            if not new:
                raise ValueError("a channel needs at least one posting time")
            pub["slots"] = sorted(set(new))
        ch, changed = _edit(ch, change, "slots")
    else:
        changed = False
    view = _view(ch, fmt or ((("shorts" if "shorts" in _formats_of(ch) else next(iter(_formats_of(ch))))
                              if _formats_of(ch) else None)))
    pub = view.get("publish") or {}
    out.set(channel=args.slug, slots=pub.get("slots") or [], timezone=pub.get("timezone"),
            format=view.get("format"), changed=changed)
    out.say(f"{args.slug}{' ' + view['format'] if view.get('format') else ''}: posts at "
            f"{', '.join(pub.get('slots') or [])} ({pub.get('timezone')})")
    return 0


def look_of(ch: dict[str, Any]) -> dict[str, Any]:
    """What a channel's videos look like: {"kind": "builtin"|"skill", "colors", "skill", "source", "style"}."""
    from studio import skills
    look = ch.get("look")
    if isinstance(look, dict) and look.get("skill"):
        folder = Path(ch["dir"]) / str(look["skill"])
        return {"kind": "skill", "colors": look.get("colors") or "midnight", "source": look.get("source"),
                "style": look.get("style"), "skill": skills.skill_name(folder) if (folder / "SKILL.md").is_file() else None,
                "description": skills.describe(folder) if (folder / "SKILL.md").is_file() else ""}
    return {"kind": "builtin", "colors": look if isinstance(look, str) and look else "midnight",
            "source": None, "style": None, "skill": None, "description": ""}


def cmd_channel_look(args, out: Out) -> int:
    """Show or change how a channel's videos look: a built-in look, or a Claude Code skill."""
    from studio import channelgen, looks, skills
    settings = _settings(args)
    ch, _ = _channel(settings, args.slug)
    skill = (args.skill or "").strip() or None
    style = args.skill_style.strip() if args.skill_style is not None else None
    picks = [bool(args.look), bool(skill), bool(args.no_skill)]
    if sum(picks) > 1:
        raise CliError("give one of --look, --skill or --no-skill", "e.g. --look ocean, or --skill ~/skills/neon")
    if args.look and args.look not in looks.LOOKS:
        raise CliError(f"unknown look {args.look!r}", f"looks: {', '.join(looks.LOOKS)} (./studio.sh looks list)")
    if args.colors and args.colors not in looks.LOOKS:
        raise CliError(f"unknown colors {args.colors!r}", f"looks: {', '.join(looks.LOOKS)}")
    if skill:
        skill, page_style = skills.resolve_pages(skill)
        style = style if style is not None else page_style
    if style and not re.fullmatch(r"[\w .()-]{1,60}", style):
        raise CliError(f"bad --skill-style {style!r}", "a style name, e.g. scifi-toon")
    if args.skill_from and not skill:
        raise CliError("--skill-from needs --skill")
    cur = look_of(ch)
    if style is not None and not skill and cur["kind"] != "skill":
        raise CliError("--skill-style needs a channel made by a skill", "add one with --skill <folder-or-URL>")
    dest = Path(ch["dir"])
    skill_dir = dest / skills.SKILL_DIR
    backup, installed = None, False
    if skill:
        try:
            got = skills.install(skill, skill_dir, Path(args.skill_from) if args.skill_from else None)
        except skills.SkillError as e:
            raise CliError(str(e), e.hint) from None
        except OSError as e:
            raise CliError(f"cannot write {rel(skill_dir)}: {e.strerror or e}", _write_hint(args.slug, "look")) from None
        backup, installed = got["backup"], True
    to_skill = bool(skill) or (cur["kind"] == "skill" and not args.look and not args.no_skill)
    colors = args.colors or args.look or cur["colors"]

    def change(data: dict[str, Any]) -> None:
        if to_skill:
            old = data.get("look") if isinstance(data.get("look"), dict) else {}
            new = {"colors": colors, "skill": skills.SKILL_DIR, "source": skill or old.get("source")}
            st = style if style is not None else (None if skill else old.get("style"))
            if st:
                new["style"] = st
            data["look"] = new
        else:
            data["look"] = colors
        pipes = [data.get("pipeline")] + [(b or {}).get("pipeline") for b in (data.get("formats") or {}).values()]
        for pipe in pipes:
            if not isinstance(pipe, list):
                continue
            for i, e in enumerate(pipe):
                if not isinstance(e, dict) or e.get("stage") != "render":
                    continue
                if to_skill:   # keep a render stage's own model/timeout when it already used a skill
                    pipe[i] = {**(e if e.get("skill") else {}), **channelgen.skill_render("skill")}
                else:
                    pipe[i] = channelgen.skill_render(None)

    try:
        ch, changed = _edit(ch, change, "look")
    except BaseException:
        if installed:
            skills.restore(skill_dir, backup)
        raise
    if backup is not None:
        shutil.rmtree(backup, ignore_errors=True)
    if not to_skill and skill_dir.exists():
        shutil.rmtree(skill_dir, ignore_errors=True)
        changed = True
    now = look_of(ch)
    out.set(channel=args.slug, look=now, changed=changed or installed)
    if now["kind"] == "skill":
        out.say(f"{args.slug}: videos are made by the skill {now['skill']!r}"
                f"{' (style ' + now['style'] + ')' if now.get('style') else ''}, colours {now['colors']}; from {now['source']}")
        out.say("videos already rendering finish in the old look; the next renders use this one."
                " Skills render on agent workers: ./studio.sh up starts them")
    else:
        out.say(f"{args.slug}: built-in look {now['colors']}")
    return 0


PLATFORM_NAMES = ("youtube", "tiktok", "instagram", "facebook")
PROMPT_ROLES = {"writer": "script", "reviewer": "review"}


def _fmt_blocks(data: dict[str, Any], fmt: str | None) -> list[tuple[str, dict[str, Any]]]:
    """(name, block) of channel.yaml's formats to change: --format, else every format (or the top level)."""
    formats = data.get("formats") or {}
    if not formats:
        return [("default", data)]
    if fmt:
        if fmt not in formats:
            raise ValueError(f"no {fmt} format; formats: {', '.join(formats)}")
        return [(fmt, formats[fmt])]
    return list(formats.items())


def settings_of(ch: dict[str, Any]) -> dict[str, Any]:
    """Everything the channel settings page shows, from a loaded channel."""
    from studio import ending
    fmts = {}
    for f in (_formats_of(ch) or {"default": None}):
        view = _view(ch, None if f == "default" else f)
        pub = view.get("publish") or {}
        script = next((e for e in view.get("pipeline") or [] if e.get("stage") == "script"), {})
        fmts[f] = {"per_day": view.get("per_day", view.get("max_per_day")), "per_week": view.get("per_week", view.get("max_per_week")),
                   "slots": pub.get("slots") or [], "timezone": pub.get("timezone"), "days_ahead": pub.get("days_ahead", 7),
                   "auto": pub.get("auto", True), "days": pub.get("days"),
                   "platforms": [p.get("platform") for p in pub.get("platforms") or [] if isinstance(p, dict)],
                   "lines": script.get("lines"),
                   "max_seconds": (view.get("video") or {}).get("max_seconds", 60),
                   "target_seconds": (view.get("video") or {}).get("target_seconds"),
                   "prompts": {r: e.get("prompt") for r, st in PROMPT_ROLES.items()
                               for e in view.get("pipeline") or [] if e.get("stage") == st and e.get("prompt")}}
    voice = ch.get("voice") if isinstance(ch.get("voice"), dict) else {}
    site = ch.get("website") if isinstance(ch.get("website"), dict) else None
    return {"slug": ch["slug"], "name": ch.get("name") or ch["slug"], "niche": ch.get("niche") or "",
            "audience": ch.get("audience") or "", "idea": ch.get("idea") or "", "language": ch.get("language") or "en",
            "voice": {"name": voice.get("name"), "speed": float(voice.get("speed") or 1.0)},
            "telling": voices.telling(ch), "formats": fmts,
            "review": {"max_rounds": (ch.get("review") or {}).get("max_rounds", 2), "human": bool((ch.get("review") or {}).get("human"))},
            "budget": (ch.get("budget") or {}).get("daily_usd"),
            "ending": ending.of(ch), "website": site, "look": look_of(ch)}


def _per(v: int | None, flag: str) -> int | None:
    if v is not None and not 1 <= v <= 50:
        raise CliError(f"{flag} must be 1 to 50")
    return v


def cmd_channel_edit(args, out: Out) -> int:
    """Change single settings of a channel; every other key of channel.yaml stays as it is."""
    from studio import channelgen, ending, languages, topics
    ch, _ = _channel(_settings(args), args.slug)
    if args.language is not None and not re.fullmatch(r"[a-z]{2}(-[A-Za-z]{2,4})?", args.language):
        raise CliError(f"bad --language {args.language!r}", "a language code such as en, de or pt-BR")
    if args.speed is not None and not 0.5 <= args.speed <= 2.0:
        raise CliError("--speed must be 0.5 to 2.0")
    if args.days_ahead is not None and not 1 <= args.days_ahead <= 30:
        raise CliError("--days-ahead must be 1 to 30")
    if args.review_rounds is not None and not 0 <= args.review_rounds <= 5:
        raise CliError("--review-rounds must be 0 to 5")
    _per(args.per_day, "--per-day"), _per(args.per_week, "--per-week")
    if args.max_seconds is not None and not 10 <= args.max_seconds <= 900:
        raise CliError("--max-seconds must be 10 to 900")
    if args.target_seconds is not None and not (args.target_seconds == 0 or 5 <= args.target_seconds <= 900):
        raise CliError("--target-seconds must be 5 to 900, or 0 for the default")
    lines = None
    if args.lines is not None:
        m = re.fullmatch(r"\s*(\d{1,2})\s*-\s*(\d{1,2})\s*", args.lines)
        if not m or not 1 <= int(m.group(1)) <= int(m.group(2)) <= 60:
            raise CliError(f"bad --lines {args.lines!r}", "MIN-MAX script lines, e.g. 4-7")
        lines = [int(m.group(1)), int(m.group(2))]
    plats = None
    if args.platforms is not None:
        plats = [p.strip().lower() for p in args.platforms.split(",") if p.strip()]
        bad = [p for p in plats if p not in PLATFORM_NAMES]
        if bad:   # an empty list is allowed: the channel posts nowhere (its videos wait unposted)
            raise CliError(f"bad --platforms {args.platforms!r}", f"a comma list of {', '.join(PLATFORM_NAMES)}, or \"\" for none")
    texts = {"name": args.name, "niche": args.niche, "audience": args.audience, "idea": args.idea}
    for k, v in texts.items():
        if v is not None and k != "idea" and not v.strip():
            raise CliError(f"--{k} must not be empty")

    settings = _settings(args)
    was = ch.get("language") or "en"
    now = args.language or was
    if args.language is not None or args.voice is not None:
        provider = voices.provider(settings)
        kept = voices.narrator_voices(ch)
        if languages.is_english(now):                   # switching to English: an unusable voice is replaced below
            kept = []
        _check_voice(settings, [args.voice.strip()] if args.voice is not None else kept, now)

    def change(data: dict[str, Any]) -> None:
        for k, v in texts.items():
            if v is not None:
                if k == "idea" and not v.strip():
                    data.pop("idea", None)
                else:
                    data[k] = " ".join(v.split()) if k != "idea" else v.strip()
        if args.language is not None:
            data["language"] = args.language
            if isinstance(data.get("ending"), dict):
                data["ending"] = ending.relocalize(data["ending"], was, now)
            voice = data.get("voice") if isinstance(data.get("voice"), dict) else {}
            name = str(voice.get("name") or "")
            if args.voice is None and languages.is_english(now) and (
                    not name or (voices.provider(settings) == "kokoro" and name not in voices.VOICES)):
                data["voice"] = {**voice, "name": channelgen.VOICE["name"]}
        if args.voice is not None or args.speed is not None:
            voice = data.get("voice") if isinstance(data.get("voice"), dict) else {}
            if args.voice is not None:
                voice["name"] = args.voice.strip()
            if args.speed is not None:
                voice["speed"] = round(float(args.speed), 2)
            data["voice"] = voice
        if args.review_rounds is not None:
            data.setdefault("review", {})["max_rounds"] = args.review_rounds
        if args.human_review is not None:
            rv = data.setdefault("review", {})
            if args.human_review:
                rv["human"] = True
            else:
                rv.pop("human", None)
        for _, block in _fmt_blocks(data, args.format):
            if args.per_day is not None:
                block["per_day" if data.get("formats") else "max_per_day"] = args.per_day
            if args.per_week is not None:
                block["per_week" if data.get("formats") else "max_per_week"] = args.per_week
            if args.days_ahead is not None and isinstance(block.get("publish"), dict):
                block["publish"].pop("days_ahead", None)          # one value for the channel: the top level
            if plats is not None:
                pub = block.setdefault("publish", {})
                old = {p.get("platform"): p for p in pub.get("platforms") or [] if isinstance(p, dict)}
                pub["platforms"] = [old.get(p) or {"platform": p} for p in plats]
            if args.max_seconds is not None or args.target_seconds is not None:
                video = block.setdefault("video", {})
                if args.max_seconds is not None:
                    video["max_seconds"] = args.max_seconds
                if args.target_seconds == 0:
                    video.pop("target_seconds", None)
                elif args.target_seconds is not None:
                    video["target_seconds"] = args.target_seconds
            if lines is not None:
                for e in block.get("pipeline") or []:
                    if isinstance(e, dict) and e.get("stage") == "script":
                        e["lines"] = list(lines)

    def change_all(data: dict[str, Any]) -> None:
        change(data)
        if args.days_ahead is not None:
            data.setdefault("publish", {})["days_ahead"] = args.days_ahead

    try:
        ch, changed = _edit(ch, change_all, "edit")
    except ValueError as e:
        raise CliError(str(e)) from None
    if changed and languages.code(was) != languages.code(now):   # the research was for the old language's audience
        topics.research_path(ch).unlink(missing_ok=True)
    out.set(channel=args.slug, changed=changed, settings=settings_of(ch))
    out.say(f"{args.slug}: {'saved' if changed else 'no change'}")
    return 0


def cmd_channel_prompt(args, out: Out) -> int:
    """Show, replace or reset a channel's writer or reviewer prompt file."""
    from studio import channelgen
    settings = _settings(args)
    ch, _ = _channel(settings, args.slug)
    fmt = args.format or (("shorts" if "shorts" in _formats_of(ch) else next(iter(_formats_of(ch)))) if _formats_of(ch) else None)
    view = _view(ch, fmt)
    entry = next((e for e in view.get("pipeline") or [] if e.get("stage") == PROMPT_ROLES[args.role] and e.get("prompt")), None)
    if entry is None:
        raise CliError(f"{args.slug} has no {args.role} stage{' for ' + fmt if fmt else ''}")
    folder = Path(ch["dir"])
    file = (folder / entry["prompt"]).resolve()
    if folder.resolve() not in file.parents:
        raise CliError(f"the prompt file {entry['prompt']} is outside the channel folder")
    changed = False
    if args.set is not None or args.reset:
        if args.reset:
            tmpl = Path(settings["templates_dir"]) / channelgen.TEMPLATE / "prompts" / (fmt or "shorts") / file.name
            if not tmpl.is_file():
                raise CliError(f"no template for {file.name}", f"looked in {rel(tmpl)}")
            text = tmpl.read_text()
        else:
            text = args.set.replace("\r\n", "\n")
            if len(text.strip()) < 20:
                raise CliError("the prompt is too short", "at least a sentence or two")
            if not text.endswith("\n"):
                text += "\n"
        if text != file.read_text():
            try:
                file.write_text(text)
            except OSError as e:
                raise CliError(f"cannot write {rel(file)}: {e.strerror or e}", _write_hint(args.slug, "prompt")) from None
            changed = True
    out.set(channel=args.slug, role=args.role, format=fmt, file=rel(file), text=file.read_text(), changed=changed)
    out.say(f"{rel(file)}{' (saved)' if changed else ''}")
    return 0


def cmd_channel_posting(args, out: Out) -> int:
    """Post by itself (auto) or hold every video for you, and on which days."""
    settings = _settings(args)
    ch, _ = _channel(settings, args.slug)
    days = None
    if args.days is not None:
        try:
            days = config.check_days(args.days, "--days")
        except ValueError as e:
            raise CliError(str(e), "e.g. --days mon,tue,wed,thu,fri") from None
    want_auto = True if args.auto else (False if args.hold else None)

    def change(data: dict[str, Any]) -> None:
        pub = data.setdefault("publish", {})
        if want_auto is not None:
            pub["auto"] = want_auto
        if days is not None:
            if len(days) == len(config.DAYS):
                pub.pop("days", None)              # every day: the key is left out
            else:
                pub["days"] = days
    changed = False
    if want_auto is not None or days is not None:
        ch, changed = _edit(ch, change, "posting")
    pub = ch.get("publish") or {}
    auto = pub.get("auto", True) is not False
    shown_days = pub.get("days") or list(config.DAYS)
    out.set(channel=args.slug, auto=auto, days=shown_days, changed=changed)
    out.say(f"{args.slug}: {'posts by itself' if auto else 'holds every video for you'}"
            f" on {', '.join(shown_days) if len(shown_days) < 7 else 'every day'}")
    return 0


def cmd_skill_check(args, out: Out) -> int:
    from studio import skills
    try:
        res = skills.check(args.source, args.format)
    except skills.SkillError as e:
        raise CliError(str(e), e.hint) from None
    out.set(**res)
    for c in res["checks"]:
        mark = "OK  " if c["ok"] else ("FAIL" if c["required"] else "NOTE")
        out.say(f"{mark} {c['name']:<15} {c['detail']}")
        if not c["ok"] and c.get("fix"):
            out.say(f"     fix: {c['fix']}")
    out.say("ready to use" if res["passed"] else "not ready: fix the FAIL lines")
    return 0


def cmd_skills(args, out: Out) -> int:
    from studio import skills
    found = skills.list_local(video_only=not args.all)
    out.set(skills=found)
    for s in found:
        out.say(f"  {s['name']:<24} {s['description'][:70]}")
        out.say(f"  {'':<24} {s['path']}")
    if not found:
        out.say("no video skills in ~/.claude/skills (--all lists every skill)")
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


def _cancelled_topics(settings: dict[str, Any], ch: dict[str, Any]) -> list[str]:
    from studio import refill
    try:
        conn = _connect(settings)
    except Exception:  # noqa: BLE001 - no database here
        return []
    try:
        return refill.cancelled(conn, ch["slug"])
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
            gone = _cancelled_topics(settings, ch)
            out.set(cancelled=gone)
            if gone:
                out.say("# cancelled (never made; ./studio.sh topics restore brings one back):")
            for t in gone:
                out.say(t)
        return 0
    if args.topics_cmd == "research":
        r = topics.research(settings, ch, progress=_progress)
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
            topics.research(settings, ch, progress=_progress)
        ideas = topics.propose(settings, ch, args.count, args.avoid or [], progress=_progress)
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
        base = None
        if args.script:
            try:
                base = topics.edited_script(json.loads(args.script))
            except ValueError as e:
                raise CliError(f"--script: {e}", 'give the sample as JSON: {"lines": [{"say": "..."}]}') from e
        elif args.change:
            raise CliError("--change needs the sample to change (--script)", "give --script with it")
        result = topics.sample(settings, ch, topic, progress=_progress, base=base, change=args.change or "")
        text = topics.sample_text(topic, result)
        path = topics.path(ch).parent / topics.SAMPLE_FILE
        path.write_text(text)
        topics.save_sample(ch, topic, result)
        rows = topics.sample_rows(result, ch.get("language"))
        checks = topics.sample_checks(rows)
        out.set(channel=ch["slug"], file=rel(path), **result, rows=rows, checks=checks,
                seconds=int(checks["seconds"] or 0))
        out.say(text.rstrip())
        out.say(f"checks: hook {checks['hook_s']} s, rehooks at {checks['rehooks'] or '-'},"
                f" longest gap {checks['longest_gap_s']} s, ending {checks['ending']}"
                f" -> {'ok' if checks['ok'] else 'needs work'}")
        return 0
    if args.topics_cmd == "keep-sample":
        try:
            kept = topics.keep_sample(ch)
        except ValueError as e:
            raise CliError(str(e), f"./studio.sh topics sample {ch['slug']} \"<topic>\" writes one") from e
        out.set(channel=ch["slug"], topic=kept["topic"], kept=True)
        out.say(f"kept: the first video of \"{kept['topic']}\" starts from this sample")
        return 0
    if args.topics_cmd in ("cancel", "restore"):
        from studio import refill
        conn = _connect(settings)
        done, errors = [], []
        try:
            for t in args.topics:
                try:
                    done.append((refill.cancel if args.topics_cmd == "cancel" else refill.restore)(conn, ch, t))
                except ValueError as exc:
                    errors.append(str(exc))
        finally:
            conn.close()
        if errors and not done:
            raise CliError(errors[0], f"./studio.sh topics list {ch['slug']} shows the ideas")
        word = "cancelled" if args.topics_cmd == "cancel" else "restored"
        out.set(channel=ch["slug"], **{word: done}, errors=errors)
        for t in done:
            out.say(f"{word}: {t}")
        for e in errors:
            out.say(f"skipped: {e}")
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


# ---------- season (season bibles of a series channel) ----------

REFERENCE_TYPES = (".md", ".json", ".txt")


def _host(p: Path) -> str:
    """A channel file as the host sees it (channels/<slug>/...): stack-write commands write to a
    channels folder mounted at STUDIO_CHANNELS_DIR, outside the working directory."""
    d = os.environ.get("STUDIO_CHANNELS_DIR")
    if d:
        try:
            return str(Path("channels") / Path(p).resolve().relative_to(Path(d).resolve()))
        except ValueError:
            pass
    return rel(p)


def _reference(raw: str) -> tuple[str, str]:
    """(label, text) of a --reference file. It must be under the repo (the working directory):
    the CLI runs in a container that sees only the repo."""
    root = Path.cwd().resolve()
    p = Path(raw).expanduser()
    p = (p if p.is_absolute() else root / p).resolve()
    hint = ("copy it into the repo first, e.g. channels/<slug>/seasons/, and pass that path "
            "(./setup.sh does this for you)")
    try:
        label = str(p.relative_to(root))
    except ValueError:
        raise CliError(f"--reference {raw}: the file is outside the repo", hint) from None
    if p.suffix.lower() not in REFERENCE_TYPES:
        raise CliError(f"--reference {raw}: use a {', '.join(REFERENCE_TYPES)} file")
    if not p.is_file():
        raise CliError(f"--reference {raw}: no such file", hint)
    text = p.read_text(errors="replace")
    if p.suffix.lower() == ".json":
        from studio import bible as bibles
        try:
            data = json.loads(text)
        except ValueError:
            raise CliError(f"--reference {raw}: not valid JSON") from None
        if isinstance(data, dict) and data.get("arcs"):
            text = bibles.render_md(data)
    if not text.strip():
        raise CliError(f"--reference {raw}: the file is empty")
    return label, text


def _season_lines(out: Out, ch: dict[str, Any], n: int, b: dict[str, Any]) -> None:
    """The lines setup.sh reads (keep their shapes)."""
    from studio import bible as bibles
    eps = bibles.episodes(b)
    file = _host(bibles.season_dir(ch, n) / bibles.MD_FILE)
    out.set(channel=ch["slug"], season=n, file=file, episodes=len(eps), approved=bibles.approved(b), bible=b)
    out.say(f"season: {n}")
    out.say(f"title: {b.get('title', '')}")
    out.say(f"logline: {b.get('logline', '')}")
    out.say(f"episodes: {len(eps)}")
    out.say("cast: " + ", ".join(f"{c.get('name')} ({c.get('role')})" for c in b.get("cast") or []))
    first = 1
    for i, arc in enumerate(b.get("arcs") or [], 1):
        k = len(arc.get("episodes") or [])
        out.say(f"arc {i}: {arc.get('title', '')} (episodes {first}-{first + k - 1})")
        first += k
    out.say(f"file: {file}")


def _series_channel(settings: dict[str, Any], slug: str) -> dict[str, Any]:
    from studio import topics
    ch, _ = _channel(settings, slug)
    if not topics.is_series(ch):
        raise CliError(f"{slug} is not a series channel", "seasons are for channels made with --format series")
    return ch


def cmd_season(args, out: Out) -> int:
    from studio import bible as bibles
    settings = _settings(args)
    ch = _series_channel(settings, args.channel)
    nums = bibles.seasons(ch)
    if args.season_cmd == "list":
        rows = []
        for n in nums:
            b = bibles.load(ch, n) or {}
            rows.append({"season": n, "title": b.get("title", ""), "episodes": len(bibles.episodes(b)),
                         "approved": bibles.approved(b), "approved_at": b.get("approved_at"),
                         "file": _host(bibles.season_dir(ch, n) / bibles.MD_FILE)})
            out.say(f"season {n}: {b.get('title', '')}  {len(bibles.episodes(b))} episodes  "
                    + (f"approved {b['approved_at']}" if bibles.approved(b) else "not approved"))
        if not rows:
            out.say(f"no seasons yet: ./studio.sh season draft {ch['slug']}")
        out.set(channel=ch["slug"], seasons=rows)
        return 0
    if args.season_cmd in ("show", "approve"):
        n = args.season if args.season is not None else (nums[-1] if nums else None)
        if n is None or n not in nums:
            raise CliError(f"{ch['slug']} has no season {n}" if n is not None else f"{ch['slug']} has no season yet",
                           f"./studio.sh season draft {ch['slug']}")
        b = bibles.load(ch, n)
        if args.season_cmd == "show":
            file = bibles.season_dir(ch, n) / bibles.MD_FILE
            text = file.read_text() if file.is_file() else bibles.render_md(b)
            out.set(channel=ch["slug"], season=n, file=_host(file), approved=bibles.approved(b), bible=b)
            out.say(text.rstrip())
            return 0
        if bibles.approved(b):
            raise CliError(f"season {n} is already approved ({b['approved_at']})",
                           f"draft the next one: ./studio.sh season draft {ch['slug']}")
        earlier = [m for m in nums if m < n and not bibles.approved(bibles.load(ch, m))]
        if earlier:
            raise CliError(f"season {earlier[0]} is not approved yet; seasons are approved in order",
                           f"./studio.sh season approve {ch['slug']} {earlier[0]}")
        from datetime import datetime, timezone
        b["approved_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
        bibles.save(ch, n, b)
        out.set(channel=ch["slug"], season=n, approved_at=b["approved_at"],
                file=_host(bibles.season_dir(ch, n) / bibles.MD_FILE))
        out.say(f"season: {n}")
        out.say(f"approved: {b['approved_at']}")
        out.say(f"file: {_host(bibles.season_dir(ch, n) / bibles.MD_FILE)}")
        return 0
    from studio import bible_write
    latest = bibles.load(ch, nums[-1]) if nums else None
    notes = (args.notes or "").strip() or None
    if args.season_cmd == "revise":
        if latest is None:
            raise CliError(f"{ch['slug']} has no season to revise", f"./studio.sh season draft {ch['slug']}")
        if bibles.approved(latest):
            raise CliError(f"season {latest['season']} is approved; an approved bible is not rewritten",
                           f"draft the next season: ./studio.sh season draft {ch['slug']}")
        if not notes:
            raise CliError("--notes must not be empty", "say what to change")
        n = latest["season"]
        label, ref_text, continuing = latest.get("reference"), None, False
        if latest.get("continues"):
            prev = bibles.load(ch, int(latest["continues"]))
            ref_text, continuing = (bibles.render_md(prev), True) if prev else (None, False)
        elif label:
            try:
                ref_text = _reference(label)[1]
            except CliError:
                ref_text = None             # the reference file is gone: the draft already holds it
        episodes = len(bibles.episodes(latest))
        data = _draft(bible_write, settings, ch, season=n, episodes=episodes, premise=latest.get("premise"),
                      reference_text=ref_text, continuing=continuing, notes=notes, previous=latest)
        data.update(reference=label, continues=latest.get("continues"), approved_at=None)
    else:
        n = latest["season"] if latest is not None and not bibles.approved(latest) else (nums[-1] + 1 if nums else 1)
        if args.continue_ and args.reference:
            raise CliError("--continue and --reference together", "pick one reference")
        series = ch.get("series") or {}
        episodes = args.episodes if args.episodes is not None else int(series.get("episodes") or SERIES_EPISODES)
        if not EPISODES[0] <= episodes <= EPISODES[1]:
            raise CliError(f"--episodes must be between {EPISODES[0]} and {EPISODES[1]}")
        label, ref_text, continues = None, None, None
        if args.continue_:
            prev = bibles.load(ch, n - 1) if n > 1 else None
            if prev is None:
                raise CliError(f"there is no season before season {n} to continue",
                               "leave out --continue for a fresh story, or use --reference FILE")
            continues = n - 1
            label = f"season {n - 1} ({_host(bibles.season_dir(ch, n - 1) / bibles.MD_FILE)}), continued"
            ref_text = bibles.render_md(prev)
        elif args.reference:
            label, ref_text = _reference(args.reference)
        premise = (args.premise or "").strip() or None
        data = _draft(bible_write, settings, ch, season=n, episodes=episodes, premise=premise,
                      reference_text=ref_text, continuing=continues is not None, notes=notes)
        data.update(reference=label, continues=continues, approved_at=None)
    bibles.save(ch, n, data)
    _season_lines(out, ch, n, bibles.load(ch, n))
    out.set(next=[f"./studio.sh season approve {ch['slug']} {n}",
                  f"./studio.sh season revise {ch['slug']} --notes \"...\""])
    return 0


def _draft(bible_write, settings, ch, **kw) -> dict[str, Any]:
    try:
        return bible_write.draft(settings, ch, progress=_progress, **kw)
    except bible_write.BibleError as e:
        raise CliError(str(e), "run it again; a smaller --episodes is easier to get right") from None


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


TEST_SECONDS = 10


def queue_preview(conn, settings: dict[str, Any], channels: dict[str, dict[str, Any]], slug: str,
                  fmt: str | None = None, topic: str | None = None, seconds: float | None = TEST_SECONDS) -> dict[str, Any]:
    """A preview story (never posted, uses up no topic or limit) queued for the stack's workers: it
    returns at once. Made to try a channel's visual: meta.look_test marks it. Raises CliError."""
    from studio import pipeline
    from studio.orchestrator import sync_channels
    if slug not in channels:
        raise CliError(f"unknown channel: {slug}")
    ch = channels[slug]
    fmts = _formats_of(ch)
    if fmt and fmts and fmt not in fmts:
        raise CliError(f"channel {slug} has no {fmt} format", f"formats: {', '.join(fmts)}")
    if not fmt and fmts:
        fmt = "shorts" if "shorts" in fmts else next(iter(fmts))
    if seconds is not None and seconds < 5:
        raise CliError("--seconds must be at least 5")
    if not topic:
        left = unused_topics(conn, ch, fmt)
        if not left:
            raise CliError(f"channel {slug} has no unused topics",
                           f"./studio.sh topics generate {slug} --count 20, or pass --topic")
        topic = left[0]
    meta: dict[str, Any] = {"preview": True, "look_test": True}
    if seconds is not None:
        meta["preview_seconds"] = float(seconds)
    sync_channels(conn, channels)
    story_id = pipeline.add_story(conn, slug, topic, format=fmt, meta=meta)
    pipeline.advance(conn, story_id, channels, settings)
    return {"story_id": story_id, "channel": slug, "format": fmt, "topic": topic, "seconds": seconds,
            "look": look_of(ch)}


def preview_state(conn, story_id: int) -> dict[str, Any] | None:
    """Where a preview story is: status, the stage it is at, the note, and final.mp4 once made."""
    s = conn.execute("select id, channel, topic, status, stage, note, meta from stories where id = %s",
                     (story_id,)).fetchone()
    if s is None or not ((s["meta"] or {}).get("preview") or (s["meta"] or {}).get("was_preview")):
        return None
    files = _final_files(conn, story_id)
    post = conn.execute("select id, status, slot_at from posts where story_id = %s", (story_id,)).fetchone()
    return {"story_id": s["id"], "channel": s["channel"], "topic": s["topic"], "status": s["status"],
            "stage": s["stage"], "note": s["note"], "video": f"/media/{s['id']}/final.mp4" if files.get("video") else None,
            "post": {"id": post["id"], "status": post["status"],
                     "slot_at": post["slot_at"].isoformat() if post["slot_at"] else None} if post else None,
            "can_post": bool(files.get("video")) and s["status"] == "done" and post is None}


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
    if args.queue:      # hand it to the stack's workers and return at once
        res = queue_preview(conn, settings, channels, ch["slug"], fmt, args.topic,
                            args.seconds if args.seconds is not None else TEST_SECONDS)
        out.set(**res, status="active", queued=True)
        out.say(f"story {res['story_id']}: queued ({res['seconds']} s of {res['topic']!r}); the workers make it."
                f" Get it with ./studio.sh export {res['story_id']} --out previews once it is done")
        return 0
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


def _ending_args(p) -> None:
    p.add_argument("--ending", choices=list(ENDING_KINDS),
                   help="how every video ends: follow, link, product or none (--update keeps it unless given)")
    p.add_argument("--ending-line", metavar="TEXT", help="what the narrator says (or the card shows) last")
    p.add_argument("--ending-mode", choices=list(ENDING_MODES), help="voice+screen (default) or screen only")
    p.add_argument("--ending-url", metavar="URL", help="link or product: where viewers go (caption and end card)")


def cmd_channel_parse(args, out: Out) -> int:
    from studio.cli_idea import cmd_channel_parse as run
    return run(args, out)


def add_parsers(sub, leaf) -> None:
    ch = sub.add_parser("channel", help="Create, inspect and switch channels")
    csub = ch.add_subparsers(dest="channel_cmd", required=True,
                             metavar="{create,show,edit,prompt,telling,ending,website,parse,slots,look,posting,skill-check,list,on,off,new,templates}")
    p = leaf(csub, "create", cmd_channel_create, "Create (or --update) a channel from a niche and audience",
             "Writes channels/<slug>/ from templates/niche: channel.yaml, prompts and an empty topics.txt "
             "(an existing topics.txt is kept). The channel starts off. Same spec again: no change. "
             "--format series makes a serial channel, made season by season: each season has a bible "
             "(./studio.sh season draft) of --episodes episodes that a person approves before any "
             "episode of it is made; episodes are posted in order. --telling says how the videos are told, "
             "for every format: narrator (one voice tells it), dialogue (the characters talk, each with "
             "their own voice) or both. A series uses its bible's cast; a Reel or long video invents two "
             "or three characters of its own. Change it later with `channel telling`.")
    p.add_argument("slug", help="folder name: lowercase letters, digits and '-'")
    p.add_argument("--niche", required=True, help='what the channel is about, e.g. "surprising space facts"')
    p.add_argument("--audience", required=True, help='who it is for, e.g. "curious teens and adults"')
    p.add_argument("--idea", help="in the creator's words: what the channel should be, what a viewer gets, "
                                   "videos they like (writers and topic ideas follow it)")
    p.add_argument("--name", help="display name (default: from the slug)")
    p.add_argument("--format", choices=["shorts", "long", "both", "series"], default="shorts",
                   help="shorts (1080x1920, under a minute), long (1920x1080, minutes), both, or series "
                        "(1080x1920 episodes of a serial story, posted in order)")
    p.add_argument("--episodes", type=int, help="series only: episodes per season, 2 to 60 (default 10)")
    p.add_argument("--telling", choices=list(TELLINGS),
                   help="how the videos are told: narrator (default), dialogue (the characters talk "
                        "to each other, no narrator) or both (a narrator plus the characters' voices); "
                        "--update keeps the channel's value unless given")
    p.add_argument("--per-day", type=int, help="shorts per day (default 3); series: episodes per day (default 1)")
    p.add_argument("--per-week", type=int, help="long videos per week (default 2)")
    p.add_argument("--platforms", help="comma list for shorts or series (default youtube,tiktok,instagram,facebook)")
    p.add_argument("--long-platforms", help="comma list for long videos (default youtube)")
    p.add_argument("--look", default="midnight", help="built-in look (./studio.sh looks list)")
    p.add_argument("--timezone", default="UTC", help="posting time zone, e.g. Europe/London")
    p.add_argument("--language", default="en", help="the narrator's language (en, he, pt-BR): topics, scripts, "
                                                    "on-screen text and captions follow it")
    p.add_argument("--voice-later", action="store_true",
                   help="setup: the voice is picked in a later step, so don't refuse the current one yet")
    p.add_argument("--voice", help="narrator voice: a name or id from ./studio.sh voices list "
                                   "(default: the provider's default voice)")
    p.add_argument("--update", action="store_true", help="rewrite channel.yaml of an existing channel")
    p.add_argument("--skill", metavar="FOLDER_OR_URL",
                   help="make the videos with your own Claude Code skill instead of a built-in look: a folder"
                        " with SKILL.md, or a git URL (URL#subdir picks one skill of several). Copied to"
                        " channels/<slug>/skill/ (replaced with --update); renders run on agent workers")
    p.add_argument("--skill-style", metavar="NAME",
                   help="with --skill: the style of that skill to use (e.g. scifi-toon), given to it on every"
                        " video. A GitHub Pages link to a style page sets it by itself")
    p.add_argument("--no-skill", action="store_true", help="with --update: drop the channel's skill, back to the built-in look")
    p.add_argument("--skill-from", help=argparse.SUPPRESS)   # ./studio.sh: where it fetched --skill on the host
    _ending_args(p)
    p.add_argument("--website", metavar="URL", help="the creator's website (noted in channel.yaml; read it with "
                   "`channel website`, after which the writers may point viewers to it)")
    p.add_argument("--no-promote", action="store_true", help="keep the website's brief but don't promote it")
    p = leaf(csub, "show", cmd_channel_show, "A channel's config summary (+ produced counts when the DB is reachable)",
             "Formats, limits, slots, platforms, look and topic count. With the database: also the topics "
             "the stack's refill added and the unused topics per format.")
    p.add_argument("slug", help="channel")
    p = leaf(csub, "telling", cmd_channel_telling, "Show or change how a channel's videos are told",
             "Sets only the narration style in channels/<slug>/channel.yaml (the rest of the file stays as "
             "it is): narrator (one voice), dialogue (characters talk, each in their own voice, no narrator) "
             "or both. A series keeps it as series.telling; other channels as the top-level telling. "
             "Without a style it prints the current one. New scripts follow it; finished videos stay.")
    p.add_argument("slug", help="channel")
    p.add_argument("style", nargs="?", choices=list(TELLINGS), help="narrator, dialogue or both")
    p = leaf(csub, "ending", cmd_channel_ending, "Show or set how every video of a channel ends",
             "channel.yaml ending: {kind, line, mode, url}. follow (ask to follow), link (send viewers to "
             "--ending-url), product (point to a product at --ending-url) or none. voice+screen: the narrator "
             "says the line last and an end card shows it; screen: the card only. The caption gets the URL. "
             "New scripts follow it; finished videos stay. "
             '--json: {"ending": {kind, line, mode, url}}.')
    p.add_argument("slug", help="channel")
    _ending_args(p)
    p = leaf(csub, "website", cmd_channel_website, "Read the channel's website; write website.md for the writers",
             "Reads robots.txt and the sitemap first, then at most --pages pages of the site, one at a time "
             "(public http(s) sites only, HTML only). One Claude call writes channels/<slug>/website.md (what "
             "it promotes, links worth sending people to, tone, what not to say) and suggests an ending. "
             "channel.yaml gets website: {url, brief, promote}. "
             '--json: {"pages_read", "brief_file", "summary": {topic, audience, tone, avoid, promote, links}, '
             '"suggested_ending": {kind, line, url}}.')
    p.add_argument("slug", help="channel")
    p.add_argument("url", help="the website, e.g. https://example.com")
    p.add_argument("--pages", type=int, default=6, help="pages to read, 1 to 20 (default 6)")
    p.add_argument("--no-promote", action="store_true", help="keep the brief, but the writers don't promote it")
    p = leaf(csub, "parse", cmd_channel_parse, "Split a free-text channel idea into niche, audience, tone, avoid",
             "One Claude call; nothing is written. "
             '--json: {"niche", "audience", "tone", "avoid", "language", "idea", "read_as": "a · b · c", "chips"}.')
    p.add_argument("--text", required=True, help="the idea in the creator's words")
    p = leaf(csub, "slots", cmd_channel_slots, "Show or change a channel's posting times",
             "Edits publish.slots in channel.yaml (of --format, default shorts or the first format); the rest "
             'of the file stays. --json: {"slots", "timezone"}.')
    p.add_argument("slug", help="channel")
    p.add_argument("--add", action="append", metavar="HH:MM", help="add a posting time (repeatable)")
    p.add_argument("--remove", action="append", metavar="HH:MM", help="remove a posting time (repeatable)")
    p.add_argument("--set", metavar='"HH:MM,HH:MM"', help="replace all posting times")
    p.add_argument("--format", choices=list(FORMATS), help="which format's times (channels with formats)")
    p = leaf(csub, "look", cmd_channel_look, "Show or change how a channel's videos look",
             "A built-in look (--look midnight|ocean|ember|forest|paper), or videos made by a Claude Code "
             "skill (--skill <folder-or-git-URL[#subdir]>, copied to channels/<slug>/skill/; --skill-style "
             "picks one style of it; --colors sets the caption and cover colours). --no-skill goes back to "
             "the built-in look. Videos already rendering finish in the old look. "
             '--json: {"look": {kind, colors, skill, source, style, description}, "changed"}.')
    p.add_argument("slug", help="channel")
    p.add_argument("--look", help="a built-in look (drops the channel's skill)")
    p.add_argument("--skill", metavar="FOLDER_OR_URL", help="make the videos with this Claude Code skill")
    p.add_argument("--skill-style", metavar="NAME", help="the skill's style to use ('' clears it)")
    p.add_argument("--colors", help="built-in colours for captions and covers")
    p.add_argument("--no-skill", action="store_true", help="back to the built-in look")
    p.add_argument("--skill-from", help=argparse.SUPPRESS)   # ./studio.sh: where it fetched --skill on the host
    p = leaf(csub, "edit", cmd_channel_edit, "Change single settings of a channel (the rest of channel.yaml stays)",
             "Name, niche, audience, idea, language, narrator voice and speed, pace (--per-day/--per-week), "
             "days planned ahead, platforms, script length (--lines MIN-MAX), review rounds and the human review "
             "gate. --format limits the format settings to one format (default: every format). "
             '--json: {"changed", "settings": {...everything the channel page shows}}.')
    p.add_argument("slug", help="channel")
    p.add_argument("--name"), p.add_argument("--niche"), p.add_argument("--audience")
    p.add_argument("--idea", help="the channel idea in the creator's words ('' removes it)")
    p.add_argument("--language", help="the narrator's language (en, he, pt-BR); the voice must speak it")
    p.add_argument("--voice", help="narrator voice id (./studio.sh voices list)")
    p.add_argument("--speed", type=float, help="narration speed, 0.5 to 2.0")
    p.add_argument("--per-day", type=int, help="videos a day (shorts, series)")
    p.add_argument("--per-week", type=int, help="videos a week (long)")
    p.add_argument("--days-ahead", type=int, help="days of posting times planned ahead, 1 to 30")
    p.add_argument("--platforms", help="comma list: youtube,tiktok,instagram,facebook (\"\" = post nowhere)")
    p.add_argument("--lines", metavar="MIN-MAX", help="script length in lines, e.g. 4-7")
    p.add_argument("--review-rounds", type=int, help="times the reviewer may send a script back, 0 to 5")
    p.add_argument("--max-seconds", type=int, help="longest video in seconds, 10 to 900 (a longer narration is cut)")
    p.add_argument("--target-seconds", type=int, help="length the writer aims for in seconds (0 = about 85%% of the max)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--human-review", dest="human_review", action="store_true", default=None,
                   help="a person approves each video before it posts")
    g.add_argument("--no-human-review", dest="human_review", action="store_false")
    p.add_argument("--format", choices=list(FORMATS), help="change only this format's pace, platforms and lines")
    p = leaf(csub, "prompt", cmd_channel_prompt, "Show, replace or reset a channel's writer or reviewer prompt",
             "The Markdown prompt file the script (writer) or review (reviewer) stage uses. --set replaces its "
             "text, --reset copies the template's again. New scripts use it. "
             '--json: {"file", "text", "changed"}.')
    p.add_argument("slug", help="channel")
    p.add_argument("role", choices=list(PROMPT_ROLES), help="writer or reviewer")
    p.add_argument("--format", choices=list(FORMATS), help="which format's prompt (default shorts or the first)")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--set", metavar="TEXT", help="the new prompt text")
    g.add_argument("--reset", action="store_true", help="back to the template's prompt")
    p = leaf(csub, "posting", cmd_channel_posting, "Post by itself or hold every video for you; which days",
             "Writes publish.auto (--auto: videos are scheduled by themselves; --hold: each waits for you) "
             "and publish.days (the days the channel posts; all seven: the key is left out). "
             '--json: {"auto", "days"}.')
    p.add_argument("slug", help="channel")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--auto", action="store_true", help="schedule finished videos by themselves")
    g.add_argument("--hold", action="store_true", help="hold every video until you approve it")
    p.add_argument("--days", help="days it posts, e.g. mon,tue,wed,thu,fri (default: every day)")
    p = leaf(csub, "skill-check", cmd_skill_check, "Check a video skill before a channel uses it (host)",
             "Runs on your computer. Checks: skill_md (SKILL.md readable), agent_workers (Docker can run "
             "them), agent_login (a Claude token or API key in .env for the workers), format (the skill speaks of the format's shape), follows_folder (whether later edits "
             'reach the next video). --json: {"passed", "skill", "checks": [{name, ok, detail, fix, required}]}.')
    p.add_argument("source", help="a folder with SKILL.md or a git URL (URL#subdir)")
    p.add_argument("--format", choices=["shorts", "long", "series"], default="shorts", help="the channel's format")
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

    sk = sub.add_parser("skills", help="Video skills on this computer (host)")
    sksub = sk.add_subparsers(dest="skills_cmd", required=True, metavar="{list}")
    p = leaf(sksub, "list", cmd_skills, "List the Claude Code video skills in ~/.claude/skills (host)",
             "Runs on your computer. Skills whose SKILL.md talks about video, reels or animation; --all lists "
             'every one. --json: {"skills": [{name, path, description}]}.')
    p.add_argument("--all", action="store_true", help="every skill, not only video ones")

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
                             metavar="{generate,list,add,cancel,restore,research,propose,sample}")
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
    p = leaf(tsub, "cancel", cmd_topics, "Cancel ideas: they are never made and not suggested again",
             "Each argument is one idea from the bank (topics.txt or the stack's ideas, any case). An idea "
             "whose video was already started can't be cancelled. The dashboard's Up next list does the same. "
             "topics restore brings one back.")
    p.add_argument("channel", help="channel")
    p.add_argument("topics", nargs="+", metavar="TOPIC", help="the idea, as topics list prints it")
    p = leaf(tsub, "restore", cmd_topics, "Bring cancelled ideas back into the bank",
             "Each argument is one idea cancelled with topics cancel or in the dashboard.")
    p.add_argument("channel", help="channel")
    p.add_argument("topics", nargs="+", metavar="TOPIC", help="the cancelled idea")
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
             "writes sample-script.md in the channel folder. Nothing is queued, voiced or posted. "
             "--script with the sample as JSON keeps your own edits (no Claude call); add --change to have "
             "Claude change only that and keep the other lines.")
    p.add_argument("channel", help="channel")
    p.add_argument("topic", nargs="+", help="topic text")
    p.add_argument("--script", help='the sample as it is now, edited or not, as JSON: {"title", "lines": [{"say", "screen", ...}]}')
    p.add_argument("--change", help="what Claude should change in --script (it keeps the rest)")
    p = leaf(tsub, "keep-sample", cmd_topics, "Approve the last sample: the first video of its topic uses it",
             "Marks the sample `topics sample` wrote last as approved. When the channel starts a video of the "
             "same topic, that video starts from this script (it is still reviewed) instead of writing a new "
             "one. Used once; a new sample replaces it.")
    p.add_argument("channel", help="channel")

    sp = sub.add_parser("season", help="Season bibles of a series channel (written, read, approved)",
                        description="A series channel is made season by season. Each season has a bible "
                        "(premise, cast, places, season rules, arcs of about five episodes with every "
                        "episode's beats and cliffhanger) in channels/<slug>/seasons/<NN>/bible.md, written "
                        "by Claude and approved by a person before any episode of it is made.")
    ssub = sp.add_subparsers(dest="season_cmd", required=True, metavar="{draft,revise,approve,show,list}")
    p = leaf(ssub, "draft", cmd_season, "Write the next season's bible (or rewrite the unapproved latest one)",
             "Prints season, title, logline, episodes, cast, one line per arc and the file. Without "
             "--premise Claude picks the strongest premise from the research and the topic bank. "
             "--continue goes on from the previous season (same cast); --reference borrows cast, world, "
             "tone and structure from any bible file (.md, .json or .txt inside the repo).")
    p.add_argument("channel", help="series channel")
    p.add_argument("--premise", help="what the season is about (default: Claude picks one)")
    p.add_argument("--episodes", type=int, help="episodes in the season, 2 to 60 (default: the channel's series.episodes)")
    p.add_argument("--reference", metavar="PATH", help="a bible file inside the repo to borrow from")
    p.add_argument("--continue", dest="continue_", action="store_true",
                   help="continue the previous season's story (its bible is the reference)")
    p.add_argument("--notes", help="extra instructions for the writer")
    p = leaf(ssub, "revise", cmd_season, "Rewrite the latest season's bible with notes (only while not approved)",
             "Same output lines as draft.")
    p.add_argument("channel", help="series channel")
    p.add_argument("--notes", required=True, help="what to change")
    p = leaf(ssub, "approve", cmd_season, "Approve a season's bible, so its episodes can be made",
             "The latest season by default. Seasons are approved in order; an approved bible is final.")
    p.add_argument("channel", help="series channel")
    p.add_argument("season", type=int, nargs="?", help="season number (default: the latest)")
    p = leaf(ssub, "show", cmd_season, "Print a season's bible.md", "The latest season by default.")
    p.add_argument("channel", help="series channel")
    p.add_argument("season", type=int, nargs="?", help="season number (default: the latest)")
    p = leaf(ssub, "list", cmd_season, "One line per season: number, title, episodes, approved or not",
             "Reads channels/<slug>/seasons/.")
    p.add_argument("channel", help="series channel")

    p = leaf(sub, "preview", cmd_preview, "Make one video now without posting it",
             "Runs a story in-process with publishing off (it can't post) and prints the story id, status "
             "and the storage key of final.mp4. Preview stories don't use up topics or limits. "
             "./studio.sh preview also copies it to previews/<channel>-<story>.mp4.")
    p.add_argument("channel", help="channel")
    p.add_argument("--format", choices=list(FORMATS), help="format (default: shorts if the channel has it)")
    p.add_argument("--topic", help="topic (default: the next unused one)")
    p.add_argument("--seconds", type=int, help="cut the script to about this long (default 60 for long, none for shorts)")
    p.add_argument("--queue", action="store_true",
                   help=f"queue it for the running stack's workers and return at once (default --seconds {TEST_SECONDS}:"
                        " a quick test of the channel's look)")
    p = leaf(sub, "export", cmd_export, "Copy a story's final.mp4 (and cover) out of storage",
             "Writes <out>/<channel>-<story>.mp4 and the cover next to it.")
    p.add_argument("story_id", type=int, help="story id")
    p.add_argument("--out", required=True, help="destination folder")
    p.add_argument("--name", help="file name without extension (default <channel>-<story>)")
