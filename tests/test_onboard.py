"""The setup chat (studio/onboard): the action whitelist, the token reader, the sample timing and
the HTTP server in fake mode. Standard library only; no Docker, no network beyond 127.0.0.1."""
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
    ("looks", {}),
    ("channel_create", {"niche": "dinosaurs for kids", "audience": "kids 6 to 10", "format": "series",
                        "per_day": 3, "episodes": 10, "look": "paper", "voice": "af_heart"}),
    ("channel_create", {"niche": "space facts", "audience": "teens", "format": "shorts", "per_day": 1}),
    ("research", {"slug": "dinosaurs-for-kids"}),
    ("propose", {"slug": "dinos", "count": 3, "avoid": ["T. rex arms"], "add": True}),
    ("topics_add", {"slug": "dinos", "topics": ["Mary Anning"]}),
    ("season_draft", {"slug": "dinos", "premise": "A girl finds a sea dragon"}),
    ("sample", {"slug": "dinos", "topic": "Mary Anning"}),
    ("postiz_own", {"url": "https://postiz.example.com/api"}),
    ("key_in_terminal", {"which": "postiz", "url": "https://postiz.example.com/api"}),
    ("channel_create", {"niche": "dinos", "audience": "kids", "format": "both", "per_day": 3, "per_week": 2,
                        "language": "he", "telling": "dialogue", "platforms": ["youtube"],
                        "voice": "21m00Tcm4TlvDq8ikWAM", "idea": "real discoveries"}),
    ("channel_create", {"niche": "dinos", "audience": "kids", "format": "long", "per_week": 1, "language": "pt-BR"}),
    ("voice_sample", {"voices": ["af_heart", "am_michael"]}),
    ("key_in_terminal", {"which": "elevenlabs", "language": "he"}),
    ("voice_design", {"describe": "A warm grandmother telling bedtime stories"}),
    ("voice_save", {"id": "abc_DEF-123", "name": "Grandma", "describe": "A warm grandmother telling stories"}),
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
    ("key_in_terminal", {"which": "postiz", "url": "javascript:alert(1)"}),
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
    ("propose", {"slug": "dinos", "count": 4}),
    ("topics_add", {"slug": "dinos", "topics": []}),
    ("season_draft", {"slug": "dinos", "premise": "p" * 601}),
    ("postiz_own", {"url": "javascript:alert(1)"}),
    ("postiz_own", {"url": "https://x.com/a;rm -rf"}),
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


def test_postiz_own_sends_the_address_only():
    url = "https://postiz.example.com"
    spec = build("postiz_own", url=url, key="k3y")          # a key sent anyway is ignored
    assert spec.argv == ["./studio.sh", "publish", "connect", "--url", url, "--json"]
    assert "k3y" not in " ".join(spec.argv) and not spec.env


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
    spec = actions.build("key_in_terminal", {"which": "postiz", "url": "https://p.example.com"}, tmp_path)
    spec.func(lambda _l: None)
    assert ran[1][0] == ["./studio.sh", "auth", "postiz", "--url", "https://p.example.com"]


def test_key_in_terminal_failure_and_no_terminal(monkeypatch, tmp_path):
    monkeypatch.setattr(actions.sys, "stdin", type("T", (), {"isatty": lambda self: True})())
    monkeypatch.setattr(actions, "_front_terminal", lambda: None)
    monkeypatch.setattr(actions.subprocess, "run", lambda argv, **kw: type("R", (), {"returncode": 1})())
    res = actions.build("key_in_terminal", {"which": "anthropic"}, tmp_path).func(lambda _l: None)
    assert res["ok"] is False
    monkeypatch.setattr(actions.sys, "stdin", type("T", (), {"isatty": lambda self: False})())
    monkeypatch.setattr(actions.sys, "platform", "linux")
    res = actions.build("key_in_terminal", {"which": "anthropic"}, tmp_path).func(lambda _l: None)
    assert res == {"ok": False, "error": "no terminal to ask in", "command": "./studio.sh auth key"}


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


# ---- find_token ---------------------------------------------------------------------------------

def test_find_token_through_ansi_and_box_wrap():
    part1 = "sk-ant-oat01-" + "Ab3_" * 12          # 61 characters, cut by the box edge
    part2 = "Zz9-" * 6
    capture = ("\x1b[2J\x1b[H\x1b[1mWelcome to Claude Code\x1b[0m\r\n"
               "\x1b]0;claude\x07Your token:\r\n"
               f"│ \x1b[32m{part1}\x1b[0m │\r\n"
               f"│ \x1b[32m{part2}\x1b[0m             │\r\n"
               "│                                      │\r\n"
               "Store this token securely.\r\n")
    assert actions.find_token(capture) == part1 + part2


def test_find_token_rejects_short_and_missing():
    assert actions.find_token("token: sk-ant-oat01-short\r\n") is None
    assert actions.find_token("\x1b[31mno token here\x1b[0m") is None
    assert actions.find_token("") is None


# ---- sample_rows / last_json --------------------------------------------------------------------

def test_sample_rows_times():
    data = actions.sample_rows({"script": {"lines": [
        {"beat": "Hook", "say": " ".join(["w"] * 13), "screen": "s1"},   # 5 s
        {"beat": "Turn", "say": "hi"},                                     # at least 1 s
        {"beat": "End", "say": " ".join(["w"] * 26)},                      # 10 s
    ]}})
    assert [r["time"] for r in data["rows"]] == ["0–5 s", "5–6 s", "6–16 s"]
    assert data["rows"][0] == {"beat": "Hook", "say": " ".join(["w"] * 13), "screen": "s1", "time": "0–5 s"}
    assert data["seconds"] == 16
    assert actions.sample_rows({})["rows"] == []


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
    a = fake.result("propose", {"count": 3}, actions.Spec())["ideas"]
    b = fake.result("propose", {"count": 3}, actions.Spec())["ideas"]
    assert len(a) == 3 and a != b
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
    assert view["ok"] and len(view["result"]["rows"]) == 6
    assert [r["beat"] for r in view["result"]["rows"]][0] == "Hook"
    view = run("postiz_start", {})
    assert view["ok"]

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
