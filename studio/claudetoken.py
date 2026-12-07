"""Make the Claude token for the agent workers with the user's own `claude setup-token` (host only).

A skill channel runs `claude -p` with tools inside the agent workers, which the Claude bridge can't
do, so the workers need a token of their own (CLAUDE_CODE_OAUTH_TOKEN in .env). Owner decision
2026-12-07: the user signs in to Claude once, at setup, and that is it. So `./studio.sh auth claude
--create` runs the unmodified `claude setup-token` in this terminal (the user approves it in the
browser), picks the token out of its output, checks that it answers, and saves it: no copy and paste.

The token is never shown: what `claude setup-token` prints goes to the terminal with the token
replaced by `sk-ant-oat01-…` (a token
wrapped over lines or coloured may show; it is still picked up). Needs a real terminal (pty); elsewhere it says so and the user pastes
the token with `./studio.sh auth claude` as before.
"""
from __future__ import annotations

import os
import re
import sys
from pathlib import Path
from typing import Callable

TOKEN = re.compile(rb"sk-ant-oat\d\d-[A-Za-z0-9_-]{20,}")
PREFIX = b"sk-ant-oat"
# for the whole transcript: terminal escapes, and a token wrapped over lines inside box borders
ANSI = re.compile(r"\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b\[[0-?]*[ -/]*[@-~]|\x1b[()][A-Z0-9]|\x1b[78=>]")
BORDER = "[\\s\u2502\u2503|]"
SHOWN = b"sk-ant-oat01-\xe2\x80\xa6"          # what the terminal shows instead of the token
MIN_COLS = 400                                 # wide enough that the token never wraps


class Redactor:
    """Feed it what `claude setup-token` prints; it returns what may be shown and keeps the tokens.
    A token split over two reads is held back until it ends, so no part of it is ever shown."""

    def __init__(self) -> None:
        self.pending = b""
        self.tokens: list[str] = []
        self.seen = bytearray()

    def _hold_from(self, buf: bytes) -> int:
        """Where an unfinished token (or the start of one) begins at the end of buf, else len(buf)."""
        m = re.search(rb"sk-ant-oat(\d\d?(-[A-Za-z0-9_-]*)?)?$", buf)
        if m:
            return m.start()
        for n in range(min(len(PREFIX) - 1, len(buf)), 0, -1):
            if PREFIX.startswith(buf[-n:]):
                return len(buf) - n
        return len(buf)

    def _swap(self, buf: bytes) -> bytes:
        def keep(m: re.Match) -> bytes:
            self.tokens.append(m.group(0).decode())
            return SHOWN
        return TOKEN.sub(keep, buf)

    def feed(self, data: bytes) -> bytes:
        self.seen += data
        buf = self.pending + data
        cut = self._hold_from(buf)
        self.pending = buf[cut:]
        return self._swap(buf[:cut])

    def flush(self) -> bytes:
        buf, self.pending = self.pending, b""
        return self._swap(buf)

    def token(self) -> str | None:
        """The token: the last one seen whole, or one joined back from a wrapped, coloured print."""
        joined = from_transcript(bytes(self.seen))
        last = self.tokens[-1] if self.tokens else None
        return joined if joined and (not last or len(joined) > len(last)) else last


def from_transcript(raw: bytes) -> str | None:
    """The last token in a terminal transcript, with escapes stripped and a token wrapped over
    several lines (inside box borders) joined back. Same rule as the old setup.sh had."""
    text = ANSI.sub("", raw.decode("utf-8", "replace")).replace("\r", "")
    lines, found = text.split("\n"), None
    for i, line in enumerate(lines):
        m = re.search(r"(sk-ant-oat\d\d-[A-Za-z0-9_-]+)" + BORDER + "*$", line)
        if not m:
            continue
        tok = m.group(1)
        for nxt in lines[i + 1:]:
            more = re.match("^" + BORDER + "*([A-Za-z0-9_-]+)" + BORDER + "*$", nxt)
            if not more:
                break
            tok += more.group(1)
        found = tok
    return found if found and len(found) >= 60 else None


