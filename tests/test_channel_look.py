"""channel look (built-in look <-> Claude Code skill), the channel helper and the dashboard's routing to it."""
import io
import json
import threading
from http.server import ThreadingHTTPServer

import httpx
import pytest
import yaml

from studio import channelhost, cli
from studio.dashboard import server
from tests.test_cli import write_settings


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STUDIO_CONFIG", str(write_settings(tmp_path)))
    return tmp_path


def run(capsys, *argv):
    rc = cli.main(list(argv))
    out = capsys.readouterr().out
    return rc, (json.loads(out.strip().splitlines()[-1]) if out.strip() else None)


def skill_folder(tmp_path, name="neon"):
    d = tmp_path / "src" / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(f"---\nname: {name}\ndescription: makes 9:16 vertical video reels\n---\n# {name}\n")
    return d


def render_stages(path):
    data = yaml.safe_load(path.read_text())
    return [e for b in data["formats"].values() for e in b["pipeline"] if e["stage"] == "render"], data


def test_look_builtin_to_skill_and_back(repo, capsys):
    rc, data = run(capsys, "channel", "create", "c", "--niche", "n", "--audience", "a", "--json")
    assert rc == 0, data
    yml = repo / "channels" / "c" / "channel.yaml"
    rc, data = run(capsys, "channel", "look", "c", "--json")
    assert rc == 0 and data["look"]["kind"] == "builtin" and data["look"]["colors"] == "midnight" and not data["changed"]

    rc, data = run(capsys, "channel", "look", "c", "--look", "ocean", "--json")
    assert rc == 0 and data["look"]["colors"] == "ocean" and data["changed"]

    src = skill_folder(repo)
    rc, data = run(capsys, "channel", "look", "c", "--skill", str(src), "--skill-style", "glow", "--json")
    assert rc == 0, data
    assert data["look"] == {**data["look"], "kind": "skill", "skill": "neon", "style": "glow", "colors": "ocean"}
    stages, raw = render_stages(yml)
    assert stages and all(e == {"stage": "render", "role": "agent", "skill": "skill"} for e in stages)
    assert raw["look"]["source"] == str(src) and (repo / "channels" / "c" / "skill" / "SKILL.md").is_file()
    assert yaml.safe_load(yml.read_text())["niche"] == "n"           # the rest of the file is kept

    rc, data = run(capsys, "channel", "look", "c", "--skill-style", "", "--colors", "paper", "--json")
    assert rc == 0 and data["look"]["style"] is None and data["look"]["colors"] == "paper"

    rc, data = run(capsys, "channel", "look", "c", "--no-skill", "--json")
    assert rc == 0 and data["look"]["kind"] == "builtin" and data["look"]["colors"] == "paper"
    stages, _ = render_stages(yml)
    assert all(e == {"stage": "render", "role": "render"} for e in stages)
    assert not (repo / "channels" / "c" / "skill").exists()


def test_look_refusals(repo, capsys):
    run(capsys, "channel", "create", "c", "--niche", "n", "--audience", "a", "--json")
    rc, data = run(capsys, "channel", "look", "c", "--look", "neon", "--json")
    assert rc == 1 and "unknown look" in data["error"]
    rc, data = run(capsys, "channel", "look", "c", "--look", "ocean", "--no-skill", "--json")
    assert rc == 1 and "one of" in data["error"]
    rc, data = run(capsys, "channel", "look", "c", "--skill-style", "x", "--json")
    assert rc == 1 and "made by a skill" in data["error"]
    rc, data = run(capsys, "channel", "look", "c", "--skill", str(repo / "nothing"), "--json")
    assert rc == 1 and "not found" in data["error"]
    assert yaml.safe_load((repo / "channels" / "c" / "channel.yaml").read_text())["look"] == "midnight"


# ---------- the channel helper ----------

def test_helper_refuses_other_commands():
    assert channelhost.refuse(["channel", "look", "c", "--look", "ocean"]) is None
    assert channelhost.refuse(["channel", "slots", "c", "--add", "09:00"]) is None
    assert "can't run" in channelhost.refuse(["auth", "key"])
    assert channelhost.refuse(["down"])
    assert "not allowed" in channelhost.refuse(["channel", "look", "c", "--config", "x"])
    assert "not allowed" in channelhost.refuse(["channel", "look", "c", "--skill-from=x"])
    assert "control" in channelhost.refuse(["channel", "look", "c\x01"])
    assert channelhost.refuse("channel look c")


