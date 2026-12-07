"""`studio` command line. Run it on the host through ./studio.sh (docs/cli.md).

Every command takes --json: stdout then gets exactly one JSON object ({"ok": true, ...} or
{"ok": false, "error": ..., "hint": ...}); logs go to stderr. Commands are split over
cli_setup (init, auth, host verbs), cli_channels (channel, looks, topics, preview, export),
cli_ops (status, doctor, publish) and cli_help.
"""
from __future__ import annotations

import logging
import os
import sys

from studio import cli_channels, cli_help, cli_ops, cli_posts, cli_setup, config
from studio import cli_floor
from studio import cli_notify
from studio import cli_idea
from studio import cli_accounts
from studio import cli_tunnel
from studio import cli_users
from studio import cli_analytics
from studio.cli_common import CliError, Out, Parser
from studio.contracts import ProviderError

log = logging.getLogger("studio.cli")


def _settings(args):
    return config.load_settings(args.config)


def _format(channel, fmt):
    """The format a story of this channel gets: --format, else the channel's first (None without formats:)."""
    formats = channel.get("formats") or {}
    if fmt and fmt not in formats:
        raise CliError(f"channel {channel['slug']} has no {fmt} format",
                       f"formats: {', '.join(formats) or 'none (drop --format)'}")
    return fmt or (next(iter(formats)) if formats else None)


def cmd_migrate(args, out: Out) -> int:
    from studio import db
    applied = db.migrate(db.connect(_settings(args)))
    out.set(applied=applied)
    out.say("applied: " + ", ".join(applied) if applied else "up to date")
    return 0


def cmd_health(args, out: Out) -> int:
    """Docker healthcheck for long-running services: is this container's heartbeat fresh?"""
    from studio import health
    ok, detail = health.check()
    out.set(healthy=ok, detail=detail)
    out.say(("ok: " if ok else "unhealthy: ") + detail)
    if not ok:
        out.set(error=f"unhealthy: {detail}")
    return 0 if ok else 1


def cmd_story_add(args, out: Out) -> int:
    from studio import db, pipeline
    from studio.orchestrator import sync_channels
    settings = _settings(args)
    channels = config.load_channels(settings)
    if args.channel not in channels:
        raise CliError(f"unknown channel: {args.channel}", "see ./studio.sh channel list")
    conn = db.connect(settings)
    sync_channels(conn, channels)
    fmt = _format(channels[args.channel], args.format)
    story_id = pipeline.add_story(conn, args.channel, args.topic, format=fmt)
    stage = pipeline.advance(conn, story_id, channels, settings)
    out.set(story_id=story_id, next=stage)
    out.say(f"story {story_id}: next {stage}")
    return 0


def cmd_orchestrator(args, out: Out) -> int:
    from studio import db
    from studio.orchestrator import run_orchestrator
    settings = _settings(args)
    run_orchestrator(db.connect(settings), settings, config.load_channels(settings), once=args.once)
    return 0


def cmd_worker(args, out: Out) -> int:
    from studio.worker import run_worker
    os.environ["STUDIO_CONFIG"] = args.config
    ran = run_worker(args.role, once=args.once)
    out.set(ran=bool(ran))
    if args.once and not ran:
        out.say("no job")
    return 0


def cmd_run_once(args, out: Out) -> int:
    from studio import db
    from studio.worker import drive_story
    settings = _settings(args)
    channels = config.load_channels(settings)
    if args.channel not in channels:
        raise CliError(f"unknown channel: {args.channel}", "see ./studio.sh channel list")
    fmt = _format(channels[args.channel], args.format)
    story = drive_story(db.connect(settings), settings, channels, args.channel, args.topic, format=fmt)
    out.set(story_id=story["id"], status=story["status"], note=story["note"])
    out.say(f"story {story['id']}: {story['status']} ({story['note']})")
    if story["status"] != "done":
        out.set(error=f"story {story['id']} ended {story['status']}", hint="./studio.sh status")
        return 1
    return 0


def cmd_dashboard(args, out: Out) -> int:
    from studio.dashboard.server import serve
    serve(_settings(args), host=args.host, port=args.port)
    return 0


def _leaf(sub, name: str, fn, summary: str, description: str = ""):
    p = sub.add_parser(name, help=summary, description=description or None)
    p.add_argument("--json", action="store_true", help="print one JSON object on stdout")
    p.set_defaults(fn=fn)
    return p


