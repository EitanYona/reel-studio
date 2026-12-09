"""The setup chat's in-page terminal: one `./studio.sh auth ...` command in a pseudo-terminal.

The page asks for a key by name (`which`, a key of actions.TERMINAL_AUTH); the command line is the
fixed one from that table (plus actions.key_params' checked extras), run from the repo folder without
a shell. What the page types is written to the command's stdin and nowhere else: it is never logged,
kept, put in a job log or in telemetry. The command's own hidden prompt (echo off) means the key is
not echoed back either. What the command prints is kept, ANSI codes stripped, for the page to read.

One session at a time: a new one stops the old one; a session ends after SESSION_MAX seconds.
`--fake` runs a canned transcript (FakeSession) with the same interface."""
from __future__ import annotations

import codecs
import os
import re
import secrets
import signal
import threading
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from studio.onboard import actions

SESSION_MAX = 15 * 60          # seconds
INPUT_MAX = 4096               # characters per /api/term/input
OUT_MAX = 200_000              # characters of output kept (older text is dropped)
ROWS, COLS = 40, 300           # wide, so a sign-in URL is not wrapped

# CSI (ESC [ ... final), OSC (ESC ] ... BEL or ESC \), other two-byte ESC sequences, stray controls
ANSI = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-Z\\-_]|\x1b[()][0-9A-Za-z]")
PARTIAL_ESC = re.compile(r"\x1b(?:\[[0-?]*[ -/]*|\][^\x07\x1b]*|[()])?$")
CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
CURSOR_COL = re.compile(r"\x1b\[\d*G")
CURSOR_FWD = re.compile(r"\x1b\[(\d*)C")
KEY = re.compile(r"sk-ant-[A-Za-z0-9_-]{8,}")                      # API keys and setup tokens
KEY_TAIL = re.compile(r"(?<![A-Za-z0-9_-])s(?:k(?:-(?:a(?:n(?:t(?:-[A-Za-z0-9_-]*)?)?)?)?)?)?$")


class TermError(ValueError):
    pass


def argv_for(params: Dict[str, Any]) -> Tuple[str, List[str]]:
    """The fixed command for a key: ValueError for any `which` not in actions.TERMINAL_AUTH."""
    p = params if isinstance(params, dict) else {}
    if not isinstance(p.get("which"), str) or ("language" in p and not isinstance(p["language"], (str, type(None)))):
        raise ValueError("which must be one of: " + ", ".join(sorted(actions.TERMINAL_AUTH)))
    which, extra = actions.key_params({k: p[k] for k in ("which", "language") if p.get(k)})
    return which, ["./studio.sh", *actions.TERMINAL_AUTH[which][0], *extra]


class Cleaner:
    """Raw pty bytes -> plain text: UTF-8 kept whole across reads, ANSI codes removed, \\r\\n -> \\n."""

    def __init__(self) -> None:
        self.dec = codecs.getincrementaldecoder("utf-8")("replace")
        self.hold = ""

    def feed(self, data: bytes, final: bool = False) -> str:
        text = self.hold + self.dec.decode(data, final)
        self.hold = ""
        if not final:
            m = PARTIAL_ESC.search(text)
            if m:
                text, self.hold = text[:m.start()], text[m.start():]
        # Claude Code places words with cursor moves (ESC[nG to column n, ESC[nC forward) instead of
        # printing spaces: each move becomes a space, or the gap it jumps, so the words stay apart.
        text = CURSOR_COL.sub(" ", text)
        text = CURSOR_FWD.sub(lambda m: " " * min(int(m.group(1) or 1), 8), text)
        text = ANSI.sub("", text).replace("\r\n", "\n")
        text = re.sub(r"\r(?!\n)", "\n", text)
        text = CONTROLS.sub("", text)
        # A second guard behind claudetoken's own: no Anthropic key or token ever reaches the page.
        # A key that may still be arriving (cut between two reads) waits for the rest.
        if not final:
            m = KEY_TAIL.search(text)
            if m:
                text, self.hold = text[:m.start()], text[m.start():] + self.hold
        return KEY.sub("sk-ant-…", text)


class Base:
    """What the page reads: the output so far (with a moving start offset), done, exit_ok."""

    def __init__(self, which: str) -> None:
        self.id = secrets.token_hex(8)
        self.which = which
        self.started = time.time()
        self.done = False
        self.exit_ok = False
        self._out = ""
        self._base = 0                     # offset of _out[0] in everything ever printed
        self._lock = threading.Lock()

    def _emit(self, text: str) -> None:
        if not text:
            return
        with self._lock:
            self._out += text
            if len(self._out) > OUT_MAX:
                cut = len(self._out) - OUT_MAX
                self._out = self._out[cut:]
                self._base += cut

    def read(self, since: int) -> Dict[str, Any]:
        with self._lock:
            start = max(int(since) - self._base, 0)
            return {"out": self._out[start:], "next": self._base + len(self._out),
                    "done": self.done, "exit_ok": self.exit_ok}

    def write(self, data: str) -> None:
        raise NotImplementedError

    def stop(self) -> None:
        raise NotImplementedError


