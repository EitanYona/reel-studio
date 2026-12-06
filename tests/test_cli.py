"""The `studio` CLI without a database: init, auth, help, channel create/show, looks, topics."""
import json
import os
import re
import sys
import threading
import time
from pathlib import Path

import pytest
import yaml

from studio import cli, cli_setup, envfile

ROOT = Path(__file__).resolve().parent.parent
# fake secrets are built at run time, so no secret-looking literal is in the source
CLAUDE_TOKEN = "sk-ant-" + "oat01-" + "Zq" * 30
API_KEY = "sk-ant-" + "api03-" + "Yp" * 30
BOT_TOKEN = "1234567" + ":" + "AbC" * 12


def write_settings(root: Path, database_url: str = "") -> Path:
    data = {"database_url": database_url, "channels_dir": "channels",
            "templates_dir": str(ROOT / "templates"),
            "storage": {"provider": "local", "path": str(root / "data")},
            "llm": {"provider": "fake", "models": {"write": "m", "check": "m"},
                    "effort": {"write": "low", "check": "low"}},
            "tts": {"provider": "fake"}, "publish": {"provider": "none"}, "limits": {}}
    (root / "channels").mkdir(exist_ok=True)
    (root / "data").mkdir(exist_ok=True)
    path = root / "studio.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STUDIO_CONFIG", str(write_settings(tmp_path)))
    return tmp_path


def run(capsys, *argv):
    rc = cli.main(list(argv))
    cap = capsys.readouterr()
    data = json.loads(cap.out) if "--json" in argv and cap.out.strip() else None
    return rc, data, cap


# ---------- init ----------

def test_init_writes_private_env_and_reports_missing(repo, capsys):
    rc, data, _ = run(capsys, "init", "--json")
    assert rc == 0 and data["ok"] and data["created"]
    env = envfile.read(repo / ".env")
    assert (repo / ".env").stat().st_mode & 0o777 == 0o600
    assert re.fullmatch(r"[0-9a-f]{48}", env["POSTGRES_PASSWORD"])
    assert env["DATABASE_URL"] == f"postgresql://studio:{env['POSTGRES_PASSWORD']}@postgres:5432/studio"
    assert env["COMPOSE_PROFILES"] == "db" and env["LLM_PROVIDER"] == "claude-code"
    assert env["TTS_PROVIDER"] == "kokoro" and env["PUBLISH_PROVIDER"] == "none"
    assert data["missing"] == []          # claude-code: the user's own `claude` login, no token (WP2)
    assert data["next"] == "./studio.sh up"
    assert env["POSTGRES_PASSWORD"] not in json.dumps(data)


def test_init_again_adds_only_missing_and_never_changes_values(repo, capsys):
    run(capsys, "init", "--llm", "fake", "--publish", "postiz")
    text = (repo / ".env").read_text().replace("TTS_PROVIDER=kokoro\n", "") + "MY_OWN=1\n"
    (repo / ".env").write_text(text)
    rc, data, cap = run(capsys, "init", "--json")             # nothing named: only what is missing
    assert rc == 0 and data["written"] == ["TTS_PROVIDER"] and data["kept"] == []
    env = envfile.read(repo / ".env")
    assert env["LLM_PROVIDER"] == "fake" and env["PUBLISH_PROVIDER"] == "postiz" and env["MY_OWN"] == "1"
    rc, data, _ = run(capsys, "init", "--json")
    assert data["written"] == [] and [m["key"] for m in data["missing"]][0] == "POSTIZ_API_KEY"


def test_init_with_a_named_provider_switches_to_it(repo, capsys):
    run(capsys, "init", "--llm", "fake", "--tts", "elevenlabs", "--publish", "postiz")
    pw = envfile.read(repo / ".env")["POSTGRES_PASSWORD"]
    rc, data, _ = run(capsys, "init", "--llm", "anthropic", "--json")   # e.g. from the fake LLM to Claude
    env = envfile.read(repo / ".env")
    assert rc == 0 and data["written"] == ["LLM_PROVIDER"] and env["LLM_PROVIDER"] == "anthropic"
    assert env["TTS_PROVIDER"] == "elevenlabs" and env["PUBLISH_PROVIDER"] == "postiz"   # not named: kept
    assert env["POSTGRES_PASSWORD"] == pw


