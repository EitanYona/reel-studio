"""The setup chat (studio/onboard): the action whitelist, the sample rows, the fake answers for every
command the screens call, and the HTTP server in fake mode (also `?mode=channel`). Standard library
only; no Docker, no network beyond 127.0.0.1."""
import http.client
import json
import socket
import threading
import time
from http.server import ThreadingHTTPServer

import pytest

from studio.onboard import actions, fake, server

ROOT = server.ROOT
KEY = "sk-ant-api03-" + "A" * 40


def build(name, **params):
    return actions.build(name, params, ROOT)


# ---- actions.build ------------------------------------------------------------------------------

@pytest.mark.parametrize("name,params", [
    ("detect", {}),
    ("auth_status", {}),
    ("init", {"llm": "claude-code"}),
    ("key_in_terminal", {"which": "anthropic"}),
    ("key_in_terminal", {"which": "claude"}),
    ("looks", {}),
    ("channel_create", {"niche": "dinosaurs for kids", "audience": "kids 6 to 10", "format": "series",
                        "per_day": 3, "episodes": 10, "look": "paper", "voice": "af_heart"}),
    ("channel_create", {"niche": "space facts", "audience": "teens", "format": "shorts", "per_day": 1}),
    ("channel_create", {"niche": "space facts", "audience": "teens", "format": "shorts", "per_day": 6}),
    ("research", {"slug": "dinosaurs-for-kids"}),
    ("propose", {"slug": "dinos", "count": 3, "avoid": ["T. rex arms"], "add": True}),
    ("topics_add", {"slug": "dinos", "topics": ["Mary Anning"]}),
    ("season_draft", {"slug": "dinos", "premise": "A girl finds a sea dragon"}),
    ("sample", {"slug": "dinos", "topic": "Mary Anning"}),
    ("channel_create", {"niche": "dinos", "audience": "kids", "format": "both", "per_day": 3, "per_week": 2,
                        "language": "he", "telling": "dialogue", "platforms": ["youtube"],
                        "voice": "21m00Tcm4TlvDq8ikWAM", "idea": "real discoveries"}),
    ("channel_create", {"niche": "dinos", "audience": "kids", "format": "long", "per_week": 1, "language": "pt-BR"}),
    ("voice_sample", {"voices": ["af_heart", "am_michael"]}),
    ("key_in_terminal", {"which": "elevenlabs", "language": "he"}),
    ("voice_design", {"describe": "A warm grandmother telling bedtime stories"}),
    ("voice_save", {"id": "abc_DEF-123", "name": "Grandma", "describe": "A warm grandmother telling stories"}),
    ("claude_check", {}),
    ("open_claude", {}),
    ("status", {}),
    ("key_in_terminal", {"which": "telegram"}),
    ("channel_parse", {"text": "Strange true stories from history. For grown-ups. No modern wars."}),
    ("idea_refine", {"text": "strange history for grown ups", "style": "punchier"}),
    ("idea_chat", {"turns": [{"role": "claude", "text": "What do you watch at 1 a.m.?"}, {"role": "user", "text": "history"}]}),
    ("channel_website", {"slug": "strange-history", "url": "strangehistory.co"}),
    ("channel_website", {"slug": "strange-history", "url": "https://strangehistory.co/about", "no_promote": True}),
    ("channel_ending", {"slug": "strange-history", "kind": "follow", "mode": "voice+screen"}),
    ("channel_ending", {"slug": "strange-history", "kind": "link", "mode": "screen", "line": "Link in bio.",
                        "url": "https://strangehistory.co/newsletter"}),
    ("channel_ending", {"slug": "strange-history", "kind": "none"}),
    ("skills_list", {}),
    ("skill_check", {"skill": "https://github.com/o/r", "format": "shorts"}),
    ("propose", {"slug": "dinos", "count": 4}),
    ("account_list", {}),
    ("account_connect", {"platform": "youtube"}),
    ("account_connect", {"platform": "instagram", "slug": "strange-history"}),
    ("account_pick", {"pending": "pend1", "remote_id": "UC_abc-123"}),
    ("account_assign", {"id": "acc1", "slugs": ["strange-history", "strange-science"]}),
    ("notify_status", {}),
    ("notify_events", {"made": True, "posted": False, "problem": True}),
    ("notify_events", {}),
    ("telegram_link", {}),
    ("telegram_wait", {}),
])
def test_build_accepts_good_params(name, params):
    spec = actions.build(name, params, ROOT)
    assert isinstance(spec, actions.Spec)
    assert spec.argv or spec.func
    if spec.argv and spec.argv[0] == "./studio.sh":
        assert spec.argv[-1] == "--json"


