"""`studio` command line."""
from __future__ import annotations

import argparse
import logging
import os
import sys
import tempfile
from pathlib import Path

from studio import config, db, pipeline


def _settings(args):
    return config.load_settings(args.config)


def _conn(args):
    return db.connect(_settings(args))


def cmd_migrate(args) -> int:
    conn = _conn(args)
    applied = db.migrate(conn)
    print("applied: " + ", ".join(applied) if applied else "up to date")
    return 0


def cmd_doctor(args) -> int:
    failed = False

    def check(name, fn):
        nonlocal failed
        try:
            detail = fn()
            print(f"OK    {name}" + (f": {detail}" if detail else ""))
            return True
        except Exception as exc:  # noqa: BLE001
            failed = True
            print(f"FAIL  {name}: {exc}")
            return False

    settings = {}

    def load():
        settings.update(_settings(args))
    if not check("settings", load):
        return 1
    check("database", lambda: db.connect(settings).execute("select version() as v").fetchone()["v"][:40])
    check("channels", lambda: ", ".join(config.load_channels(settings)) or "none found")

    mods = {}
    if not check("providers import", lambda: mods.setdefault("p", __import__("studio.providers", fromlist=["x"])) and None):
        return 1
    providers = mods["p"]
    makers = {"storage": providers.make_storage, "llm": providers.make_llm, "tts": providers.make_tts,
              "publish": providers.make_publisher}
    for name, make in makers.items():
        def probe(make=make, name=name):
            obj = make(settings)
            if obj is None:
                return "not configured (videos stay in storage; set PUBLISH_PROVIDER to post them)"
            if name == "storage":
                with tempfile.TemporaryDirectory() as tmp:
                    src, back = Path(tmp) / "probe.txt", Path(tmp) / "back.txt"
                    src.write_text("ok")
                    obj.put("doctor/probe.txt", src)
                    obj.get("doctor/probe.txt", back)
                    if back.read_text() != "ok":
                        raise RuntimeError("read back differs")
            if hasattr(obj, "check"):
                return obj.check() or None
            return type(obj).__name__
        check(name, probe)

    def notifiers():
        made = providers.make_notifiers(settings)
        if not made:
            return "not configured (set NOTIFY_PROVIDERS for Telegram or email messages)"
        return "; ".join(n.check() if hasattr(n, "check") else type(n).__name__ for n in made)
    check("notify", notifiers)

    def ffmpeg():
        import shutil
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise RuntimeError("ffmpeg/ffprobe not on PATH")
        return shutil.which("ffmpeg")
    check("ffmpeg", ffmpeg)

    def font():
        from studio.render.fonts import find_font
        return str(find_font())
    check("font", font)
    return 1 if failed else 0


def cmd_health(args) -> int:
    """Docker healthcheck for long-running services: is this container's heartbeat fresh?"""
    from studio import health
    ok, detail = health.check()
    print(("ok: " if ok else "unhealthy: ") + detail)
    return 0 if ok else 1


def cmd_status(args) -> int:
    conn = _conn(args)
    print("stories:")
    for r in conn.execute("select id, channel, status, stage, topic, note from stories"
                          " order by status = 'active' desc, id desc limit 30"):
        note = f"  [{r['note']}]" if r["note"] and r["status"] != "active" else ""
        print(f"  #{r['id']:<5} {r['channel']:<12} {r['status']:<7} {r['stage'] or '-':<8} {r['topic'][:50]}{note}")
    print("open jobs:")
    for r in conn.execute("select id, story_id, stage, role, status, attempts, run_after, locked_by from jobs"
                          " where status in ('queued', 'running') order by id"):
        where = f" on {r['locked_by']}" if r["locked_by"] else f" after {r['run_after']:%Y-%m-%d %H:%M}"
        print(f"  job {r['id']} story {r['story_id']} {r['stage']}/{r['role']} {r['status']}"
              f" try {r['attempts']}{where}")
    print("failed jobs:")
    for r in conn.execute("select id, story_id, stage, last_error from jobs where status = 'failed'"
                          " order by id desc limit 10"):
        last = (r["last_error"] or "").strip().splitlines()
        print(f"  job {r['id']} story {r['story_id']} {r['stage']}: {last[-1] if last else ''}")
    print("next posts:")
    for r in conn.execute("select p.story_id, p.channel, p.slot_at, p.ref, s.topic from posts p"
                          " join stories s on s.id = p.story_id where p.slot_at > now() - interval '1 day'"
                          " order by p.slot_at limit 15"):
        state = "scheduled" if r["ref"] else "reserved"
        print(f"  {r['slot_at']:%Y-%m-%d %H:%M %Z} {r['channel']:<12} story {r['story_id']} {state}: {r['topic'][:40]}")
    total = conn.execute("select coalesce(sum(usd), 0) as usd from costs").fetchone()["usd"]
    print(f"cost today ${pipeline.cost_today(conn):.4f}, total ${float(total):.4f}")
    return 0