def child_env() -> dict[str, str]:
    """The user's environment without any Claude or Anthropic key, so setup-token signs in afresh."""
    return {k: v for k, v in os.environ.items()
            if k not in ("CLAUDE_CODE_OAUTH_TOKEN", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN")}


def run_setup_token(exe: str, write: Callable[[bytes], object] | None = None) -> str | None:
    """Run `claude setup-token` in a pty that passes keys and output through (the token hidden).
    Returns the token it printed, or None (cancelled, failed, or no terminal here)."""
    import pty
    import select
    import termios
    import tty
    import struct
    import fcntl

    # stderr: with --json, stdout carries only the one JSON object
    out = write or (lambda b: (sys.stderr.buffer.write(b), sys.stderr.buffer.flush()))
    stdin = sys.stdin.fileno() if sys.stdin is not None and sys.stdin.isatty() else None
    try:
        rows, cols = os.get_terminal_size(sys.stderr.fileno())
    except OSError:
        rows, cols = 40, 120
    pid, fd = pty.fork()
    if pid == 0:                                                  # the child: claude itself
        try:
            os.execve(exe, [exe, "setup-token"], child_env())
        finally:
            os._exit(127)
    fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", rows, max(cols, MIN_COLS), 0, 0))
    red = Redactor()
    saved = termios.tcgetattr(stdin) if stdin is not None else None
    try:
        if stdin is not None:
            tty.setraw(stdin)
        while True:
            ready, _, _ = select.select([fd] + ([stdin] if stdin is not None else []), [], [])
            if fd in ready:
                try:
                    data = os.read(fd, 4096)
                except OSError:                                   # EIO: claude has ended
                    data = b""
                if not data:
                    break
                out(red.feed(data))
            if stdin is not None and stdin in ready:
                data = os.read(stdin, 1024)
                if data:
                    os.write(fd, data)
    finally:
        if saved is not None:
            termios.tcsetattr(stdin, termios.TCSADRAIN, saved)
        out(red.flush())
        try:
            os.close(fd)
        except OSError:
            pass
        os.waitpid(pid, 0)
    return red.token()


class TokenError(ValueError):
    def __init__(self, error: str, hint: str = "") -> None:
        super().__init__(error)
        self.hint = hint


def create(env_file: str | Path = ".env", run: Callable[[str], str | None] | None = None) -> dict:
    """`./studio.sh auth claude --create` (on the host): run the user's own `claude setup-token` in
    this terminal, take the token from what it prints, check that it answers, save it in .env."""
    from studio import claudehost, envfile
    path = Path(env_file)
    if not path.is_file():
        raise TokenError(f"no {path} yet", "run ./studio.sh init first")
    if os.path.exists("/.dockerenv"):
        raise TokenError("this runs on your computer, not in a container", "run ./studio.sh auth claude --create")
    exe = claudehost.binary()
    if not exe:
        raise TokenError("Claude Code is not installed on this computer",
                         "install it (https://claude.com/claude-code), or use an API key: ./studio.sh auth key")
    if run is None and (os.name != "posix" or sys.stdin is None or not sys.stdin.isatty()):
        raise TokenError("making the Claude token needs a terminal",
                         "run ./studio.sh auth claude --create in a terminal, or paste a token from"
                         " `claude setup-token` into ./studio.sh auth claude")
    sys.stderr.write("\nSign in to Claude in the browser (one approval). reel-studio saves the token itself;"
                     " you don't copy it.\n\n")
    sys.stderr.flush()
    tok = (run or run_setup_token)(exe)
    if not tok:
        raise TokenError("no Claude token came back from `claude setup-token`",
                         "run ./studio.sh auth claude --create again, or paste one into ./studio.sh auth claude")
    r = claudehost.check(token=tok)
    if not r["signed_in"]:
        raise TokenError(f"the new Claude token does not answer: {r['detail']}", r.get("fix") or "try again later")
    changed = envfile.set_keys(path, {"CLAUDE_CODE_OAUTH_TOKEN": tok, "LLM_PROVIDER": "claude-code"})
    return {"created": True, "saved": ["CLAUDE_CODE_OAUTH_TOKEN", "LLM_PROVIDER"], "changed": sorted(changed)}