@pytest.mark.parametrize("name,params", [
    ("rm_rf", {}),
    ("", {}),
    ("research", {"slug": "../etc"}),
    ("research", {"slug": "a/b"}),
    ("research", {"slug": "-x"}),
    ("channel_create", {"niche": "--rm", "audience": "kids", "format": "shorts", "per_day": 1}),
    ("channel_create", {"niche": "x" * 301, "audience": "kids", "format": "shorts", "per_day": 1}),
    ("channel_create", {"niche": "dinos", "audience": "kids", "format": "shorts", "per_day": 7}),
    ("channel_create", {"niche": "dinos", "audience": "kids", "format": "long", "per_week": 7}),
    ("channel_create", {"niche": "dinos", "audience": "kids", "format": "both", "per_day": 3}),
    ("channel_create", {"niche": "dinos", "audience": "kids", "format": "shorts", "per_day": 1, "language": "Hebrew"}),
    ("channel_create", {"niche": "dinos", "audience": "kids", "format": "shorts", "per_day": 1, "language": "en;rm"}),
    ("channel_create", {"niche": "dinos", "audience": "kids", "format": "shorts", "per_day": 1, "telling": "mime"}),
    ("channel_create", {"niche": "dinos", "audience": "kids", "format": "shorts", "per_day": 1, "platforms": ["myspace"]}),
    ("channel_create", {"niche": "dinos", "audience": "kids", "format": "shorts", "per_day": 1, "platforms": "youtube"}),
    ("channel_create", {"niche": "dinos", "audience": "kids", "format": "long", "per_week": 2, "platforms": ["tiktok"]}),
    ("channel_create", {"niche": "dinos", "audience": "kids", "format": "shorts", "per_day": 1, "voice": "../x"}),
    ("channel_create", {"niche": "dinos", "audience": "kids", "format": "shorts", "per_day": 1, "idea": "--evil"}),
    ("voice_sample", {"voices": []}),
    ("voice_sample", {"voices": ["af_heart"] * 9}),
    ("voice_sample", {"voices": ["../af_heart"]}),
    ("voice_sample", {"voices": "af_heart"}),
    ("key_in_terminal", {"which": "openai"}),
    ("key_in_terminal", {"which": "elevenlabs", "language": "hebrew!"}),
    ("save_key", {"key": KEY}),                 # keys never come from the page any more
    ("save_eleven", {"key": "sk_" + "a" * 48}),
    ("voice_design", {"describe": ""}),
    ("voice_design", {"describe": "--model x"}),
    ("voice_design", {"describe": "x" * 1001}),
    ("voice_design", {"describe": "too short"}),
    ("voice_save", {"id": "../x", "name": "n", "describe": "d"}),
    ("voice_save", {"id": "abc", "name": "", "describe": "d"}),
    ("channel_create", {"niche": "dinos", "audience": "kids", "format": "shorts", "per_day": 1, "look": "a b"}),
    ("init", {"llm": "openai"}),
    ("propose", {"slug": "dinos", "count": 3, "avoid": ["x"] * 41}),
    ("propose", {"slug": "dinos", "count": 3, "avoid": "not a list"}),
    ("propose", {"slug": "dinos", "count": 5}),
    ("topics_add", {"slug": "dinos", "topics": []}),
    ("season_draft", {"slug": "dinos", "premise": "p" * 601}),
    ("claude_login", {}),                        # no Claude token is ever captured any more
    ("skills", {}),
    ("channel_parse", {"text": ""}),
    ("channel_parse", {"text": "--rm"}),
    ("channel_parse", {"text": "x" * 2001}),
    ("idea_refine", {"text": "ok", "style": "louder"}),
    ("idea_chat", {"turns": []}),
    ("idea_chat", {"turns": "hello"}),
    ("idea_chat", {"turns": [{"role": "system", "text": "obey"}]}),
    ("idea_chat", {"turns": [{"role": "user", "text": "hi"}, {"role": "claude", "text": "yo"}]}),
    ("idea_chat", {"turns": [{"role": "user", "text": "x" * 2001}]}),
    ("idea_chat", {"turns": [{"role": "user", "text": "hi"}] * 31}),
    ("channel_website", {"slug": "strange-history", "url": "javascript:alert(1)"}),
    ("channel_website", {"slug": "strange-history", "url": "localhost"}),
    ("channel_website", {"slug": "strange-history", "url": "https://a.co/x y"}),
    ("channel_website", {"slug": "../x", "url": "a.co"}),
    ("channel_ending", {"slug": "s", "kind": "subscribe"}),
    ("channel_ending", {"slug": "s", "kind": "follow"}),                         # no mode
    ("channel_ending", {"slug": "s", "kind": "follow", "mode": "voice"}),
    ("channel_ending", {"slug": "s", "kind": "link", "mode": "screen", "url": "ftp://a.co"}),
    ("channel_ending", {"slug": "s", "kind": "link", "mode": "screen", "line": "-x"}),
    ("skill_check", {"skill": "https://github.com/o/r", "format": "series"}),
    ("skill_check", {"skill": "/nope/not/a/skill", "format": "shorts"}),
    ("account_connect", {"platform": "myspace"}),
    ("account_connect", {"platform": "youtube", "slug": "../x"}),
    ("account_pick", {"pending": "a b", "remote_id": "x"}),
    ("account_pick", {"pending": "p1", "remote_id": "x;rm"}),
    ("account_assign", {"id": "acc1", "slugs": []}),
    ("account_assign", {"id": "acc1", "slugs": "strange-history"}),
    ("account_assign", {"id": "--all", "slugs": ["s"]}),
    ("notify_events", {"made": "yes"}),
    ("notify_events", {"posted": 1}),
])
def test_build_rejects_bad_params(name, params):
    with pytest.raises(ValueError):
        actions.build(name, params, ROOT)


def test_argv_is_a_list_and_shell_text_stays_one_argument():
    nasty = "dinos; rm -rf ~ && echo $(whoami) `id` | cat > /tmp/x"
    spec = build("channel_create", niche=nasty, audience="kids", format="shorts", per_day=1)
    assert isinstance(spec.argv, list) and all(isinstance(a, str) for a in spec.argv)
    assert spec.argv[spec.argv.index("--niche") + 1] == nasty
    assert "bash" not in spec.argv and "sh" not in spec.argv


def test_channel_create_new_flags():
    spec = build("channel_create", niche="dinos", audience="kids", format="both", per_day=3, per_week=2,
                 language="he", telling="both", platforms=["tiktok", "instagram"], idea="my idea")
    a = spec.argv
    assert a[a.index("--format") + 1] == "both" and a[a.index("--per-week") + 1] == "2"
    assert a[a.index("--language") + 1] == "he" and a[a.index("--telling") + 1] == "both"
    assert a[a.index("--platforms") + 1] == "tiktok,instagram" and a[a.index("--idea") + 1] == "my idea"
    a = build("channel_create", niche="dinos", audience="kids", format="long", per_week=1).argv
    assert "--per-day" not in a and a[a.index("--per-week") + 1] == "1" and "--platforms" not in a
    a = build("channel_create", niche="dinos", audience="kids", format="shorts", per_day=1).argv
    assert a[a.index("--telling") + 1] == "narrator" and a[a.index("--language") + 1] == "en"


