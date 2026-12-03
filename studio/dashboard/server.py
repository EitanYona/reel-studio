"""`studio dashboard`: a small read-only web server (standard library only).

  GET /                       the page (static/index.html, app.css, app.js)
  GET /api/status             every video by status (status.overview)
  GET /api/videos/<id>        one video (status.video)
  GET /media/<id>/final.mp4   the finished video (Range requests, so players can seek)
  GET /media/<id>/cover.jpg   its cover
  GET /media/<id>/voice.mp3   its narration, once the voice step is done
  GET /healthz                "ok"

  POST /api/track            {"event", "props"}: an anonymous usage event (studio/telemetry.py)
  POST /api/topics/cancel     {"channel", "topic"}: cancel a waiting idea (refill.cancel)
  POST /api/topics/restore    {"channel", "topic"}: bring a cancelled idea back
  POST /api/topics/script     {"channel", "topic", "format"}: write that idea's script now, without
                              making the video (refill.write_script: one script preview story the
                              stack's workers write; the video of the idea later uses that script)

There is no login (phase 1, docs/dashboard.md): bind it to 127.0.0.1 on the host. Reads use a
read-only database connection. The only writes are the three idea POSTs above, and they are refused
unless they come from this page (same Origin, the X-Studio header, a localhost or IP-literal Host,
which keeps out other sites and DNS rebinding). Nothing here posts to Postiz or changes a file."""
from __future__ import annotations

import json
import logging
import mimetypes
import os
import re
import shutil
import tempfile
import threading
import time
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import httpx

from studio import config, db
from studio.dashboard import status
from studio.dashboard.postiz import PostizStatus

log = logging.getLogger("studio.dashboard")

STATIC = Path(__file__).parent / "static"
STATIC_FILES = {"index.html": "text/html; charset=utf-8", "app.css": "text/css; charset=utf-8",
                "app.js": "text/javascript; charset=utf-8", "favicon.svg": "image/svg+xml",
                **{f"rocco-{n}.png": "image/png" for n in ("head", "wave", "think", "cheer", "read")}}