def test_init_force_replaces_choices_but_keeps_the_password(repo, capsys):
    run(capsys, "init")
    pw = envfile.read(repo / ".env")["POSTGRES_PASSWORD"]
    rc, data, _ = run(capsys, "init", "--force", "--llm", "fake", "--publish", "fake", "--json")
    env = envfile.read(repo / ".env")
    assert rc == 0 and env["LLM_PROVIDER"] == "fake" and env["PUBLISH_PROVIDER"] == "fake"
    assert env["POSTGRES_PASSWORD"] == pw and pw in env["DATABASE_URL"]


def test_init_own_database(repo, capsys):
    rc, data, _ = run(capsys, "init", "--llm", "fake", "--database-url", "postgresql://u:p@db.example:6543/x", "--json")
    env = envfile.read(repo / ".env")
    assert rc == 0 and env["COMPOSE_PROFILES"] == "" and env["DATABASE_URL"].endswith("6543/x")
    assert env["POSTGRES_PASSWORD"]                    # compose requires it even then
    assert any("pooler" in w for w in data["warnings"])


def test_init_validates_before_writing(repo, capsys):
    rc, data, _ = run(capsys, "init", "--database-url", "mysql://x", "--json")
    assert rc == 1 and data["ok"] is False and "postgresql://" in data["error"]
    assert not (repo / ".env").exists()


# ---------- auth ----------

def test_auth_from_env_sets_secret_and_provider(repo, capsys, monkeypatch):
    run(capsys, "init")
    monkeypatch.setenv("MY_TOKEN", f'  "{CLAUDE_TOKEN[:20]}\n{CLAUDE_TOKEN[20:]}"  ')
    rc, data, _ = run(capsys, "auth", "claude", "--from-env", "MY_TOKEN", "--json")
    assert rc == 0 and data["saved"] == ["CLAUDE_CODE_OAUTH_TOKEN", "LLM_PROVIDER"]
    assert "warnings" not in data and data["next"] == "./studio.sh up"
    env = envfile.read(repo / ".env")
    assert env["CLAUDE_CODE_OAUTH_TOKEN"] == CLAUDE_TOKEN and env["LLM_PROVIDER"] == "claude-code"
    monkeypatch.setenv("MY_TOKEN", API_KEY)
    rc, data, _ = run(capsys, "auth", "claude", "--from-env", "MY_TOKEN", "--json")
    assert rc == 1 and "API key" in data["error"] and "auth key" in data["hint"]     # refused, not saved
    monkeypatch.setenv("MY_TOKEN", CLAUDE_TOKEN[13:])                 # a paste that lost its start
    rc, data, cap = run(capsys, "auth", "claude", "--from-env", "MY_TOKEN", "--json")
    assert rc == 1 and "sk-ant-oat01-" in data["error"] and CLAUDE_TOKEN[13:] not in cap.out + cap.err
    assert envfile.read(repo / ".env")["CLAUDE_CODE_OAUTH_TOKEN"] == CLAUDE_TOKEN   # the good one stays


def test_auth_claude_asks_again_until_the_token_is_whole(repo, capsys, monkeypatch):
    run(capsys, "init")
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    pastes = iter([CLAUDE_TOKEN[20:], API_KEY, CLAUDE_TOKEN])
    monkeypatch.setattr(cli_setup, "_read_hidden", lambda label: next(pastes))
    rc, data, cap = run(capsys, "auth", "claude", "--json")
    assert rc == 0 and envfile.read(repo / ".env")["CLAUDE_CODE_OAUTH_TOKEN"] == CLAUDE_TOKEN
    assert cap.err.count("Not saved") == 2 and CLAUDE_TOKEN[20:] not in cap.err
    pastes = iter([CLAUDE_TOKEN[20:]] * cli_setup.CLAUDE_TOKEN_TRIES)
    rc, data, _ = run(capsys, "auth", "claude", "--json")
    assert rc == 1 and "sk-ant-oat01-" in data["error"]