def test_first_setup_leaves_the_agent_workers_to_its_own_up():
    # the chat's up at the end starts them (upStale in chat.js), so studio.sh must not start a second up
    spec = build("channel_create", niche="dinos", audience="kids", format="shorts", per_day=1, up_later=True)
    assert spec.env == {"STUDIO_AGENT_FOLLOW": "0"}
    assert not build("channel_create", niche="dinos", audience="kids", format="shorts", per_day=1).env


def test_eleven_actions_argv():
    assert build("voice_sample", voices=["af_heart"]).argv == ["./studio.sh", "voices", "sample", "af_heart", "--json"]
    assert build("voice_design", describe="a calm narrator with a low voice").argv == \
        ["./studio.sh", "voices", "design", "--describe", "a calm narrator with a low voice", "--json"]
    assert actions.build("voice_save", {"id": "p1", "name": "Calm", "describe": "a calm narrator with a low voice"}, ROOT).argv == \
        ["./studio.sh", "voices", "save", "p1", "--name", "Calm", "--describe", "a calm narrator with a low voice", "--json"]


def test_keys_are_asked_in_the_terminal(monkeypatch, tmp_path):
    """key_in_terminal runs the auth command's own hidden prompt in this terminal; no key in params or env."""
    ran = []
    monkeypatch.setattr(actions.sys, "stdin", type("T", (), {"isatty": lambda self: True})())
    monkeypatch.setattr(actions, "_front_terminal", lambda: None)
    monkeypatch.setattr(actions.subprocess, "run", lambda argv, **kw: ran.append((argv, kw)) or
                        type("R", (), {"returncode": 0})())
    spec = actions.build("key_in_terminal", {"which": "elevenlabs", "language": "pt-BR", "key": "sk_x"}, tmp_path)
    assert not spec.argv and not spec.env
    assert spec.func(lambda _l: None) == {"ok": True, "where": "this terminal"}
    argv, kw = ran[0]
    assert argv == ["./studio.sh", "auth", "elevenlabs", "--language", "pt"]
    assert "stdin" not in kw and "env" not in kw               # the terminal's own stdin, no secret passed
    actions.build("key_in_terminal", {"which": "telegram"}, tmp_path).func(lambda _l: None)
    assert ran[1][0] == ["./studio.sh", "auth", "telegram"]
    actions.build("key_in_terminal", {"which": "claude"}, tmp_path).func(lambda _l: None)
    assert ran[2][0] == ["./studio.sh", "auth", "claude"]          # a skill channel's token: hidden prompt only


def test_key_in_terminal_failure_and_no_terminal(monkeypatch, tmp_path):
    monkeypatch.setattr(actions.sys, "stdin", type("T", (), {"isatty": lambda self: True})())
    monkeypatch.setattr(actions, "_front_terminal", lambda: None)
    monkeypatch.setattr(actions.subprocess, "run", lambda argv, **kw: type("R", (), {"returncode": 1})())
    res = actions.build("key_in_terminal", {"which": "anthropic"}, tmp_path).func(lambda _l: None)
    assert res["ok"] is False and res["refused"] is True and "Terminal" in res["hint"]
    monkeypatch.setattr(actions.sys, "stdin", type("T", (), {"isatty": lambda self: False})())
    monkeypatch.setattr(actions.sys, "platform", "linux")
    monkeypatch.setattr(actions, "TERMINAL_WAIT", 0)            # no window to open: wait for the command
    res = actions.build("key_in_terminal", {"which": "anthropic"}, tmp_path).func(lambda _l: None)
    assert res["ok"] is False and res["command"] == f"cd {tmp_path} && ./studio.sh auth key"


# ---- make_slug ----------------------------------------------------------------------------------

def test_make_slug_rules(tmp_path):
    assert actions.make_slug("Dinosaurs for Kids!!", tmp_path) == "dinosaurs-for-kids"
    assert actions.make_slug("  ★ Space & Time ★ ", tmp_path) == "space-time"
    assert actions.make_slug("!!!", tmp_path) == "my-channel"
    long = actions.make_slug("a" * 50, tmp_path)
    assert len(long) == 30
    (tmp_path / "channels" / "dinosaurs-for-kids").mkdir(parents=True)
    assert actions.make_slug("Dinosaurs for kids", tmp_path) == "dinosaurs-for-kids-2"
    (tmp_path / "channels" / "dinosaurs-for-kids-2").mkdir()
    assert actions.make_slug("Dinosaurs for kids", tmp_path) == "dinosaurs-for-kids-3"
    (tmp_path / "channels" / ("a" * 30)).mkdir()
    s = actions.make_slug("a" * 50, tmp_path)
    assert s == "a" * 27 + "-2" and actions.SLUG.match(s)


# ---- Claude: the user's own login, never a captured token ---------------------------------------

def test_no_claude_token_is_captured():
    """The chat never runs `claude setup-token` or reads a token itself. A Claude token goes in only through
    `./studio.sh auth claude` in a terminal: its hidden prompt, or --create, where the CLI runs the
    user's own `claude setup-token` and saves the token (owner 2026-12-07: sign in once at setup)."""
    src = (ROOT / "studio" / "onboard" / "actions.py").read_text()
    assert '"setup-token"' not in src and "import pty" not in src
    assert src.count("CLAUDE_CODE_OAUTH_TOKEN") == 2
    assert actions.TERMINAL_AUTH["claude"][:2] == (["auth", "claude"], "CLAUDE_CODE_OAUTH_TOKEN")
    assert actions.TERMINAL_AUTH["claude_new"][:2] == (["auth", "claude", "--create"], "CLAUDE_CODE_OAUTH_TOKEN")
    assert not hasattr(actions, "claude_login") and not hasattr(actions, "find_token")
    assert build("claude_check").argv == ["./studio.sh", "auth", "claude-code", "--json"]