class PtySession(Base):
    """`./studio.sh auth ...` in a pty (pty.fork, so the command gets a controlling terminal)."""

    def __init__(self, which: str, argv: List[str], cwd: Path,
                 before: Optional[Callable[[Callable[[str], None]], Optional[str]]] = None) -> None:
        super().__init__(which)
        self.argv, self.cwd, self.before = argv, cwd, before
        self.pid = 0
        self.fd = -1
        self._stopping = threading.Event()
        self._wlock = threading.Lock()
        threading.Thread(target=self._run, daemon=True).start()

    def _env(self) -> Dict[str, str]:
        env = {k: v for k, v in os.environ.items() if k not in ("STUDIO_NO_TTY", "CAPTURE")}
        env["TERM"] = "xterm-256color"
        env["COLUMNS"], env["LINES"] = str(COLS), str(ROWS)
        return env

    def _run(self) -> None:
        try:
            if self.before:
                problem = self.before(lambda line: self._emit(line + "\n"))
                if problem:
                    self._emit(problem + "\n")
                    return self._end(False)
            if self._stopping.is_set():
                return self._end(False)
            self._spawn()
        except Exception as exc:                          # noqa: BLE001 - shown to the page, never input
            self._emit(f"could not start the terminal: {exc}\n")
            return self._end(False)
        self._pump()

    def _spawn(self) -> None:
        import fcntl
        import pty
        import struct
        import termios
        env, cwd, argv = self._env(), str(self.cwd), list(self.argv)
        exe = str(self.cwd / argv[0])                     # everything ready before the fork
        pid, fd = pty.fork()                              # (pty.fork: the command gets a controlling tty)
        if pid == 0:                                      # the child: the fixed command, no shell
            try:
                os.chdir(cwd)
                os.execve(exe, argv, env)
            finally:
                os._exit(127)
        self.pid, self.fd = pid, fd
        try:
            fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", ROWS, COLS, 0, 0))
        except OSError:
            pass

    def _pump(self) -> None:
        import select
        clean = Cleaner()
        deadline = self.started + SESSION_MAX
        while True:
            if time.time() > deadline and not self._stopping.is_set():
                self._emit("\n(stopped after 15 minutes)\n")
                self.stop()
            try:
                ready, _, _ = select.select([self.fd], [], [], 0.5)
            except (OSError, ValueError):
                break
            if not ready:
                continue
            try:
                data = os.read(self.fd, 4096)
            except OSError:                               # EIO: the command has ended
                data = b""
            if not data:
                break
            self._emit(clean.feed(data))
        self._emit(clean.feed(b"", final=True))
        rc = self._reap()
        try:
            os.close(self.fd)
        except OSError:
            pass
        self._end(rc == 0 and not self._stopping.is_set())

    def _reap(self) -> int:
        try:
            _, status = os.waitpid(self.pid, 0)
        except ChildProcessError:
            return -1
        return os.waitstatus_to_exitcode(status) if hasattr(os, "waitstatus_to_exitcode") else (status >> 8)

    def _end(self, ok: bool) -> None:
        with self._lock:
            self.exit_ok, self.done = ok, True

    def write(self, data: str) -> None:
        if self.done or self.fd < 0:
            raise TermError("the terminal has ended")
        # Enter goes on its own: a TUI (claude setup-token) reads one chunk as a paste and would take a
        # trailing "\r" in it as part of the code instead of submitting it
        enter = len(data) > 1 and data.endswith("\r")
        raw = (data[:-1] if enter else data).encode("utf-8")
        with self._wlock:
            while raw:
                n = os.write(self.fd, raw)
                raw = raw[n:]
            if enter:
                time.sleep(0.2)
                os.write(self.fd, b"\r")

    def stop(self) -> None:
        """SIGTERM to the command's process group first (docker passes it on to the container), then
        SIGKILL if it is still there after two seconds."""
        self._stopping.set()
        pid = self.pid
        if not pid or self.done:
            return
        try:
            os.killpg(pid, signal.SIGTERM)
        except OSError:
            pass

        def later() -> None:
            time.sleep(2)
            if not self.done:
                try:
                    os.killpg(pid, signal.SIGKILL)
                except OSError:
                    pass
        threading.Thread(target=later, daemon=True).start()


# ---- --fake: the same prompts the real commands print, nothing is run or saved ----------------

