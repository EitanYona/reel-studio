"""`studio analytics ...`: how the posted videos and connected accounts are doing.

Read from the accounts reel-studio posts to itself (Direct Connect), every hour by the orchestrator,
or now with `analytics collect`. Runs in the stack (database and token store).
"""
from __future__ import annotations

from typing import Any

from studio import analytics, config
from studio.cli_common import CliError, Out


def _ctx(args):
    from studio import db
    settings = config.load_settings(args.config)
    return db.connect(settings), settings


def _n(v: Any) -> str:
    return "-" if v is None else f"{v:,}"


def cmd_analytics_collect(args, out: Out) -> int:
    from studio.connect.store import TokenStoreError
    conn, _ = _ctx(args)
    try:
        res = analytics.collect(conn, account=args.account)
    except TokenStoreError as e:
        raise CliError(str(e), "./studio.sh auth youtube-app creates ACCOUNTS_KEY; then ./studio.sh up") from None
    out.set(**res)
    for a in res["accounts"]:
        line = f"#{a['id']} {a['platform']} {a['handle']}: "
        line += f"{a['posts']} posts read" if a.get("ok") else f"not read ({a.get('error')})"
        if a.get("missing"):
            line += f"; reconnect with {a['missing']['scope']} for {a['missing']['unlocks']}"
        out.say(line)
    if not res["accounts"]:
        out.say("no connected accounts: ./studio.sh account connect youtube --channel <slug>")
    return 0


def cmd_analytics_show(args, out: Out) -> int:
    conn, settings = _ctx(args)
    if args.post:
        res = analytics.post_stats(conn, args.post)
        out.set(**res)
        for p in res["platforms"]:
            out.say(f"{p['platform']:<10} views {_n(p['views'])}  likes {_n(p['likes'])}  "
                    f"comments {_n(p['comments'])}  (typical {_n(p['typical_views'])})")
        return 0
    channels = config.load_channels(settings)
    if args.channel and args.channel not in channels:
        raise CliError(f"no channel {args.channel!r}", "./studio.sh status --json lists them")
    res = analytics.overview(conn, channels, days=args.days, channel=args.channel, platform=args.platform)
    out.set(**res)
    t = res["totals"]
    out.say(f"last {args.days} days: {t['videos']} videos, {_n(t['views'])} views, {_n(t['likes'])} likes, "
            f"{_n(t['comments'])} comments")
    for v in res["videos"][:args.limit]:
        out.say(f"  post {v['post_id']:<5} {_n(v['views']):>9} views  {v['channel']}: {v['title'][:60]}")
    for a in res["accounts"]:
        if a["missing"]:
            out.say(f"  {a['platform']} {a['handle']}: reconnect with {a['missing']['scope']} "
                    f"to see {a['missing']['unlocks']}")
    return 0


PERMS = {"meta": "instagram_manage_insights, read_insights", "tiktok": "video.list, user.info.stats"}


def cmd_analytics_access(args, out: Out) -> int:
    """Whether the Meta or TikTok sign-in asks for the analytics permissions. Turn it on only after adding
    them to that developer app: both platforms refuse the whole sign-in for a permission the app lacks."""
    from pathlib import Path
    from studio import envfile
    from studio.connect import ANALYTICS_KEYS, analytics_on
    path = Path(args.env_file)
    env = envfile.read(path) if path.exists() else {}
    key = ANALYTICS_KEYS[args.app]
    if args.on or args.off:
        envfile.set_keys(path, {key: "1" if args.on else "0"})
        env[key] = "1" if args.on else "0"
    on = analytics_on(args.app, env)
    out.set(app=args.app, on=on, permissions=PERMS[args.app].split(", "),
            changed=bool(args.on or args.off))
    out.say(f"{args.app}: analytics permissions {'asked' if on else 'not asked'} at sign-in ({PERMS[args.app]})")
    if args.on or args.off:
        out.say("restart so the stack reads it: ./studio.sh up; then reconnect each account in its channel's Connections")
    elif not on:
        out.say(f"add {PERMS[args.app]} to your {args.app} app first (docs/providers/direct.md), then: "
                f"./studio.sh analytics access {args.app} --on")
    return 0


def add_parsers(sub, leaf) -> None:
    an = sub.add_parser("analytics", help="Views, likes and followers from the connected accounts")
    asub = an.add_subparsers(dest="analytics_cmd", required=True, metavar="{collect,show,access}")
    p = leaf(asub, "collect", cmd_analytics_collect, "Read every connected account and its live posts now",
             "Saves today's reading (the orchestrator does this every hour by itself). --json: "
             "{accounts: [{id, platform, handle, ok, posts, error?, missing?: {scope, unlocks}}], posts}")
    p.add_argument("--account", type=int, help="only this account id (./studio.sh account list)")
    p = leaf(asub, "show", cmd_analytics_show, "Totals, every video and every account, from the saved readings",
             "--json: {totals, daily, by_channel, by_platform, videos, accounts, last_run}; with --post: "
             "{post_id, platforms: [{platform, views, likes, comments, typical_views, history}]}")
    p.add_argument("--days", type=int, default=30, help="videos posted in the last N days (default 30)")
    p.add_argument("--channel", help="only this channel")
    p.add_argument("--platform", choices=("youtube", "instagram", "facebook", "tiktok"), help="only this platform")
    p.add_argument("--post", type=int, help="one post's numbers per platform and per day")
    p.add_argument("--limit", type=int, default=20, help="videos listed in the text output")
    p = leaf(asub, "access", cmd_analytics_access, "Ask Meta or TikTok for the analytics permissions at sign-in",
             "Off by default: Facebook and TikTok refuse the whole sign-in if the app lacks a permission, so add "
             "them to the app first (docs/providers/direct.md), turn it on, restart, reconnect. YouTube always asks. "
             "--json: {app, on, permissions, changed}")
    p.add_argument("app", choices=("meta", "tiktok"))
    g = p.add_mutually_exclusive_group()
    g.add_argument("--on", action="store_true", help="ask for them from now on")
    g.add_argument("--off", action="store_true", help="stop asking")
    p.add_argument("--env-file", default=".env", help="the .env file to update")