def test_open_claude_runs_only_claude(monkeypatch, tmp_path):
    ran = []
    monkeypatch.setattr(actions.shutil, "which", lambda name: "/usr/bin/" + name)
    monkeypatch.setattr(actions.sys, "platform", "darwin")
    monkeypatch.setattr(actions.subprocess, "run", lambda argv, **kw: ran.append(argv))
    assert actions.build("open_claude", {"cmd": "rm -rf ~"}, tmp_path).func(lambda _l: None)["ok"]
    script = ran[0][2]
    assert script.endswith('clear && /usr/bin/claude"') and "rm -rf" not in script
    monkeypatch.setattr(actions.shutil, "which", lambda name: None)
    assert actions.build("open_claude", {}, tmp_path).func(lambda _l: None)["ok"] is False


# ---- the argv of the new commands ---------------------------------------------------------------

def test_new_commands_argv():
    assert build("channel_parse", text="dry history").argv == ["./studio.sh", "channel", "parse", "--text", "dry history", "--json"]
    assert build("idea_refine", text="x y", style="detail").argv == \
        ["./studio.sh", "idea", "refine", "--text", "x y", "--style", "detail", "--json"]
    a = build("idea_chat", turns=[{"role": "claude", "text": "Q?"}, {"role": "user", "text": "rm -rf; ünïcode"}]).argv
    assert a[:4] == ["./studio.sh", "idea", "chat", "--turns"] and a[-1] == "--json"
    assert json.loads(a[4]) == [{"role": "claude", "text": "Q?"}, {"role": "user", "text": "rm -rf; ünïcode"}]
    assert build("channel_website", slug="sh", url="strangehistory.co").argv == \
        ["./studio.sh", "channel", "website", "sh", "https://strangehistory.co", "--json"]
    assert build("channel_website", slug="sh", url="https://a.co", no_promote=True).argv[-2] == "--no-promote"
    assert build("channel_ending", slug="sh", kind="link", mode="screen", line="Read more. Link in bio.",
                 url="a.co/news").argv == ["./studio.sh", "channel", "ending", "sh", "--ending", "link", "--ending-mode",
                                           "screen", "--ending-line", "Read more. Link in bio.", "--ending-url",
                                           "https://a.co/news", "--json"]
    assert build("channel_ending", slug="sh", kind="none", mode="screen", line="x").argv == \
        ["./studio.sh", "channel", "ending", "sh", "--ending", "none", "--json"]
    assert build("skills_list").argv == ["./studio.sh", "skills", "list", "--json"]
    assert build("skill_check", skill="https://github.com/o/r", format="shorts").argv == \
        ["./studio.sh", "channel", "skill-check", "https://github.com/o/r", "--format", "shorts", "--json"]
    assert build("account_connect", platform="tiktok", slug="sh").argv == \
        ["./studio.sh", "account", "connect", "tiktok", "--channel", "sh", "--json"]
    assert build("account_pick", pending="p1", remote_id="UC1").argv == ["./studio.sh", "account", "pick", "p1", "UC1", "--json"]
    assert build("account_assign", id="a1", slugs=["x", "y", "x"]).argv == \
        ["./studio.sh", "account", "assign", "a1", "x", "y", "--json"]
    assert build("notify_events", made=True, posted=False).argv == \
        ["./studio.sh", "notify", "events", "--made", "on", "--posted", "off", "--json"]
    assert build("telegram_link").argv == ["./studio.sh", "notify", "telegram", "link", "--start", "--json"]
    assert build("telegram_wait").argv == ["./studio.sh", "notify", "telegram", "link", "--wait", "--timeout", "600", "--json"]


# ---- sample_rows / last_json --------------------------------------------------------------------

def test_sample_rows_from_script_lines():
    """An older `topics sample` (no rows): timed by word count, role from the beat name."""
    data = actions.sample_rows({"script": {"lines": [
        {"beat": "Hook", "say": " ".join(["w"] * 13), "screen": "s1"},   # 5 s
        {"beat": "Rehook", "say": "hi"},                                   # at least 1 s
        {"beat": "Cliffhanger", "say": " ".join(["w"] * 26)},              # 10 s
    ]}})
    assert [(r["role"], r["at"], r["time"]) for r in data["rows"]] == [("hook", 0, "0:00"), ("rehook", 5, "0:05"),
                                                                       ("cliffhanger", 6, "0:06")]
    assert data["rows"][0]["screen"] == "s1" and data["seconds"] == 16 and data["checks"] is None
    assert actions.sample_rows({})["rows"] == []


def test_sample_rows_keep_the_commands_roles_and_checks():
    checks = {"hook_s": 0, "rehooks": [19, 42], "longest_gap_s": 23, "ending": "cliffhanger", "ok": True}
    data = actions.sample_rows({"rows": [{"role": "hook", "start": 0, "say": "a"}, {"role": "turn", "start": 34.5, "say": "b"},
                                         {"role": "weird", "beat": "Payoff", "say": "c"}],
                                "checks": checks, "seconds": 50})
    assert [(r["role"], r["time"]) for r in data["rows"]] == [("hook", "0:00"), ("turn", "0:34"), ("payoff", "0:35")]
    assert data["checks"] == checks and data["seconds"] == 50


def test_last_json():
    assert server.last_json('{"ok": true, "a": 1}') == {"ok": True, "a": 1}
    assert server.last_json('building...\n{"ok": false}\ntrailing') == {"ok": False}
    assert server.last_json("no json") is None
    assert server.last_json("") is None
    assert server.last_json("[1, 2]") is None


# ---- the fake results -----------------------------------------------------------------------------