def test_auth_key_switches_llm(repo, capsys, monkeypatch):
    monkeypatch.setattr(cli_setup, "verify_anthropic_key", lambda key, transport=None: (True, ""))
    run(capsys, "init")
    monkeypatch.setenv("K", API_KEY)
    assert run(capsys, "auth", "key", "--from-env", "K")[0] == 0
    env = envfile.read(repo / ".env")
    assert env["ANTHROPIC_API_KEY"] == API_KEY and env["LLM_PROVIDER"] == "anthropic"


def test_auth_refuses_non_tty_and_needs_env_file(repo, capsys, monkeypatch):
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    rc, data, _ = run(capsys, "auth", "claude", "--json")
    assert rc == 1 and "init" in data["hint"]                   # no .env yet
    run(capsys, "init")
    rc, data, _ = run(capsys, "auth", "claude", "--json")
    assert rc == 1 and "terminal" in data["error"] and "--from-env" in data["hint"]
    rc, data, _ = run(capsys, "auth", "claude", "--from-env", "NOT_SET_ANYWHERE", "--json")
    assert rc == 1 and "NOT_SET_ANYWHERE" in data["error"]
    assert "CLAUDE_CODE_OAUTH_TOKEN" not in envfile.read(repo / ".env")


def test_auth_telegram_postiz_openai_s3(repo, capsys, monkeypatch):
    run(capsys, "init", "--llm", "fake")
    monkeypatch.setenv("T", BOT_TOKEN)
    rc, data, _ = run(capsys, "auth", "telegram", "--from-env", "T", "--json")
    assert rc == 0 and data["next"] == "./studio.sh notify telegram link --start"   # chat id optional now
    (repo / ".env").write_text((repo / ".env").read_text() + "NOTIFY_PROVIDERS=email\n")
    assert run(capsys, "auth", "telegram", "--from-env", "T", "--chat-id", "123456789")[0] == 0
    monkeypatch.setenv("P", "postiz-key-" + "x" * 20)
    rc, data, _ = run(capsys, "auth", "postiz", "--from-env", "P", "--json")
    assert rc == 0 and any("host.docker.internal" in w for w in data["warnings"])
    monkeypatch.setenv("O", "sk-" + "o" * 40)
    assert run(capsys, "auth", "openai", "--from-env", "O", "--base-url", "http://tts.local:8000/v1")[0] == 0
    monkeypatch.setenv("S", "s3-secret-" + "s" * 20)
    rc, data, _ = run(capsys, "auth", "s3", "--from-env", "S", "--json")
    assert rc == 1 and "--bucket" in data["error"]
    assert run(capsys, "auth", "s3", "--from-env", "S", "--bucket", "b", "--access-key-id", "id")[0] == 0
    env = envfile.read(repo / ".env")
    assert env["NOTIFY_PROVIDERS"] == "email,telegram" and env["TELEGRAM_CHAT_ID"] == "123456789"
    assert env["PUBLISH_PROVIDER"] == "postiz" and env["POSTIZ_URL"] == cli_setup.POSTIZ_LOCAL_URL
    assert env["TTS_PROVIDER"] == "openai" and env["OPENAI_BASE_URL"] == "http://tts.local:8000/v1"
    assert env["STORAGE_PROVIDER"] == "s3" and env["S3_BUCKET"] == "b"
    rc, data, _ = run(capsys, "auth", "status", "--json")
    assert data["ready"] is True
    assert all(isinstance(v, bool) for v in data["secrets"].values())