def test_last_json():
    assert channelhost.last_json('noise\n{"ok": true, "a": 1}\nmore') == {"ok": True, "a": 1}
    assert channelhost.last_json("nothing") is None


class FakeUpper:
    def __init__(self):
        self.n = 0

    def running(self):
        return self.n > 0

    def failed(self):
        return False

    def start(self):
        self.n += 1
        return True


@pytest.fixture
def helper():
    calls, upper = [], FakeUpper()

    def fake_run(repo, argv):
        calls.append(argv)
        return {"ok": True, "argv": argv}

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), channelhost.make_handler("tok", "/r", run=fake_run,
                                                                            agents=lambda: False, upper=upper))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}", calls, upper
    httpd.shutdown()


def test_helper_http(helper):
    url, calls, upper = helper
    assert httpx.get(url + "/health").status_code == 401
    assert httpx.get(url + "/health", headers={"X-Channel-Token": "nope"}).status_code == 401
    t = {"X-Channel-Token": "tok"}
    assert httpx.get(url + "/health", headers=t).json() == {"ok": True, "agent_workers": False, "starting": False,
                                                                 "up_failed": False}
    r = httpx.post(url + "/v1/run", headers=t, json={"argv": ["channel", "look", "c", "--look", "ocean"]})
    assert r.json()["ok"] and calls == [["channel", "look", "c", "--look", "ocean"]]
    r = httpx.post(url + "/v1/run", headers=t, json={"argv": ["auth", "key"]})
    assert r.status_code == 400 and len(calls) == 1
    assert httpx.post(url + "/v1/up", headers=t).json()["started"] and upper.n == 1


# ---------- the dashboard hands writes to the helper ----------

def test_dashboard_routes_changes_to_helper(monkeypatch, helper):
    url, calls, _ = helper
    app = server.App.__new__(server.App)
    app._commands, app._cli_lock = {}, threading.Lock()
    app.channels = lambda fresh=False: {}
    app.config_path = "studio.yaml"
    monkeypatch.setenv("CHANNEL_HOST_URL", url)
    monkeypatch.setenv("CHANNEL_HOST_TOKEN", "tok")
    data = app.run_cli(["channel", "look", "c", "--look", "ocean"])
    assert data["ok"] and calls[-1] == ["channel", "look", "c", "--look", "ocean"]
    data = app.run_cli(["channel", "slots", "c", "--add", "09:00"])
    assert data["ok"] and calls[-1] == ["channel", "slots", "c", "--add", "09:00"]
    monkeypatch.setenv("CHANNEL_HOST_TOKEN", "")
    data = app.run_cli(["channel", "look", "c", "--look", "ocean"])
    assert not data["ok"] and data["no_host"] and "./studio.sh up" in data["hint"]
    assert server.App._changes("channel slots", ["channel", "slots", "c"]) is False
    assert server.App._changes("skills list", ["skills", "list"]) is True


# ---------- channel edit / channel prompt (the channel settings window) ----------

def test_edit_changes_only_what_is_given(repo, capsys):
    run(capsys, "channel", "create", "c", "--niche", "n", "--audience", "a", "--json")
    yml = repo / "channels" / "c" / "channel.yaml"
    before = yaml.safe_load(yml.read_text())
    rc, data = run(capsys, "channel", "edit", "c", "--name", "Clinic", "--voice", "am_adam", "--speed", "1.1",
                   "--per-day", "2", "--lines", "3-5", "--platforms", "youtube,instagram", "--days-ahead", "10",
                   "--review-rounds", "1", "--human-review", "--idea", "calm tips", "--json")
    assert rc == 0, data
    st = data["settings"]
    assert st["name"] == "Clinic" and st["voice"] == {"name": "am_adam", "speed": 1.1} and st["idea"] == "calm tips"
    f = st["formats"]["shorts"]
    assert f["per_day"] == 2 and f["lines"] == [3, 5] and f["platforms"] == ["youtube", "instagram"] and f["days_ahead"] == 10
    assert st["review"] == {"max_rounds": 1, "human": True}
    after = yaml.safe_load(yml.read_text())
    assert after["niche"] == before["niche"] and after["look"] == before["look"]
    assert after["formats"]["shorts"]["publish"]["slots"] == before["formats"]["shorts"]["publish"]["slots"]
    rc, data = run(capsys, "channel", "edit", "c", "--no-human-review", "--idea", "", "--json")
    assert rc == 0 and data["settings"]["review"]["human"] is False and data["settings"]["idea"] == ""
    for bad, err in ((["--speed", "3"], "0.5 to 2.0"), (["--lines", "7-3"], "bad --lines"),
                     (["--platforms", "myspace"], "bad --platforms"), (["--name", " "], "must not be empty"),
                     (["--language", "english"], "bad --language")):
        rc, data = run(capsys, "channel", "edit", "c", *bad, "--json")
        assert rc == 1 and err in data["error"], (bad, data)


