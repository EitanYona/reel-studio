"""`studio learn ...` (what a channel has learned, its daily tasks) and `studio channel daily`."""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from studio.cli_common import CliError, Out, rel

DOC_NAMES = {"playbook": "playbook.md", "failed": "failed-directions.md", "kit": "kit-notes.md",
             "trends": "trends.md"}


def _ctx(args):
    from studio.cli_channels import _channel, _connect, _settings
    settings = _settings(args)
    ch, channels = _channel(settings, args.channel)
    return settings, ch, channels, _connect


def cmd_learn(args, out: Out) -> int:
    from studio import learning, tasks, topics
    settings, ch, channels, connect = _ctx(args)
    slug = ch["slug"]
    conn = connect(settings)
    if args.learn_cmd == "show":
        names = list(DOC_NAMES.values()) if args.doc == "all" else [DOC_NAMES[args.doc]]
        docs = {}
        for name in names:
            row = learning.doc_info(conn, slug, name)
            docs[name] = {"text": row["body"] if row else "", "updated": row["created_at"] if row else None}
            if args.doc != "all" or row:
                out.say(f"===== {name} ({row['created_at']:%Y-%m-%d %H:%M} UTC)" if row else f"===== {name}: none yet")
                if row:
                    out.say(row["body"].rstrip())
        recent = conn.execute("select id, task, key, status, result, last_error, finished_at from channel_tasks"
                              " where channel = %s order by id desc limit 12", (slug,)).fetchall()
        unused = topics.unused(conn, ch)
        out.set(channel=slug, docs=docs, daily=ch.get("daily") or {}, unused_topics=len(unused),
                tasks=[{**dict(r), "last_error": (r["last_error"] or "")[-300:] or None} for r in recent])
        out.say(f"\n{len(unused)} unused topic(s). Recent tasks:")
        for r in recent:
            out.say(f"  #{r['id']} {r['task']} {r['key']}: {r['status']} {r['result'] or ''}")
        return 0
    if args.learn_cmd == "export":
        dest = Path(args.out or Path(ch["dir"]) / "learning")
        dest.mkdir(parents=True, exist_ok=True)
        written = []
        for name in DOC_NAMES.values():
            body = learning.latest_doc(conn, slug, name)
            if body:
                (dest / name).write_text(body)
                written.append(rel(dest / name))
        out.set(channel=slug, written=written)
        out.say("\n".join(written) or "nothing learned yet")
        return 0
    # run: queue now, on the running workers (a manual key never clashes with a daily one)
    chosen = list(tasks.DAILY) + ["metrics"] if args.task == "all" else [args.task]
    key = "manual-" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    from studio.orchestrator import sync_channels
    sync_channels(conn, channels)
    queued = {t: tasks.add_task(conn, slug, t, key) for t in chosen}
    out.set(channel=slug, key=key, queued=queued)
    out.say(f"queued {', '.join(chosen)} for {slug} ({key}); see ./studio.sh learn show {slug}")
    return 0


def _onoff(value: str | None) -> bool | None:
    return None if value is None else value == "on"


