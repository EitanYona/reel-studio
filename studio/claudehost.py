"""Claude Code on this computer, with the user's own `claude` login (stdlib only; runs on the host).

reel-studio never signs in to Claude itself (owner decision 2026-12-05). Channels whose videos a
skill makes run `claude -p` with tools in the agent workers, which this bridge can't do, so those
workers use a token of their own (owner decision 2026-12-06). Since 2026-12-07 the setup chat makes
it once for every install: `./studio.sh auth claude --create` runs the user's own `claude
setup-token` in a terminal and saves what it prints (studio/claudetoken.py); `./studio.sh auth claude`
still takes a pasted one. With that
token set, ./studio.sh up runs no bridge and every LLM job uses the token too. The user logs in to the unmodified Claude Code binary themselves; reel-studio only runs
`claude -p` here:

- `check()` (`./studio.sh auth claude-code`): does the user's own login work? One tiny prompt.
- `serve()` (the Claude bridge, started by `./studio.sh up` when LLM_PROVIDER=claude-code and no
  CLAUDE_CODE_OAUTH_TOKEN is set): the stack's LLM jobs send their prompt and JSON schema here and
  get `claude -p --output-format json` back. Same restrictions as providers/llm_claude_code.py: no
  tools (web research: WebSearch and WebFetch only), no MCP servers, a private temp folder, an
  allowlisted environment. Listens on 127.0.0.1 (see studio.sh gpu_bind for Linux), and every request
  needs the token from .claude-bridge/token.

    python3 -m studio.claudehost check [--json]
    python3 -m studio.claudehost serve --port 4032 --bind 127.0.0.1 --token-file .claude-bridge/token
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
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Callable

# what `claude -p` may see of this computer's environment: no tokens, so it uses the user's login
ENV_ALLOW = ("PATH", "HOME", "USER", "LOGNAME", "LANG", "LC_ALL", "TZ", "TMPDIR", "SSL_CERT_FILE",
             "SSL_CERT_DIR", "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy", "no_proxy")
AUTH_HINTS = ("authenticat", "login", "log in", "oauth", "credential", "not logged in", "/login", "api key")
MODEL = re.compile(r"^[A-Za-z0-9._\[\]-]{1,80}$")
EFFORT = re.compile(r"^[a-z]{0,12}$")
MAX_BODY = 4_000_000
MAX_JOBS = 2                       # claude -p runs at the same time
CHECK_TIMEOUT = 120.0


def env() -> dict[str, str]:
    e = {k: v for k, v in os.environ.items() if k in ENV_ALLOW}
    e["ENABLE_CLAUDEAI_MCP_SERVERS"] = "false"
    e["DISABLE_AUTOUPDATER"] = "1"
    return e


def binary() -> str | None:
    return shutil.which(os.environ.get("CLAUDE_BINARY") or "claude")


def check(run: Callable[..., Any] | None = None, which: Callable[[], str | None] | None = None,
          timeout: float = CHECK_TIMEOUT, token: str | None = None) -> dict[str, Any]:
    """{signed_in, detail}: is `claude` installed here and does the user's own login answer?
    With token, does that Claude token answer instead (`auth claude --create` checks the new one)."""
    exe = (which or binary)()
    if not exe:
        return {"signed_in": False, "installed": False,
                "detail": "Claude Code is not installed on this computer",
                "fix": "install it (https://claude.com/claude-code), run `claude` in a Terminal and log in"}
    args = [exe, "-p", "--output-format", "json", "--tools", "", "--strict-mcp-config", "--setting-sources", "",
            "--model", "haiku", "Reply with the single word: ready"]
    try:
        with tempfile.TemporaryDirectory(prefix="claude-check-") as cwd:
            proc = (run or subprocess.run)(args, capture_output=True, text=True, cwd=cwd,
                                           env=dict(env(), CLAUDE_CODE_OAUTH_TOKEN=token) if token else env(),
                                           timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return {"signed_in": False, "installed": True, "detail": "claude did not answer in time",
                "fix": "run `claude` in a Terminal once to see what it is waiting for"}
    except OSError as e:
        return {"signed_in": False, "installed": True, "detail": f"claude could not start: {e}",
                "fix": "reinstall Claude Code"}
    try:
        r = json.loads(proc.stdout or "")
    except json.JSONDecodeError:
        r = None
    if isinstance(r, dict) and not r.get("is_error") and r.get("subtype") == "success":
        return {"signed_in": True, "installed": True, "detail": "your own Claude Code login works", "fix": ""}
    msg = ((r or {}).get("result") if isinstance(r, dict) else None) or (proc.stderr or proc.stdout or "")
    msg = " ".join(str(msg).split())[-300:] or f"exit {proc.returncode}"
    if any(h in msg.lower() for h in AUTH_HINTS):
        return {"signed_in": False, "installed": True, "detail": f"claude is not signed in ({msg})",
                "fix": "run `claude` in a Terminal and log in, then check again"}
    return {"signed_in": False, "installed": True, "detail": f"claude answered with an error: {msg}",
            "fix": "run `claude` in a Terminal to see it; a usage limit clears up later"}


def command(req: dict[str, Any], exe: str) -> list[str]:
    """The `claude -p` arguments for one bridge request. Raises ValueError on a bad request."""
    for key in ("system", "schema", "model"):
        if not isinstance(req.get(key), str) or not req[key]:
            raise ValueError(f"{key} is required (text)")
    if not MODEL.match(req["model"]) or not EFFORT.match(str(req.get("effort") or "")):
        raise ValueError("bad model or effort")
    json.loads(req["schema"])                                   # must be JSON
    web = bool(req.get("web"))
    tools = "WebSearch,WebFetch" if web else ""
    # stream-json (it carries plan usage) only when asked: a container on an older image reads plain json
    output = ["stream-json", "--verbose"] if req.get("stream") else ["json"]
    args = [exe, "-p", "--output-format", *output, "--tools", tools,
            *(["--allowedTools", tools] if web else []), "--strict-mcp-config", "--setting-sources", "",
            "--model", req["model"]]
    if req.get("effort"):
        args += ["--effort", str(req["effort"])]
    return args + ["--system-prompt", req["system"], "--json-schema", req["schema"]]


def run_codex(req: dict[str, Any], run: Callable[..., Any] | None = None) -> dict[str, Any]:
    """A bridge request with cli=codex: `codex exec` with the user's own codex login."""
    from studio.providers import llm_codex
    for key in ("system", "schema", "model"):
        if not isinstance(req.get(key), str) or not req[key]:
            raise ValueError(f"{key} is required (text)")
    if not MODEL.match(req["model"]) or not EFFORT.match(str(req.get("effort") or "")):
        raise ValueError("bad model or effort")
    json.loads(req["schema"])
    if not isinstance(req.get("prompt"), str):
        raise ValueError("prompt is required (text)")
    exe = codex_binary()
    if not exe:
        return {"stdout": "", "stderr": "codex is not installed on this computer", "returncode": 127}
    timeout = min(float(req.get("timeout") or 900), 3600.0)
    kw = {"run": run} if run else {}
    try:
        proc = llm_codex.run_exec(exe, system=req["system"], prompt=req["prompt"], schema=req["schema"],
                                  model=req["model"], effort=str(req.get("effort") or ""),
                                  web=bool(req.get("web")), timeout=timeout, **kw)
    except subprocess.TimeoutExpired:
        return {"stdout": "", "stderr": f"codex exec timed out after {timeout:.0f}s", "returncode": 124}
    return {"stdout": proc.stdout, "stderr": (proc.stderr or "")[-4000:], "returncode": proc.returncode}