def test_no_secret_value_in_any_output(repo, capsys, monkeypatch):
    seen = ""
    monkeypatch.setenv("A", CLAUDE_TOKEN)
    monkeypatch.setenv("B", BOT_TOKEN)
    for argv in (["init"], ["init", "--json"], ["auth", "claude", "--from-env", "A"],
                 ["auth", "claude", "--from-env", "A", "--json"],
                 ["auth", "telegram", "--from-env", "B", "--chat-id", "42424242", "--json"],
                 ["auth", "status"], ["auth", "status", "--json"], ["init", "--force", "--json"]):
        _, _, cap = run(capsys, *argv)
        seen += cap.out + cap.err
    env = envfile.read(repo / ".env")
    for secret in (CLAUDE_TOKEN, BOT_TOKEN, env["POSTGRES_PASSWORD"], env["DATABASE_URL"]):
        assert secret not in seen
    assert CLAUDE_TOKEN[10:30] not in seen


def test_hidden_prompt_takes_a_wrapped_paste_without_echo(monkeypatch):
    master, slave = os.openpty()
    import termios
    stdin = os.fdopen(slave, "r")
    monkeypatch.setattr(sys, "stdin", stdin)
    got = {}
    reader = threading.Thread(target=lambda: got.setdefault("v", cli_setup._read_hidden("token")))
    reader.start()
    for _ in range(200):                                  # wait until echo is off
        if not termios.tcgetattr(slave)[3] & termios.ECHO:
            break
        time.sleep(0.01)
    os.write(master, f"{CLAUDE_TOKEN[:25]}\n{CLAUDE_TOKEN[25:]}\n\n".encode())
    reader.join(5)
    os.set_blocking(master, False)
    try:
        echoed = os.read(master, 4096).decode()
    except BlockingIOError:
        echoed = ""
    os.close(master)
    stdin.close()
    assert cli_setup._clean_secret(got["v"]) == CLAUDE_TOKEN
    assert CLAUDE_TOKEN[:25] not in echoed and CLAUDE_TOKEN[25:] not in echoed


# ---------- json convention, host-only verbs, help ----------

def test_host_only_verbs_say_so(repo, capsys):
    for verb in ("up", "down", "detect"):
        rc, data, _ = run(capsys, verb, "--json")
        assert rc == 2 and data["ok"] is False and f"./studio.sh {verb}" in data["hint"]


def test_usage_errors_are_json_with_json(repo, capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["channel", "create", "x", "--json"])                 # --niche missing
    out = json.loads(capsys.readouterr().out)
    assert e.value.code == 2 and out["ok"] is False and "--niche" in out["error"]


def test_help_json_lists_every_command_with_transport(repo, capsys):
    rc, data, _ = run(capsys, "help", "--json")
    cmds = {c["command"]: c for c in data["commands"]}
    for name in ("init", "auth claude", "auth status", "up", "down", "detect", "channel create",
                 "channel show", "channel list", "looks preview", "topics generate", "topics add",
                 "preview", "export", "publish connect", "publish status", "status", "doctor",
                 "help", "run-once", "story add", "migrate"):
        assert name in cmds, name
        assert cmds[name]["summary"]
    assert cmds["up"]["host_only"] and cmds["up"]["transport"] == "host"
    assert cmds["init"]["transport"] == "plain" and cmds["topics generate"]["transport"] == "stack-write"
    assert cmds["status"]["transport"] == "stack"
    args = {a["name"]: a for a in cmds["channel create"]["args"]}
    assert args["slug"]["required"] and args["--niche"]["required"]
    assert args["--format"]["choices"] == ["shorts", "long", "both", "series"]
    assert args["--format"]["default"] == "shorts" and "--episodes" in args
    assert "--json" not in args


# ---------- channels, looks, topics ----------

