"""`studio channel parse`, `idea refine` and `idea chat`: Claude helps put a channel idea into words.

Each is one call to the configured LLM (studio/ideas.py); nothing is written.
"""
from __future__ import annotations

from studio import config, ideas
from studio.cli_common import CliError, Out


def _settings(args):
    return config.load_settings(args.config)


def cmd_channel_parse(args, out: Out) -> int:
    try:
        data = ideas.parse(_settings(args), args.text)
    except ValueError as e:
        raise CliError(str(e), "say what the channel is about and who it is for") from None
    out.set(**data)
    out.say(f"I read it as: {data['read_as']}")
    for k in ("niche", "audience", "tone", "avoid", "language"):
        out.say(f"  {k:<9} {data[k] or '-'}")
    return 0


def cmd_idea(args, out: Out) -> int:
    settings = _settings(args)
    if args.idea_cmd == "refine":
        try:
            text = ideas.refine(settings, args.text, args.style)
        except ValueError as e:
            raise CliError(str(e)) from None
        out.set(text=text, style=args.style)
        out.say(text)
        return 0
    try:
        res = ideas.chat(settings, args.turns, language=args.language)
    except ValueError as e:
        raise CliError(str(e), 'e.g. --turns \'[{"role": "user", "text": "true crime for teens"}]\'') from None
    out.set(**res)
    out.say(res["reply"])
    for s in res["suggestions"]:
        out.say(f"  - {s}")
    if res["draft"]:
        out.say("")
        out.say(f"draft: {res['draft']}")
    return 0


def add_parsers(sub, leaf) -> None:
    ip = sub.add_parser("idea", help="Claude helps put a channel idea into words")
    isub = ip.add_subparsers(dest="idea_cmd", required=True, metavar="{refine,chat}")
    p = leaf(isub, "refine", cmd_idea, "Rewrite a channel idea: clearer, shorter, punchier, more detail or spelling",
             'One Claude call; nothing is written. --json: {"text"}.')
    p.add_argument("--text", required=True, help="the idea as written")
    p.add_argument("--style", required=True, choices=list(ideas.STYLES), help="how to rewrite it")
    p = leaf(isub, "chat", cmd_idea, "Work out a channel idea with Claude, one question at a time",
             "Stateless: send every turn so far as JSON, the last one the user's. Claude asks one question, "
             "or proposes a description in `draft` (null until it does). "
             '--json: {"reply", "draft", "suggestions"} (suggestions: up to 4 short answers to the question).')
    p.add_argument("--language", help="the narrator's language when it is already chosen: `draft` is written in it")
    p.add_argument("--turns", required=True, help='JSON list of {"role": "user"|"claude", "text": "..."}')
