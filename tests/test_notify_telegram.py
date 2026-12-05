"""Telegram link (deep link + QR), notify events in studio.yaml, the three message kinds, 429/403/big
videos, and the `notify` commands. No live Telegram: httpx.MockTransport only."""
import json
import re
import stat
from pathlib import Path

import httpx
import pytest

from studio import cli, envfile, notify, telegram_link
from studio.contracts import ProviderError
from studio.providers import notify_telegram
from studio.providers.notify_telegram import TelegramNotifier

TOKEN = "123456:AAtest-token-not-real-xxxxxxxxxxxxxxxx"
REAL_CLIENT = httpx.Client


@pytest.fixture(autouse=True)
def _no_gap(monkeypatch):
    monkeypatch.setattr(notify_telegram, "MIN_GAP", 0)


def _method(req: httpx.Request) -> str:
    return req.url.path.rsplit("/", 1)[-1]


def _form(req: httpx.Request) -> dict:
    return dict(httpx.QueryParams(req.content.decode()))


class Fake:
    """A Bot API stand-in: records calls, answers from `handlers` (method -> fn(req) -> Response)."""

    def __init__(self, **handlers):
        self.calls: list[httpx.Request] = []
        self.handlers = handlers

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.calls.append(req)
        m = _method(req)
        if m in self.handlers:
            return self.handlers[m](req)
        if m == "getMe":
            return httpx.Response(200, json={"ok": True, "result": {"username": "my_reels_bot"}})
        if m == "getUpdates":
            return httpx.Response(200, json={"ok": True, "result": []})
        return httpx.Response(200, json={"ok": True, "result": True})

    def client(self, **_kw):
        return REAL_CLIENT(transport=httpx.MockTransport(self))

    def methods(self):
        return [_method(c) for c in self.calls]


@pytest.fixture
def env(tmp_path):
    p = tmp_path / ".env"
    envfile.set_keys(p, {"TELEGRAM_BOT_TOKEN": TOKEN, "NOTIFY_PROVIDERS": "email"})
    return p


# ---------- QR ----------
def test_qr_structure():
    url = "https://t.me/my_reels_bot?start=" + "A" * 32
    m = telegram_link.qr_matrix(url)
    assert len(m) == 37 and all(len(r) == 37 for r in m)          # 64 bytes, level M -> version 5
    for cx, cy in ((3, 3), (33, 3), (3, 33)):                       # three finder patterns
        assert m[cy][cx] and not m[cy - 2][cx] and m[cy - 3][cx]
    assert m[37 - 8][8]                                             # the dark module
    assert [m[6][x] for x in range(8, 29)] == [x % 2 == 0 for x in range(8, 29)]   # timing
    svg = telegram_link.qr_svg(url)
    assert svg.startswith("<svg") and 'viewBox="0 0 45 45"' in svg and svg.endswith("</svg>")
    with pytest.raises(ValueError):
        telegram_link.qr_matrix("x" * 500)


@pytest.mark.parametrize("text,ecl", [("https://t.me/my_reels_bot?start=" + "Ab_-9" * 6 + "xy", "M"),
                                      ("hi", "L"), ("https://t.me/x?start=" + "z" * 64, "M"),
                                      ("q" * 150, "L"), ("v" * 200, "L"), ("w" * 260, "L")])
def test_qr_matches_segno(text, ecl, monkeypatch):
    """Same modules as segno (when installed) for every mask. segno 1.6 pads a byte-aligned stream
    with 8 extra zero bits (valid, a decoder stops at the count); patched to the plain rule."""
    segno = pytest.importorskip("segno")
    from segno import encoder
    monkeypatch.setattr(encoder, "write_padding_bits",
                        lambda buff, version, length: buff.extend([0] * (-length % 8)))
    for mask in range(8):
        mine = telegram_link.qr_matrix(text, ecl, mask=mask)
        ver = (len(mine) - 17) // 4
        ref = segno.make(text, error=ecl.lower(), version=ver, mask=mask, mode="byte",
                         boost_error=False, micro=False)
        assert [[bool(v) for v in row] for row in ref.matrix] == mine, (ver, mask)