def cmd_channel_daily(args, out: Out) -> int:
    from studio.channelgen import _daily_text, daily_block, replace_daily
    from studio.cli_channels import _channel, _settings
    from studio.config import load_channel
    from studio.tasks import parse_daily
    settings = _settings(args)
    ch, _ = _channel(settings, args.channel)
    file = Path(ch["dir"]) / "channel.yaml"
    daily: dict[str, Any] = {k: v for k, v in (ch.get("daily") or {}).items()}
    if args.at:
        daily["at"] = args.at
    for name, flag in (("learn", args.learn), ("trends", args.trends), ("topics_refill", args.refill)):
        on = _onoff(flag)
        if on is False:
            daily.pop(name, None)
        elif on and name not in daily:
            daily[name] = True
    if args.max_searches is not None or args.no_promote:
        if "trends" not in daily:
            raise CliError("--max-searches/--no-promote need trends on", "add --trends on")
        block = dict(daily["trends"]) if isinstance(daily["trends"], dict) else {}
        if args.max_searches is not None:
            block["max_searches"] = args.max_searches
        if args.no_promote:
            block["promote"] = False
        daily["trends"] = block
    if args.refill_below is not None or args.refill_to is not None:
        if "topics_refill" not in daily:
            raise CliError("--refill-below/--refill-to need the refill on", "add --refill on")
        block = dict(daily["topics_refill"]) if isinstance(daily["topics_refill"], dict) else {}
        if args.refill_below is not None:
            block["below"] = args.refill_below
        if args.refill_to is not None:
            block["to"] = args.refill_to
        daily["topics_refill"] = block
    try:
        clean = parse_daily(daily, "daily")
    except ValueError as e:
        raise CliError(str(e)) from None
    has_task = any(k != "at" for k in clean)
    old = file.read_text()
    text = replace_daily(old, daily_block(clean) if has_task else None)
    if text != old:
        file.write_text(text)
        try:
            load_channel(file)
        except ValueError as e:
            file.write_text(old)
            raise CliError(f"channel.yaml would not load: {e}") from None
    out.set(channel=ch["slug"], daily=clean if has_task else {}, changed=text != old,
            file=rel(file), block=_daily_text(text))
    out.say((_daily_text(text) or "no daily tasks\n").rstrip())
    return 0


def add_parsers(sub, leaf) -> None:
    lr = sub.add_parser("learn", help="What a channel learned from its numbers, and its daily tasks")
    lsub = lr.add_subparsers(dest="learn_cmd", required=True, metavar="{show,export,run}")
    p = leaf(lsub, "show", cmd_learn, "Print a channel's playbook and the other learned notes",
             "playbook.md (rewritten daily by the learner), failed-directions.md, kit-notes.md, trends.md, "
             "the number of unused topics and the latest daily tasks. Needs the database.")
    p.add_argument("channel", help="channel")
    p.add_argument("--doc", choices=["all", *DOC_NAMES], default="all", help="which document (default all)")
    p = leaf(lsub, "export", cmd_learn, "Write the learned notes as files",
             "Writes playbook.md, failed-directions.md, kit-notes.md and trends.md to channels/<slug>/learning/ "
             "(or --out). They are copies: the studio reads its own from the database.")
    p.add_argument("channel", help="channel")
    p.add_argument("--out", help="folder (default channels/<slug>/learning)")
    p = leaf(lsub, "run", cmd_learn, "Queue a channel's daily tasks now",
             "Queues learn, trends, topics_refill and/or metrics for the running workers, outside the daily time.")
    p.add_argument("channel", help="channel")
    p.add_argument("--task", choices=["all", "learn", "trends", "topics_refill", "metrics"], default="all")


def add_daily_parser(channel_sub, leaf) -> None:
    p = leaf(channel_sub, "daily", cmd_channel_daily, "Switch a channel's daily tasks on or off",
             "Edits the daily: block of channel.yaml (other lines are kept): learn rewrites the playbook "
             "from the numbers, trends scouts the week with a few web searches, topics_refill tops up the "
             "topic bank. Runs once a day from --at (the channel's posting time zone). No restart needed.")
    p.add_argument("channel", help="channel")
    p.add_argument("--at", help='local time the day\'s tasks start, e.g. "06:00"')
    p.add_argument("--learn", choices=["on", "off"], help="daily learner")
    p.add_argument("--trends", choices=["on", "off"], help="daily trend scout (needs the claude-code agent)")
    p.add_argument("--max-searches", type=int, help="web searches per trends run (1-10, default 5)")
    p.add_argument("--no-promote", action="store_true", help="trends never moves a topic to the front")
    p.add_argument("--refill", choices=["on", "off"], help="daily topic bank refill")
    p.add_argument("--refill-below", type=int, help="refill when fewer unused topics than this remain")
    p.add_argument("--refill-to", type=int, help="refill up to this many unused topics")
