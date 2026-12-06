"""The dashboard's Telegram setup through the channel helper (studio.channelhost.telegram)."""
from studio import channelhost

TOKEN = "123456789:AAH" + "x" * 32


def fake(answers):
    calls = []

    def run(repo, argv, timeout=None, extra_env=None):
        calls.append((argv, extra_env or {}))
        return answers.get(" ".join(argv[:3]), {"ok": True})
    return run, calls


def test_token_saves_quietly_then_makes_a_link():
    run, calls = fake({"notify telegram link": {"ok": True, "url": "https://t.me/b?start=x", "bot": "b"}})
    applied = []
    res = channelhost.telegram("/r", {"step": "token", "token": TOKEN}, run, applied.append)
    assert res["url"].startswith("https://t.me/")
    argv, env = calls[0]
    assert argv == ["auth", "telegram", "--from-env", channelhost.TOKEN_VAR]
    assert TOKEN not in argv and env[channelhost.TOKEN_VAR] == TOKEN and env["STUDIO_NO_APPLY"] == "1"
    assert calls[1][0][:4] == ["notify", "telegram", "link", "--start"]
    assert applied == ["/r"]


def test_bad_token_never_runs():
    run, calls = fake({})
    res = channelhost.telegram("/r", {"step": "token", "token": "nope"}, run, lambda r: None)
    assert res["ok"] is False and calls == []


def test_wait_without_start_is_still_waiting():
    run, _ = fake({"notify telegram link": {"ok": False, "error": "no Start yet"}})
    applied = []
    assert channelhost.telegram("/r", {"step": "wait"}, run, applied.append) == {"ok": True, "linked": False, "waiting": True}
    assert applied == []


def test_wait_linked_applies():
    run, _ = fake({"notify telegram link": {"ok": True, "linked": True, "chat": {"name": "Me"}}})
    applied = []
    assert channelhost.telegram("/r", {"step": "wait"}, run, applied.append)["linked"] is True
    assert applied == ["/r"]


def test_unknown_step():
    run, _ = fake({})
    assert channelhost.telegram("/r", {"step": "rm -rf"}, run, lambda r: None)["ok"] is False


def test_status_reads_the_container_environment_without_env_file(tmp_path, monkeypatch):
    from studio import telegram_link
    monkeypatch.setenv("TELEGRAM_BOT_TOKEN", TOKEN)
    monkeypatch.setenv("TELEGRAM_CHAT_ID", "42")
    monkeypatch.setenv("NOTIFY_PROVIDERS", "telegram")
    out = telegram_link.status(tmp_path / ".env", live=False)
    assert out["linked"] is True and out["token"] is True