# ---------- link ----------
def test_link_start_keeps_only_a_hash(env):
    fake = Fake()
    res = telegram_link.start_link(env, client=fake.client(), now=lambda: 1_000_000.0)
    m = re.fullmatch(r"https://t\.me/my_reels_bot\?start=([A-Za-z0-9_-]{32})", res["url"])
    assert m and res["bot"] == "my_reels_bot" and res["qr_svg"].startswith("<svg")
    assert res["expires_at"] == "1970-01-12T14:01:40+00:00"         # 1_000_000 + 900 s
    f = telegram_link.link_file(env)
    assert stat.S_IMODE(f.stat().st_mode) == 0o600
    saved = json.loads(f.read_text())
    assert m.group(1) not in f.read_text() and TOKEN not in f.read_text()
    assert saved["expires_at"] == 1_000_900.0 and saved["last_update_id"] == 0
    assert TOKEN not in json.dumps(res)


def _start_update(uid, text, chat_id=777):
    return {"update_id": uid, "message": {"text": text, "chat": {"id": chat_id, "type": "private",
                                                                  "first_name": "Dana"}}}


def test_link_wait_saves_the_matching_chat(env):
    fake = Fake()
    res = telegram_link.start_link(env, client=fake.client())
    code = res["url"].split("start=")[1]
    batches = [[_start_update(10, "/start wrong-code", 1), _start_update(11, "hello", 2)],
               [_start_update(12, f"/start {code}", 777)]]

    def updates(req):
        return httpx.Response(200, json={"ok": True, "result": batches.pop(0) if batches else []})

    fake2 = Fake(getUpdates=updates)
    out = telegram_link.wait_link(env, timeout=600, client=fake2.client())
    assert out == {"linked": True, "chat": {"id": 777, "name": "Dana", "username": "", "type": "private"}}
    ms = fake2.methods()
    assert ms[0] == "deleteWebhook" and ms[-1] == "sendMessage"
    polls = [_form(c) for c in fake2.calls if _method(c) == "getUpdates"]
    assert polls[0]["offset"] == "1" and polls[1]["offset"] == "12" and polls[-1]["offset"] == "13"
    sent = _form(fake2.calls[-1])
    assert sent["chat_id"] == "777" and sent["text"].startswith("Linked to reel-studio")
    e = envfile.read(env)
    assert e["TELEGRAM_CHAT_ID"] == "777" and e["NOTIFY_PROVIDERS"] == "email,telegram"
    assert e["TELEGRAM_BOT_TOKEN"] == TOKEN
    assert not telegram_link.link_file(env).exists()


def test_link_wait_times_out_and_keeps_the_link(env):
    telegram_link.start_link(env, client=Fake().client(), now=lambda: 1000.0)
    clock = iter(range(1000, 100000, 40))
    with pytest.raises(telegram_link.LinkError, match="no Start yet"):
        telegram_link.wait_link(env, timeout=100, client=Fake().client(), now=lambda: float(next(clock)))
    assert telegram_link.link_file(env).exists()


def test_link_wait_expired(env):
    telegram_link.start_link(env, client=Fake().client(), now=lambda: 1000.0)
    with pytest.raises(telegram_link.LinkError, match="expired"):
        telegram_link.wait_link(env, client=Fake().client(), now=lambda: 1000.0 + 901)
    assert not telegram_link.link_file(env).exists()
    with pytest.raises(telegram_link.LinkError, match="no link is waiting"):
        telegram_link.wait_link(env, client=Fake().client())


def test_link_needs_a_token_and_reports_a_bad_one(tmp_path, env):
    with pytest.raises(telegram_link.LinkError, match="no Telegram bot"):
        telegram_link.start_link(tmp_path / "none.env")
    bad = Fake(getMe=lambda r: httpx.Response(401, json={"ok": False, "description": "Unauthorized"}))
    with pytest.raises(telegram_link.LinkError, match="does not accept") as ei:
        telegram_link.start_link(env, client=bad.client())
    assert TOKEN not in str(ei.value) + ei.value.hint


