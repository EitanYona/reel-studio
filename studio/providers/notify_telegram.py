"""Telegram notifier: messages (and the video) from your own bot to one chat.

Setup (no chat id to copy):
  1. In Telegram, talk to @BotFather, send /newbot and copy the token.
  2. ./studio.sh auth telegram           (pastes the token in a hidden prompt)
  3. ./studio.sh notify telegram link --start, open the link (or scan the QR) and press Start;
     ./studio.sh notify telegram link --wait saves the chat id (studio/telegram_link.py).

Sending follows the Bot API limits: about one message a second to a chat (429 `retry_after` is
waited out), videos up to 50 MB by upload (a bigger one is sent as a 720p copy that fits, else the
cover and a line). A blocked bot (403) raises a ProviderError with `blocked=True`; callers stop
using it instead of retrying.

The token is part of every request URL, so httpx request logging is silenced and the token is
scrubbed from every error message.
"""
from __future__ import annotations

import json
import logging
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

import httpx

from studio.contracts import ProviderError

# httpx logs each request URL at INFO, and the URL carries the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)
log = logging.getLogger("studio.notify")

API = "https://api.telegram.org"
TIMEOUT = httpx.Timeout(120.0, connect=10.0)
MAX_VIDEO_BYTES = 49 * 1024 * 1024   # bots may upload up to 50 MB
CAPTION_LIMIT = 1024
TEXT_LIMIT = 4096
MIN_GAP = 1.05                       # seconds between two messages to the same chat
MAX_RETRY_AFTER = 60                 # longest 429 wait we accept; longer -> give up this message
RETRIES_429 = 3
TOO_BIG_NOTE = "(video too large to attach; it is in storage)"


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _probe(video: Path) -> tuple[int, int, float] | None:
    """(width, height, seconds) of a video, or None."""
    if not shutil.which("ffprobe"):
        return None
    try:
        r = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "v:0", "-show_entries",
                            "stream=width,height:format=duration", "-of", "json", str(video)],
                           capture_output=True, text=True, timeout=60)
        d = json.loads(r.stdout or "{}")
        s = (d.get("streams") or [{}])[0]
        return int(s["width"]), int(s["height"]), float(d["format"]["duration"])
    except (KeyError, ValueError, IndexError, OSError, subprocess.SubprocessError):
        return None


def shrink_video(video: Path, limit: int, workdir: Path) -> Path | None:
    """A 720p copy of `video` that fits in `limit` bytes, or None (no ffmpeg, too long, failed)."""
    info = _probe(video)
    if not info or not shutil.which("ffmpeg"):
        return None
    w, h, secs = info
    if secs <= 0:
        return None
    total_kbps = int(limit * 0.92 * 8 / 1000 / secs)       # 8% headroom for the container
    audio_kbps = 96
    video_kbps = total_kbps - audio_kbps
    if video_kbps < 150:                                    # would be unwatchable
        return None
    scale = "scale=-2:'min(720,ih)'" if w >= h else "scale='min(720,iw)':-2"
    out = workdir / "telegram-720p.mp4"
    try:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-vf", scale,
                        "-c:v", "libx264", "-preset", "veryfast", "-b:v", f"{video_kbps}k",
                        "-maxrate", f"{video_kbps}k", "-bufsize", f"{video_kbps * 2}k",
                        "-c:a", "aac", "-b:a", f"{audio_kbps}k", "-movflags", "+faststart", str(out)],
                       check=True, capture_output=True, timeout=1800)
    except (OSError, subprocess.SubprocessError):
        return None
    return out if out.is_file() and 0 < out.stat().st_size <= limit else None


def thumbnail(cover: Path, workdir: Path) -> Path | None:
    """The cover as a Telegram thumbnail: JPEG, at most 320 px a side, under 200 kB."""
    if not shutil.which("ffmpeg"):
        return None
    out = workdir / "thumb.jpg"
    try:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(cover), "-vf",
                        "scale=320:320:force_original_aspect_ratio=decrease", "-q:v", "5", str(out)],
                       check=True, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return out if out.is_file() and out.stat().st_size < 200_000 else None


def find_cover(video: Path) -> Path | None:
    for name in ("cover.jpg", "cover.jpeg", "cover.png"):
        p = Path(video).with_name(name)
        if p.is_file():
            return p
    return None