CSP = ("default-src 'self'; img-src 'self' data:; media-src 'self'; script-src 'self'; "
       "style-src 'self' https://fonts.googleapis.com; font-src https://fonts.gstatic.com; "
       "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
VIDEO = re.compile(r"^/api/videos/(\d{1,18})$")
MEDIA = re.compile(r"^/media/(\d{1,18})/(final\.mp4|cover\.jpg|voice\.mp3)$")
RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")
CHANNELS_TTL = 10.0
KOKORO_TTL = 30.0


class App:
    """What every request shares: settings, channels (re-read every few seconds, so channel
    and topic edits show without a restart), storage, the script cache and the Postiz cache."""

    def __init__(self, settings: dict[str, Any], postiz_refresh: float = 300.0):
        from studio.providers import make_storage
        self.settings = settings
        self.storage = make_storage(settings)
        self.scripts = status.Scripts(self.storage)
        self.postiz = PostizStatus(settings, refresh=postiz_refresh)
        self._channels: dict[str, dict[str, Any]] = {}
        self._channels_at = 0.0
        self._kokoro: dict[str, Any] | None = None
        self._kokoro_at = 0.0
        self._lock = threading.Lock()
        self._cache_dir = Path(tempfile.mkdtemp(prefix="studio-dashboard-"))

    def channels(self) -> dict[str, dict[str, Any]]:
        with self._lock:
            if time.monotonic() - self._channels_at > CHANNELS_TTL:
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


def make_handler(app: App):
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

        def _json(self, data: Any, code: int = 200) -> None:
            body = json.dumps(data, default=str, separators=(",", ":")).encode()
            self._send(code, body, "application/json; charset=utf-8", {"Cache-Control": "no-store"})

        def _error(self, code: int, message: str) -> None:
            self._json({"error": message}, code)

        def do_HEAD(self) -> None:  # noqa: N802
            self.do_GET()

        def _same_page(self) -> bool:
            """A write must come from this page: a localhost or IP-literal Host (no DNS rebinding),
            an Origin equal to it, and the X-Studio header (another site can't send it without CORS)."""
            host = self.headers.get("Host") or ""
            name = host.rsplit(":", 1)[0].strip("[]") if not host.startswith("[") else host[1:].split("]")[0]
            local = name == "localhost" or re.fullmatch(r"[0-9.]+|[0-9a-fA-F:]+", name or "-") is not None
            return (local and self.headers.get("X-Studio") == "1"
                    and self.headers.get("Origin") in (f"http://{host}", f"https://{host}"))

        def do_POST(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            if path not in ("/api/topics/cancel", "/api/topics/restore", "/api/topics/script", "/api/track"):
                return self._error(404, "not found")
            if not self._same_page():
                return self._error(403, "only the dashboard page itself can change ideas")
            if path == "/api/track":
                try:
                    size = min(int(self.headers.get("Content-Length") or 0), 4 * 1024)
                    body = json.loads(self.rfile.read(size) or b"{}")
                except ValueError:
                    return self._error(400, "bad JSON")
                from studio import telemetry
                telemetry.page_event("dashboard", body)
                return self._json({"ok": True})
            try:
                size = min(int(self.headers.get("Content-Length") or 0), 16 * 1024)
                body = json.loads(self.rfile.read(size) or b"{}")
                slug, topic = str(body.get("channel") or ""), str(body.get("topic") or "").strip()
                fmt = body.get("format")
                fmt = str(fmt) if fmt else None
            except (ValueError, AttributeError):
                return self._error(400, "send JSON: {\"channel\": ..., \"topic\": ...}")
            ch = app.channels().get(slug)
            if not ch or not topic:
                return self._error(400, "unknown channel or empty idea")
            from studio import refill
            try:
                with app.write_conn() as conn:
                    if path.endswith("script"):
                        res = refill.write_script(conn, app.channels(), app.settings, ch, topic, fmt)
                        log.info("idea script on %s: %s (story %s)", slug, topic, res["story_id"])
                        return self._json({"ok": True, "channel": slug, **res})
                    done = (refill.cancel if path.endswith("cancel") else refill.restore)(conn, ch, topic)
            except ValueError as exc:
                return self._error(409, str(exc))
            except Exception as exc:  # noqa: BLE001 - the page shows the message
                log.exception("POST %s failed", path)
                return self._error(500, f"{type(exc).__name__}: {exc}"[:300])
            log.info("idea %s on %s: %s", "cancelled" if path.endswith("cancel") else "restored", slug, done)
            return self._json({"ok": True, "channel": slug, "topic": done})

        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?", 1)[0]
            try:
                if path in ("/", "/index.html"):
                    return self._static("index.html")
                if path.startswith("/static/"):
                    return self._static(path[len("/static/"):])
                if path == "/healthz":
                    return self._send(200, b"ok\n", "text/plain; charset=utf-8")
                if path == "/api/status":
                    with app.conn() as conn:
                        data = status.overview(conn, app.settings, app.channels(), app.scripts,
                                               app.postiz, kokoro=app.kokoro())
                    return self._json(data)
                if m := VIDEO.match(path):
                    with app.conn() as conn:
                        data = status.video(conn, app.settings, app.channels(), app.scripts, app.postiz,
                                            int(m.group(1)))
                    return self._json(data) if data else self._error(404, "no such video")
                if m := MEDIA.match(path):
                    return self._media(int(m.group(1)), m.group(2))
                return self._error(404, "not found")
            except (BrokenPipeError, ConnectionResetError):
                return None
            except Exception as exc:  # noqa: BLE001 - the page shows the message
                log.exception("GET %s failed", path)
                try:
                    return self._error(500, f"{type(exc).__name__}: {exc}"[:300])
                except OSError:
                    return None

        def _static(self, name: str) -> None:
            if name not in STATIC_FILES:
                return self._error(404, "not found")
            body = (STATIC / name).read_bytes()
            self._send(200, body, STATIC_FILES[name], {"Cache-Control": "no-cache"})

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
                extra["Content-Disposition"] = f'attachment; filename="story-{story_id}-{name}"'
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


def serve(settings: dict[str, Any], host: str = "0.0.0.0", port: int = 4020) -> None:
    from studio import health
    refresh = float(os.environ.get("DASHBOARD_POSTIZ_REFRESH") or 300)
    app = App(settings, postiz_refresh=max(60.0, refresh))
    health.start(settings)
    server = ThreadingHTTPServer((host, port), make_handler(app))
    server.daemon_threads = True
    log.info("dashboard on http://%s:%s (read-only, no login)", host, port)
    try:
        server.serve_forever()
    finally:
        server.server_close()
        shutil.rmtree(app._cache_dir, ignore_errors=True)
