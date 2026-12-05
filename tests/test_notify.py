from email.message import EmailMessage

import httpx
import pytest

from studio.contracts import ProviderError
from studio.providers import make_notifiers
from studio.providers import notify_email, notify_telegram
from studio.providers.notify_email import EmailNotifier
from studio.providers.notify_telegram import TelegramNotifier

TOKEN = "123:test-token-not-real"
TG_CONF = {"bot_token": TOKEN, "chat_id": "42"}


@pytest.fixture(autouse=True)
def _no_gap(monkeypatch):
    monkeypatch.setattr(notify_telegram, "MIN_GAP", 0)   # no 1 s spacing between test messages


def _tg(handler):
    calls = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return handler(request)

    return TelegramNotifier(TG_CONF, client=httpx.Client(transport=httpx.MockTransport(wrapped))), calls


def _method(req: httpx.Request) -> str:
    return req.url.path.rsplit("/", 1)[-1]


def _ok(request):
    if _method(request) == "getMe":
        return httpx.Response(200, json={"ok": True, "result": {"username": "reel_test_bot"}})
    return httpx.Response(200, json={"ok": True, "result": {"message_id": 1}})


@pytest.fixture
def video(tmp_path):
    p = tmp_path / "final.mp4"
    p.write_bytes(b"\x00" * 1000)
    return p


def test_telegram_text_only():
    tg, calls = _tg(_ok)
    tg.send(text="hello " * 1000)
    assert [_method(c) for c in calls] == ["sendMessage"]
    form = dict(httpx.QueryParams(calls[0].content.decode()))
    assert form["chat_id"] == "42" and len(form["text"]) == 4096


def test_telegram_video(video):
    tg, calls = _tg(_ok)
    tg.send(text="x" * 2000, video=video)
    assert [_method(c) for c in calls] == ["sendVideo"]
    body = calls[0].content
    assert b'name="video"; filename="final.mp4"' in body
    assert b'name="supports_streaming"' in body and b'name="chat_id"\r\n\r\n42' in body
    assert b"x" * 1023 + "…".encode() in body and b"x" * 1024 not in body


def test_telegram_big_video_falls_back_to_text(video, monkeypatch):
    monkeypatch.setattr(notify_telegram, "MAX_VIDEO_BYTES", 10)
    tg, calls = _tg(_ok)
    tg.send(text="episode ready", video=video)
    assert [_method(c) for c in calls] == ["sendMessage"]
    assert "too large" in dict(httpx.QueryParams(calls[0].content.decode()))["text"]


def test_telegram_413_falls_back_to_text(video):
    def handler(request):
        if _method(request) == "sendVideo":
            return httpx.Response(413, json={"ok": False, "description": "Request Entity Too Large"})
        return _ok(request)

    tg, calls = _tg(handler)
    tg.send(text="episode ready", video=video)
    assert [_method(c) for c in calls] == ["sendVideo", "sendMessage"]


def test_telegram_400_too_big_falls_back(video):
    def handler(request):
        if _method(request) == "sendVideo":
            return httpx.Response(400, json={"ok": False, "description": "Bad Request: file is too big"})
        return _ok(request)

    tg, calls = _tg(handler)
    tg.send(text="episode ready", video=video)
    assert [_method(c) for c in calls] == ["sendVideo", "sendMessage"]


def test_telegram_error_scrubs_token():
    def handler(request):
        return httpx.Response(401, json={"ok": False, "description": f"Unauthorized {request.url}"})

    tg, _ = _tg(handler)
    with pytest.raises(ProviderError) as ei:
        tg.send(text="hi")
    assert TOKEN not in str(ei.value) and "***" in str(ei.value) and "401" in str(ei.value)
    assert ei.value.retryable is False


def test_telegram_network_error_scrubs_token():
    def handler(request):
        raise httpx.ConnectError(f"cannot reach {request.url}")

    tg, _ = _tg(handler)
    with pytest.raises(ProviderError) as ei:
        tg.send(text="hi")
    assert TOKEN not in str(ei.value) and ei.value.retryable is True


def test_telegram_check():
    tg, calls = _tg(_ok)
    assert tg.check() == "telegram bot @reel_test_bot → chat 42"
    assert _method(calls[0]) == "getMe"


