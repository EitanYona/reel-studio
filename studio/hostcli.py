"""The `studio` commands ./studio.sh runs on the host itself (stdlib only, Python 3.9+), because they
need this computer: its ~/.claude/skills, its folders and git, its Docker, its own `claude` login.

    python3 -m studio.hostcli skills list [--all] [--json]
    python3 -m studio.hostcli channel skill-check SRC [--format shorts|long|series] [--json]
    python3 -m studio.hostcli auth claude-code [--json]
    python3 -m studio.hostcli auth codex [--json]
    python3 -m studio.hostcli auth claude --create [--env-file .env] [--json]   (studio.claudetoken)
    python3 -m studio.hostcli tunnel auto|start|stop|dashboard ... [--json]     (studio.tunnelhost)
    python3 -m studio.hostcli connect check meta|youtube|tiktok [--json]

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
    args_in = sys.argv[1:] if argv is None else argv
    if args_in[:1] == ["report"]:
        from studio import report
        return report.main(args_in[1:])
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
    au.add_parser("codex").add_argument("--json", action="store_true")
    a = au.add_parser("claude")                 # only --create runs here; a pasted token goes to the container
    a.add_argument("--create", action="store_true", required=True)
    a.add_argument("--env-file", default=".env")
    a.add_argument("--json", action="store_true")
    tu = sub.add_parser("tunnel").add_subparsers(dest="cmd", required=True)
    a = tu.add_parser("auto")
    a.add_argument("--tool", required=True, choices=("cloudflare", "ngrok"))
    a.add_argument("--hostname", default="", help="Cloudflare: a subdomain on your domain")
    a.add_argument("--domain", default="", help="ngrok: your free static domain")
    a.add_argument("--no-install", action="store_true", help="don't install the tool with Homebrew")
    a.add_argument("--no-dashboard", action="store_true", help="Cloudflare: sign-in callbacks only, no dashboard")
    a.add_argument("--json", action="store_true")
    for name in ("start", "stop"):
        tu.add_parser(name).add_argument("--json", action="store_true")
    a = tu.add_parser("dashboard")
    a.add_argument("--off", action="store_true", help="take the dashboard off the address")
    a.add_argument("--json", action="store_true")
    co = sub.add_parser("connect").add_subparsers(dest="cmd", required=True)
    a = co.add_parser("check")
    a.add_argument("app", choices=("meta", "youtube", "tiktok"))
    a.add_argument("--json", action="store_true")
    args = p.parse_args(argv)
    if args.group in ("tunnel", "connect"):
        return _tunnel(args)
    try:
        if args.group == "skills":
            data = skills_list(args.all)
        elif args.group == "channel":
            data = skill_check(args.source, args.format)
        elif args.cmd == "claude":
            from studio import claudetoken
            data = claudetoken.create(args.env_file)
        elif args.cmd == "codex":
            from studio import claudehost
            data = claudehost.check_codex()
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
        if args.group == "auth" and args.cmd == "claude":
            print("saved the Claude token in .env (the agent workers and every Claude job use it)", file=sys.stderr)
        else:
            _say(args.cmd if args.group != "auth" else "claude-code", data)
    return 0


def _tunnel(args) -> int:
    from studio import tunnelhost as T
    try:
        if args.group == "connect":
            data = T.connect_check(args.app)
        elif args.cmd == "auto":
            data = T.auto(args.tool, args.hostname, args.domain, install=not args.no_install, dashboard=not args.no_dashboard)
        elif args.cmd == "dashboard":
            data = T.dashboard(off=args.off)
        else:
            data = T.start() if args.cmd == "start" else T.stop()
    except ValueError as e:
        hint = getattr(e, "hint", "")
        print(json.dumps({"ok": False, "error": str(e), "hint": hint}) if args.json
              else f"error: {e}" + (f"\nhint: {hint}" if hint else ""), file=sys.stdout if args.json else sys.stderr)
        return 1
    if args.group == "connect" and not data["ready"]:
        bad = next(c for c in data["checks"] if not c["ok"])
        data = {"ok": False, "error": f"{bad['name']}: {bad['detail']}", "hint": bad["fix"], **data}
    if args.json:
        print(json.dumps({"ok": True, **data} if "ok" not in data else data, default=str))
    elif args.group == "connect":
        for c in data["checks"]:
            mark = "OK  " if c["ok"] and not c.get("warning") else ("WARN" if c["ok"] else "FAIL")
            print(f"{mark} {c['name']:<28} {c['detail']}")
            if c["fix"]:
                print(f"     fix: {c['fix']}")
        if data.get("redirect_uri"):
            print(f"redirect URI to register: {data['redirect_uri']}")
        print(f"next: {data['next']}")
    else:
        for k in ("url", "detail", "note", "next"):
            if data.get(k):
                print(f"{k}: {data[k]}")
        if "stopped" in data:
            print("tunnel stopped" if data["stopped"] else "no tunnel was running")
    return 0 if data.get("ok", True) else 1


if __name__ == "__main__":
    sys.exit(main())