def test_unlink(env):
    envfile.set_keys(env, {"TELEGRAM_CHAT_ID": "777", "NOTIFY_PROVIDERS": "telegram,email"})
    assert telegram_link.unlink(env) == {"linked": False}
    e = envfile.read(env)
    assert e["TELEGRAM_CHAT_ID"] == "" and e["NOTIFY_PROVIDERS"] == "email" and e["TELEGRAM_BOT_TOKEN"] == TOKEN


def test_status_linked_and_blocked(env):
    envfile.set_keys(env, {"TELEGRAM_CHAT_ID": "777", "NOTIFY_PROVIDERS": "telegram"})
    chat = lambda r: httpx.Response(200, json={"ok": True, "result": {"id": 777, "type": "private",  # noqa: E731
                                                                        "first_name": "Dana"}})
    st = telegram_link.status(env, client=Fake(getChat=chat).client())
    assert st["linked"] and st["bot"] == "my_reels_bot" and st["chat"]["name"] == "Dana"
    blocked = Fake(getChat=chat, sendChatAction=lambda r: httpx.Response(
        403, json={"ok": False, "description": "Forbidden: bot was blocked by the user"}))
    st = telegram_link.status(env, client=blocked.client())
    assert st["linked"] is False and st["blocked"] is True
    assert TOKEN not in json.dumps(st)


# ---------- events in studio.yaml ----------
YAML = """\
llm:
  provider: claude-code
notify:                    # docs/providers/notifications.md
  providers: ${NOTIFY_PROVIDERS:-}       # comma list
  events: [produced, uploaded, problem]  # which messages
  telegram:
    bot_token: ${TELEGRAM_BOT_TOKEN:-}
# trailing comment
storage: {provider: local}
"""


def test_events_writer_changes_only_that_line(tmp_path):
    p = tmp_path / "studio.yaml"
    p.write_text(YAML)
    assert notify.read_events(p) == ["produced", "posted", "problem"]     # uploaded = posted
    ino = p.stat().st_ino
    assert notify.write_events(p, ["produced", "problem"]) is True
    new = p.read_text()
    assert p.stat().st_ino == ino                                         # in place: ro mounts see it
    assert new == YAML.replace("events: [produced, uploaded, problem]  # which messages",
                               "events: [produced, problem]  # which messages")
    assert notify.write_events(p, ["produced", "problem"]) is False


def test_events_writer_block_list_and_missing(tmp_path):
    text = "notify:\n  providers: telegram\n  events:\n    - produced\n    - uploaded\n  telegram: {}\nx: 1\n"
    out = notify.render_events(text, ["posted"])
    assert out == "notify:\n  providers: telegram\n  events: [posted]\n  telegram: {}\nx: 1\n"
    assert notify.render_events("x: 1\n", ["problem"]) == "x: 1\n\nnotify:\n  events: [problem]\n"
    assert notify.render_events("notify:\n  providers: a\n", []) == "notify:\n  events: []\n  providers: a\n"
    with pytest.raises(ValueError):
        notify.parse_events(["sometimes"])


def test_real_studio_yaml_round_trips():
    text = (Path(__file__).resolve().parents[1] / "studio.yaml").read_text()
    out = notify.render_events(text, ["produced", "posted"])
    assert len(out.splitlines()) == len(text.splitlines())
    assert sum(a != b for a, b in zip(out.splitlines(), text.splitlines())) == 1


# ---------- the three kinds of message ----------
class Rec:
    def __init__(self, exc=None):
        self.sent, self.exc = [], exc

    def send(self, *, text, video=None):
        if self.exc:
            raise self.exc
        self.sent.append((text, video))


def test_notify_labels_aliases_and_switches(tmp_path):
    r = Rec()
    n = notify.Notify([r], ["produced", "uploaded"])
    n("produced", "🎬 Space: \"Venus\" is ready", video=Path("v.mp4"))
    n("uploaded", "📅 Space: \"Venus\" scheduled")
    n("problem", "❌ story failed")                                        # off
    assert r.sent == [("🎬 Space: \"Venus\" is ready", Path("v.mp4")), ("✅ Space: \"Venus\" scheduled", None)]
    assert notify.label("problem", "parked") == "⚠️ parked"
    assert notify.label("problem", "\"Venus\" parked") == "⚠️ \"Venus\" parked"


