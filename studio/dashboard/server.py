"""`studio dashboard`: the studio's web page (standard library only). It reads the database and
changes things only through the same functions and commands as the CLI (AGENTS.md).

Reads (GET):
  /                           the page (static/index.html, app.css, app.js)
  /api/hello                  {"token", "user"}: the per-run token every write must carry (X-Studio-Token);
                              user: the signed-in email on the public address (null on localhost)
  /api/status                 every video by status (status.overview) + the top figures + needs
  /api/needs                  what needs you (studio/needs.py)
  /api/videos[?stage&channel&since]   every video (Table; cli_floor.videos)
  /api/videos/<id>            one video (status.video)
  /api/upnext                 the idea queue of every line, in the order they get made
  /api/calendar?from&to       posts, free posting times and Ready posts (dashboard/calendar.py)
  /api/posts/<id>             one post for the side peek
  /api/channels/<slug>        the channel page
  /api/telegram {"step"}      Telegram setup through the channel helper (token, start, wait, unlink)
  /api/connections            accounts (WP5 `account list`), Telegram (`notify status`)
  /api/views, /api/ui         saved views, what the page remembers (first visit, Getting started)
  /media/<id>/final.mp4|cover.jpg|voice.mp3|frames/<t>.jpg   (Range requests, so players can seek)
  /healthz                    "ok"

Writes (POST, JSON body; refused without the token):
  /api/run {"argv": [...]}    one whitelisted ./studio.sh command, run in this process (RUNNABLE);
                              the answer is the command's own --json object
  /api/topics/cancel|restore|script|add|move|find, /api/views/save|delete, /api/ui,
  /api/needs/dismiss, /api/posts/<id>/cover-file (an image body), /api/track
  /api/stories/<id>/post {"when": "now"|"next"|WHEN}   post a finished video that never got a post
                              (`post add <id> --to WHEN [--yes]`; the answer is that command's --json)
  /oauth/..., /api/accounts...   handed to studio.connect.web (Direct Connect) when it is installed

Security (docs/dashboard.md): compose publishes it on 127.0.0.1 only. Every request must name a local
Host (localhost, 127.0.0.1, [::1], *.localhost; DASHBOARD_HOSTS adds more), which keeps out DNS
rebinding, or the public address `./studio.sh tunnel dashboard` sets up (DASHBOARD_PUBLIC_URL).
Once the studio has an account every request, local or public, needs a signed-in session (email and
password, 24 hours, studio/dashboard/auth.py); without one, pages go to /login and the API answers 401.
Writes need the per-run token from /api/hello, which only this page can read
(no CORS), plus a SameSite=Strict cookie with the same token, and a same-origin Origin when sent."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import logging
import mimetypes
import os
import re
import secrets
import shlex
import shutil
import tempfile
import threading
import time
from datetime import date, datetime, timedelta, timezone
from http import HTTPStatus  # noqa: F401 - kept for callers
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote

import httpx

from studio import config, db
from studio.dashboard import auth, status

log = logging.getLogger("studio.dashboard")

STATIC = Path(__file__).parent / "static"
STATIC_FILES = {"index.html": "text/html; charset=utf-8", "app.css": "text/css; charset=utf-8",
                "login.html": "text/html; charset=utf-8", "login.css": "text/css; charset=utf-8",
                "login.js": "text/javascript; charset=utf-8",
                "app.js": "text/javascript; charset=utf-8", "calendar.js": "text/javascript; charset=utf-8",
                "peek.js": "text/javascript; charset=utf-8", "analytics.js": "text/javascript; charset=utf-8", "favicon.svg": "image/svg+xml",
                **{f"rocco-{n}.png": "image/png" for n in ("head", "wave", "think", "cheer", "read")}}
CSP = ("default-src 'self'; img-src 'self' data:; media-src 'self'; script-src 'self'; "
       "style-src 'self' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
VIDEO = re.compile(r"^/api/videos/(\d{1,18})$")
POST = re.compile(r"^/api/posts/(\d{1,18})$")
POST_STATS = re.compile(r"^/api/analytics/posts/(\d{1,18})$")
COVER_FILE = re.compile(r"^/api/posts/(\d{1,18})/cover-file$")
VIDEO_UPLOAD = "/api/videos/upload"     # a video added by hand: the file is the body, the rest is the query
CHANNEL = re.compile(r"^/api/channels/([a-z0-9][a-z0-9_-]{0,63})$")
CHANNEL_TEST = re.compile(r"^/api/channels/([a-z0-9][a-z0-9_-]{0,63})/test$")
TEST = re.compile(r"^/api/tests/(\d{1,18})$")
STORY_POST = re.compile(r"^/api/stories/(\d{1,18})/post$")
VOICE_SAMPLE = re.compile(r"^/api/voices/([A-Za-z0-9_.-]{1,80})/sample\.mp3$")
MEDIA = re.compile(r"^/media/(\d{1,18})/(final\.mp4|cover\.jpg|voice\.mp3|frames/\d{1,5}\.\d\.jpg)$")
RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
CHANNELS_TTL = 10.0
KOKORO_TTL = 30.0
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")

# ./studio.sh commands the page may run (POST /api/run): first words -> what the page uses them for.
RUNNABLE = {
    "post move", "post book", "post add", "post unschedule", "post fill", "post now", "post undo", "post retry", "post skip",
    "post frames", "post cover", "post caption", "post show", "post list", "post swap", "post shift", "post duplicate",
    "post delete", "post platforms", "post settings", "post preview", "post send",
    "story add", "story approve", "story redo", "story stop", "story retry",
    "season approve", "budget set", "channel on", "channel off", "channel slots", "channel posting", "channel show",
    "account list", "account pause", "account resume", "account assign", "account unassign", "account disconnect",
    "notify status", "notify events", "notify test", "publish status", "needs list", "video list",
    "view save", "view list", "view delete", "topics move", "channel look", "skills list",
    "channel edit", "channel prompt", "channel telling", "channel ending", "channel website", "voices list",
}
# These change files on this computer (channels/ is read-only in the stack) or read its ~/.claude/skills:
# the dashboard hands them to the channel helper that ./studio.sh up starts (studio/channelhost.py).
ON_HOST = {"channel slots", "channel posting", "channel look", "skills list", "channel edit", "channel prompt",
           "channel telling", "channel ending", "channel website", "budget set"}
READS_ONLY = {"channel slots": ("--add", "--remove", "--set"), "channel posting": ("--auto", "--hold", "--days"),
              "channel look": ("--look", "--skill", "--skill-style", "--colors", "--no-skill"),
              "channel prompt": ("--set", "--reset"),
              "channel ending": ("--ending", "--ending-line", "--ending-mode", "--ending-url")}
BY_YOU = {"post move", "post book", "post add", "post unschedule", "post fill", "post now", "post undo", "post swap",
          "post shift", "post retry", "post skip", "post duplicate", "post delete", "post settings", "post platforms"}


def host_ok(host: str) -> bool:
    """Is `host` (a Host header) this machine? No DNS name but localhost: DNS rebinding stays out."""
    host = (host or "").strip().lower()
    name = host[1:].split("]")[0] if host.startswith("[") else host.rsplit(":", 1)[0]
    extra = {h.strip().lower() for h in (os.environ.get("DASHBOARD_HOSTS") or "").split(",") if h.strip()}
    return bool(name) and (name in LOCAL_HOSTS or name.endswith(".localhost") or name in extra)


def public_ok(host: str) -> bool:
    """Is `host` the dashboard's public address (DASHBOARD_PUBLIC_URL, `./studio.sh tunnel dashboard`)?
    Such a request needs a signed-in session (studio/dashboard/auth.py, Handler._host_ok)."""
    want = auth.public_host()
    name = (host or "").strip().lower().rsplit(":", 1)[0]
    return bool(want) and name == want


class App:
    """What every request shares: settings, channels (re-read every few seconds, so channel
    and topic edits show without a restart), storage, the script cache and the
    per-run write token."""

    def __init__(self, settings: dict[str, Any], config_path: str | None = None):
        from studio.providers import make_storage
        self.settings = settings
        self.config_path = config_path or os.environ.get("STUDIO_CONFIG") or "studio.yaml"
        self.storage = make_storage(settings)
        self.scripts = status.Scripts(self.storage)
        self.token = secrets.token_hex(16)
        self._channels: dict[str, dict[str, Any]] = {}
        self._channels_at = 0.0
        self._kokoro: dict[str, Any] | None = None
        self._kokoro_at = 0.0
        self._lock = threading.Lock()
        self._cli_lock = threading.Lock()
        self._commands: dict[str, bool] = {}
        self._cache_dir = Path(tempfile.mkdtemp(prefix="studio-dashboard-"))

    def channels(self, fresh: bool = False) -> dict[str, dict[str, Any]]:
        with self._lock:
            if fresh or time.monotonic() - self._channels_at > CHANNELS_TTL:
                self._channels = config.reload_channels(self.settings, self._channels, log)
                self._channels_at = time.monotonic()
            return self._channels

    def kokoro(self) -> dict[str, Any] | None:
        tts = self.settings.get("tts") or {}
        if tts.get("provider") != "kokoro" or not tts.get("url"):
            return None
        with self._lock:
            if self._kokoro is None or time.monotonic() - self._kokoro_at > KOKORO_TTL:
                try:
                    r = httpx.get(str(tts["url"]).rstrip("/") + "/health", timeout=3.0)
                    self._kokoro = {"ok": r.status_code < 400, "error": None if r.status_code < 400
                                    else f"HTTP {r.status_code}"}
                except httpx.HTTPError as exc:
                    self._kokoro = {"ok": False, "error": type(exc).__name__}
                self._kokoro_at = time.monotonic()
            return self._kokoro

    def conn(self):
        return db.connect(self.settings, read_only=True)

    def write_conn(self):
        return db.connect(self.settings)

    def has_command(self, words: str) -> bool:
        """Is `words` (e.g. "channel slots") a command of this build? Other parts of the studio add
        commands over time; the page offers a control only when its command exists."""
        import argparse

        from studio import cli
        if words not in self._commands:
            p: Any = cli.build_parser()
            found = True
            for w in words.split():
                sub = next((a for a in p._actions if isinstance(a, argparse._SubParsersAction)), None)
                if sub is None or w not in sub.choices:
                    found = False
                    break
                p = sub.choices[w]
            self._commands[words] = found
        return self._commands[words]

    def run_cli(self, argv: list[str]) -> dict[str, Any]:
        """One ./studio.sh command in this process, as `--json`: its JSON object."""
        from studio import cli
        argv = [str(a) for a in argv]
        if any(a == "--config" or a.startswith("--config=") or a.startswith("--env") for a in argv):
            return {"ok": False, "error": "the page can't choose the settings file"}
        words = " ".join(argv[:2])
        if words not in RUNNABLE:
            return {"ok": False, "error": f"the page can't run {words!r}", "hint": f"./studio.sh {shlex.join(argv)}"}
        if not self.has_command(words):
            return {"ok": False, "error": f"this build has no {words!r} command yet",
                    "hint": "update reel-studio (git pull, ./studio.sh up)"}
        if words in ON_HOST and self._changes(words, argv):
            data = self.host("POST", "/v1/run", {"argv": argv})
            if words.startswith("channel "):
                self.channels(fresh=True)
            data.setdefault("command", "./studio.sh " + shlex.join(argv))
            return data
        if words in BY_YOU and "--by" not in argv:
            argv += ["--by", "you"]
        if "--json" not in argv:
            argv.append("--json")
        buf = io.StringIO()
        with self._cli_lock, contextlib.redirect_stdout(buf):
            try:
                cli.main(["--config", self.config_path, *argv])
            except SystemExit:
                pass
        lines = [ln for ln in buf.getvalue().strip().splitlines() if ln.startswith("{")]
        try:
            data = json.loads(lines[-1]) if lines else {"ok": False, "error": "the command printed nothing"}
        except ValueError:
            data = {"ok": False, "error": "the command's answer was not JSON"}
        if words.startswith(("channel ", "budget ")):
            self.channels(fresh=True)
        data.setdefault("command", "./studio.sh " + shlex.join([a for a in argv if a != "--json"]))
        return data

    @staticmethod
    def _changes(words: str, argv: list[str]) -> bool:
        """Does this command write (or need this computer)? Plain reads run here, in the stack."""
        if words == "channel telling":                       # `channel telling <slug> <style>` writes
            return len([a for a in argv if not a.startswith("--")]) > 3
        flags = READS_ONLY.get(words)
        return flags is None or any(a.split("=")[0] in flags for a in argv)

    def host(self, method: str, path: str, body: dict[str, Any] | None = None, timeout: float = 620.0) -> dict[str, Any]:
        """A call to the channel helper on this computer (CHANNEL_HOST_URL/TOKEN, set by ./studio.sh up)."""
        url, token = os.environ.get("CHANNEL_HOST_URL", ""), os.environ.get("CHANNEL_HOST_TOKEN", "")
        if not url or not token:
            return {"ok": False, "error": "the channel helper is not running, so the page can't change channel files",
                    "hint": "run ./studio.sh up on your computer (it starts the helper), then try again", "no_host": True}
        try:
            r = httpx.request(method, url.rstrip("/") + path, json=body, timeout=timeout,
                              headers={"X-Channel-Token": token})
            data = r.json()
        except (httpx.HTTPError, ValueError) as e:
            return {"ok": False, "error": f"the channel helper did not answer ({type(e).__name__})",
                    "hint": "run ./studio.sh up on your computer, then try again", "no_host": True}
        return data if isinstance(data, dict) else {"ok": False, "error": "the channel helper answered oddly"}

    def media_path(self, key: str) -> Path:
        """A local file for a storage key: the file itself for local storage, else a cached copy."""
        local = getattr(self.storage, "_path", None)
        if local is not None:
            return local(key)
        dest = self._cache_dir / key
        if not dest.is_file():
            dest.parent.mkdir(parents=True, exist_ok=True)
            tmp = dest.with_suffix(dest.suffix + ".part")
            self.storage.get(key, tmp)
            tmp.replace(dest)
        return dest


def _connect_web():
    try:
        from studio.connect import web  # Direct Connect (WP5); absent in older builds
        return web
    except ImportError:
        return None


def _day(text: str | None, default: date) -> date:
    try:
        return date.fromisoformat(text) if text else default
    except ValueError:
        return default


def _settings_of(ch: dict[str, Any]) -> dict[str, Any]:
    from studio.cli_channels import settings_of
    return settings_of(ch)


def _look(ch: dict[str, Any]) -> dict[str, Any]:
    from studio.cli_channels import look_of
    return look_of(ch)


STATIC_REF = re.compile(rb'(/static/[\w.-]+\.(?:js|css))"')
_static_version: list[str] = []


def static_version() -> str:
    """A short hash of the page's files, made once per run: changes with every build."""
    if not _static_version:
        h = hashlib.sha256()
        for name in sorted(STATIC_FILES):
            h.update(name.encode() + (STATIC / name).read_bytes())
        _static_version.append(h.hexdigest()[:10])
    return _static_version[0]


