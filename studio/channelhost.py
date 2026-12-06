"""The channel helper: lets the dashboard change channel files on this computer (stdlib only; runs on the host).

The stack mounts channels/ read-only, so the dashboard (in Docker) cannot write channel.yaml or copy a
skill into a channel. `./studio.sh up` starts this small helper here; the dashboard sends it one
whitelisted command at a time and it runs `./studio.sh <command> --json` in the repo, where the
user's folders, ~/.claude/skills and git are. Listens on 127.0.0.1 (see studio.sh gpu_bind for Linux);
every request needs the token from .channel-host/token.

    GET  /health                    {"ok": true, "agent_workers": bool, "starting": bool}
    POST /v1/run {"argv": [...]}    the command's JSON object ({"ok": false, "error"} when refused)
    POST /v1/up                     start `./studio.sh up` in the background (adds agent workers)

    python3 -m studio.channelhost serve --port 4033 --bind 127.0.0.1 --token-file .channel-host/token --repo .
"""
from __future__ import annotations

import argparse
import hmac
import json
import os
import re
import shutil
import subprocess
import sys
import threading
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


def run_studio(repo: str, argv: list[str], timeout: float = TIMEOUT) -> dict[str, Any]:
    args = [os.path.join(repo, "studio.sh"), *argv]
    if "--json" not in args:
        args.append("--json")
    env = dict(os.environ, INTERACTIVE="0")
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
        self.repo, self.popen, self.proc = repo, popen, None
        self.lock = threading.Lock()

    def running(self) -> bool:
        return self.proc is not None and self.proc.poll() is None

    def start(self) -> bool:
        with self.lock:
            if self.running():
                return False
            log = open(os.path.join(self.repo, ".channel-host", "up.log"), "w")
            self.proc = self.popen([os.path.join(self.repo, "studio.sh"), "up"], cwd=self.repo, stdout=log,
                                   stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                   env=dict(os.environ, INTERACTIVE="0", STUDIO_KEEP_CHANNEL_HOST="1"))
            return True


def make_handler(token: str, repo: str, run: Callable[..., dict[str, Any]] = run_studio,
                 agents: Callable[[], bool] = agent_workers, upper: Upper | None = None) -> type:
    lock = threading.Lock()                 # one channel change at a time
    upper = upper or Upper(repo)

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
                self._send(200, {"ok": True, "agent_workers": agents(), "starting": upper.running()})
            else:
                self._send(404, {"ok": False, "error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._authorised():
                return
            if self.path == "/v1/up":
                started = upper.start()
                self._send(200, {"ok": True, "started": started, "starting": upper.running()})
                return
            if self.path != "/v1/run":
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
            argv = req.get("argv") if isinstance(req, dict) else None
            why = refuse(argv)
            if why:
                self._send(400, {"ok": False, "error": why})
                return
            with lock:
                self._send(200, run(repo, list(argv)))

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