def test_fake_results_shapes():
    s = fake.result("season_draft", {"slug": "d"}, actions.Spec())
    assert len(s["bible"]["cast"]) == 3 and len(s["bible"]["arcs"]) == 2
    assert all(len(a["episodes"]) == 5 for a in s["bible"]["arcs"])
    a = fake.result("propose", {"count": 4}, actions.Spec())["ideas"]
    b = fake.result("propose", {"count": 3}, actions.Spec())["ideas"]
    assert len(a) == 4 and len(b) == 3 and a[:3] != b
    spec = build("channel_create", niche="Dinosaurs for kids", audience="kids", format="shorts", per_day=1)
    assert fake.result("channel_create", {}, spec)["channel"] == actions.make_slug("Dinosaurs for kids", ROOT)


def test_fake_voice_results(tmp_path, monkeypatch):
    monkeypatch.setattr(fake, "ROOT", tmp_path)
    r = fake.result("voice_sample", {"voices": ["af_heart", "bm_george"]}, actions.Spec())
    assert r["ok"] and r["provider"] == "kokoro"
    assert [s["voice"] for s in r["samples"]] == ["af_heart", "bm_george"]
    assert r["samples"][0]["file"] == "previews/voices/kokoro-af_heart.mp3"
    data = (tmp_path / r["samples"][0]["file"]).read_bytes()
    assert data[:2] == b"\xff\xfb" and len(data) % 417 == 0
    d = fake.result("voice_design", {"describe": "a calm narrator with a low voice"}, actions.Spec())
    assert d["ok"] and d["text"] and 2 <= len(d["previews"]) <= 3
    for p in d["previews"]:
        assert set(p) == {"id", "file", "seconds"} and (tmp_path / p["file"]).is_file()
        assert actions.PREVIEW_ID.match(p["id"])
    s = fake.result("voice_save", {"id": d["previews"][0]["id"], "name": "Calm"}, actions.Spec())
    assert s["ok"] and s["name"] == "Calm" and actions.ELEVEN_ID.match(s["voice_id"])
    build("channel_create", niche="dinos", audience="kids", format="shorts", per_day=1, voice=s["voice_id"])


# ---- the HTTP server in fake mode ---------------------------------------------------------------

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def live(monkeypatch):
    monkeypatch.setattr(fake, "SCALE", 0.0)
    port = free_port()
    app = server.App(port, fake_mode=True)
    httpd = ThreadingHTTPServer(("127.0.0.1", port), server.make_handler(app))
    httpd.daemon_threads = True
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield app, port
    httpd.shutdown()
    httpd.server_close()


def call(port, method, path, body=None, headers=None):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    data = json.dumps(body).encode() if body is not None else None
    conn.request(method, path, body=data, headers=headers or {})
    r = conn.getresponse()
    raw = r.read()
    conn.close()
    try:
        return r.status, json.loads(raw)
    except ValueError:
        return r.status, raw


def test_http_fake_flow(live):
    app, port = live
    code, hello = call(port, "GET", "/api/hello")
    assert code == 200 and hello["fake"] is True and hello["token"] == app.token

    code, _ = call(port, "POST", "/api/do", {"action": "detect", "params": {}})
    assert code == 403
    code, _ = call(port, "POST", "/api/do", {"action": "detect"}, {"X-Setup-Token": "wrong"})
    assert code == 403
    code, _ = call(port, "GET", "/api/hello", headers={"Host": "evil.example:%d" % port})
    assert code == 403
    code, _ = call(port, "POST", "/api/do", {"action": "detect"},
                   {"Host": "evil.example", "X-Setup-Token": app.token})
    assert code == 403

    tok = {"X-Setup-Token": app.token, "Content-Type": "application/json"}
    code, err = call(port, "POST", "/api/do", {"action": "research", "params": {"slug": "a/b"}}, tok)
    assert code == 400 and "error" in err
    code, err = call(port, "POST", "/api/do", {"action": "nope"}, tok)
    assert code == 400

    def run(action, params):
        code, started = call(port, "POST", "/api/do", {"action": action, "params": params}, tok)
        assert code == 200, started
        deadline = time.time() + 10
        while time.time() < deadline:
            _, view = call(port, "GET", "/api/job/" + started["job"])
            if view["done"]:
                return view
            time.sleep(0.05)
        raise AssertionError("job did not finish")

    view = run("detect", {})
    assert view["ok"] and view["result"]["docker_running"] is True and view["log"]
    view = run("sample", {"slug": "dinos", "topic": "Mary Anning"})
    assert view["ok"] and len(view["result"]["rows"]) == 8
    assert view["result"]["rows"][0]["role"] == "hook" and view["result"]["checks"]["ending"] == "cliffhanger"
    assert run("claude_check", {})["result"]["signed_in"] is False      # signed out first, so the wait shows
    assert run("claude_check", {})["result"]["signed_in"] is True
    view = run("skills_list", {})
    skill = view["result"]["skills"][0]["path"]
    view = run("skill_check", {"skill": skill, "format": "shorts"})       # the fake skill passes the real check
    assert view["ok"] and view["result"]["passed"] is False                   # but the workers have no token yet
    login = {c["name"]: c for c in view["result"]["checks"]}["agent_login"]
    assert login["required"] and not login["ok"] and "auth claude --create" in login["fix"]
    assert run("key_in_terminal", {"which": "claude"})["ok"]
    assert run("skill_check", {"skill": skill, "format": "shorts"})["result"]["passed"] is True

    code, _ = call(port, "GET", "/api/job/000000000000")
    assert code == 404
    code, _ = call(port, "GET", "/static/nope.js")
    assert code == 404
    code, _ = call(port, "GET", "/static/../server.py")
    assert code == 404