def codex_binary() -> str | None:
    return shutil.which(os.environ.get("CODEX_BINARY") or "codex")


def check_codex(run: Callable[..., Any] | None = None) -> dict[str, Any]:
    """{signed_in, detail}: is `codex` installed here and does `codex login status` say signed in?"""
    exe = codex_binary()
    if not exe:
        return {"signed_in": False, "installed": False, "detail": "Codex is not installed on this computer",
                "fix": "install it (npm install -g @openai/codex), then run `codex login` in a Terminal"}
    try:
        proc = (run or subprocess.run)([exe, "login", "status"], capture_output=True, text=True,
                                       timeout=30, stdin=subprocess.DEVNULL)
    except (subprocess.TimeoutExpired, OSError) as e:
        return {"signed_in": False, "installed": True, "detail": f"codex could not run: {e}",
                "fix": "run `codex` in a Terminal to see what it is waiting for"}
    msg = " ".join((proc.stdout or proc.stderr or "").split())[-300:]
    if proc.returncode == 0 and "not logged in" not in msg.lower():
        return {"signed_in": True, "installed": True, "detail": f"your own Codex login works ({msg})", "fix": ""}
    return {"signed_in": False, "installed": True, "detail": f"codex is not signed in ({msg})",
            "fix": "run `codex login` in a Terminal, then check again"}