FAKE_URL = "https://claude.ai/oauth/authorize?code=true&client_id=FAKE-setup-chat&state=FAKE"
FAKE_LABELS = {
    "claude": "Claude subscription token (create it with `claude setup-token`)",
    "anthropic": "Anthropic API key (https://console.anthropic.com/settings/keys)",
    "codex_key": "Codex (OpenAI) API key (https://platform.openai.com/api-keys)",
    "elevenlabs": "ElevenLabs API key (https://elevenlabs.io/app/settings/api-keys)",
    "telegram": "Telegram bot token (from @BotFather)",
    "meta": "Meta App Secret",
    "youtube": "Google OAuth client secret",
    "tiktok": "TikTok client secret",
}
FAKE_IDS = {"meta": "Meta App ID: ", "youtube": "Google OAuth client id: ", "tiktok": "TikTok client key: "}
HIDDEN = "\n  Paste it, then press Enter (input is hidden):\n  > "


class FakeSession(Base):
    """A canned transcript: a prompt, then whatever is typed is accepted (and thrown away)."""

    def __init__(self, which: str, argv: List[str], delay: float = 0.3) -> None:
        super().__init__(which)
        self.var = actions.TERMINAL_AUTH[which][1]
        self._steps: List[str] = []
        self._delay = delay
        self._emit(f"$ {' '.join(argv)}\n(fake: nothing runs, nothing is saved)\n")
        if which == "claude_new":
            self._emit("\nSign in to Claude in the browser (one approval). reel-studio saves the token itself;"
                       " you don't copy it.\n\nOpening browser to sign in…\n"
                       f"Browser didn't open? Use the url below to sign in:\n\n{FAKE_URL}\n\n"
                       "Paste code here if prompted > ")
            self._steps = ["code"]
        else:
            if which in FAKE_IDS:
                self._emit(FAKE_IDS[which])
                self._steps.append("id")
                self._steps.append("secret")
            else:
                self._emit(FAKE_LABELS[which] + HIDDEN)
                self._steps.append("secret")

    def write(self, data: str) -> None:
        if self.done:
            raise TermError("the terminal has ended")
        if "\r" not in data and "\n" not in data:
            return                       # only a whole line moves the transcript on
        step = self._steps.pop(0) if self._steps else ""
        typed = len(re.sub(r"[\s\"']", "", data))
        if step == "id":
            self._emit("\n" + FAKE_LABELS[self.which] + HIDDEN)
            return
        if step == "secret":
            self._emit(f"\n  received ({typed} characters)\n")
        else:
            self._emit("\n")
        if self._steps:
            return

        def finish() -> None:
            time.sleep(self._delay)
            saved = "CLAUDE_CODE_OAUTH_TOKEN, LLM_PROVIDER" if self.which == "claude_new" else self.var
            self._emit(f"saved in .env: {saved} (fake: nothing was written)\n✓ Saved\n")
            with self._lock:
                self.exit_ok, self.done = True, True
        threading.Thread(target=finish, daemon=True).start()

    def stop(self) -> None:
        with self._lock:
            self.done = True


class Terminals:
    """The server's one terminal session."""

    def __init__(self, root: Path, fake_mode: bool = False,
                 before: Optional[Callable[[Callable[[str], None]], Optional[str]]] = None,
                 fake_delay: float = 0.3) -> None:
        self.root, self.fake, self.before, self.fake_delay = root, fake_mode, before, fake_delay
        self.current: Optional[Base] = None
        self.lock = threading.Lock()

    def start(self, params: Dict[str, Any]) -> str:
        which, argv = argv_for(params)                   # ValueError for anything not in the table
        with self.lock:
            self._stop_current()
            if self.fake:
                self.current = FakeSession(which, argv, self.fake_delay)
            else:
                self.current = PtySession(which, argv, self.root, self.before)
            return self.current.id

    def get(self, sid: str) -> Base:
        cur = self.current
        if cur is None or not isinstance(sid, str) or not secrets.compare_digest(sid, cur.id):
            raise TermError("no such terminal")
        if not cur.done and time.time() - cur.started > SESSION_MAX:
            cur.stop()
        return cur

    def write(self, sid: str, data: Any) -> None:
        if not isinstance(data, str):
            raise TermError("data must be text")
        if len(data) > INPUT_MAX:
            raise TermError(f"too long: at most {INPUT_MAX} characters at a time")
        self.get(sid).write(data)

    def stop(self, sid: str) -> None:
        cur = self.get(sid)
        with self.lock:
            cur.stop()
            if self.current is cur:
                self.current = None

    def stop_all(self) -> None:
        with self.lock:
            self._stop_current()

    def _stop_current(self) -> None:
        if self.current is not None and not self.current.done:
            self.current.stop()
        self.current = None