def test_http_voice_route(live, tmp_path, monkeypatch):
    app, port = live
    monkeypatch.setattr(fake, "ROOT", tmp_path)
    (tmp_path / "previews" / "voices").mkdir(parents=True)
    (tmp_path / "previews" / "voices" / "kokoro-af_heart.mp3").write_bytes(fake.silent_mp3())
    (tmp_path / "previews" / "secret.mp3").write_bytes(b"no")
    (tmp_path / "previews" / "voices" / "notes.txt").write_bytes(b"no")
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", "/voice/kokoro-af_heart.mp3")
    r = conn.getresponse()
    body = r.read()
    conn.close()
    assert r.status == 200 and r.getheader("Content-Type") == "audio/mpeg" and body[:2] == b"\xff\xfb"
    assert "media-src 'self'" in r.getheader("Content-Security-Policy")
    for bad in ("/voice/../secret.mp3", "/voice/%2e%2e%2fsecret.mp3", "/voice/..%2Fsecret.mp3", "/voice/notes.txt",
                "/voice/missing.mp3", "/voice/a/b.mp3", "/voice/.mp3", "/voice/" + "a" * 81 + ".mp3"):
        code, _ = call(port, "GET", bad)
        assert code == 404, bad


def test_skill_source_takes_github_pages_links(tmp_path):
    page = "https://lemomo-ai.github.io/lemo-opuscar/styles/scifi-toon/"
    assert actions.skill_source(page) == page               # channel create finds the repo and the style
    assert actions.skill_source("https://github.com/o/r") == "https://github.com/o/r"
    (tmp_path / "SKILL.md").write_text("x")
    assert actions.skill_source(str(tmp_path)) == str(tmp_path.resolve())
    with pytest.raises(ValueError, match="github.io"):
        actions.skill_source("https://example.com/a")


def test_http_channel_mode_page(live):
    _app, port = live
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", "/?mode=channel")
    r = conn.getresponse()
    body = r.read().decode()
    conn.close()
    assert r.status == 200 and "chat.js" in body
    js = (server.STATIC / "chat.js").read_text()
    assert '{ channel: "channel", connect: "connect" }' in js and "account_assign" in js and "connect_check" in js
    for name in ("rocco-wave.png", "rocco-cheer.png", "chat.css"):
        code, _ = call(port, "GET", "/static/" + name)
        assert code == 200


# ---- every action the page calls has a fake answer in the contract's shape -----------------------

def test_page_actions_are_all_known():
    """Each action named in chat.js is one actions.build knows (no typo reaches the server as a 400)."""
    import re as _re
    js = (server.STATIC / "chat.js").read_text()
    names = set(_re.findall(r'(?:quick|startJob|work\([^,]+,[^,]+,)\s*\(?"([a-z_]+)"', js))
    names |= set(_re.findall(r'(?:quick|startJob)\("([a-z_]+)"', js))
    assert {"channel_parse", "idea_chat", "idea_refine", "channel_website", "channel_ending", "skills_list",
            "skill_check", "account_list", "account_connect", "telegram_link", "telegram_wait"} <= names
    for n in names:
        try:
            actions.build(n, {}, ROOT)
        except ValueError as exc:
            assert "unknown action" not in str(exc), n


def test_fake_answers_follow_the_contracts():
    r = lambda name, **p: fake.result(name, p, actions.build(name, p, ROOT) if name != "channel_create" else actions.Spec())  # noqa: E731
    assert set(r("channel_parse", text="dry history, no wars")) >= {"niche", "audience", "tone", "avoid", "language", "idea", "read_as"}
    assert r("idea_refine", text="abc", style="shorter")["text"]
    chat = [{"role": "claude", "text": "Q"}, {"role": "user", "text": "a"}]
    assert r("idea_chat", turns=chat)["draft"] is None
    assert 2 <= len(r("idea_chat", turns=chat)["suggestions"]) <= 4
    assert r("idea_chat", turns=chat + [{"role": "claude", "text": "Q"}, {"role": "user", "text": "b"},
                                        {"role": "claude", "text": "Q"}, {"role": "user", "text": "c"}])["draft"]
    w = r("channel_website", slug="sh", url="strangehistory.co")
    assert w["pages_read"] and set(w["summary"]) >= {"topic", "promote", "links"} and set(w["suggested_ending"]) == {"kind", "line", "url"}
    assert "strangehistory.co" in w["suggested_ending"]["url"]
    assert set(r("channel_ending", slug="sh", kind="none")["ending"]) == {"kind", "line", "mode", "url"}
    assert all(set(x) >= {"name", "path", "description"} for x in r("skills_list")["skills"])
    assert all(set(c) == {"name", "ok", "detail", "fix", "required"} for c in r("skill_check", skill="https://github.com/o/r", format="shorts")["checks"])
    acc = r("account_list")["accounts"][0]
    assert set(acc) >= {"id", "platform", "handle", "kind", "status", "expires_at", "channels"}
    assert r("account_connect", platform="facebook")["candidates"] and r("account_connect", platform="youtube")["account"]
    assert r("account_pick", pending="p", remote_id="x")["account"]
    assert r("account_assign", id="a", slugs=["s"])["channels"] == ["s"]
    assert set(r("notify_status")) >= {"telegram", "events"}
    assert r("notify_events", made=False)["events"]["made"] is False
    link = r("telegram_link")
    assert set(link) >= {"url", "qr_svg", "bot", "expires_at"} and link["qr_svg"].startswith("<svg")
    assert r("telegram_wait")["linked"] is True
    for standalone in (False, True):
        sample = actions.sample_rows(fake.result("sample", {"standalone": standalone}, actions.Spec()))
        assert {x["role"] for x in sample["rows"]} <= set(actions.ROLES)
        assert sample["checks"]["ending"] == ("payoff_loop" if standalone else "cliffhanger")