# the views that list channels: the shipped demo channel stays out of them until it is used (status.shown)
LISTS = {"/api/status", "/api/needs", "/api/upnext", "/api/calendar", "/api/analytics"}

# what is answered without a session: the login page and what it needs
OPEN_PATHS = {"/login", "/auth/state", "/auth/login", "/auth/logout", "/static/login.css", "/static/login.js",
              "/static/favicon.svg", "/static/rocco-wave.png"}
SESSION_CACHE = 60.0   # seconds a checked session is trusted before the database is asked again
FIRST_CHANNEL_KEY = "first_channel_offered"   # ui_state: the first-channel chat was opened after sign-in


def make_handler(app: App):
    limiter = auth.Limiter()
    sessions: dict[str, tuple[str, float]] = {}   # token -> (email, trusted until)
    sessions_lock = threading.Lock()

    has_account: list[bool] = []   # set once an account exists; accounts are never all removed in use

    def account_made() -> bool:
        """Does the studio have its first account yet? A database that can't answer counts as yes,
        so a hiccup never opens the dashboard without a sign-in."""
        if has_account:
            return True
        try:
            with app.conn() as c:
                made = auth.count(c) > 0
        except Exception:  # noqa: BLE001
            log.exception("account check failed")
            return True
        if made:
            has_account.append(True)
        return made

    def studio_used() -> bool:
        """Has the studio been set up (a channel of its own, or the demo in use)? Before that, a visit
        goes to the setup chat. A database that can't answer counts as yes."""
        try:
            with app.conn() as c:
                return bool(status.shown(c, app.channels()))
        except Exception:  # noqa: BLE001
            log.exception("setup check failed")
            return True

    def session_email(token: str) -> str | None:
        if not token:
            return None
        now = time.monotonic()
        with sessions_lock:
            hit = sessions.get(token)
        if hit and hit[1] > now:
            return hit[0]
        try:
            with app.conn() as c:
                found = auth.session(c, token)
        except Exception:  # noqa: BLE001 - no database answer means no entry
            log.exception("session check failed")
            return None
        with sessions_lock:
            if len(sessions) > 5000:
                sessions.clear()
            if found:   # never trusted past the session's own end
                sessions[token] = (found[0], now + min(SESSION_CACHE, found[1]))
            else:
                sessions.pop(token, None)
        return found[0] if found else None

    def forget_sessions() -> None:
        with sessions_lock:
            sessions.clear()

    class Handler(BaseHTTPRequestHandler):
        server_version = "reel-studio-dashboard"
        sys_version = ""

        def log_message(self, fmt: str, *args: Any) -> None:  # quiet: one line per error only
            log.debug("%s " + fmt, self.address_string(), *args)

        def _headers(self, code: int, ctype: str, length: int | None, extra: dict[str, str] | None = None):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            if length is not None:
                self.send_header("Content-Length", str(length))
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Content-Security-Policy", CSP)
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()

        def _send(self, code: int, body: bytes, ctype: str, extra: dict[str, str] | None = None) -> None:
            self._headers(code, ctype, len(body), extra)
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, data: Any, code: int = 200, extra: dict[str, str] | None = None) -> None:
            body = json.dumps(data, default=str, separators=(",", ":")).encode()
            self._send(code, body, "application/json; charset=utf-8", {"Cache-Control": "no-store", **(extra or {})})

        def _error(self, code: int, message: str, hint: str = "") -> None:
            self._json({"ok": False, "error": message, **({"hint": hint} if hint else {})}, code)

        def _public(self) -> bool:
            """Is this request on the public dashboard address (`tunnel dashboard`)?"""
            return public_ok(self.headers.get("Host") or "")

        def _local(self) -> bool:
            return host_ok(self.headers.get("Host") or "")

        def _who(self) -> str | None:
            """The signed-in email, else None."""
            return session_email(auth.token_from(self.headers.get("Cookie") or ""))

        def _host_ok(self) -> bool:
            """A local or the public Host, else 403. Then: the login page and its files, or a signed-in
            session. On this computer, while there is no account yet, every page leads to making it."""
            path = self.path.partition("?")[0]
            local = self._local()
            if not local and not self._public():
                self._error(403, "open this page at http://localhost (this machine only)")
                return False
            if path in OPEN_PATHS or self._who():
                return True
            # a platform's sign-in coming back: guarded by its one-time `state`, as on port 4021
            if self.command == "GET" and CALLBACK_PATH.fullmatch(path):
                return True
            if local and not account_made():
                if path in ("/auth/setup", "/setup"):
                    return True
                if self._page(path) and not studio_used():   # never set up: the setup chat does it all
                    self._send(303, b"", "text/plain; charset=utf-8", {"Location": "/setup", "Cache-Control": "no-store"})
                    return False
                return self._to_login(path, "make the studio's account first",
                                      "open http://localhost:4020/login on this computer")
            return self._to_login(path, "sign in first", "open the dashboard and sign in")

        def _page(self, path: str) -> bool:
            return self.command in ("GET", "HEAD") and not path.startswith(("/api/", "/media/"))

        def _to_login(self, path: str, message: str, hint: str) -> bool:
            """Pages go to /login (and back after it); the API and media answer 401."""
            if self._page(path):
                where = "/login" + ("" if path == "/" else "?next=" + quote(self.path, safe=""))
                self._send(303, b"", "text/plain; charset=utf-8", {"Location": where, "Cache-Control": "no-store"})
            else:
                self._error(401, message, hint)
            return False

        def _setup_chat(self, mode: str) -> None:
            """GET /setup[?mode=channel]: start the setup chat on this computer (the channel helper does it)
            and go there. Without the helper, a studio with no account goes to its first-account form."""
            if not self._local():
                return self._error(403, "the setup chat runs on the studio computer")
            where = self._chat_at(mode)
            if where:
                return self._send(303, b"", "text/plain; charset=utf-8", {"Location": where, "Cache-Control": "no-store"})
            if not account_made():
                return self._send(303, b"", "text/plain; charset=utf-8", {"Location": "/login", "Cache-Control": "no-store"})
            msg = "The setup chat can't be started from here. On the studio computer, run ./setup.sh in the reel-studio folder.\n"
            return self._send(503, msg.encode(), "text/plain; charset=utf-8", {"Cache-Control": "no-store"})

        def _chat_at(self, mode: str) -> str | None:
            """Start the setup chat through the channel helper; its address, or None without a helper."""
            res = app.host("POST", "/v1/setup", timeout=20)
            if not (res.get("ok") and isinstance(res.get("port"), int)):
                return None
            name = (self.headers.get("Host") or "localhost").rsplit(":", 1)[0] or "localhost"
            return f"http://{name}:{res['port']}/" + ("?mode=channel" if mode == "channel" else "")

        def _first_channel_chat(self) -> str | None:
            """Signed in on this computer with no channel of its own yet (the demo doesn't count, even
            used): the setup chat's first-channel step, once per studio, so every new account starts
            with onboarding. None when it was offered already, or the chat can't start here."""
            if not self._local() or any(s != status.DEMO for s in app.channels()):
                return None
            try:
                with app.conn() as c:
                    row = c.execute("select 1 from ui_state where key = %s", (FIRST_CHANNEL_KEY,)).fetchone()
            except Exception:  # noqa: BLE001
                log.exception("first channel check failed")
                return None
            if row:
                return None
            where = self._chat_at("channel")
            if where:   # offered once: skipping the chat comes back to the dashboard, not here again
                try:
                    from studio import cli_floor
                    with app.write_conn() as c:
                        cli_floor.ui_set(c, FIRST_CHANNEL_KEY, True)
                except Exception:  # noqa: BLE001
                    log.exception("first channel mark failed")
                    return None
            return where

        def _client(self) -> str:
            """The visitor's address: Cloudflare's header through the tunnel, else the socket's."""
            sent = self.headers.get("CF-Connecting-IP") if self._public() else None
            return (sent or self.client_address[0] or "").strip()[:64]

        def _auth_state(self) -> None:
            try:
                with app.conn() as c:
                    users = auth.count(c)
            except Exception:  # noqa: BLE001
                log.exception("auth state")
                return self._error(503, "the studio's database isn't ready", "./studio.sh up")
            url = os.environ.get("DASHBOARD_PUBLIC_URL") or ""
            token = auth.token_from(self.headers.get("Cookie") or "")
            found = None
            if token:
                with app.conn() as c:
                    found = auth.session(c, token)
            self._json({"ok": True, "users": users, "local": self._local(), "signed_in": bool(found),
                        "email": found[0] if found else None,
                        "expires_in": int(found[1]) if found else 0, "public_url": url or None})

        def _auth_post(self, path: str) -> None:
            """POST /auth/login, /auth/setup (first account, this computer only), /auth/logout."""
            origin, host = self.headers.get("Origin"), self.headers.get("Host") or ""
            if origin is not None and origin not in (f"http://{host}", f"https://{host}"):
                return self._error(403, "not allowed from another site")
            if path == "/auth/logout":
                token = auth.token_from(self.headers.get("Cookie") or "")
                try:
                    with app.write_conn() as c:
                        auth.sign_out(c, token)
                except Exception:  # noqa: BLE001
                    log.exception("sign out")
                forget_sessions()
                return self._json({"ok": True}, extra={
                    "Set-Cookie": auth.cookie("", max_age=0, secure=self._public())})
            try:
                body = self._body(8 * 1024)
                email, password = str(body.get("email") or ""), str(body.get("password") or "")
            except (ValueError, AttributeError):
                return self._error(400, "send email and password")
            if path == "/auth/setup":
                if not self._local():
                    return self._error(403, "make the first account on the studio computer",
                                       "open http://localhost:4020/login there")
                try:
                    with app.write_conn() as c:
                        made = auth.first_user(c, email, password)
                        token = auth.sign_in(c, made, password)   # making the account signs you in
                except auth.AuthError as e:
                    return self._error(400, str(e), e.hint)
                except Exception:  # noqa: BLE001
                    log.exception("first account")
                    return self._error(503, "the studio's database isn't ready", "./studio.sh up")
                return self._json({"ok": True, "email": made},
                                  extra={"Set-Cookie": auth.cookie(token, secure=self._public())})
            # counted apart, so wrong tries on the public address never lock out this computer
            where = "public " if self._public() else "local "
            keys = (where + "ip:" + self._client(), where + "email:" + email.strip().lower())
            if limiter.blocked(*keys):
                return self._error(429, "too many tries: wait 15 minutes and try again")
            try:
                with app.write_conn() as c:
                    token = auth.sign_in(c, email, password)
            except Exception:  # noqa: BLE001
                log.exception("sign in")
                return self._error(503, "the studio's database isn't ready", "try again in a minute")
            if not token:
                limiter.fail(*keys)
                return self._error(401, "wrong email or password")
            limiter.clear(*keys)
            return self._json({"ok": True}, extra={"Set-Cookie": auth.cookie(token, secure=self._public())})

        def _token_ok(self) -> bool:
            """The per-run token in the header and in the SameSite cookie, and no other site's Origin."""
            sent = self.headers.get("X-Studio-Token") or ""
            cookie = re.search(r"(?:^|;\s*)rs_token=([0-9a-f]+)", self.headers.get("Cookie") or "")
            origin = self.headers.get("Origin")
            host = self.headers.get("Host") or ""
            return (secrets.compare_digest(sent, app.token) and cookie is not None
                    and secrets.compare_digest(cookie.group(1), app.token)
                    and (origin is None or origin in (f"http://{host}", f"https://{host}")))

        def _body(self, limit: int = 64 * 1024) -> Any:
            size = int(self.headers.get("Content-Length") or 0)
            if size > limit:
                raise ValueError("too big")
            return json.loads(self.rfile.read(size) or b"{}")

        def do_HEAD(self) -> None:  # noqa: N802
            self.do_GET()

        def do_PUT(self) -> None:  # noqa: N802
            self._error(405, "not allowed")

        def do_DELETE(self) -> None:  # noqa: N802
            self._error(405, "not allowed")

        # ---------- writes ----------

        def do_POST(self) -> None:  # noqa: N802
            path, _, query = self.path.partition("?")
            if not self._host_ok():
                return None
            if path in ("/auth/login", "/auth/setup", "/auth/logout"):
                return self._auth_post(path)
            web = _connect_web()
            if path.startswith("/oauth/") or path.startswith("/api/accounts"):
                return self._connect(web, "POST", path, query)
            if not self._token_ok():
                return self._error(403, "this page's key is out of date: reload the page")
            try:
                if m := COVER_FILE.match(path):
                    return self._cover_file(int(m.group(1)))
                if path == VIDEO_UPLOAD:
                    return self._video_upload(query)
                try:
                    body = self._body()
                except (ValueError, TypeError):
                    return self._error(400, "send a JSON object")
                if not isinstance(body, dict):
                    return self._error(400, "send a JSON object")
                return self._post(path, body)
            except (BrokenPipeError, ConnectionResetError):
                return None
            except Exception as exc:  # noqa: BLE001 - the page shows the message
                log.exception("POST %s failed", path)
                return self._error(500, f"{type(exc).__name__}: {exc}"[:300])

        def _post(self, path: str, body: dict[str, Any]) -> None:
            from studio import cli_floor
            from studio.cli_common import CliError
            if path == "/api/track":
                from studio import telemetry
                telemetry.page_event("dashboard", body)
                return self._json({"ok": True})
            if (m := CHANNEL_TEST.match(path)):
                from studio.cli_channels import queue_preview
                secs = body.get("seconds", 10)
                if not isinstance(secs, (int, float)) or not 5 <= secs <= 60:
                    return self._error(400, "seconds: 5 to 60")
                try:
                    with app.write_conn() as conn:
                        res = queue_preview(conn, app.settings, app.channels(), m.group(1), seconds=secs)
                except CliError as exc:
                    return self._error(409, str(exc), exc.hint)
                return self._json({"ok": True, **res})
            if path == "/api/telegram":      # the bot token passes through to the helper; never logged
                step = body.get("step")
                if step not in ("token", "start", "wait", "unlink"):
                    return self._error(400, "step: token, start, wait or unlink")
                fwd = {"step": step, **({"token": str(body.get("token") or "")} if step == "token" else {})}
                data = app.host("POST", "/v1/telegram", fwd, timeout=120)
                return self._json(data, 200 if data.get("ok") else 409)
            if path == "/api/host/up":
                return self._json(app.host("POST", "/v1/up", {}, timeout=10))
            if (m := STORY_POST.match(path)):
                when = str(body.get("when") or "next").strip()
                if not when or len(when) > 40:
                    return self._error(400, 'when: "now", "next" or a time like "sat 10:30"')
                argv = ["post", "add", m.group(1), "--to", when] + (["--yes"] if when.lower() == "now" else [])
                data = app.run_cli(argv)
                log.info("ran %s: %s", data.get("command"), "ok" if data.get("ok") else data.get("error"))
                return self._json(data, 200 if data.get("ok") else 409)
            if path == "/api/run":
                argv = body.get("argv")
                if isinstance(argv, str):
                    argv = shlex.split(argv.removeprefix("./studio.sh").strip())
                if not isinstance(argv, list) or not argv or len(argv) > 40:
                    return self._error(400, 'send {"argv": ["post", "move", "12", "--to", "sat"]}')
                data = app.run_cli(argv)
                log.info("ran %s: %s", data.get("command"), "ok" if data.get("ok") else data.get("error"))
                return self._json(data, 200 if data.get("ok") else 409)
            try:
                with app.write_conn() as conn:
                    if path == "/api/ui":
                        cli_floor.ui_set(conn, str(body.get("key") or ""), body.get("value"))
                        return self._json({"ok": True})
                    if path == "/api/needs/dismiss":
                        cli_floor.dismiss(conn, str(body.get("key") or ""))
                        return self._json({"ok": True})
                    if path == "/api/views/save":
                        res = cli_floor.view_save(conn, str(body.get("name") or ""), body.get("filters") or {},
                                                  str(body.get("page") or "calendar"))
                        return self._json({"ok": True, "view": res})
                    if path == "/api/views/delete":
                        return self._json({"ok": cli_floor.view_delete(conn, str(body.get("name") or ""))})
                    if path.startswith("/api/topics/"):
                        return self._topics(conn, path.rsplit("/", 1)[1], body)
            except CliError as exc:
                return self._error(409, str(exc), exc.hint)
            except ValueError as exc:
                return self._error(409, str(exc))
            return self._error(404, "not found")

        def _topics(self, conn, action: str, body: dict[str, Any]) -> None:
            from studio import cli_floor, refill
            slug, topic = str(body.get("channel") or ""), str(body.get("topic") or "").strip()
            ch = app.channels().get(slug)
            if not ch:
                return self._error(400, "unknown channel")
            if action == "find":
                started = refill.start(app.settings, ch, lambda: db.connect(app.settings))
                return self._json({"ok": True, "channel": slug, "started": started is not None,
                                   "note": "Looking for ideas. They show up here in a minute or two."
                                   if started else "Already looking for ideas for this line."})
            if action not in ("cancel", "restore", "script", "add", "move") or not topic:
                return self._error(400, "send {\"channel\": ..., \"topic\": ...}")
            if action == "add":
                to = body.get("to")
                done = cli_floor.add_idea(conn, ch, topic, int(to) if to else None)
                return self._json({"ok": True, "channel": slug, "topic": done})
            if action == "move":
                order = cli_floor.move_idea(conn, ch, topic, int(body.get("to") or 1))
                return self._json({"ok": True, "channel": slug, "order": order})
            if action == "script":
                fmt = body.get("format")
                res = refill.write_script(conn, app.channels(), app.settings, ch, topic, str(fmt) if fmt else None)
                log.info("idea script on %s: %s (story %s)", slug, topic, res["story_id"])
                return self._json({"ok": True, "channel": slug, **res})
            done = (refill.cancel if action == "cancel" else refill.restore)(conn, ch, topic)
            log.info("idea %s on %s: %s", "cancelled" if action == "cancel" else "restored", slug, done)
            return self._json({"ok": True, "channel": slug, "topic": done})

        def _cover_file(self, post_id: int) -> None:
            from studio import scheduler
            from studio.cli_common import CliError
            from studio.cli_posts import set_cover
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 < size <= 12 * 1024 * 1024:
                return self._error(400, "send an image of at most 12 MB")
            ext = {"image/png": ".png", "image/webp": ".webp"}.get(self.headers.get("Content-Type") or "", ".jpg")
            with tempfile.TemporaryDirectory(prefix="studio-upload-") as tmp:
                f = Path(tmp) / f"upload{ext}"
                f.write_bytes(self.rfile.read(size))
                with app.write_conn() as conn:
                    row = scheduler.get(conn, post_id)
                    if row is None:
                        return self._error(404, "no such post")
                    try:
                        res = set_cover(conn, app.storage, dict(row), file=str(f))
                    except CliError as exc:
                        return self._error(409, str(exc), exc.hint)
            return self._json({"ok": True, **res})

        def _video_upload(self, query: str) -> None:
            """`video add` from the page: the body is the file, streamed to disk in pieces (owner 2026-12-06)."""
            from urllib.parse import parse_qs

            from studio import manual
            from studio.cli_common import CliError
            q = {k: v[-1] for k, v in parse_qs(query, keep_blank_values=True).items()}
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 < size <= manual.MAX_BYTES:
                return self._error(400, "send a video of at most 1 GB")
            ext = Path(q.get("name") or "video.mp4").suffix.lower()
            if ext not in manual.VIDEO_TYPES:
                return self._error(400, "send .mp4, .mov, .m4v or .webm")
            when = q.get("when") or "next"
            with tempfile.TemporaryDirectory(prefix="studio-video-") as tmp:
                f = Path(tmp) / f"upload{ext}"
                left = size
                with f.open("wb") as fh:
                    while left > 0:
                        chunk = self.rfile.read(min(left, 1024 * 1024))
                        if not chunk:
                            return self._error(400, "the upload stopped part way: try again")
                        fh.write(chunk)
                        left -= len(chunk)
                with app.write_conn() as conn:
                    try:
                        res = manual.add_video(conn, app.settings, app.channels(), app.storage, q.get("channel") or "", f,
                                               title=q.get("title") or "", caption=q.get("caption") or "",
                                               fmt=q.get("format") or None, when=None if when == "ready" else when,
                                               by="you")
                    except CliError as exc:
                        return self._error(409, str(exc), exc.hint)
            log.info("video added by hand to %s: story %s, post %s", res["channel"], res["story"], res.get("post"))
            return self._json({"ok": True, **res})

        def _connect(self, web, method: str, path: str, query: str) -> None:
            if web is None:
                return self._error(404, "Direct Connect is not in this build")
            try:
                body = self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 256 * 1024)) \
                    if method == "POST" else b""
                code, headers, out = web.handle(method, path, query, body, self._token_ok())
            except Exception as exc:  # noqa: BLE001
                log.exception("%s %s failed", method, path)
                return self._error(500, f"{type(exc).__name__}: {exc}"[:300])
            headers = dict(headers or {})
            ctype = headers.pop("Content-Type", "application/json; charset=utf-8")
            data = out if isinstance(out, bytes) else (out if isinstance(out, str) else json.dumps(out)).encode()
            return self._send(int(code), data, ctype, headers)

        # ---------- reads ----------

        def do_GET(self) -> None:  # noqa: N802
            path, _, query = self.path.partition("?")
            q = {k: v[-1] for k, v in parse_qs(query).items()}
            if path == "/healthz":
                return self._send(200, b"ok\n", "text/plain; charset=utf-8")
            if not self._host_ok():
                return None
            try:
                if path == "/login":
                    return self._static("login.html")
                if path == "/auth/state":
                    return self._auth_state()
                if path == "/setup":
                    return self._setup_chat(q.get("mode") or "")
                if path in ("/", "/index.html"):
                    if where := self._first_channel_chat():
                        return self._send(303, b"", "text/plain; charset=utf-8",
                                          {"Location": where, "Cache-Control": "no-store"})
                    return self._static("index.html")
                if path.startswith("/static/"):
                    return self._static(path[len("/static/"):])
                if path.startswith("/oauth/") or path.startswith("/api/accounts"):
                    return self._connect(_connect_web(), "GET", path, query)
                if path == "/api/hello":
                    return self._json({"token": app.token, "setup": "/setup?mode=channel",
                                       "user": self._who()},
                                      extra={"Set-Cookie": f"rs_token={app.token}; Path=/; SameSite=Strict; HttpOnly"
                                                           + ("; Secure" if self._public() else "")})
                if m := MEDIA.match(path):
                    return self._media(int(m.group(1)), m.group(2))
                if m := VOICE_SAMPLE.match(path):
                    return self._voice_sample(m.group(1))
                if path.startswith("/api/"):
                    with app.conn() as conn:
                        data = self._read(conn, path, q)
                    if data is None:
                        return self._error(404, "not found")
                    return self._json(data)
                return self._error(404, "not found")
            except (BrokenPipeError, ConnectionResetError):
                return None
            except Exception as exc:  # noqa: BLE001 - the page shows the message
                log.exception("GET %s failed", path)
                try:
                    return self._error(500, f"{type(exc).__name__}: {exc}"[:300])
                except OSError:
                    return None

        def _read(self, conn, path: str, q: dict[str, str]) -> Any:
            from studio import cli_floor, needs
            from studio.dashboard import calendar
            channels = app.channels()
            if path in LISTS:   # the floor, calendar and analytics list the channels in use
                channels = status.shown(conn, channels)
            if path == "/api/status":
                data = status.overview(conn, app.settings, channels, app.scripts, kokoro=app.kokoro())
                items = needs.needs(conn, app.settings, channels)
                data["needs"] = items
                data["figures"] = status.figures(data, len(items))
                flags: dict[str, list[str]] = {}
                for n in items:
                    if n.get("channel"):
                        flags.setdefault(n["channel"], []).append(n["kind"])
                for c in data["channels"]:
                    c["flags"] = (["off"] if not c["enabled"] else []) + sorted(set(flags.get(c["slug"], [])))
                data["ui"] = cli_floor.ui_get(conn)
                return data
            if path == "/api/needs":
                return {"needs": needs.needs(conn, app.settings, channels)}
            if path == "/api/videos":
                since = None
                if q.get("since"):
                    since = datetime.combine(_day(q["since"], date.today()), datetime.min.time(), tzinfo=timezone.utc)
                return {"videos": cli_floor.videos(conn, channels, stage=q.get("stage") or None,
                                                   channel=q.get("channel") or None, since=since)}
            if m := VIDEO.match(path):
                return status.video(conn, app.settings, channels, app.scripts, int(m.group(1)))
            if path == "/api/analytics":
                from studio import analytics
                try:
                    days = max(1, min(365, int(q.get("days") or 30)))
                except ValueError:
                    days = 30
                return analytics.overview(conn, channels, days=days, channel=q.get("channel") or None,
                                          platform=q.get("platform") or None)
            if m := POST_STATS.match(path):
                from studio import analytics
                return analytics.post_stats(conn, int(m.group(1)))
            if path == "/api/upnext":
                return {"lines": self._upnext(conn, channels)}
            if path == "/api/calendar":
                today = date.today()
                start = _day(q.get("from"), today.replace(day=1))
                end = _day(q.get("to"), start + timedelta(days=34))
                return calendar.calendar(conn, channels, start, end)
            if m := POST.match(path):
                return calendar.post_detail(conn, channels, int(m.group(1)), storage=app.storage)
            if m := CHANNEL.match(path):
                return self._channel(conn, channels, m.group(1))
            if (m := TEST.match(path)):
                from studio.cli_channels import preview_state
                return preview_state(conn, int(m.group(1)))
            if path == "/api/voices":
                from studio import voices
                from studio.cli_setup import voice_rows
                return {"provider": voices.provider(app.settings), "voices": voice_rows(app.settings)}
            if path == "/api/host":
                return app.host("GET", "/health", timeout=10)
            if path == "/api/looks":
                from studio import looks
                return {"looks": [{"name": n, "description": v.get("description", ""), "accent": v.get("accent"),
                                   "palette": v.get("palette"), "text": v.get("text")} for n, v in looks.LOOKS.items()],
                        "skills": self._skills_in_use(channels)}
            if path == "/api/connections":
                return self._connections()
            if path == "/api/views":
                return {"views": cli_floor.view_list(conn)}
            if path == "/api/ui":
                return {"ui": cli_floor.ui_get(conn)}
            return None

        def _upnext(self, conn, channels) -> list[dict[str, Any]]:
            from studio import bible, cli_floor
            on = {r["slug"]: r["enabled"] for r in conn.execute("select slug, enabled from channels")}
            lines = []
            for slug, ch in channels.items():
                line = {"channel": slug, "name": ch.get("name") or slug, "enabled": bool(on.get(slug))}
                if bible.uses_bible(ch):
                    season = status._season(conn, ch, datetime.now(timezone.utc)) or {}
                    eps = [e for e in season.get("episodes") or [] if e["state"] == "todo"]
                    line.update(series=True, season=season.get("n"), left=len(eps),
                                ideas=[{"topic": f"Ep {e['n']} · {e['title']}", "source": "season",
                                        "position": i + 1, "episode": e["n"], "arc": e.get("arc")}
                                       for i, e in enumerate(eps)])
                else:
                    try:
                        ideas = cli_floor.ordered_ideas(conn, ch)
                    except Exception:  # noqa: BLE001 - a broken line shows empty, not a broken page
                        log.debug("up next of %s", slug, exc_info=True)
                        ideas = []
                    line.update(series=False, left=len(ideas), ideas=ideas[:40])
                lines.append(line)
            return lines

        def _skills_in_use(self, channels) -> list[dict[str, Any]]:
            """Skills the channels already use (one entry per source), to reuse on another channel."""
            from studio.cli_channels import look_of
            seen: dict[str, dict[str, Any]] = {}
            for slug, ch in channels.items():
                lk = look_of(ch)
                if lk["kind"] == "skill" and lk.get("source"):
                    seen.setdefault(lk["source"], {"name": lk["skill"] or lk["source"], "source": lk["source"],
                                                   "description": lk.get("description") or "", "channels": []})
                    seen[lk["source"]]["channels"].append(slug)
            return list(seen.values())

        def _channel(self, conn, channels, slug: str) -> dict[str, Any] | None:
            from studio.dashboard import calendar
            ch = channels.get(slug)
            if ch is None:
                return None
            on = {r["slug"]: r["enabled"] for r in conn.execute("select slug, enabled from channels")}
            info = calendar.channel_info(channels, on)[slug]
            fmt = next(iter(ch.get("formats") or {}), None)
            from studio import pipeline
            view = pipeline.story_channel(channels, {"channel": slug, "format": fmt}) or {}
            pub = view.get("publish") or {}
            return {"slug": slug, **info, "niche": ch.get("niche"), "format": fmt,
                    "per_day": view.get("per_day") if fmt else ch.get("max_per_day"),
                    "days_ahead": pub.get("days_ahead", 7),
                    "accounts": [{"platform": str(p.get("platform")), "name": p.get("name") or p.get("account") or ""}
                                 for p in pub.get("platforms") or [] if isinstance(p, dict)],
                    "budget": (ch.get("budget") or {}).get("daily_usd"),
                    "review_human": bool((ch.get("review") or {}).get("human")),
                    "look": _look(ch),
                    "settings": _settings_of(ch),
                    "file": f"channels/{slug}/channel.yaml",
                    "can": {"slots": app.has_command("channel slots"), "posting": app.has_command("channel posting"),
                            "look": app.has_command("channel look"),
                            "accounts": app.has_command("account list")}}

        def _connections(self) -> dict[str, Any]:
            out: dict[str, Any] = {"accounts": None, "telegram": None}
            if app.has_command("account list"):
                res = app.run_cli(["account", "list"])
                out["accounts"] = res.get("accounts") if res.get("ok") else []
                out["accounts_error"] = None if res.get("ok") else res.get("error")
            if app.has_command("notify status"):
                res = app.run_cli(["notify", "status"])
                out["telegram"] = res if res.get("ok") else None
            return out

        def _static(self, name: str) -> None:
            if name not in STATIC_FILES:
                return self._error(404, "not found")
            body = (STATIC / name).read_bytes()
            if name.endswith(".html"):
                # /static/x.js -> /static/x.js?v=<this build>: a proxy that keeps files for hours (Cloudflare's
                # Browser Cache TTL) still fetches each new build at once
                body = STATIC_REF.sub(lambda m: m.group(1) + b"?v=" + static_version().encode() + b'"', body)
            # private: Cloudflare (the tunnel) must not keep a copy at its edge, where it would skip the login
            self._send(200, body, STATIC_FILES[name], {"Cache-Control": "private, no-cache"})

        def _voice_sample(self, voice: str) -> None:
            """A short sample of a narrator voice (made once with the configured TTS, then cached)."""
            from studio.cli_setup import SAMPLE_TEXT, voice_rows
            from studio.contracts import ProviderError
            from studio.providers import make_tts
            f = app._cache_dir / "voices" / f"{voice}.mp3"
            if not (f.is_file() and f.stat().st_size > 0):
                try:
                    if voice not in {r["id"] for r in voice_rows(app.settings)}:
                        return self._error(404, "no such voice")
                    f.parent.mkdir(parents=True, exist_ok=True)
                    make_tts(app.settings).synthesize(text=SAMPLE_TEXT, voice=voice, speed=1.0, out_path=f)
                except ProviderError as e:
                    return self._error(502, f"could not voice {voice}: {e}")
            body = f.read_bytes()
            self._send(200, body, "audio/mpeg", {"Cache-Control": "private, max-age=3600"})

        def _media(self, story_id: int, name: str) -> None:
            with app.conn() as conn:
                key = status.media_key(conn, story_id, name)
            if not key:
                return self._error(404, "no such file")
            try:
                path = app.media_path(key)
                size = path.stat().st_size    # local storage hands back a path that may not exist
            except (FileNotFoundError, ValueError):
                return self._error(404, "file missing from storage")
            ctype = mimetypes.guess_type(name)[0] or "application/octet-stream"
            start, end, code = 0, size - 1, 200
            rng = self.headers.get("Range")
            if rng and (m := RANGE.match(rng.strip())) and (m.group(1) or m.group(2)):
                if m.group(1):
                    start = int(m.group(1))
                    end = min(int(m.group(2)), size - 1) if m.group(2) else size - 1
                else:
                    start = max(0, size - int(m.group(2)))
                if start > end or start >= size:
                    return self._headers(416, ctype, 0, {"Content-Range": f"bytes */{size}"})
                code = 206
            extra = {"Accept-Ranges": "bytes", "Cache-Control": "private, max-age=300"}
            if code == 206:
                extra["Content-Range"] = f"bytes {start}-{end}/{size}"
            if self.command == "GET" and "download" in self.path.split("?", 1)[-1]:
                extra["Content-Disposition"] = f'attachment; filename="story-{story_id}-{Path(name).name}"'
            self._headers(code, ctype, end - start + 1, extra)
            if self.command == "HEAD":
                return None
            with open(path, "rb") as f:
                f.seek(start)
                left = end - start + 1
                while left > 0:
                    chunk = f.read(min(256 * 1024, left))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    left -= len(chunk)
            return None

    return Handler