class TelegramNotifier:
    def __init__(self, conf: dict[str, Any], client: httpx.Client | None = None,
                 sleep: Callable[[float], None] = time.sleep):
        self.token = str(conf.get("bot_token") or "").strip()
        self.chat_id = str(conf.get("chat_id") or "").strip()
        self.http = client or httpx.Client(timeout=TIMEOUT)
        self.sleep = sleep
        self._last_send = 0.0

    def _scrub(self, text: str) -> str:
        return text.replace(self.token, "***") if self.token else text

    def _require(self) -> None:
        if not self.token:
            raise ProviderError("telegram not configured: run ./studio.sh auth telegram", retryable=False)
        if not self.chat_id:
            raise ProviderError("telegram not linked: run ./studio.sh notify telegram link --start",
                                retryable=False)

    def call(self, method: str, *, timeout: float | None = None, **kwargs: Any) -> Any:
        """POST to the Bot API; returns the `result`. Raises ProviderError with the token scrubbed
        (attributes: status_code, retry_after, blocked)."""
        if not self.token:
            raise ProviderError("telegram not configured: run ./studio.sh auth telegram", retryable=False)
        if timeout is not None:
            kwargs["timeout"] = timeout
        try:
            r = self.http.post(f"{API}/bot{self.token}/{method}", **kwargs)
        except httpx.HTTPError as e:
            raise ProviderError(self._scrub(f"telegram {method} unreachable: {e}")) from None
        try:
            body = r.json()
        except ValueError:
            body = {"ok": False, "description": r.text[:300]}
        if r.status_code >= 400 or not body.get("ok"):
            desc = str(body.get("description") or r.text[:300])
            err = ProviderError(self._scrub(f"telegram {method} {r.status_code}: {desc}"),
                                retryable=r.status_code >= 500 or r.status_code == 429)
            err.status_code = r.status_code  # type: ignore[attr-defined]
            err.retry_after = (body.get("parameters") or {}).get("retry_after")  # type: ignore[attr-defined]
            err.blocked = r.status_code == 403  # type: ignore[attr-defined]
            raise err
        return body.get("result") if "result" in body else {}

    _call = call   # older name

    def _send(self, method: str, **kwargs: Any) -> Any:
        """One message to the chat: spaced MIN_GAP apart, 429 waited out (a few times)."""
        for attempt in range(RETRIES_429 + 1):
            gap = MIN_GAP - (time.monotonic() - self._last_send)
            if gap > 0:
                self.sleep(gap)
            for f in (kwargs.get("files") or {}).values():   # a retry re-sends the upload
                if hasattr(f[1], "seek"):
                    f[1].seek(0)
            try:
                return self.call(method, **kwargs)
            except ProviderError as e:
                wait = getattr(e, "retry_after", None)
                if getattr(e, "status_code", 0) != 429 or attempt == RETRIES_429:
                    raise
                wait = int(wait or 1)
                if wait > MAX_RETRY_AFTER:
                    raise
                log.info("telegram asks to wait %ss (429)", wait)
                self.sleep(wait)
            finally:
                self._last_send = time.monotonic()
        raise AssertionError("unreachable")

    def _message(self, text: str) -> None:
        self._send("sendMessage", data={"chat_id": self.chat_id, "text": _cut(text, TEXT_LIMIT)})

    def _too_big(self, text: str, video: Path, size: int) -> None:
        line = f"{text}\n\n(video too large to attach: {size // (1024 * 1024)} MB; it is in storage)"
        cover = find_cover(video)
        if cover:
            try:
                with open(cover, "rb") as f:
                    self._send("sendPhoto", data={"chat_id": self.chat_id, "caption": _cut(line, CAPTION_LIMIT)},
                               files={"photo": (cover.name, f, "image/jpeg")})
                return
            except ProviderError as e:
                if getattr(e, "blocked", False):
                    raise
        self._message(line)

    def _video(self, text: str, video: Path, tmp: Path) -> None:
        files: dict[str, Any] = {}
        handles = []
        try:
            fv = open(video, "rb")
            handles.append(fv)
            files["video"] = (Path(video).name, fv, "video/mp4")
            data = {"chat_id": self.chat_id, "caption": _cut(text, CAPTION_LIMIT), "supports_streaming": "true"}
            cover = find_cover(video)
            thumb = thumbnail(cover, tmp) if cover else None
            if thumb:
                ft = open(thumb, "rb")
                handles.append(ft)
                files["thumbnail"] = ("thumb.jpg", ft, "image/jpeg")
            self._send("sendVideo", data=data, files=files)
        finally:
            for h in handles:
                h.close()

    def send(self, *, text: str, video: Path | None = None) -> None:
        self._require()
        if video is None:
            self._message(text)
            return
        video = Path(video)
        size = video.stat().st_size
        with tempfile.TemporaryDirectory(prefix="tg-") as td:
            tmp = Path(td)
            if size > MAX_VIDEO_BYTES:
                small = shrink_video(video, MAX_VIDEO_BYTES, tmp)
                if small is None:
                    self._too_big(text, video, size)
                    return
                # keep the cover lookup on the original folder
                self._video_from(text, small, video, tmp)
                return
            try:
                self._video(text, video, tmp)
            except ProviderError as e:
                status = getattr(e, "status_code", 0)
                if status == 413 or (status == 400 and "too big" in str(e).lower()):
                    self._too_big(text, video, size)
                    return
                raise

    def _video_from(self, text: str, small: Path, original: Path, tmp: Path) -> None:
        cover = find_cover(original)
        if cover and not small.with_name(cover.name).exists():
            shutil.copy(cover, small.with_name(cover.name))
        self._video(text, small, tmp)

    def check(self) -> str:
        if not self.token or not self.chat_id:
            missing = [n for n, v in (("TELEGRAM_BOT_TOKEN", self.token), ("TELEGRAM_CHAT_ID", self.chat_id)) if not v]
            raise ProviderError(f"telegram not configured: set {' and '.join(missing)} "
                                "(./studio.sh auth telegram, then notify telegram link)", retryable=False)
        me = self.call("getMe")
        return f"telegram bot @{me.get('username', '?')} → chat {self.chat_id}"