def cmd_channel(args) -> int:
    from studio.orchestrator import sync_channels
    settings = _settings(args)
    if args.action == "templates":
        for name in config.list_templates(settings):
            print(f"  {name}")
        return 0
    if args.action == "new":
        if not args.slug or not args.template:
            print("usage: studio channel new <slug> --from <template>   (templates: studio channel templates)")
            return 1
        dest = config.new_channel(settings, args.slug, args.template, args.dir)
        print(f"created {dest} from template {args.template} (off).\n"
              f"Edit its channel.yaml, prompts and topics.txt, restart the stack, then: studio channel on {args.slug}")
        return 0
    channels = config.load_channels(settings)
    conn = db.connect(settings)
    sync_channels(conn, channels)
    if args.action == "list":
        for r in conn.execute("select slug, enabled from channels order by slug"):
            where = "" if r["slug"] in channels else "  (not in config)"
            print(f"  {r['slug']:<16} {'on' if r['enabled'] else 'off'}{where}")
        return 0
    if not args.slug or args.slug not in channels:
        print(f"unknown channel: {args.slug}")
        return 1
    conn.execute("update channels set enabled = %s, updated_at = now() where slug = %s",
                 (args.action == "on", args.slug))
    print(f"{args.slug}: {args.action}")
    return 0


def cmd_story_add(args) -> int:
    from studio.orchestrator import sync_channels
    settings = _settings(args)
    channels = config.load_channels(settings)
    if args.channel not in channels:
        print(f"unknown channel: {args.channel}")
        return 1
    conn = db.connect(settings)
    sync_channels(conn, channels)
    story_id = pipeline.add_story(conn, args.channel, args.topic)
    stage = pipeline.advance(conn, story_id, channels, settings)
    print(f"story {story_id}: next {stage}")
    return 0


def cmd_orchestrator(args) -> int:
    from studio.orchestrator import run_orchestrator
    settings = _settings(args)
    run_orchestrator(db.connect(settings), settings, config.load_channels(settings), once=args.once)
    return 0


def cmd_worker(args) -> int:
    from studio.worker import run_worker
    os.environ["STUDIO_CONFIG"] = args.config
    ran = run_worker(args.role, once=args.once)
    if args.once and not ran:
        print("no job")
    return 0


def cmd_run_once(args) -> int:
    from studio.worker import drive_story
    settings = _settings(args)
    channels = config.load_channels(settings)
    if args.channel not in channels:
        print(f"unknown channel: {args.channel}")
        return 1
    story = drive_story(db.connect(settings), settings, channels, args.channel, args.topic)
    print(f"story {story['id']}: {story['status']} ({story['note']})")
    return 0 if story["status"] == "done" else 1


def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"),
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    p = argparse.ArgumentParser(prog="studio")
    p.add_argument("--config", default=os.environ.get("STUDIO_CONFIG", "studio.yaml"))
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("migrate").set_defaults(fn=cmd_migrate)
    sub.add_parser("doctor").set_defaults(fn=cmd_doctor)
    sub.add_parser("status").set_defaults(fn=cmd_status)
    sub.add_parser("health").set_defaults(fn=cmd_health)
    ch = sub.add_parser("channel")
    ch.add_argument("action", choices=["list", "on", "off", "new", "templates"])
    ch.add_argument("slug", nargs="?")
    ch.add_argument("--from", dest="template", help="template for `new` (see `channel templates`)")
    ch.add_argument("--dir", help="channels folder for `new` (default: channels_dir from studio.yaml)")
    ch.set_defaults(fn=cmd_channel)
    st = sub.add_parser("story")
    st_sub = st.add_subparsers(dest="story_cmd", required=True)
    add = st_sub.add_parser("add")
    add.add_argument("channel")
    add.add_argument("topic")
    add.set_defaults(fn=cmd_story_add)
    orc = sub.add_parser("orchestrator")
    orc.add_argument("--once", action="store_true")
    orc.set_defaults(fn=cmd_orchestrator)
    wk = sub.add_parser("worker")
    wk.add_argument("--role", required=True, choices=list(config.WORKER_ROLES))
    wk.add_argument("--once", action="store_true")
    wk.set_defaults(fn=cmd_worker)
    ro = sub.add_parser("run-once")
    ro.add_argument("channel")
    ro.add_argument("topic")
    ro.set_defaults(fn=cmd_run_once)
    args = p.parse_args(argv)
    try:
        return args.fn(args)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
