"""`./setup.sh` (or `python3 -m studio.onboard`): the setup chat in the browser.

  GET  /                    the chat (static/index.html, chat.css, chat.js, Rocco's pictures)
  GET  /api/hello           {"token": ...} the per-run token every POST must carry (X-Setup-Token), and
                            {"account", "signed_in", "email"}
  POST /api/signup          {"email", "password"}: make (or, signed in, change) the account; signs you in
  POST /api/login           {"email", "password"}; POST /api/logout
  POST /api/do              {"action": NAME, "params": {...}} -> {"job": ID}; NAME is one of ACTIONS
  GET  /voice/<name>.mp3     a voice sample from previews/voices (only plain names, no folders)
  GET  /api/job/<id>        {"done", "ok", "result", "log"}: the command's --json object and the
                            last lines it printed on stderr
  POST /api/track           {"event", "props"}: an anonymous usage event (studio/telemetry.py)
  POST /api/finish          stop this server (the stack's dashboard takes over at localhost:4020)
  POST /api/term/start      {"which", ["language"]} -> {"ok", "id"}: one `./studio.sh auth ...` from
                            actions.TERMINAL_AUTH in a pty (onboard/pty_term.py); one session at a time
  GET  /api/term/read       ?id=&since=N -> {"ok", "out", "next", "done", "exit_ok"} (needs X-Setup-Token)
  POST /api/term/input      {"id", "data"}: written to the command's stdin only, never logged or kept
  POST /api/term/stop       {"id"}

The page is one question per screen (static/chat.js); `/?mode=channel` is the same chat for adding
another channel (no machine check, no Claude or key steps; the accounts already connected are offered).

Only the actions in onboard/actions.py run, each as a fixed `./studio.sh` command line built from
checked parameters; nothing from the page reaches a shell. Keys are asked by `./studio.sh auth ...`'s
own hidden prompt: in the page's terminal box (/api/term/*, a pty running only a TERMINAL_AUTH command;
what is typed goes to its stdin and nowhere else), or in a Terminal window (actions.key_in_terminal). The page never captures a Claude token: the user logs in to their own
`claude` and `auth claude-code` only reports whether that login works. A skill channel's agent workers
can't use that login, so the Claude step also runs `./studio.sh auth claude --create` in the terminal:
the user's own `claude setup-token`, approved once in the browser, its token saved in .env by the CLI.
It listens on 127.0.0.1 only and refuses requests whose Host is not localhost (DNS rebinding).
Once the studio has an account, running anything needs a signed-in session (onboard/signin.py).

`--fake` (or SETUP_FAKE=1) runs nothing: every action is still checked by actions.build, then
studio/onboard/fake.py answers with canned results, so the chat can be clicked through without
Docker, Claude or credits."""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional

from studio import report, telemetry
from studio.dashboard import auth
from studio.onboard import actions, fake, pty_term, signin