def test_edit_video_length(repo, capsys):
    from studio import stages
    run(capsys, "channel", "create", "c", "--niche", "n", "--audience", "a", "--json")
    rc, data = run(capsys, "channel", "edit", "c", "--max-seconds", "60", "--target-seconds", "40", "--json")
    assert rc == 0, data
    f = data["settings"]["formats"]["shorts"]
    assert f["max_seconds"] == 60 and f["target_seconds"] == 40
    v = stages.length_values({"max_seconds": 60, "target_seconds": 40})
    assert v == {"max_seconds": 60, "target_seconds": 40, "target_set": True}
    assert "about 40 seconds" in stages.append_length("no placeholder", "P", v)
    assert stages.append_length("x {target_seconds}", "P", v) == "P"
    assert stages.length_values({"max_seconds": 60})["target_seconds"] == 51
    rc, data = run(capsys, "channel", "edit", "c", "--target-seconds", "0", "--json")
    assert rc == 0 and data["settings"]["formats"]["shorts"]["target_seconds"] is None
    rc, data = run(capsys, "channel", "edit", "c", "--max-seconds", "5", "--json")
    assert rc == 1 and "10 to 900" in data["error"]


def test_prompt_show_set_reset(repo, capsys):
    run(capsys, "channel", "create", "c", "--niche", "n", "--audience", "a", "--json")
    rc, data = run(capsys, "channel", "prompt", "c", "writer", "--json")
    assert rc == 0 and data["file"].endswith("prompts/shorts/writer.md") and len(data["text"]) > 100
    tmpl = data["text"]
    rc, data = run(capsys, "channel", "prompt", "c", "writer", "--set", "Write calm, short scripts.\nNo hype.", "--json")
    assert rc == 0 and data["changed"] and data["text"] == "Write calm, short scripts.\nNo hype.\n"
    rc, data = run(capsys, "channel", "prompt", "c", "writer", "--set", "short", "--json")
    assert rc == 1 and "too short" in data["error"]
    rc, data = run(capsys, "channel", "prompt", "c", "writer", "--reset", "--json")
    assert rc == 0 and data["changed"] and data["text"] == tmpl


def test_helper_allows_prompt_text_with_newlines():
    assert channelhost.refuse(["channel", "prompt", "c", "writer", "--set", "line one\nline two\ttab"]) is None
    assert channelhost.refuse(["channel", "prompt", "c", "writer", "--set", "bad\x00"])
    assert channelhost.refuse(["budget", "set", "--daily", "4", "--channel", "c"]) is None


def test_setup_chat_starts_once_and_detached(tmp_path, monkeypatch):
    """POST /v1/setup starts the setup chat in its own session unless something already answers on its port."""
    monkeypatch.setenv("SETUP_PORT", "4119")
    up, spawned = {"on": False}, []

    def popen(argv, **kw):
        spawned.append((argv, kw))
        up["on"] = True

    chat = channelhost.SetupChat(str(tmp_path), popen=popen, answers=lambda port: up["on"], wait=1)
    assert chat.start() == {"ok": True, "port": 4119, "started": True}
    argv, kw = spawned[0]
    assert argv[1:] == ["-m", "studio.onboard", "--no-open", "--port", "4119"]
    assert kw["start_new_session"] and kw["env"]["STUDIO_KEEP_CHANNEL_HOST"] == "1" and kw["cwd"] == str(tmp_path)
    assert chat.start() == {"ok": True, "port": 4119, "started": False} and len(spawned) == 1   # already running

    dead = channelhost.SetupChat(str(tmp_path), popen=lambda *a, **k: None, answers=lambda port: False, wait=0.3)
    assert dead.start()["ok"] is False


def test_helper_starts_the_setup_chat(tmp_path):
    class Chat:
        def start(self):
            return {"ok": True, "port": 4019, "started": True}

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), channelhost.make_handler("tok", str(tmp_path), chat=Chat()))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    try:
        url = f"http://127.0.0.1:{httpd.server_address[1]}/v1/setup"
        assert httpx.post(url).status_code == 401
        assert httpx.post(url, headers={"X-Channel-Token": "tok"}).json() == {"ok": True, "port": 4019, "started": True}
    finally:
        httpd.shutdown()