def test_notify_rereads_events_when_the_file_changes(tmp_path):
    p = tmp_path / "studio.yaml"
    p.write_text(YAML)
    r = Rec()
    n = notify.Notify([r], notify.read_events(p), config_path=p)
    n("problem", "one")
    notify.write_events(p, ["produced"])
    import os
    os.utime(p, (1, 1))                                                   # mtime surely differs
    n("problem", "two")
    assert [t for t, _ in r.sent] == ["⚠️ one"]


def test_notify_drops_a_blocked_bot():
    e = ProviderError("telegram sendMessage 403: Forbidden")
    e.blocked = True
    bad, good = Rec(e), Rec()
    n = notify.Notify([bad, good])
    n("problem", "a")
    n("problem", "b")
    assert n.notifiers == [good] and len(good.sent) == 2


# ---------- the Telegram sender ----------
def _tg(fake, sleeps=None):
    return TelegramNotifier({"bot_token": TOKEN, "chat_id": "42"}, client=fake.client(),
                            sleep=(sleeps.append if sleeps is not None else lambda s: None))


def test_429_waits_retry_after():
    tries = []

    def send(req):
        tries.append(1)
        if len(tries) < 3:
            return httpx.Response(429, json={"ok": False, "description": "Too Many Requests",
                                             "parameters": {"retry_after": 7}})
        return httpx.Response(200, json={"ok": True, "result": {}})

    sleeps: list = []
    _tg(Fake(sendMessage=send), sleeps).send(text="hi")
    assert len(tries) == 3 and sleeps == [7, 7]


def test_429_gives_up_on_a_long_wait():
    fake = Fake(sendMessage=lambda r: httpx.Response(429, json={"ok": False, "parameters": {"retry_after": 3600}}))
    with pytest.raises(ProviderError):
        _tg(fake).send(text="hi")
    assert len(fake.calls) == 1


def test_403_is_blocked_not_retried():
    fake = Fake(sendMessage=lambda r: httpx.Response(403, json={"ok": False,
                                                                "description": "Forbidden: bot was blocked by the user"}))
    with pytest.raises(ProviderError) as ei:
        _tg(fake).send(text="hi")
    assert ei.value.blocked is True and ei.value.retryable is False and len(fake.calls) == 1


def test_messages_are_spaced(monkeypatch):
    monkeypatch.setattr(notify_telegram, "MIN_GAP", 1.0)
    sleeps: list = []
    tg = _tg(Fake(), sleeps)
    tg.send(text="a")
    tg.send(text="b")
    assert len(sleeps) == 1 and 0.5 < sleeps[0] <= 1.0


@pytest.fixture
def big(tmp_path, monkeypatch):
    monkeypatch.setattr(notify_telegram, "MAX_VIDEO_BYTES", 100)
    v = tmp_path / "final.mp4"
    v.write_bytes(b"\x00" * 1000)
    return v


def test_big_video_sends_a_smaller_copy(big, monkeypatch, tmp_path):
    small = tmp_path / "small.mp4"
    small.write_bytes(b"\x01" * 50)
    seen = {}

    def shrink(video, limit, workdir):
        seen["args"] = (video, limit)
        return small

    monkeypatch.setattr(notify_telegram, "shrink_video", shrink)
    fake = Fake()
    _tg(fake).send(text="ready", video=big)
    assert seen["args"] == (big, 100) and fake.methods() == ["sendVideo"]
    assert b"\x01" * 50 in fake.calls[0].content


def test_big_video_falls_back_to_the_cover(big, monkeypatch):
    monkeypatch.setattr(notify_telegram, "shrink_video", lambda *a: None)
    (big.parent / "cover.jpg").write_bytes(b"\xff\xd8jpeg")
    fake = Fake()
    _tg(fake).send(text="ready", video=big)
    assert fake.methods() == ["sendPhoto"]
    assert b"too large" in fake.calls[0].content and b"\xff\xd8jpeg" in fake.calls[0].content