ROOT = Path(__file__).resolve().parents[2]
STATIC = Path(__file__).parent / "static"
STATIC_FILES = {
    "index.html": "text/html; charset=utf-8", "chat.css": "text/css; charset=utf-8",
    "chat.js": "text/javascript; charset=utf-8", "term.js": "text/javascript; charset=utf-8",
    "rocco-icon.svg": "image/svg+xml",
    **{f"rocco-{n}.png": "image/png" for n in ("head", "wave", "think", "cheer", "read", "clap", "listen")},
}
CSP = ("default-src 'self'; img-src 'self' data:; media-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline' "
       "https://fonts.googleapis.com; font-src https://fonts.gstatic.com; connect-src 'self'{dash}; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
JOB = re.compile(r"^/api/job/([0-9a-f]{12})$")
VOICE = re.compile(r"^/voice/([A-Za-z0-9_-]{1,80}\.mp3)$")
VOICE_DIR = "previews/voices"
LOG_LINES = 40
JOB_KEEP = 3600.0
CHAT_LOG_MAX = 2_000_000
_chat_log_lock = threading.Lock()


def chat_log(line: str) -> None:
    """Every job's progress and result, for `./studio.sh report`: the page keeps only the last lines."""
    log = Path(os.environ.get("STUDIO_LOG_DIR") or ROOT / ".setup-logs") / "chat.log"
    try:
        with _chat_log_lock:
            log.parent.mkdir(parents=True, exist_ok=True)
            if log.exists() and log.stat().st_size > CHAT_LOG_MAX:
                log.replace(log.with_suffix(".log.1"))
            with log.open("a") as f:
                f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {report.redact(line)}\n")
    except OSError:
        pass                    # a log that can't be written never stops setup


class Job:
    def __init__(self, spec: "actions.Spec", env: Dict[str, str], action: str = "", fake_mode: bool = False,
                 after: Optional[List["Job"]] = None):
        self.action = action
        self.after = after or []
        self.fake = fake_mode
        self.argv = spec.argv
        self._func = spec.func
        parse = spec.parse
        self.done = False
        self.ok = False
        self.result: Any = None
        self.log: List[str] = []
        self.started = time.time()
        self._parse = parse
        self._lock = threading.Lock()
        self._log = (lambda line: None) if fake_mode else chat_log
        self._log(f"start {action}: {' '.join(self.argv) if self.argv else '(in the chat)'}")
        self.thread = threading.Thread(target=self._run, args=(env,), daemon=True)
        self.thread.start()

    def _note(self, line: str) -> None:
        self._log(f"  {self.action}: {line}")
        with self._lock:
            self.log.append(line[:300])
            del self.log[:-LOG_LINES]

    def _wait(self) -> bool:
        """Let the jobs this one stands on finish, showing their progress. False when `init` failed.
        A failed image download is not fatal: the command gets or builds the image itself."""
        for job in self.after:
            while job.thread.is_alive():
                if job.log:
                    with self._lock:
                        self.log[-1:] = [job.log[-1]]
                job.thread.join(timeout=1)
            if job.action == "init" and not job.ok:
                self._finish(False, job.result)
                return False
        return True

    def _run(self, env: Dict[str, str]) -> None:
        if not self._wait():
            return
        if self._func:
            try:
                data = self._func(self._note)
            except Exception as exc:  # noqa: BLE001 - shown in the chat
                data = {"ok": False, "error": f"{type(exc).__name__}: {exc}"[:300]}
            self._finish(data.get("ok", True) is not False, data)
            return
        try:
            proc = subprocess.Popen(self.argv, cwd=str(ROOT), env=env, stdin=subprocess.DEVNULL,
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        except OSError as exc:
            self._finish(False, {"ok": False, "error": str(exc)})
            return
        err = threading.Thread(target=self._read_err, args=(proc,), daemon=True)
        err.start()
        out = proc.stdout.read() if proc.stdout else ""
        rc = proc.wait()
        err.join(timeout=2)
        data = last_json(out)
        if data is None:
            data = {"ok": rc == 0, "output": out.strip()[-4000:]}
            if rc:
                data["error"] = (self.log[-1] if self.log else f"exit status {rc}")
        if self._parse:
            try:
                data = self._parse(data)
            except Exception as exc:  # noqa: BLE001 - shown in the chat
                data = {"ok": False, "error": f"could not read the result: {exc}"}
        self._finish(rc == 0 and data.get("ok", True) is not False, data)

    def _read_err(self, proc: subprocess.Popen) -> None:
        for line in proc.stderr or []:
            line = ANSI.sub("", line.rstrip("\n"))
            if line.strip():
                self._log(f"  {self.action}: {line}")
                with self._lock:
                    self.log.append(line[:300])
                    del self.log[:-LOG_LINES]

    def _finish(self, ok: bool, result: Any) -> None:
        self._log(f"{'done' if ok else 'FAILED'} {self.action}: {json.dumps(result, default=str)[:2000]}")
        with self._lock:
            self.ok, self.result, self.done = ok, result, True
        telemetry.capture("onboarding_action", {"action": self.action, "ok": ok, "fake": self.fake or None,
                                                "seconds": round(time.time() - self.started)},
                          env_file=ROOT / ".env")

    def view(self) -> Dict[str, Any]:
        with self._lock:
            return {"done": self.done, "ok": self.ok, "result": self.result, "log": self.log[-12:],
                    "seconds": round(time.time() - self.started)}


ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\r")


def last_json(text: str) -> Optional[Dict[str, Any]]:
    """The --json object a command printed: the whole stdout, else its last {...} line."""
    text = (text or "").strip()
    if not text:
        return None
    for chunk in [text] + [ln for ln in reversed(text.splitlines()) if ln.strip().startswith("{")]:
        try:
            obj = json.loads(chunk)
        except ValueError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


# Written when the creator leaves setup for the Factory floor. Not .setup-done: `up --onboarded` writes
# that one halfway through the chat, and the head start makes a channel before the chat ends.
FINISHED = ".setup-finished"


class App:
    def __init__(self, port: int, fake_mode: bool = False):
        self.port = port
        self.fake = fake_mode
        self.token = secrets.token_hex(16)
        self.jobs: Dict[str, Job] = {}
        self.lock = threading.Lock()
        self.image_job: Optional[Job] = None
        self.init_job: Optional[Job] = None
        self.init_spec: "Optional[actions.Spec]" = None
        self.claude_job: Optional[Job] = None
        self.stop = threading.Event()
        if fake_mode:       # an account of its own, in a throwaway folder: nothing real is read or written
            self.gate = signin.Gate(Path(tempfile.mkdtemp(prefix="reel-setup-")), lambda: None)
        else:
            self.gate = signin.Gate(ROOT, signin.running_dashboard(ROOT))
        if telemetry.enabled(ROOT / ".env"):
            telemetry.ensure_id_file(ROOT / ".env")  # the funnel needs an id before `init` writes .env
        self.terms = pty_term.Terminals(ROOT, fake_mode, before=self._ready_for_auth)

    def _ready_for_auth(self, say) -> Optional[str]:
        """Before an auth command runs in the page's terminal: let the image download and `init` (which
        writes .env) finish. Their error when `init` failed, else None."""
        job = self.init_job or self.image_job
        if job is not None and job.thread.is_alive():
            say("Getting the studio ready (the first time takes a minute)...")
            job.thread.join()
        if self.init_job is not None and not self.init_job.ok:
            res = self.init_job.result if isinstance(self.init_job.result, dict) else {}
            return "The studio could not get ready: " + str(res.get("error") or "init failed") + \
                (f" ({res['hint']})" if res.get("hint") else "")
        return None

    def sign_up(self, email: str, password: str) -> str:
        """Keep the account (saved in the studio at once when it runs) and sign in. The cookie value."""
        if self.fake:
            fake.CONNECT["account"] = auth.hold(self.gate.root, email, password)
        else:
            data = actions.account_hold(ROOT, email, password)(lambda line: None)
            if not data.get("ok"):
                raise auth.AuthError(data.get("error") or "that didn't work", data.get("hint") or "")
        telemetry.capture("onboarding_action", {"action": "account_hold", "ok": True, "fake": self.fake or None},
                          env_file=ROOT / ".env")
        return self.gate.sign_in(email, password)

    def prefetch(self) -> None:
        """Get the studio image while the user answers the first questions."""
        env = dict(os.environ, STUDIO_NO_TTY="1")
        self.image_job = Job(actions.Spec(["bash", "scripts/image.sh", "prefetch"]), env, "get_image")

    def finished(self) -> bool:
        """Setup ran to its end (the creator went to the Factory floor): the chat sends them back there."""
        return (self.gate.root / FINISHED).exists()

    def install_claude_early(self) -> None:
        """Claude Code is installed the moment setup starts, while the user signs in: the welcome screen
        and the Claude step then find it there (or join this install) instead of waiting for it."""
        if self.fake or shutil.which("claude"):
            return
        env = dict(os.environ, STUDIO_NO_TTY="1")
        self.claude_job = Job(actions.install_deps("claude"), env, "install_claude")

    def _early_claude(self, name: str) -> "Optional[Job]":
        """The early install, while it runs or once it worked, for the steps that would install it again."""
        job = self.claude_job
        if job is None or name not in ("install_claude", "install_deps"):
            return None
        return job if job.thread.is_alive() or job.ok else None

    def _stands_on(self, name: str, spec: "actions.Spec", env: Dict[str, str]) -> List[Job]:
        """Commands that run in the studio image wait for the download; all but `init` also wait for
        `init`, which the chat no longer waits for. A failed `init` is tried again."""
        argv = spec.argv
        if argv[:1] != ["./studio.sh"] or argv[1:2] == ["detect"] or argv[1:3] == ["auth", "claude-code"]:
            return []
        waits = [self.image_job] if self.image_job else []
        if name != "init" and self.init_job and self.init_spec:
            if self.init_job.done and not self.init_job.ok:
                self.init_job = Job(self.init_spec, env, "init", self.fake, list(waits))
            waits.append(self.init_job)
        return waits

    def start(self, name: str, params: Dict[str, Any]) -> str:
        spec = actions.build(name, params, ROOT)          # ValueError for anything not allowed
        actions.local_bin_on_path()                       # finds a `claude` the early install just put there
        early = self._early_claude(name)
        if self.fake:
            spec = actions.Spec(func=fake.job(name, params if isinstance(params, dict) else {}, spec))
        env = dict(os.environ)
        env.update(spec.env)
        env["STUDIO_NO_TTY"] = "1"
        if early is not None and name == "install_claude":
            job = early                                   # the same install, not a second one
        else:                                             # install_deps: Docker after it (the script skips claude)
            job = Job(spec, env, name, self.fake, ([early] if early else []) + self._stands_on(name, spec, env))
        if name == "init":
            self.init_job, self.init_spec = job, spec
        jid = secrets.token_hex(6)
        with self.lock:
            now = time.time()
            for k in [k for k, j in self.jobs.items() if j.done and now - j.started > JOB_KEEP]:
                del self.jobs[k]
            self.jobs[jid] = job
        return jid


def make_handler(app: App):
    allowed_hosts = {f"localhost:{app.port}", f"127.0.0.1:{app.port}", f"[::1]:{app.port}"}

    class Handler(BaseHTTPRequestHandler):
        server_version = "reel-studio-setup"
        sys_version = ""

        def log_message(self, fmt: str, *args: Any) -> None:
            pass

        def _send(self, code: int, body: bytes, ctype: str, cookie: str = "") -> None:
            self.send_response(code)
            if cookie:
                self.send_header("Set-Cookie", cookie)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP.replace("{dash}", self._dashboard_origin()))
            self.end_headers()
            self.wfile.write(body)

        def _json(self, data: Any, code: int = 200, cookie: str = "") -> None:
            self._send(code, json.dumps(data, default=str).encode(), "application/json; charset=utf-8", cookie)

        def _token(self) -> str:
            return auth.token_from(self.headers.get("Cookie") or "")

        def _allowed(self) -> bool:
            """No account yet, or signed in. Else 401."""
            who = app.gate.state(self._token())
            if who["signed_in"] or not who["account"]:
                return True
            self._json({"error": "sign in first", "signin": True}, 401)
            return False

        def _auth_post(self, path: str, body: Dict[str, Any]) -> None:
            if path == "/api/logout":
                app.gate.sign_out(self._token())
                return self._json({"ok": True}, cookie=auth.cookie("", max_age=0, secure=False))
            if path == "/api/signup" and not self._allowed():
                return None
            email, password = str(body.get("email") or ""), str(body.get("password") or "")
            try:
                held = signin._read(app.gate.root / auth.HELD)
                if app.fake and path == "/api/login" and email.strip() and password \
                        and email.strip().lower() != held.get("email"):
                    # dummy pages: a new email signs in with any password (it becomes the fake account);
                    # the account's own email still needs its password, so the wrong-password path works
                    auth.write_private(app.gate.root / auth.HELD, {"email": email.strip().lower(),
                                                                   "password_hash": auth.hash_password(password)})
                token = (app.sign_up if path == "/api/signup" else app.gate.sign_in)(email, password)
            except signin.SignInError as exc:
                return self._json({"error": str(exc), "hint": exc.hint}, exc.code)
            except auth.AuthError as exc:
                return self._json({"error": str(exc), "hint": exc.hint}, 400)
            return self._json({"ok": True, "email": email.strip().lower()},
                              cookie=auth.cookie(token, secure=False))

        def _host_ok(self) -> bool:
            if (self.headers.get("Host") or "") not in allowed_hosts:
                self._json({"error": "open this page at http://localhost:%d" % app.port}, 403)
                return False
            return True

        def do_GET(self) -> None:  # noqa: N802
            if not self._host_ok():
                return
            path, _, query = self.path.partition("?")
            if path in ("/", "/index.html"):
                if app.finished() and "mode=" not in query:       # setup is over: back to the floor
                    return self._redirect(self._dashboard() + "/#/floor")
                return self._static("index.html")
            if path.startswith("/static/"):
                return self._static(path[len("/static/"):])
            if path == "/api/hello":
                return self._json({"token": app.token, "fake": app.fake, "finished": app.finished(),
                                   "ssh": actions.ssh_forward(actions.dashboard_port(ROOT)),
                                   "dashboard": self._dashboard(),
                                   "waiting": app.gate.waiting(), **app.gate.state(self._token())})
            if path == "/api/term/read":
                return self._term_read()
            if (VOICE.match(path) or JOB.match(path)) and not self._allowed():
                return None
            if m := VOICE.match(path):
                return self._voice(m.group(1))
            if m := JOB.match(path):
                job = app.jobs.get(m.group(1))
                return self._json(job.view()) if job else self._json({"error": "no such job"}, 404)
            return self._json({"error": "not found"}, 404)

        def do_POST(self) -> None:  # noqa: N802
            if not self._host_ok():
                return
            if not secrets.compare_digest(self.headers.get("X-Setup-Token") or "", app.token):
                return self._json({"error": "bad token: reload the page"}, 403)
            try:
                size = min(int(self.headers.get("Content-Length") or 0), 64 * 1024)
                body = json.loads(self.rfile.read(size) or b"{}")
            except ValueError:
                return self._json({"error": "bad JSON"}, 400)
            path = self.path.split("?", 1)[0]
            if not isinstance(body, dict):
                return self._json({"error": "bad JSON"}, 400)
            if path in ("/api/signup", "/api/login", "/api/logout"):
                return self._auth_post(path, body)
            if path != "/api/track" and not self._allowed():
                return None
            if path == "/api/do":
                try:
                    jid = app.start(str(body.get("action") or ""), body.get("params") or {})
                except ValueError as exc:
                    return self._json({"error": str(exc)}, 400)
                return self._json({"job": jid})
            if path.startswith("/api/term/"):
                return self._term_post(path, body)
            if path == "/api/track":
                telemetry.page_event("setup", body, env_file=ROOT / ".env", fake=app.fake)
                return self._json({"ok": True})
            if path == "/api/finish":
                if body.get("setup"):                        # the first setup, not "add a channel"
                    try:
                        (app.gate.root / FINISHED).touch()
                    except OSError:
                        pass
                self._json({"ok": True})
                app.terms.stop_all()
                app.stop.set()
                return None
            return self._json({"error": "not found"}, 404)

        # ---- the in-page terminal (pty_term): the body's `data` goes to the command's stdin only,
        # never to a log, a job or telemetry
        def _term_read(self) -> None:
            if not secrets.compare_digest(self.headers.get("X-Setup-Token") or "", app.token):
                return self._json({"error": "bad token: reload the page"}, 403)
            if not self._allowed():
                return None
            q = urllib.parse.parse_qs(urllib.parse.urlsplit(self.path).query)
            try:
                since = max(int((q.get("since") or ["0"])[0]), 0)
            except ValueError:
                return self._json({"ok": False, "error": "bad since"}, 400)
            try:
                term = app.terms.get((q.get("id") or [""])[0])
            except pty_term.TermError as exc:
                return self._json({"ok": False, "error": str(exc)}, 404)
            return self._json({"ok": True, **term.read(since)})

        def _term_post(self, path: str, body: Dict[str, Any]) -> None:
            try:
                if path == "/api/term/start":
                    return self._json({"ok": True, "id": app.terms.start(body)})
                if path == "/api/term/input":
                    app.terms.write(body.get("id"), body.get("data"))
                    return self._json({"ok": True})
                if path == "/api/term/stop":
                    app.terms.stop(body.get("id"))
                    return self._json({"ok": True})
            except pty_term.TermError as exc:
                return self._json({"ok": False, "error": str(exc)}, 404 if "no such" in str(exc) else 400)
            except ValueError as exc:
                return self._json({"ok": False, "error": str(exc)}, 400)
            except OSError:
                return self._json({"ok": False, "error": "the terminal has ended"}, 409)
            return self._json({"error": "not found"}, 404)

        def _dashboard(self) -> str:
            """Its address on the creator's domain when it has one (works from anywhere), else next to
            this page's host name (the cookie's host name)."""
            public = actions.dashboard_public_url(ROOT)
            if public:
                return public
            name = (self.headers.get("Host") or "localhost").rsplit(":", 1)[0]
            return "http://%s:%s" % (name, actions.dashboard_port(ROOT))

        def _dashboard_origin(self) -> str:
            """For the page's connect-src: the last screen checks that this browser can open the dashboard
            before it leaves setup (on a server the dashboard's port may not be brought over yet)."""
            u = urllib.parse.urlsplit(self._dashboard())
            origin = f"{u.scheme}://{u.netloc}"
            return " " + origin if u.scheme in ("http", "https") and re.fullmatch(r"[A-Za-z0-9.:\[\]-]+", u.netloc) else ""

        def _redirect(self, url: str) -> None:
            self.send_response(302)
            self.send_header("Location", url)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def _static(self, name: str) -> None:
            if name not in STATIC_FILES:
                return self._json({"error": "not found"}, 404)
            self._send(200, (STATIC / name).read_bytes(), STATIC_FILES[name])

        def _voice(self, name: str) -> None:
            root = fake.ROOT if app.fake else ROOT
            folder = (root / VOICE_DIR).resolve()
            f = (folder / name).resolve()
            if f.parent != folder or not f.is_file():
                return self._json({"error": "not found"}, 404)
            self._send(200, f.read_bytes(), "audio/mpeg")

    return Handler


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(prog="setup", description="Set up reel-studio in the browser")
    ap.add_argument("--port", type=int, default=int(os.environ.get("SETUP_PORT") or 4019))
    ap.add_argument("--no-open", action="store_true", help="don't open the browser")
    ap.add_argument("--open-path", default="/", choices=("/", "/?mode=connect", "/?mode=channel"),
                    help="the page to open: /?mode=connect is only the step that connects accounts")
    ap.add_argument("--fake", action="store_true", default=os.environ.get("SETUP_FAKE") == "1",
                    help="click through the chat with canned answers; nothing is installed or run")
    args = ap.parse_args(argv)
    actions.local_bin_on_path()      # find a `claude` or `docker` installed by setup
    app = App(args.port, fake_mode=args.fake)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), make_handler(app))
    except OSError as exc:
        print(f"error: port {args.port} is busy ({exc}); try SETUP_PORT=4029 ./setup.sh", file=sys.stderr)
        return 1
    server.daemon_threads = True
    url = f"http://localhost:{args.port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()
    if not app.fake:
        app.prefetch()
        app.install_claude_early()
    if app.fake:
        print("FAKE MODE: nothing is installed, nothing is run; every answer is canned.", file=sys.stderr)
    print(f"Setup is open in your browser: {url}\n(leave this window open; Ctrl-C stops it)", file=sys.stderr)
    if forward := actions.ssh_forward(str(args.port), actions.dashboard_port(ROOT)):
        print(f"This is a server: on your own computer run\n  {forward}\nthen open {url} there "
              "(the same command opens the dashboard when setup ends).", file=sys.stderr)
    if telemetry.enabled(ROOT / ".env"):
        print("Reel Studio sends anonymous usage counts (docs/telemetry.md). "
              "Turn them off: STUDIO_TELEMETRY=0 ./setup.sh", file=sys.stderr)
    if not args.no_open:
        webbrowser.open(url + ("" if args.open_path == "/" else args.open_path))
    try:
        while not app.stop.wait(0.5):
            pass
        time.sleep(0.5)          # let the last response go out
    except KeyboardInterrupt:
        pass
    app.terms.stop_all()
    server.shutdown()
    print("Setup finished.", file=sys.stderr)
    return 0
