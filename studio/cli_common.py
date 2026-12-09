"""Shared pieces of the `studio` CLI: output (human or --json), errors and the transport table."""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

# How ./studio.sh runs each command (see studio.sh and docs/cli.md). Keys are command paths;
# a group name ("auth") covers all its subcommands. Everything not listed runs in "stack".
#   plain        docker run of the image, repo mounted at /repo; no .env or database needed
#   stack-write  docker compose run as your user, channels/ and previews/ writable
#   stack        docker compose run --rm orchestrator (the running stack's environment)
#   host         implemented by studio.sh itself, on the host
TRANSPORTS = {
    "init": "plain", "auth": "plain", "help": "plain", "looks": "plain",
    "channel create": "plain", "channel new": "plain", "channel templates": "plain",
    "channel show": "plain", "channel telling": "plain", "topics add": "plain", "topics list": "plain",
    "season show": "plain", "season list": "plain",
    "notify": "plain",
    "topics generate": "stack-write", "topics research": "stack-write", "topics propose": "stack-write",
    "topics sample": "stack-write", "export": "stack-write",
    "voices sample": "stack-write", "voices design": "stack-write", "voices save": "stack",
    "season draft": "stack-write", "season revise": "stack-write", "season approve": "stack-write",
    "up": "host", "down": "host", "detect": "host", "report": "host",
    "channel ending": "plain", "channel slots": "plain", "channel look": "plain", "channel edit": "plain", "channel prompt": "plain", "channel posting": "plain",
    "channel website": "stack-write", "channel parse": "stack-write", "idea": "stack-write",
    "skills": "host", "channel skill-check": "host", "auth claude-code": "host", "auth codex": "host",
    "budget set": "plain", "tunnel": "plain", "analytics access": "plain",
    "tunnel auto": "host", "tunnel start": "host", "tunnel stop": "host", "tunnel dashboard": "host", "users": "stack", "connect": "host",
}


def transport(command: str) -> str:
    parts = command.split()
    for n in range(len(parts), 0, -1):
        t = TRANSPORTS.get(" ".join(parts[:n]))
        if t:
            return t
    return "stack"


class CliError(Exception):
    def __init__(self, message: str, hint: str = "", code: int = 1):
        super().__init__(message)
        self.hint, self.code = hint, code


class Out:
    """Human text goes to stdout as it happens; with --json, stdout gets one object at the end."""

    def __init__(self, as_json: bool):
        self.json = as_json
        self.data: dict[str, Any] = {}
        self.warnings: list[str] = []

    def say(self, text: str = "") -> None:
        if not self.json:
            print(text, flush=True)

    def warn(self, text: str) -> None:
        self.warnings.append(text)
        if not self.json:
            print(f"warning: {text}", file=sys.stderr, flush=True)

    def set(self, **kw: Any) -> None:
        self.data.update(kw)

    def emit(self, ok: bool, error: str = "", hint: str = "") -> None:
        if not self.json:
            if error:
                print(f"error: {error}", file=sys.stderr)
                if hint:
                    print(f"hint: {hint}", file=sys.stderr)
            return
        body: dict[str, Any] = {"ok": ok}
        if not ok:
            body["error"] = error or self.data.pop("error", "") or "failed"
            body["hint"] = hint or self.data.pop("hint", "")
        body.update({k: v for k, v in self.data.items() if k not in body})
        if self.warnings:
            body["warnings"] = self.warnings
        print(json.dumps(body, default=str, indent=None), flush=True)


class Parser(argparse.ArgumentParser):
    """argparse that answers with a JSON error object when --json was asked for."""
    want_json = False

    def error(self, message: str):  # noqa: D401 - argparse API
        if Parser.want_json:
            print(json.dumps({"ok": False, "error": f"{self.prog}: {message}",
                              "hint": f"{self.prog} --help"}), flush=True)
            sys.exit(2)
        super().error(message)


def env_path(args) -> Path:
    return Path(getattr(args, "env_file", None) or ".env")


def rel(p: Path | str) -> str:
    """A path relative to the working directory when it is inside it (host-relative under /repo)."""
    p = Path(p)
    try:
        return str(p.resolve().relative_to(Path.cwd().resolve()))
    except ValueError:
        return str(p)