def test_telegram_check_missing_config():
    with pytest.raises(ProviderError, match="TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID") as ei:
        TelegramNotifier({}).check()
    assert ei.value.retryable is False
    with pytest.raises(ProviderError, match="TELEGRAM_CHAT_ID"):
        TelegramNotifier({"bot_token": TOKEN}).check()


# ---------- email ----------

class FakeSMTP:
    instances: list["FakeSMTP"] = []

    def __init__(self, host, port, timeout=None, context=None):
        self.host, self.port, self.timeout = host, port, timeout
        self.calls: list[str] = []
        self.sent: list[tuple[EmailMessage, list[str]]] = []
        self.login_args = None
        FakeSMTP.instances.append(self)

    def ehlo(self):
        self.calls.append("ehlo")

    def starttls(self, context=None):
        self.calls.append("starttls")

    def login(self, user, password):
        self.calls.append("login")
        self.login_args = (user, password)

    def send_message(self, msg, from_addr=None, to_addrs=None):
        self.sent.append((msg, to_addrs))

    def quit(self):
        self.calls.append("quit")


class FakeSSL(FakeSMTP):
    pass


@pytest.fixture
def smtp(monkeypatch):
    FakeSMTP.instances = []
    monkeypatch.setattr(notify_email.smtplib, "SMTP", FakeSMTP)
    monkeypatch.setattr(notify_email.smtplib, "SMTP_SSL", FakeSSL)
    return FakeSMTP


EMAIL_CONF = {"host": "smtp.example.test", "user": "bot@example.test", "password": "not-a-real-password",
              "to": "a@example.test, b@example.test"}


def test_email_text_and_attachment(smtp, video):
    EmailNotifier(EMAIL_CONF).send(text="Episode produced: " + "y" * 200 + "\nmore", video=video)
    s = smtp.instances[0]
    assert (s.host, s.port, s.timeout) == ("smtp.example.test", 587, 30)
    assert s.calls == ["ehlo", "starttls", "ehlo", "login", "quit"]
    msg, to = s.sent[0]
    assert to == ["a@example.test", "b@example.test"]
    assert msg["Subject"].startswith("[reel-studio] Episode produced: ")
    assert len(msg["Subject"]) == len("[reel-studio] ") + 80
    assert msg["From"] == "bot@example.test"
    atts = list(msg.iter_attachments())
    assert len(atts) == 1 and atts[0].get_filename() == "final.mp4"


def test_email_big_video_not_attached(smtp, video, monkeypatch):
    monkeypatch.setattr(notify_email, "MAX_ATTACH_BYTES", 10)
    EmailNotifier(EMAIL_CONF).send(text="Episode produced", video=video)
    msg, _ = smtp.instances[0].sent[0]
    assert not list(msg.iter_attachments())
    assert "in storage" in msg.get_content()


def test_email_ssl_no_login(smtp):
    EmailNotifier({"host": "h.example.test", "port": "465", "tls": "ssl", "from": "r@example.test",
                   "to": "a@example.test"}).send(text="hi")
    s = smtp.instances[0]
    assert isinstance(s, FakeSSL) and s.port == 465
    assert s.calls == ["ehlo", "quit"]
    assert s.sent[0][0]["From"] == "r@example.test"


def test_email_check_and_missing(smtp):
    assert EmailNotifier(EMAIL_CONF).check() == "smtp smtp.example.test:587 → a@example.test, b@example.test"
    assert smtp.instances[0].calls == ["ehlo", "starttls", "ehlo", "login", "quit"]
    with pytest.raises(ProviderError, match="SMTP_HOST and NOTIFY_EMAIL_TO") as ei:
        EmailNotifier({}).check()
    assert ei.value.retryable is False


def test_email_error_hides_password(monkeypatch):
    class Boom(FakeSMTP):
        def login(self, user, password):
            raise notify_email.smtplib.SMTPException(f"rejected {password}")

    monkeypatch.setattr(notify_email.smtplib, "SMTP", Boom)
    with pytest.raises(ProviderError) as ei:
        EmailNotifier(EMAIL_CONF).send(text="hi")
    assert "not-a-real-password" not in str(ei.value)


def test_make_notifiers():
    ns = make_notifiers({"notify": {"providers": "telegram,email", "telegram": TG_CONF, "email": EMAIL_CONF}})
    assert [type(n).__name__ for n in ns] == ["TelegramNotifier", "EmailNotifier"]