def test_channel_create_show_and_idempotence(repo, capsys):
    argv = ["channel", "create", "space", "--niche", "surprising space facts", "--audience", "curious teens",
            "--format", "both", "--look", "ocean", "--timezone", "Europe/London", "--json"]
    rc, data, _ = run(capsys, *argv)
    assert rc == 0, data
    assert data["path"] == "channels/space" and data["existed"] is False
    assert data["formats"] == {"shorts": {"per_day": 3, "platforms": ["youtube", "tiktok", "instagram", "facebook"]},
                               "long": {"per_week": 2, "platforms": ["youtube"]}}
    assert (repo / "channels" / "space" / "topics.txt").exists()
    rc, data, _ = run(capsys, *argv)
    assert rc == 0 and data["existed"] is True                   # same answers: no-op
    rc, data, _ = run(capsys, *argv[:-1], "--per-day", "5", "--json")
    assert rc == 1 and "--update" in data["error"]
    rc, data, _ = run(capsys, *argv[:-1], "--per-day", "5", "--update", "--json")
    assert rc == 0
    rc, data, _ = run(capsys, "channel", "show", "space", "--json")
    ch = data["channel"]
    assert rc == 0 and data["database"] is False
    assert ch["niche"] == "surprising space facts" and ch["look"] == "ocean"
    assert ch["formats"]["shorts"]["per_day"] == 5 and ch["formats"]["long"]["per_week"] == 2
    assert ch["formats"]["long"]["video"] == "1920x1080"


def test_channel_create_series(repo, capsys):
    argv = ["channel", "create", "tales", "--niche", "true sea mysteries", "--audience", "adults",
            "--format", "series", "--episodes", "5", "--per-day", "2", "--look", "ocean", "--json"]
    rc, data, _ = run(capsys, *argv)
    assert rc == 0, data
    assert data["formats"] == {"series": {"episodes": 5, "per_day": 2,
                                          "platforms": ["youtube", "tiktok", "instagram", "facebook"]}}
    rc, data, _ = run(capsys, *argv)
    assert rc == 0 and data["existed"] is True                   # same answers: no-op
    rc, data, _ = run(capsys, *[a if a != "5" else "6" for a in argv[:-1]], "--json")
    assert rc == 1 and "--update" in data["error"]
    rc, data, _ = run(capsys, *[a if a != "5" else "6" for a in argv[:-1]], "--update", "--json")
    assert rc == 0
    rc, data, _ = run(capsys, "channel", "show", "tales", "--json")
    ch = data["channel"]
    assert ch["series_episodes"] == 6 and ch["formats"]["default"]["video"] == "1080x1920"
    assert ch["formats"]["default"]["per_day"] == 2 and ch["formats"]["default"]["slots"] == ["10:00", "18:00"]
    assert ch["formats"]["default"]["max_seconds"] == 55


@pytest.mark.parametrize("extra,message", [
    (["--format", "series", "--episodes", "1"], "--episodes"),
    (["--format", "series", "--per-week", "2"], "--per-week"),
    (["--episodes", "4"], "only for --format series"),
    (["--platforms", "youtube,myspace"], "myspace"),
    (["--look", "neon"], "unknown look"),
    (["--timezone", "Mars/Olympus"], "time zone"),
    (["--per-day", "0"], "--per-day"),
])
def test_channel_create_validates_before_writing(repo, capsys, extra, message):
    rc, data, _ = run(capsys, "channel", "create", "space", "--niche", "n", "--audience", "a", *extra, "--json")
    assert rc == 1 and message in data["error"]
    assert not (repo / "channels" / "space").exists()


def test_looks_list_and_preview(repo, capsys):
    rc, data, _ = run(capsys, "looks", "list", "--json")
    names = [lk["name"] for lk in data["looks"]]
    assert rc == 0 and "midnight" in names and len(names) == 5
    rc, data, cap = run(capsys, "looks", "preview", "midnight", "paper", "--json")
    assert rc == 0 and data["files"] == ["previews/looks/midnight.png", "previews/looks/paper.png"]
    assert (repo / "previews" / "looks" / "paper.png").stat().st_size > 1000
    rc, _, cap = run(capsys, "looks", "preview", "ocean", "--landscape", "--out", "out")
    assert rc == 0 and cap.out.strip() == "out/ocean.png"


