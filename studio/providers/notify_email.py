"""Email notifier over SMTP (stdlib only).

conf: host, port (default 587), user, password, from (default user), to (comma-separated),
tls: starttls (default) | ssl (implicit TLS, usually port 465) | none.
"""
from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from pathlib import Path
from typing import Any

from studio.contracts import ProviderError

TIMEOUT = 30
MAX_ATTACH_BYTES = 20 * 1024 * 1024
SUBJECT_LEN = 80
TLS_MODES = ("starttls", "ssl", "none")


class EmailNotifier:
    def __init__(self, conf: dict[str, Any]):
        self.host = str(conf.get("host") or "").strip()
        self.port = int(conf.get("port") or 587)
        self.user = str(conf.get("user") or "").strip()
        self.password = str(conf.get("password") or "")
        self.sender = str(conf.get("from") or "").strip() or self.user
        raw_to = conf.get("to") or ""
        items = raw_to if isinstance(raw_to, list) else str(raw_to).split(",")
        self.to = [a.strip() for a in items if str(a).strip()]
        self.tls = str(conf.get("tls") or "starttls").strip().lower()

    def _require(self) -> None:
        missing = [n for n, v in (("SMTP_HOST", self.host), ("NOTIFY_EMAIL_TO", self.to)) if not v]
        if missing:
            raise ProviderError(f"email not configured: set {' and '.join(missing)}", retryable=False)
        if self.tls not in TLS_MODES:
            raise ProviderError(f"SMTP_TLS {self.tls!r} invalid; use one of {', '.join(TLS_MODES)}",
                                retryable=False)

    def _connect(self) -> smtplib.SMTP:
        """Connected, (TLS-)secured and logged-in session. Errors never include the password."""
        try:
            if self.tls == "ssl":
                smtp: smtplib.SMTP = smtplib.SMTP_SSL(self.host, self.port, timeout=TIMEOUT,
                                                      context=ssl.create_default_context())
            else:
                smtp = smtplib.SMTP(self.host, self.port, timeout=TIMEOUT)
            smtp.ehlo()
            if self.tls == "starttls":
                smtp.starttls(context=ssl.create_default_context())
                smtp.ehlo()
            if self.user:
                smtp.login(self.user, self.password)
            return smtp
        except smtplib.SMTPAuthenticationError as e:
            raise ProviderError(f"smtp login failed for {self.user} at {self.host}:{self.port} "
                                f"({e.smtp_code})", retryable=False) from None
        except (smtplib.SMTPException, OSError) as e:
            raise ProviderError(self._clean(f"smtp {self.host}:{self.port}: {type(e).__name__}: {e}")) from None

    def _clean(self, text: str) -> str:
        return text.replace(self.password, "***") if self.password else text

    def _build(self, text: str, video: Path | None) -> EmailMessage:
        first = (text.strip().splitlines() or [""])[0]
        if len(first) > SUBJECT_LEN:
            first = first[: SUBJECT_LEN - 1] + "…"
        msg = EmailMessage()
        msg["Subject"] = f"[reel-studio] {first}"
        msg["From"] = self.sender or "reel-studio"
        msg["To"] = ", ".join(self.to)
        body = text
        attach = video is not None and Path(video).stat().st_size <= MAX_ATTACH_BYTES
        if video is not None and not attach:
            body += "\n\n(video too large to attach; it is in storage)"
        msg.set_content(body)
        if attach:
            msg.add_attachment(Path(video).read_bytes(), maintype="video", subtype="mp4",
                               filename=Path(video).name)
        return msg

    def send(self, *, text: str, video: Path | None = None) -> None:
        self._require()
        msg = self._build(text, video)
        smtp = self._connect()
        try:
            smtp.send_message(msg, from_addr=self.sender or None, to_addrs=self.to)
        except (smtplib.SMTPException, OSError) as e:
            raise ProviderError(self._clean(f"smtp send failed: {type(e).__name__}: {e}")) from None
        finally:
            try:
                smtp.quit()
            except (smtplib.SMTPException, OSError):
                pass

    def check(self) -> str:
        self._require()
        smtp = self._connect()
        try:
            smtp.quit()
        except (smtplib.SMTPException, OSError):
            pass
        return f"smtp {self.host}:{self.port} → {', '.join(self.to)}"