def test_big_video_without_cover_is_a_line(big, monkeypatch):
    monkeypatch.setattr(notify_telegram, "shrink_video", lambda *a: None)
    fake = Fake()
    _tg(fake).send(text="ready", video=big)
    assert fake.methods() == ["sendMessage"] and "too large" in _form(fake.calls[0])["text"]


# ---------- commands ----------
def _run(capsys, *argv):
    rc = cli.main(list(argv) + ["--json"])
    out = capsys.readouterr().out.strip().splitlines()[-1]
    return rc, json.loads(out)


def test_cli_events(tmp_path, capsys):
    p = tmp_path / "studio.yaml"
    p.write_text(YAML)
    rc, body = _run(capsys, "--config", str(p), "notify", "events")
    assert rc == 0 and body["events"] == {"made": True, "posted": True, "problem": True}
    rc, body = _run(capsys, "--config", str(p), "notify", "events", "--posted", "off", "--problem", "off")
    assert rc == 0 and body["events"] == {"made": True, "posted": False, "problem": False} and body["changed"]
    assert notify.read_events(p) == ["produced"]
    rc, body = _run(capsys, "--config", str(p), "notify", "events", "--posted", "on")
    assert body["events"] == {"made": True, "posted": True, "problem": False}


def test_cli_link_status_test_unlink(env, tmp_path, capsys, monkeypatch):
    cfg = tmp_path / "studio.yaml"
    cfg.write_text(YAML)
    fake = Fake()
    monkeypatch.setattr(telegram_link.httpx, "Client", fake.client)
    rc, body = _run(capsys, "--config", str(cfg), "notify", "telegram", "link", "--start", "--env-file", str(env))
    assert rc == 0 and body["url"].startswith("https://t.me/my_reels_bot?start=") and "qr_svg" in body
    code = body["url"].split("start=")[1]
    fake.handlers["getUpdates"] = lambda r: httpx.Response(
        200, json={"ok": True, "result": [_start_update(5, f"/start {code}", 99)]})
    rc, body = _run(capsys, "--config", str(cfg), "notify", "telegram", "link", "--wait", "--env-file", str(env))
    assert rc == 0 and body["linked"] is True and body["chat"]["id"] == 99
    rc, body = _run(capsys, "--config", str(cfg), "notify", "status", "--env-file", str(env))
    assert rc == 0 and body["telegram"]["linked"] and body["telegram"]["bot"] == "my_reels_bot"
    assert body["events"] == {"made": True, "posted": True, "problem": True}
    rc, body = _run(capsys, "--config", str(cfg), "notify", "test", "--env-file", str(env))
    assert rc == 0 and body == {"ok": True, "sent": True}
    assert "Test from reel-studio" in _form(fake.calls[-1])["text"]
    rc, body = _run(capsys, "--config", str(cfg), "notify", "telegram", "unlink", "--env-file", str(env))
    assert rc == 0 and body["linked"] is False
    rc, body = _run(capsys, "--config", str(cfg), "notify", "test", "--env-file", str(env))
    assert rc == 1 and body["ok"] is False and "not linked" in body["error"]
    assert TOKEN not in capsys.readouterr().out


def test_cli_link_needs_start_or_wait(env, capsys):
    rc, body = _run(capsys, "notify", "telegram", "link", "--env-file", str(env))
    assert rc == 1 and "--start" in body["error"]


def test_auth_telegram_without_chat_id(tmp_path, capsys, monkeypatch):
    p = tmp_path / ".env"
    envfile.set_keys(p, {"NOTIFY_PROVIDERS": ""})
    monkeypatch.setenv("TG_TOKEN", TOKEN)
    rc, body = _run(capsys, "auth", "telegram", "--from-env", "TG_TOKEN", "--env-file", str(p))
    assert rc == 0 and body["next"] == "./studio.sh notify telegram link --start"
    e = envfile.read(p)
    assert e["TELEGRAM_BOT_TOKEN"] == TOKEN and "TELEGRAM_CHAT_ID" not in e and e["NOTIFY_PROVIDERS"] == ""
    assert TOKEN not in json.dumps(body)
