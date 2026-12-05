"""The `studio` commands ./studio.sh runs on the host itself (stdlib only, Python 3.9+), because they
need this computer: its ~/.claude/skills, its folders and git, its Docker, its own `claude` login.

    python3 -m studio.hostcli skills list [--all] [--json]
    python3 -m studio.hostcli channel skill-check SRC [--format shorts|long|series] [--json]
    python3 -m studio.hostcli auth claude-code [--json]

Output matches `studio <command>`: with --json one object, {"ok": true, ...} or
{"ok": false, "error": ..., "hint": ...} (exit 1).
"""
from __future__ import annotations

import argparse
import json
import sys
from typing import Any


def skills_list(all_skills: bool = False) -> dict[str, Any]:
    from studio import skills
    return {"skills": skills.list_local(video_only=not all_skills)}


def skill_check(source: str, fmt: str = "shorts") -> dict[str, Any]:
    from studio import skills
    return skills.check(source, fmt)


def claude_code() -> dict[str, Any]:
    from studio import claudehost
    return claudehost.check()


def _say(cmd: str, data: dict[str, Any]) -> None:
    if cmd == "skills":
        for s in data["skills"]:
            print(f"  {s['name']:<24} {s['description'][:70]}")
            print(f"  {'':<24} {s['path']}")
        if not data["skills"]:
            print("no video skills in ~/.claude/skills (--all lists every skill)")
    elif cmd == "skill-check":
        for c in data["checks"]:
            mark = "OK  " if c["ok"] else ("FAIL" if c["required"] else "NOTE")
            print(f"{mark} {c['name']:<15} {c['detail']}")
            if not c["ok"] and c.get("fix"):
                print(f"     fix: {c['fix']}")
        print("ready to use" if data["passed"] else "not ready: fix the FAIL lines")
    else:
        print(("signed in: " if data["signed_in"] else "not signed in: ") + data["detail"])
        if data.get("fix"):
            print("next: " + data["fix"])


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="studio (host)")
    sub = p.add_subparsers(dest="group", required=True)
    sk = sub.add_parser("skills").add_subparsers(dest="cmd", required=True)
    a = sk.add_parser("list")
    a.add_argument("--all", action="store_true")
    a.add_argument("--json", action="store_true")
    ch = sub.add_parser("channel").add_subparsers(dest="cmd", required=True)
    a = ch.add_parser("skill-check")
    a.add_argument("source")
    a.add_argument("--format", default="shorts", choices=("shorts", "long", "series"))
    a.add_argument("--json", action="store_true")
    au = sub.add_parser("auth").add_subparsers(dest="cmd", required=True)
    a = au.add_parser("claude-code")
    a.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    try:
        if args.group == "skills":
            data = skills_list(args.all)
        elif args.group == "channel":
            data = skill_check(args.source, args.format)
        else:
            data = claude_code()
    except ValueError as e:
        hint = getattr(e, "hint", "")
        if args.json:
            print(json.dumps({"ok": False, "error": str(e), "hint": hint}))
        else:
            print(f"error: {e}", file=sys.stderr)
            if hint:
                print(f"hint: {hint}", file=sys.stderr)
        return 1
    if args.json:
        print(json.dumps({"ok": True, **data}, default=str))
    else:
        _say(args.cmd if args.group != "auth" else "claude-code", data)
    return 0


if __name__ == "__main__":
    sys.exit(main())