def test_topics_add_list_generate(repo, capsys):
    run(capsys, "channel", "create", "space", "--niche", "space facts", "--audience", "teens")
    rc, data, _ = run(capsys, "topics", "add", "space", "Black holes", "black holes", "Comets", "--json")
    assert rc == 0 and data["added"] == ["Black holes", "Comets"] and data["total"] == 2
    rc, data, _ = run(capsys, "topics", "generate", "space", "--count", "3", "--json")
    assert rc == 0 and data["added"] == [f"space facts: idea {i}" for i in (3, 4, 5)]
    rc, data, _ = run(capsys, "topics", "list", "space", "--json")
    assert data["count"] == 5 and data["file"] == "channels/space/topics.txt"
    rc, data, _ = run(capsys, "topics", "list", "nope", "--json")
    assert rc == 1 and "unknown channel" in data["error"]


def test_publish_connect_bundled_writes_postiz_env(repo, capsys, monkeypatch):
    from studio import cli_ops

    def no_postiz(*a):
        raise OSError("down")
    monkeypatch.setattr(cli_ops, "_postiz_get", no_postiz)
    run(capsys, "init", "--llm", "fake")
    rc, data, _ = run(capsys, "publish", "connect", "--bundled", "--json")
    assert rc == 0 and sorted(data["postiz_env_written"]) == ["POSTIZ_DB_PASSWORD", "POSTIZ_JWT_SECRET",
                                                               "POSTIZ_PUBLIC_URL"]
    assert (repo / "postiz.env").stat().st_mode & 0o777 == 0o600
    assert envfile.read(repo / ".env")["POSTIZ_URL"] == cli_setup.POSTIZ_LOCAL_URL
    assert data["check"]["url"] == cli_setup.POSTIZ_LOCAL_URL and data["check"]["key_set"] is False
    assert data["next"] == "./studio.sh auth postiz" and len(data["steps"]) == 5
    secret = envfile.read(repo / "postiz.env")["POSTIZ_JWT_SECRET"]
    rc, data, _ = run(capsys, "publish", "connect", "--bundled", "--json")
    assert data["postiz_env_written"] == [] and envfile.read(repo / "postiz.env")["POSTIZ_JWT_SECRET"] == secret


def test_init_force_keeps_your_own_database(repo, capsys):
    run(capsys, "init", "--llm", "fake", "--database-url", "postgresql://u:p@db.example:5432/x")
    run(capsys, "init", "--force", "--llm", "fake")
    env = envfile.read(repo / ".env")
    assert env["DATABASE_URL"] == "postgresql://u:p@db.example:5432/x" and env["COMPOSE_PROFILES"] == ""


def test_from_env_with_the_secret_itself_does_not_echo_it(repo, capsys):
    run(capsys, "init")
    rc, data, cap = run(capsys, "auth", "claude", "--from-env", CLAUDE_TOKEN, "--json")
    assert rc == 1 and CLAUDE_TOKEN not in cap.out + cap.err


def test_channel_create_with_a_skill(repo, capsys):
    skill = repo / "looks" / "neon"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: neon\n---\nMake videos.\n")
    argv = ["channel", "create", "space", "--niche", "space facts", "--audience", "teens", "--json"]
    rc, data, _ = run(capsys, *argv, "--skill", str(repo / "looks"))
    assert rc == 0 and data["skill"] == {"path": "channels/space/skill", "source": str(repo / "looks"), "name": "neon"}
    rc, data, _ = run(capsys, *argv, "--skill", str(repo / "nowhere"), "--update")
    assert rc == 1 and "not found" in data["error"] and data["hint"]
    rc, data, _ = run(capsys, *argv, "--skill", "x", "--no-skill", "--update")
    assert rc == 1 and "--no-skill" in data["error"]
    rc, _, cap = run(capsys, "channel", "show", "space")
    assert rc == 0 and "look: skill skill/ from" in cap.out