def build_parser() -> Parser:
    p = Parser(prog="studio", description="Turn topics into narrated videos. Run commands as ./studio.sh <command>.")
    p.add_argument("--config", default=None, help="settings file (default: $STUDIO_CONFIG or studio.yaml)")
    sub = p.add_subparsers(dest="cmd", required=True, metavar="<command>")
    cli_setup.add_parsers(sub, _leaf)
    cli_channels.add_parsers(sub, _leaf)
    cli_ops.add_parsers(sub, _leaf)
    cli_posts.add_parsers(sub, _leaf)
    cli_notify.add_parsers(sub, _leaf)
    cli_idea.add_parsers(sub, _leaf)
    cli_accounts.add_parsers(sub, _leaf)
    cli_tunnel.add_parsers(sub, _leaf)
    cli_users.add_parsers(sub, _leaf)
    cli_analytics.add_parsers(sub, _leaf)

    _leaf(sub, "migrate", cmd_migrate, "Apply database migrations", "Run by the stack's migrate service.")
    _leaf(sub, "health", cmd_health, "Container healthcheck (heartbeat fresh?)", "Used by compose.")
    st = sub.add_parser("story", help="Stories")
    st_sub = st.add_subparsers(dest="story_cmd", required=True, metavar="{add}")
    add = _leaf(st_sub, "add", cmd_story_add, "Start a story on a topic now",
                "Adds the story and queues its first stage for the workers.")
    add.add_argument("channel", help="channel")
    add.add_argument("topic", help="topic text")
    add.add_argument("--format", choices=list(cli_channels.FORMATS), help="format (default: the channel's first)")
    orc = _leaf(sub, "orchestrator", cmd_orchestrator, "Run the orchestrator loop (a stack service)",
                "Reclaims lost jobs, keeps channels busy, guards the budget.")
    orc.add_argument("--once", action="store_true", help="one tick, then exit")
    wk = _leaf(sub, "worker", cmd_worker, "Run a worker for one role (a stack service)", "Claims and runs jobs.")
    wk.add_argument("--role", required=True, choices=list(config.WORKER_ROLES), help="job role")
    wk.add_argument("--once", action="store_true", help="at most one job, then exit")
    ro = _leaf(sub, "run-once", cmd_run_once, "Run one story to the end in this process (it may post)",
               "Dev helper; prints `story N: done (...)`. Use `preview` to make a video without posting.")
    ro.add_argument("channel", help="channel")
    ro.add_argument("topic", help="topic text")
    ro.add_argument("--format", choices=list(cli_channels.FORMATS), help="format (default: the channel's first)")
    dash = _leaf(sub, "dashboard", cmd_dashboard, "Serve the read-only status page (a stack service)",
                 "Every video's status in a browser: up next, in production, ready, scheduled, live.")
    dash.add_argument("--host", default="0.0.0.0", help="address to listen on (default 0.0.0.0, in the container)")
    dash.add_argument("--port", type=int, default=4020, help="port (default 4020)")
    cli_floor.add_parsers(sub, _leaf)       # needs, video, budget, view; story/topics extras
    cli_help.add_parsers(sub, _leaf)
    return p


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), stream=sys.stderr,
                        format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    Parser.want_json = "--json" in argv
    parser = build_parser()
    args = parser.parse_args(argv)
    args.config = args.config or os.environ.get("STUDIO_CONFIG") or "studio.yaml"
    args.root_parser = parser
    out = Out(bool(getattr(args, "json", False)))
    try:
        rc = args.fn(args, out) or 0
    except CliError as exc:
        out.emit(False, str(exc), exc.hint)
        return exc.code
    except (ValueError, FileNotFoundError) as exc:
        out.emit(False, str(exc))
        return 1
    except Exception as exc:  # noqa: BLE001 - one line (and JSON) instead of a traceback
        if args.cmd in ("orchestrator", "worker"):
            raise                           # long-running services: keep the traceback in the logs
        if type(exc).__name__ == "ClaudeNotConnected":     # the fake LLM: say so, with the fix
            out.emit(False, str(exc), exc.hint)
            return 1
        log.debug("command failed", exc_info=True)
        text = str(exc).strip()
        first = text.splitlines()[0] if text else ""
        stack_hint = "is the stack running? ./studio.sh up" if "connect" in text.lower() else ""
        if isinstance(exc, ProviderError):  # written for people (the setup chat shows it as it is)
            out.emit(False, first, exc.hint or stack_hint)
            return 1
        out.emit(False, f"{type(exc).__name__}: {first}", stack_hint or "LOG_LEVEL=DEBUG shows the traceback")
        return 1
    if rc:
        out.emit(False, out.data.pop("error", "") or "failed", out.data.pop("hint", ""))
    else:
        out.emit(True)
    return rc


if __name__ == "__main__":
    sys.exit(main())
