"""Telegram notifier: messages (and the video, when small enough) from a bot to one chat.

Setup:
  1. In Telegram, talk to @BotFather, send /newbot and copy the token -> TELEGRAM_BOT_TOKEN.
  2. Send any message to your new bot (bots cannot start a chat themselves).
  3. Find your chat id -> TELEGRAM_CHAT_ID, either:
     - open https://api.telegram.org/bot<token>/getUpdates in a browser and read
       result[0].message.chat.id, or
     - message @userinfobot, which replies with your numeric id.
     For a group, add the bot to the group; group ids are negative (e.g. -100...).

The token is part of every request URL, so httpx request logging is silenced and the token is
scrubbed from every error message.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

import httpx

from studio.contracts import ProviderError

# httpx logs each request URL at INFO, and the URL carries the bot token.
logging.getLogger("httpx").setLevel(logging.WARNING)

API = "https://api.telegram.org"
TIMEOUT = httpx.Timeout(120.0, connect=10.0)
MAX_VIDEO_BYTES = 49 * 1024 * 1024   # bots may upload up to 50 MB
CAPTION_LIMIT = 1024
TEXT_LIMIT = 4096
TOO_BIG_NOTE = "(video too large to attach; it is in storage)"


def _cut(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[: limit - 1] + "…"


class TelegramNotifier:
    def __init__(self, conf: dict[str, Any], client: httpx.Client | None = None):
        self.token = str(conf.get("bot_token") or "").strip()
        self.chat_id = str(conf.get("chat_id") or "").strip()
        self.http = client or httpx.Client(timeout=TIMEOUT)

    def _scrub(self, text: str) -> str:
        return text.replace(self.token, "***") if self.token else text

    def _require(self) -> None:
        missing = [n for n, v in (("TELEGRAM_BOT_TOKEN", self.token), ("TELEGRAM_CHAT_ID", self.chat_id)) if not v]
        if missing:
            raise ProviderError(f"telegram not configured: set {' and '.join(missing)}", retryable=False)

    def _call(self, method: str, **kwargs: Any) -> dict[str, Any]:
        """POST to the Bot API; returns the `result`. Raises ProviderError with the token scrubbed."""
        try:
            r = self.http.post(f"{API}/bot{self.token}/{method}", **kwargs)
        except httpx.HTTPError as e:
            raise ProviderError(self._scrub(f"telegram {method} unreachable: {e}")) from None
        try:
            body = r.json()
        except ValueError:
            body = {"ok": False, "description": r.text[:300]}
        if r.status_code >= 400 or not body.get("ok"):
            desc = body.get("description") or r.text[:300]
            err = ProviderError(self._scrub(f"telegram {method} {r.status_code}: {desc}"),
                                retryable=r.status_code >= 500 or r.status_code == 429)
            err.status_code = r.status_code  # type: ignore[attr-defined]
            raise err
        return body.get("result") or {}

    def _message(self, text: str) -> None:
        self._call("sendMessage", data={"chat_id": self.chat_id, "text": _cut(text, TEXT_LIMIT)})

    def send(self, *, text: str, video: Path | None = None) -> None:
        self._require()
        if video is None:
            self._message(text)
            return
        if Path(video).stat().st_size > MAX_VIDEO_BYTES:
            self._message(f"{text}\n\n{TOO_BIG_NOTE}")
            return
        try:
            with open(video, "rb") as f:
                self._call("sendVideo",
                           data={"chat_id": self.chat_id, "caption": _cut(text, CAPTION_LIMIT),
                                 "supports_streaming": "true"},
                           files={"video": (Path(video).name, f, "video/mp4")})
        except ProviderError as e:
            status = getattr(e, "status_code", 0)
            if status == 413 or (status == 400 and "too big" in str(e).lower()):
                self._message(f"{text}\n\n{TOO_BIG_NOTE}")
                return
            raise

    def check(self) -> str:
        self._require()
        me = self._call("getMe")
        return f"telegram bot @{me.get('username', '?')} → chat {self.chat_id}"
