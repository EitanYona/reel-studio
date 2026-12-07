"""The channel helper: lets the dashboard change channel files on this computer (stdlib only; runs on the host).

The stack mounts channels/ read-only, so the dashboard (in Docker) cannot write channel.yaml or copy a
skill into a channel. `./studio.sh up` starts this small helper here; the dashboard sends it one
whitelisted command at a time and it runs `./studio.sh <command> --json` in the repo, where the
user's folders, ~/.claude/skills and git are. Listens on 127.0.0.1 (see studio.sh gpu_bind for Linux);
every request needs the token from .channel-host/token.

    GET  /health                    {"ok": true, "agent_workers": bool, "starting": bool, "up_failed": bool}
    POST /v1/run {"argv": [...]}    the command's JSON object ({"ok": false, "error"} when refused)
    POST /v1/up                     start `./studio.sh up` in the background (adds agent workers)
    POST /v1/setup                  start the setup chat (port SETUP_PORT, 4019) unless it runs: {"ok", "port"}
    POST /v1/telegram {"step": ...} Telegram setup from the dashboard: "token" (+ "token": saves it and
                                    makes a link), "start" (a new link), "wait" (up to 25 s for Start),
                                    "unlink". .env changes reach the stack after the answer is sent.

    python3 -m studio.channelhost serve --port 4033 --bind 127.0.0.1 --token-file .channel-host/token --repo .
"""
from __future__ import annotations

import argparse
import hashlib
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

# first two words -> allowed. Nothing else runs, and no flag may pick another settings file.
ALLOWED = {"channel slots", "channel posting", "channel look", "skills list", "channel edit", "channel prompt",
           "channel telling", "channel ending", "channel website", "budget set"}
SAFE_ARG = re.compile(r"^[^\x00-\x08\x0b-\x1f]{0,20000}$")      # newlines and tabs: prompt text
MAX_BODY = 64 * 1024
TIMEOUT = 600.0


def refuse(argv: Any) -> str | None:
    """Why argv may not run here, or None."""
    if not isinstance(argv, list) or len(argv) < 2 or not all(isinstance(a, str) for a in argv):
        return "argv must be a list of strings"
    words = " ".join(argv[:2])
    if words not in ALLOWED:
        return f"the helper can't run {words!r}"
    for a in argv:
        if not SAFE_ARG.fullmatch(a):
            return "an argument has control characters or is too long"
        if a == "--config" or a.startswith(("--config=", "--env", "--skill-from")):
            return f"{a.split('=')[0]} is not allowed here"
    return None


def skill_switch(argv: list[str]) -> bool:
    """Does argv give a channel a skill (`channel look ... --skill X`)? Its videos then render on agent workers."""
    return argv[:2] == ["channel", "look"] and any(a == "--skill" or a.startswith("--skill=") for a in argv)