CALLBACK_PATH = re.compile(r"/oauth/(youtube|meta|tiktok)/callback/?")


def make_callback_handler():
    """The sign-in port (4021): what a tunnel may expose. It answers only the platforms' sign-in
    callbacks and /oauth/ping (for `tunnel check`); the dashboard, its files and its API stay on 4020,
    on this machine only."""
    class Callback(BaseHTTPRequestHandler):
        server_version = "reel-studio-signin"
        sys_version = ""

        def log_message(self, fmt: str, *args: Any) -> None:
            log.debug("signin %s " + fmt, self.address_string(), *args)

        def _send(self, code: int, body: bytes, ctype: str = "text/plain; charset=utf-8",
                  extra: dict[str, str] | None = None) -> None:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:  # noqa: N802
            path, _, query = self.path.partition("?")
            if path == "/oauth/ping":
                return self._send(200, b"reel-studio sign-in\n")
            web = _connect_web()
            if web is None or not CALLBACK_PATH.fullmatch(path):
                return self._send(404, b"not found\n")
            try:
                code, headers, out = web.handle("GET", path, query, b"", False)
            except Exception as exc:  # noqa: BLE001
                log.exception("sign-in callback failed")
                return self._send(500, f"{type(exc).__name__}".encode())
            headers = dict(headers or {})
            ctype = headers.pop("Content-Type", "text/html; charset=utf-8")
            data = out if isinstance(out, bytes) else str(out).encode()
            return self._send(int(code), data, ctype, headers)

        def _refuse(self) -> None:
            self._send(405, b"method not allowed\n")

        do_POST = do_PUT = do_DELETE = do_PATCH = _refuse  # noqa: N815

    return Callback


def _serve_callbacks(host: str, port: int) -> ThreadingHTTPServer | None:
    try:
        srv = ThreadingHTTPServer((host, port), make_callback_handler())
    except OSError as exc:
        log.warning("sign-in port %s not started: %s", port, exc)
        return None
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, name="signin", daemon=True).start()
    log.info("sign-in callbacks on port %s (the only port a tunnel should reach)", port)
    return srv


def serve(settings: dict[str, Any], host: str = "0.0.0.0", port: int = 4020) -> None:
    from studio import health
    app = App(settings)
    health.start(settings)
    server = ThreadingHTTPServer((host, port), make_handler(app))
    server.daemon_threads = True
    callbacks = _serve_callbacks(host, int(os.environ.get("DASHBOARD_SIGNIN_PORT") or 4021))
    log.info("dashboard on http://localhost:%s (this machine only; sign-in, writes need the page's key)", port)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        if callbacks:
            callbacks.shutdown()
            callbacks.server_close()
        shutil.rmtree(app._cache_dir, ignore_errors=True)