def run_request(req: dict[str, Any], run: Callable[..., Any] | None = None, exe: str | None = None) -> dict[str, Any]:
    if req.get("cli") == "codex":
        return run_codex(req, run)
    exe = exe or binary()
    if not exe:
        return {"stdout": "", "stderr": "claude is not installed on this computer", "returncode": 127}
    args = command(req, exe)
    if not isinstance(req.get("prompt"), str):
        raise ValueError("prompt is required (text)")
    timeout = min(float(req.get("timeout") or 900), 3600.0)
    with tempfile.TemporaryDirectory(prefix="bridge-") as cwd:
        os.chmod(cwd, 0o700)
        try:
            proc = (run or subprocess.run)(args, input=req["prompt"], capture_output=True, text=True,
                                           cwd=cwd, env=env(), timeout=timeout)
        except subprocess.TimeoutExpired:
            return {"stdout": "", "stderr": f"claude -p timed out after {timeout:.0f}s", "returncode": 124}
    return {"stdout": proc.stdout, "stderr": (proc.stderr or "")[-4000:], "returncode": proc.returncode}


def make_handler(token: str, run: Callable[..., Any] | None = None) -> type:
    slots = threading.BoundedSemaphore(MAX_JOBS)

    class Handler(BaseHTTPRequestHandler):
        server_version = "reel-studio-claude-bridge"

        def log_message(self, fmt: str, *args: Any) -> None:     # no prompts in the log
            sys.stderr.write("%s %s\n" % (self.command, self.path))

        def _send(self, code: int, body: dict[str, Any]) -> None:
            data = json.dumps(body).encode()
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _authorised(self) -> bool:
            got = self.headers.get("X-Bridge-Token") or ""
            if not token or not hmac.compare_digest(got, token):
                self._send(401, {"error": "bad token"})
                return False
            return True

        def do_GET(self) -> None:  # noqa: N802 - http.server API
            if not self._authorised():
                return
            if self.path == "/health":
                self._send(200, {"ok": True, "claude": bool(binary()), "codex": bool(codex_binary())})
            else:
                self._send(404, {"error": "not found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._authorised():
                return
            if self.path != "/v1/complete":
                self._send(404, {"error": "not found"})
                return
            size = int(self.headers.get("Content-Length") or 0)
            if size <= 0 or size > MAX_BODY:
                self._send(413, {"error": "body too large or empty"})
                return
            try:
                req = json.loads(self.rfile.read(size))
                if not isinstance(req, dict):
                    raise ValueError("a JSON object is expected")
                with slots:
                    self._send(200, run_request(req, run))
            except (ValueError, json.JSONDecodeError) as e:
                self._send(400, {"error": str(e)})

    return Handler


def serve(port: int, bind: str, token: str) -> None:
    httpd = ThreadingHTTPServer((bind, port), make_handler(token))
    print(f"claude bridge on {bind}:{port}", file=sys.stderr, flush=True)
    httpd.serve_forever()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python3 -m studio.claudehost")
    sub = p.add_subparsers(dest="cmd", required=True)
    c = sub.add_parser("check")
    c.add_argument("--codex", action="store_true", help="check codex instead of claude")
    c.add_argument("--json", action="store_true")
    s = sub.add_parser("serve")
    s.add_argument("--port", type=int, default=4032)
    s.add_argument("--bind", default="127.0.0.1")
    s.add_argument("--token-file", required=True)
    a = p.parse_args(argv)
    if a.cmd == "check":
        r = check_codex() if a.codex else check()
        if a.json:
            print(json.dumps({"ok": True, **r}))
        else:
            print(("signed in: " if r["signed_in"] else "not signed in: ") + r["detail"])
            if r.get("fix"):
                print("next: " + r["fix"])
        return 0
    with open(a.token_file) as f:
        token = f.read().strip()
    serve(a.port, a.bind, token)
    return 0


if __name__ == "__main__":
    sys.exit(main())