def last_json(text: str) -> dict[str, Any] | None:
    for line in reversed(text.strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                data = json.loads(line)
            except ValueError:
                continue
            if isinstance(data, dict):
                return data
    return None


def run_studio(repo: str, argv: list[str], timeout: float = TIMEOUT,
               extra_env: dict[str, str] | None = None) -> dict[str, Any]:
    args = [os.path.join(repo, "studio.sh"), *argv]
    if "--json" not in args:
        args.append("--json")
    # STUDIO_AGENT_FOLLOW=0: studio.sh leaves starting the agent workers to this helper (skill_switch)
    env = dict(os.environ, INTERACTIVE="0", STUDIO_AGENT_FOLLOW="0", **(extra_env or {}))
    try:
        proc = subprocess.run(args, cwd=repo, capture_output=True, text=True, timeout=timeout, env=env,
                              stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": f"./studio.sh {' '.join(argv[:2])} took longer than {int(timeout)} s"}
    except OSError as e:
        return {"ok": False, "error": f"could not run ./studio.sh: {e}"}
    data = last_json(proc.stdout) or last_json(proc.stderr)
    if data is None:
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-3:]
        return {"ok": False, "error": " ".join(tail) or f"./studio.sh exited {proc.returncode}"}
    return data


BOT_TOKEN = re.compile(r"^\d{5,15}:[A-Za-z0-9_-]{30,60}$")
TOKEN_VAR = "RS_TELEGRAM_BOT_TOKEN"
WAIT_SECONDS = 25


def apply_later(repo: str, delay: float = 1.5) -> None:
    """`./studio.sh apply` after the answer went out: it recreates the dashboard's container."""
    def go() -> None:
        import time
        time.sleep(delay)
        subprocess.run([os.path.join(repo, "studio.sh"), "apply"], cwd=repo, capture_output=True,
                       stdin=subprocess.DEVNULL, env=dict(os.environ, INTERACTIVE="0"), timeout=TIMEOUT)
    threading.Thread(target=go, daemon=True).start()


def telegram(repo: str, req: dict[str, Any], run: Callable[..., dict[str, Any]] = run_studio,
             later: Callable[[str], None] = apply_later) -> dict[str, Any]:
    """One step of the dashboard's Telegram setup. The token travels in an environment variable
    (--from-env), never on a command line, and is never returned."""
    step = req.get("step")
    quiet = {"STUDIO_NO_APPLY": "1"}
    if step == "token":
        tok = str(req.get("token") or "").strip()
        if not BOT_TOKEN.fullmatch(tok):
            return {"ok": False, "error": "that doesn't look like a bot token",
                    "hint": "copy the whole line @BotFather gave you, like 123456789:AA..."}
        res = run(repo, ["auth", "telegram", "--from-env", TOKEN_VAR], extra_env={**quiet, TOKEN_VAR: tok})
        if not res.get("ok"):
            return res
        later(repo)                       # the stack gets the token; linking does not need it yet
        step = "start"
    if step == "start":
        return run(repo, ["notify", "telegram", "link", "--start"], timeout=60)
    if step == "wait":
        res = run(repo, ["notify", "telegram", "link", "--wait", "--timeout", str(WAIT_SECONDS)],
                  timeout=WAIT_SECONDS + 60, extra_env=quiet)
        if res.get("ok") and res.get("linked"):
            later(repo)
        elif str(res.get("error") or "").startswith("no Start yet"):
            return {"ok": True, "linked": False, "waiting": True}
        return res
    if step == "unlink":
        res = run(repo, ["notify", "telegram", "unlink"], timeout=60, extra_env=quiet)
        if res.get("ok"):
            later(repo)
        return res
    return {"ok": False, "error": "step: token, start, wait or unlink"}


def agent_workers() -> bool:
    exe = shutil.which("docker")
    if not exe:
        return False
    try:
        ps = subprocess.run([exe, "ps", "-q", "--filter", "label=com.docker.compose.service=worker-agent"],
                            capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return bool(ps.stdout.strip())


class Upper:
    """`./studio.sh up` in the background, one at a time."""

    def __init__(self, repo: str, popen: Callable[..., Any] = subprocess.Popen):
        self.repo, self.popen, self.proc, self.again = repo, popen, None, False
        self.lock = threading.Lock()

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def failed(self) -> bool:      # the last up ended with an error (its log: .channel-host/up.log)
        return self.proc is not None and self.proc.poll() not in (None, 0)

    def start(self) -> bool:
        with self.lock:
            if self.running():
                self.again = True       # something changed since it began (a skill picked): once more after it
                return False
            log = open(os.path.join(self.repo, ".channel-host", "up.log"), "w")
            # --onboarded: only ever asked for once setup made a channel (as setup's own up)
            self.proc = self.popen([os.path.join(self.repo, "studio.sh"), "up", "--onboarded"], cwd=self.repo, stdout=log,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                   env=dict(os.environ, INTERACTIVE="0", STUDIO_KEEP_CHANNEL_HOST="1"))
            threading.Thread(target=self._follow, args=(self.proc,), daemon=True).start()
            return True

    def _follow(self, proc: Any) -> None:
        proc.wait()
        with self.lock:
            again, self.again = self.again, False
        if again:
            self.start()


def setup_port() -> int:
    try:
        return int(os.environ.get("SETUP_PORT") or 4019)
    except ValueError:
        return 4019


def port_answers(port: int, timeout: float = 0.5) -> bool:
    import socket
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


class SetupChat:
    """The setup chat (`python3 -m studio.onboard`) started for the dashboard, at most one. It runs in its
    own session so restarting this helper (the chat's own `./studio.sh up`) doesn't stop it."""

    def __init__(self, repo: str, popen: Callable[..., Any] = subprocess.Popen,
                 answers: Callable[[int], bool] = port_answers, wait: float = 10.0):
        self.repo, self.popen, self.answers, self.wait = repo, popen, answers, wait
        self.lock = threading.Lock()

    def start(self) -> dict[str, Any]:
        port = setup_port()
        with self.lock:
            if self.answers(port):
                return {"ok": True, "port": port, "started": False}
            # this helper may run on a Python without scrypt (scripts/python.sh); the chat can't
            if not hasattr(hashlib, "scrypt"):
                return {"ok": False, "error": "the setup chat needs a Python with hashlib.scrypt",
                        "hint": "run ./setup.sh on this computer (it offers to install one)"}
            os.makedirs(os.path.join(self.repo, ".setup-logs"), exist_ok=True)
            log = open(os.path.join(self.repo, ".setup-logs", "chat.log"), "a")
            self.popen([sys.executable, "-m", "studio.onboard", "--no-open", "--port", str(port)], cwd=self.repo,
                       stdout=log, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, start_new_session=True,
                       env=dict(os.environ, STUDIO_KEEP_CHANNEL_HOST="1"))
            deadline = time.monotonic() + self.wait
            while time.monotonic() < deadline:
                if self.answers(port):
                    return {"ok": True, "port": port, "started": True}
                time.sleep(0.2)
        return {"ok": False, "error": "the setup chat did not start", "hint": "run ./setup.sh on this computer"}


def make_handler(token: str, repo: str, run: Callable[..., dict[str, Any]] = run_studio,
                 agents: Callable[[], bool] = agent_workers, upper: Upper | None = None,
                 later: Callable[[str], None] = apply_later, chat: SetupChat | None = None) -> type:
    lock = threading.Lock()                 # one channel change at a time
    upper = upper or Upper(repo)
    chat = chat or SetupChat(repo)

    class Handler(BaseHTTPRequestHandler):
        server_version = "reel-studio-channel-host"

        def log_message(self, fmt: str, *args: Any) -> None:
            sys.stderr.write("%s %s\n" % (self.command, self.path))

        def _send(self, code: int, body: dict[str, Any]) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authorised(self) -> bool:
            got = self.headers.get("X-Channel-Token") or ""
            if not token or not hmac.compare_digest(got, token):
                self._send(401, {"ok": False, "error": "bad token"})
                return False
            return True

        def do_GET(self) -> None:  # noqa: N802
            if not self._authorised():
                return
            if self.path == "/health":
                self._send(200, {"ok": True, "agent_workers": agents(), "starting": upper.running(),
                                 "up_failed": upper.failed()})
            else:
                self._send(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._authorised():
                return
            if self.path == "/v1/up":
                started = upper.start()
                self._send(200, {"ok": True, "started": started, "starting": upper.running()})
                return
            if self.path == "/v1/setup":
                self._send(200, chat.start())
                return
            if self.path not in ("/v1/run", "/v1/telegram"):
                self._send(404, {"ok": False, "error": "not found"})
                return
            size = int(self.headers.get("Content-Length") or 0)
            if size <= 0 or size > MAX_BODY:
                self._send(413, {"ok": False, "error": "body too large or empty"})
                return
            try:
                req = json.loads(self.rfile.read(size))
            except ValueError:
                self._send(400, {"ok": False, "error": "not JSON"})
                return
            if self.path == "/v1/telegram":
                with lock:
                    self._send(200, telegram(repo, req if isinstance(req, dict) else {}, run, later))
                return
            argv = req.get("argv") if isinstance(req, dict) else None
            why = refuse(argv)
            if why:
                self._send(400, {"ok": False, "error": why})
                return
            with lock:
                res = run(repo, list(argv))
            if res.get("ok") and skill_switch(argv) and not agents():
                upper.start()       # the new skill renders on agent workers: none run, so start them
                res = dict(res, agent_workers="starting")
            self._send(200, res)

    return Handler


def serve(port: int, bind: str, token: str, repo: str) -> None:
    httpd = ThreadingHTTPServer((bind, port), make_handler(token, repo))
    print(f"channel helper on {bind}:{port}", file=sys.stderr, flush=True)
    httpd.serve_forever()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python3 -m studio.channelhost")
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=4033)
    s.add_argument("--bind", default="127.0.0.1")
    s.add_argument("--token-file", required=True)
    s.add_argument("--repo", default=".")
    a = p.parse_args(argv)
    with open(a.token_file) as f:
        token = f.read().strip()
    serve(a.port, a.bind, token, os.path.abspath(a.repo))
    return 0


if __name__ == "__main__":
    sys.exit(main())