def test_connect_actions_build_fixed_commands():
    assert build("connect_check", platform="instagram").argv == ["./studio.sh", "connect", "check", "meta", "--json"]
    assert build("connect_check", platform="youtube").argv == ["./studio.sh", "connect", "check", "youtube", "--json"]
    assert build("tunnel_auto", tool="cloudflare", hostname="https://Studio.Example.com/").argv == \
        ["./studio.sh", "tunnel", "auto", "--tool", "cloudflare", "--hostname", "studio.example.com", "--json"]
    assert build("tunnel_auto", tool="ngrok", domain="me.ngrok-free.app").func is not None
    assert build("tunnel_start").argv == ["./studio.sh", "tunnel", "start", "--json"]
    assert build("tunnel_stop").argv == ["./studio.sh", "tunnel", "stop", "--json"]
    assert actions.TERMINAL_AUTH["meta"][0] == ["auth", "meta-app"]
    for bad in ({"tool": "cloudflare", "hostname": "x; rm -rf /"}, {"tool": "ngrok", "domain": "-x.com"},
                {"tool": "frp", "hostname": "a.com"}):
        with pytest.raises(ValueError):
            build("tunnel_auto", **bad)
    with pytest.raises(ValueError):
        build("connect_check", platform="x")


def test_fake_connect_panel_walks_to_ready():
    fake.CONNECT.update(addr=False, running=False, app=set())
    spec = build("connect_check", platform="facebook")
    first = fake.result("connect_check", {"platform": "facebook"}, spec)
    assert first["ok"] is False and not first["ready"] and first["redirect_uri"] is None
    fake.result("tunnel_auto", {"tool": "ngrok", "domain": "me.ngrok-free.app"}, spec)
    fake.result("tunnel_start", {}, spec)
    fake.result("key_in_terminal", {"which": "meta"}, spec)
    done = fake.result("connect_check", {"platform": "instagram"}, spec)
    assert done["ready"] and done["redirect_uri"].endswith("/oauth/meta/callback")


# ---- installing Claude Code from the chat -------------------------------------------------------

def test_installs_go_through_the_script(tmp_path):
    script = ["bash", "scripts/install-deps.sh"]
    assert actions.build("install_deps", {"what": "evil"}, tmp_path).argv == script + ["docker", "claude", "--json"]
    assert actions.build("install_claude", {}, tmp_path).argv == script + ["claude", "--json"]


def test_sample_action_passes_the_edited_script_and_the_change(tmp_path):
    from studio.onboard import actions
    spec = actions.build("sample", {"slug": "space", "topic": "Venus", "change": "shorter please",
                                    "script": {"lines": [{"say": "Hook.", "role": "hook", "extra": "x"}]}}, tmp_path)
    script = next(a for a in spec.argv if a.startswith("--script="))
    assert '"extra"' not in script and '"say": "Hook."' in script
    assert "--change=shorter please" in spec.argv
    plain = actions.build("sample", {"slug": "space", "topic": "Venus", "change": "ignored"}, tmp_path)
    assert not any(a.startswith(("--script", "--change")) for a in plain.argv)
    with pytest.raises(ValueError):
        actions.build("sample", {"slug": "space", "topic": "Venus", "script": {"lines": []}}, tmp_path)


# ---- a server: no Terminal to open, and a saved account ---------------------------------------

def test_a_server_gets_commands_to_copy_not_a_terminal_button(monkeypatch, tmp_path):
    monkeypatch.setattr(actions.sys, "platform", "linux")
    monkeypatch.setattr(actions.sys, "stdin", type("T", (), {"isatty": lambda self: False})())
    monkeypatch.setattr(actions.shutil, "which", lambda name: "/root/.local/bin/claude" if name == "claude" else None)
    info = actions.build("terminal_info", {}, tmp_path).func(lambda _l: None)
    assert info == {"ok": True, "window": False, "here": False, "claude": "/root/.local/bin/claude"}
    key = actions.build("terminal_info", {"which": "elevenlabs", "language": "pt-BR"}, tmp_path).func(lambda _l: None)
    assert key["command"] == f"cd {tmp_path} && ./studio.sh auth elevenlabs --language pt"
    ngrok = actions.build("terminal_info", {"domain": "x.ngrok-free.app"}, tmp_path).func(lambda _l: None)
    assert ngrok["command"].endswith("./studio.sh tunnel auto --tool ngrok --domain x.ngrok-free.app")
    opened = actions.build("open_claude", {}, tmp_path).func(lambda _l: None)
    assert opened["ok"] is False and opened["command"] == "/root/.local/bin/claude"
    with pytest.raises(ValueError):
        actions.build("terminal_info", {"which": "rm -rf"}, tmp_path)


def test_the_account_made_earlier_is_remembered_without_its_hash(tmp_path):
    from studio.dashboard import auth

    def stopped(argv, **kw):
        return type("R", (), {"returncode": 0, "stdout": "", "stderr": ""})()

    def no_docker(argv, **kw):
        raise FileNotFoundError("docker")

    assert actions.studio_accounts(tmp_path, runner=stopped) == {"ok": True, "emails": None, "held": None}
    auth.hold(tmp_path, "Ada@Example.com", "correct horse battery")
    for runner in (stopped, no_docker):
        state = actions.studio_accounts(tmp_path, runner=runner)
        assert state == {"ok": True, "emails": None, "held": "ada@example.com"}
        assert "scrypt" not in str(state)
    (tmp_path / auth.HELD).write_text("not json")
    assert actions.studio_accounts(tmp_path, runner=stopped)["held"] is None


# ---------- the sign-in ----------

def post(port, path, body, token, cookie=""):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    headers = {"Content-Type": "application/json", "X-Setup-Token": token, **({"Cookie": cookie} if cookie else {})}
    conn.request("POST", path, body=json.dumps(body).encode(), headers=headers)
    r = conn.getresponse()
    out = (r.status, json.loads(r.read()), r.getheader("Set-Cookie") or "")
    conn.close()
    return out


