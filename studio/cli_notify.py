"""`studio notify ...`: Telegram link by QR / deep link, which messages are sent, status, test.

Runs with the repo's .env and studio.yaml and the network; no database (transport "plain").
The bot token is set with `./studio.sh auth telegram` and never printed.
"""
from __future__ import annotations

from typing import Any

from studio import notify, telegram_link
from studio.cli_common import CliError, Out, env_path
from studio.contracts import ProviderError

APPLY = "./studio.sh up applies it to a running stack"


def _link_error(e: telegram_link.LinkError) -> CliError:
    return CliError(str(e), e.hint)


def _events_view(config_path: str) -> dict[str, bool]:
    return notify.switches(notify.read_events(config_path))


def cmd_notify_link(args, out: Out) -> int:
    path = env_path(args)
    if not path.is_file():
        raise CliError(f"no {path} yet", "run ./studio.sh init first")
    if args.start == args.wait:
        raise CliError("say --start (make a link) or --wait (wait for its Start)",
                       "./studio.sh notify telegram link --start, then --wait")
    try:
        if args.start:
            res = telegram_link.start_link(path)
            out.set(**res)
            out.say(f"Open this link on your phone and press Start (works for 15 minutes):\n  {res['url']}")
            out.say("then run: ./studio.sh notify telegram link --wait")
            return 0
        out.say("waiting for Start in Telegram…")
        res = telegram_link.wait_link(path, timeout=args.timeout)
    except telegram_link.LinkError as e:
        raise _link_error(e) from None
    out.set(**res, next=APPLY)
    chat = res["chat"]
    out.say(f"linked to {chat.get('name') or chat.get('username') or 'your chat'}; {APPLY}")
    return 0


def cmd_notify_unlink(args, out: Out) -> int:
    out.set(**telegram_link.unlink(env_path(args)), next=APPLY)
    out.say(f"Telegram unlinked (the bot token is kept; link again with --start); {APPLY}")
    return 0


def _onoff(v: str | None) -> bool | None:
    return None if v is None else v == "on"


def cmd_notify_events(args, out: Out) -> int:
    try:
        current = notify.read_events(args.config)
    except ValueError as e:
        raise CliError(str(e), f"fix notify.events in {args.config}") from None
    want = {name: _onoff(getattr(args, name)) for name in notify.SWITCHES}
    changed = False
    if any(v is not None for v in want.values()):
        events = [ev for sw, ev in notify.SWITCHES.items()
                  if (want[sw] if want[sw] is not None else ev in current)]
        changed = notify.write_events(args.config, events)
        current = events
    view = notify.switches(current)
    out.set(events=view, changed=changed)
    labels = {"made": "🎬 video made", "posted": "✅ video posted", "problem": "⚠️ needs you"}
    for k, v in view.items():
        out.say(f"  {labels[k]:<16} {'on' if v else 'off'}")
    return 0


def cmd_notify_status(args, out: Out) -> int:
    tg = telegram_link.status(env_path(args), live=not args.offline)
    try:
        events = _events_view(args.config)
    except (OSError, ValueError) as e:
        events = None
        out.warn(f"notify.events: {e}")
    out.set(telegram=tg, events=events)
    if not tg["token"]:
        out.say("Telegram: no bot yet (make one with @BotFather, then ./studio.sh auth telegram)")
    elif tg["linked"]:
        chat = tg.get("chat") or {}
        out.say(f"Telegram: linked, bot @{tg.get('bot') or '?'} → {chat.get('name') or chat.get('id')}")
    else:
        out.say(f"Telegram: not linked{' (' + tg['error'] + ')' if tg.get('error') else ''}; "
                "./studio.sh notify telegram link --start")
    if events:
        out.say("messages: " + ", ".join(f"{k} {'on' if v else 'off'}" for k, v in events.items()))
    return 0


def cmd_notify_test(args, out: Out) -> int:
    path = env_path(args)
    tg = telegram_link.status(path, live=False)
    if not tg["token"]:
        raise CliError("no Telegram bot yet", "make one with @BotFather, then ./studio.sh auth telegram")
    if not tg["linked"]:
        raise CliError("Telegram is not linked", "./studio.sh notify telegram link --start")
    try:
        events = notify.read_events(args.config)
    except (OSError, ValueError):
        events = list(notify.EVENTS)
    kinds = {"produced": "🎬 a video is made", "posted": "✅ a video is posted", "problem": "⚠️ something needs you"}
    lines = [kinds[e] for e in notify.EVENTS if e in events]
    text = ("Test from reel-studio. You'll get a message here when:\n" + "\n".join(lines)) if lines else \
        "Test from reel-studio. All messages are off (./studio.sh notify events)."
    bot = telegram_link._bot(path)
    try:
        bot.send(text=text)
    except ProviderError as e:
        if getattr(e, "blocked", False):
            raise CliError("the bot is blocked in Telegram", "unblock it, or link again: "
                           "./studio.sh notify telegram link --start") from None
        raise CliError(str(e), "./studio.sh notify status") from None
    out.set(sent=True)
    out.say("sent; check Telegram")
    return 0


def add_parsers(sub, leaf) -> None:
    no = sub.add_parser("notify", help="Messages on Telegram: link, which ones, status, test")
    nsub = no.add_subparsers(dest="notify_cmd", required=True, metavar="{telegram,events,status,test}")

    def envf(p) -> Any:
        p.add_argument("--env-file", default=".env", help="the .env file to read and update")
        return p

    tg = nsub.add_parser("telegram", help="Link or unlink your Telegram bot")
    tsub = tg.add_subparsers(dest="telegram_cmd", required=True, metavar="{link,unlink}")
    p = envf(leaf(tsub, "link", cmd_notify_link, "Link Telegram: a one-time link / QR, then wait for Start",
                  "--start makes a link (and QR SVG) that works for 15 minutes; --wait waits for its "
                  "Start and saves your chat. Needs the bot token first: ./studio.sh auth telegram. "
                  "--json: --start {url, qr_svg, bot, expires_at}; --wait {linked, chat}."))
    p.add_argument("--start", action="store_true", help="make a new one-time link")
    p.add_argument("--wait", action="store_true", help="wait for Start on the link")
    p.add_argument("--timeout", type=float, default=600, help="seconds to wait with --wait (default 600)")
    envf(leaf(tsub, "unlink", cmd_notify_unlink, "Stop messages to your chat (the bot token is kept)",
              "--json: {linked: false}."))
    p = leaf(nsub, "events", cmd_notify_events, "Which messages are sent: made, posted, problem",
             "Without flags it shows them. Saved as notify.events in studio.yaml. "
             "--json: {events: {made, posted, problem}}.")
    for name, what in (("made", "🎬 a video is made (sent as the video)"),
                       ("posted", "✅ a video is posted"), ("problem", "⚠️ something needs you")):
        p.add_argument(f"--{name}", choices=("on", "off"), help=what)
    p = envf(leaf(nsub, "status", cmd_notify_status, "Is Telegram linked, to which bot and chat; which messages",
                  "Never prints the token. --json: {telegram: {linked, chat, bot}, events}."))
    p.add_argument("--offline", action="store_true", help="don't ask Telegram (no blocked check)")
    envf(leaf(nsub, "test", cmd_notify_test, "Send a test message to the linked chat", "--json: {sent: true}."))