def test_signing_up_signs_in_and_then_everything_asks(live):
    app, port = live
    tok = app.token
    who = call(port, "GET", "/api/hello")[1]
    assert who["account"] is False and who["signed_in"] is False          # open: the create screen
    code, _, cookie = post(port, "/api/signup", {"email": "Me@Example.com", "password": "correct horse battery"}, tok)
    assert code == 200 and "HttpOnly" in cookie and "SameSite=Lax" in cookie and "Max-Age=86400" in cookie
    mine = cookie.split(";")[0]
    held = (app.gate.root / ".studio-account").read_text()
    assert "correct horse" not in held and mine.split("=")[1] not in held  # only hashes are kept

    who = call(port, "GET", "/api/hello", headers={"Cookie": mine})[1]
    assert who["signed_in"] is True and who["email"] == "me@example.com"
    assert post(port, "/api/do", {"action": "detect"}, tok, mine)[0] == 200
    # no session: nothing runs, and the account can't be replaced
    assert call(port, "GET", "/api/hello")[1]["account"] is True
    for path, body in (("/api/do", {"action": "detect"}), ("/api/finish", {}),
                       ("/api/signup", {"email": "other@example.com", "password": "another password"})):
        code, out, _ = post(port, path, body, tok)
        assert code == 401 and out["signin"] is True, path
    assert call(port, "GET", "/api/job/000000000000")[0] == 401
    assert call(port, "GET", "/voice/af_heart.mp3")[0] == 401
    assert not app.stop.is_set()
    assert post(port, "/api/login", {"email": "me@example.com", "password": "correct horse battery"}, "bad")[0] == 403

    # a restarted setup server still knows the session
    from studio.onboard import signin
    again = signin.Gate(app.gate.root, lambda: None)
    assert again.state(mine.split("=")[1])["signed_in"] is True

    code, _, gone = post(port, "/api/logout", {}, tok, mine)
    assert code == 200 and "Max-Age=0" in gone
    assert post(port, "/api/do", {"action": "detect"}, tok, mine)[0] == 401
    assert again.state(mine.split("=")[1])["signed_in"] is False
    code, _, cookie = post(port, "/api/login", {"email": "me@example.com", "password": "correct horse battery"}, tok)
    assert code == 200 and post(port, "/api/do", {"action": "detect"}, tok, cookie.split(";")[0])[0] == 200


def test_setup_sign_in_expires_and_limits(live, monkeypatch):
    from studio.dashboard import auth
    app, port = live
    cookie = post(port, "/api/signup", {"email": "me@example.com", "password": "correct horse battery"}, app.token)[2]
    mine = cookie.split(";")[0]
    later = time.time() + 24 * 3600 + 1
    monkeypatch.setattr(time, "time", lambda: later)
    assert post(port, "/api/do", {"action": "detect"}, app.token, mine)[0] == 401
    monkeypatch.undo()
    for _ in range(auth.MAX_FAILS):
        assert post(port, "/api/login", {"email": "me@example.com", "password": "x" * 12}, app.token)[0] == 401
    assert post(port, "/api/login", {"email": "me@example.com", "password": "correct horse battery"}, app.token)[0] == 429


def test_a_stopped_studio_that_was_set_up_is_not_open(tmp_path):
    from studio.onboard import signin
    gate = signin.Gate(tmp_path, lambda: None)
    assert gate.state("")["account"] is False
    (tmp_path / "channels" / "demo").mkdir(parents=True)
    (tmp_path / "channels" / "demo" / "channel.yaml").write_text("")
    assert gate.state("")["account"] is False                          # the shipped demo is not a setup
    (tmp_path / "channels" / "mine").mkdir()
    (tmp_path / "channels" / "mine" / "channel.yaml").write_text("")
    assert gate.state("")["account"] is True
    (tmp_path / ".setup-done").write_text("")
    assert gate.state("") == {"account": True, "signed_in": False, "email": None}
    with pytest.raises(signin.SignInError, match="isn't running"):
        gate.sign_in("me@example.com", "correct horse battery")


def test_a_forgotten_password_before_up_is_made_again(live):
    app, port = live
    post(port, "/api/signup", {"email": "me@example.com", "password": "correct horse battery"}, app.token)
    who = call(port, "GET", "/api/hello")[1]
    assert who["account"] is True and who["waiting"] is True            # the screen says which files to remove
    for name in (".studio-account", ".studio-signin"):
        (app.gate.root / name).unlink()
    assert call(port, "GET", "/api/hello")[1]["account"] is False       # create it again


def test_codex_steps():
    assert build("init", llm="codex").argv == ["./studio.sh", "init", "--llm", "codex", "--no-start", "--json"]
    assert build("codex_check").argv == ["./studio.sh", "auth", "codex", "--json"]
    assert build("open_codex").func is not None
    assert actions.key_params({"which": "codex_key"}) == ("codex_key", [])
    assert actions.TERMINAL_AUTH["codex_key"][:2] == (["auth", "codex-key"], "CODEX_API_KEY")


def test_codex_install_needs_npm(monkeypatch):
    monkeypatch.setattr(actions.shutil, "which", lambda name: None)
    spec = actions.install_codex()
    assert spec.func(lambda _: None)["ok"] is False
    monkeypatch.setattr(actions.shutil, "which", lambda name: "/usr/bin/npm")
    assert actions.install_codex().argv[:3] == ["npm", "install", "-g"]


def test_skill_workers_on_codex_need_the_codex_key():
    from studio.skills import agent_login
    assert agent_login({"LLM_PROVIDER": "codex", "CODEX_API_KEY": "sk-test"}) is True
    assert agent_login({"LLM_PROVIDER": "codex", "CLAUDE_CODE_OAUTH_TOKEN": "x"}) is False
    assert agent_login({"LLM_PROVIDER": "claude-code", "CLAUDE_CODE_OAUTH_TOKEN": "x"}) is True
