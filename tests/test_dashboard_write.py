"""The read-write dashboard: the Factory floor commands (video list, topics move, budget set, views),
the calendar data, post covers and captions, and the write API's guards (token, Host).
Needs TEST_DATABASE_URL."""
import http.client
import json
import shutil
import subprocess
import threading
from datetime import date, datetime, timedelta, timezone
from http.server import ThreadingHTTPServer
from zoneinfo import ZoneInfo

import pytest
import yaml

from studio import cli, cli_floor, config
from tests.test_cli import write_settings
from tests.test_dashboard import add_channel, add_story, add_video
from tests.test_queue import URL, conn  # noqa: F401 - fixture

pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
SLOTS = ["10:30", "14:00", "17:00"]


def write_channel(root, slug="space", topics=("Moon drift", "Neutron spoon", "Saturn floats"), **extra):
    folder = root / "channels" / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "script.md").write_text("Write about {topic}.\n")
    data = {"name": slug.title(), "enabled": True, "topics_file": "topics.txt", "max_per_day": 1,
            "voice": {}, "video": {},
            "pipeline": [{"stage": "script", "role": "llm", "prompt": "script.md"}, {"stage": "render", "role": "render"},
                         {"stage": "publish", "role": "publish"}],
            "publish": {"timezone": "UTC", "slots": SLOTS, "days_ahead": 7, "lead_minutes": 0,
                        "platforms": [{"platform": "youtube"}, {"platform": "instagram"}]}}
    data.update(extra)
    (folder / "channel.yaml").write_text("# my channel\n" + yaml.safe_dump(data, sort_keys=False))
    (folder / "topics.txt").write_text("\n".join(topics) + "\n")


@pytest.fixture
def repo(tmp_path, monkeypatch, conn):  # noqa: F811
    monkeypatch.chdir(tmp_path)
    path = write_settings(tmp_path, URL)
    monkeypatch.setenv("STUDIO_CONFIG", str(path))
    write_channel(tmp_path)
    add_channel(conn, "space")
    return tmp_path


def run(capsys, *argv):
    rc = cli.main([*argv, "--json"])
    out = capsys.readouterr().out.strip().splitlines()
    return rc, json.loads(out[-1])


def channels(repo):
    return config.load_channels(config.load_settings(repo / "studio.yaml"))


# ---------- commands ----------

def test_topics_move_and_add(repo, capsys, conn):  # noqa: F811
    rc, data = run(capsys, "topics", "move", "space", "saturn", "--to", "1")
    assert rc == 0 and data["order"] == ["Saturn floats", "Moon drift", "Neutron spoon"]
    rc, data = run(capsys, "topics", "move", "space", "3", "--to", "2")       # by its place
    assert data["order"] == ["Saturn floats", "Neutron spoon", "Moon drift"]
    ch = channels(repo)["space"]
    cli_floor.add_idea(conn, ch, "Mars sunsets are blue", to=1)
    ideas = cli_floor.ordered_ideas(conn, ch)
    assert [i["topic"] for i in ideas][:2] == ["Mars sunsets are blue", "Saturn floats"]
    assert ideas[0]["source"] == "you" and ideas[1]["source"] == "rocco"
    assert cli_floor.apply_order(conn, ch, ["Moon drift", "Saturn floats"]) == ["Saturn floats", "Moon drift"]
    rc, data = run(capsys, "topics", "move", "space", "nothing like it", "--to", "1")
    assert rc == 1 and "no waiting idea" in data["error"]


def test_video_list_stages(repo, capsys, conn):  # noqa: F811
    making = add_story(conn, "Moon drift", channel="space")
    ready = add_story(conn, "Saturn floats", channel="space")
    add_video(conn, ready)
    sched = add_story(conn, "Neutron spoon", channel="space")
    add_video(conn, sched)
    slot = datetime.now(timezone.utc) + timedelta(days=1)
    conn.execute("insert into posts (story_id, channel, slot_at, provider, status, title) values (%s, 'space', %s, 'x',"
                 " 'scheduled', 'Neutron star spoon')", (sched, slot))
    conn.execute("insert into costs (story_id, provider, usd) values (%s, 'fake', 0.5)", (sched,))
    rc, data = run(capsys, "video", "list")
    by = {v["id"]: v for v in data["videos"]}
    assert rc == 0 and by[making]["stage"] == "making" and by[ready]["stage"] == "ready"
    assert by[sched]["stage"] == "scheduled" and by[sched]["title"] == "Neutron star spoon"
    assert by[sched]["goes_to"] == ["YT", "IG"] and by[sched]["cost"] == 0.5 and by[sched]["length_s"] == 30
    rc, data = run(capsys, "video", "list", "--stage", "ready,scheduled")
    assert {v["id"] for v in data["videos"]} == {ready, sched}


def test_story_commands(repo, capsys, conn):  # noqa: F811
    sid = add_story(conn, "Moon drift", channel="space")
    rc, data = run(capsys, "story", "stop", str(sid))
    assert rc == 0 and data["spent_usd"] == 0
    rc, data = run(capsys, "story", "retry", str(sid))
    assert rc == 1 and "stopped" in data["error"]
    rc, data = run(capsys, "story", "approve", "999999")
    assert rc == 1 and "no story" in data["error"]


def test_budget_set_keeps_the_file(repo, capsys):
    rc, data = run(capsys, "budget", "set", "--daily", "12.5")
    assert rc == 0, data
    assert rc == 0 and data["daily_usd"] == 12.5
    assert yaml.safe_load((repo / "studio.yaml").read_text())["limits"]["daily_budget_usd"] == 12.5
    rc, data = run(capsys, "budget", "set", "--daily", "3", "--channel", "space")
    text = (repo / "channels/space/channel.yaml").read_text()
    assert rc == 0 and text.startswith("# my channel\n") and yaml.safe_load(text)["budget"]["daily_usd"] == 3
    run(capsys, "budget", "set", "--daily", "4", "--channel", "space")
    assert yaml.safe_load((repo / "channels/space/channel.yaml").read_text())["budget"] == {"daily_usd": 4}


def test_set_yaml_key():
    text = "a: 1\nlimits:\n  other: 2   # keep\n  daily_budget_usd: 5  # usd\nz: 3\n"
    assert cli_floor.set_yaml_key(text, "limits", "daily_budget_usd", "9") == \
        "a: 1\nlimits:\n  other: 2   # keep\n  daily_budget_usd: 9  # usd\nz: 3\n"
    assert cli_floor.set_yaml_key("a: 1", "limits", "x", "2") == "a: 1\nlimits:\n  x: 2\n"
    assert cli_floor.set_yaml_key("limits: {}\n", "limits", "y", "1") == "limits:\n  y: 1\n"
    with pytest.raises(ValueError):
        cli_floor.set_yaml_key("limits: {a: 1}\n", "limits", "y", "1")


def test_saved_views(repo, capsys):
    rc, data = run(capsys, "view", "save", "Problems only", "--filters", '{"status": ["failed", "waiting"]}')
    assert rc == 0 and data["view"]["filters"] == {"status": ["failed", "waiting"]}
    run(capsys, "view", "save", "This week", "--filters", '{"when": "week"}')
    run(capsys, "view", "save", "Problems only", "--filters", '{"status": ["failed"]}')    # replaces
    rc, data = run(capsys, "view", "list")
    assert [(v["name"], v["filters"]) for v in data["views"]] == [("Problems only", {"status": ["failed"]}),
                                                                 ("This week", {"when": "week"})]
    assert run(capsys, "view", "delete", "This week")[0] == 0
    rc, data = run(capsys, "view", "delete", "This week")
    assert rc == 1 and "no view" in data["error"]
    rc, data = run(capsys, "view", "save", "x", "--filters", "[1]")
    assert rc == 1


def test_needs_list_command(repo, capsys, conn):  # noqa: F811
    sid = add_story(conn, "Moon drift", channel="space", status="failed", stage="script", note="boom")
    rc, data = run(capsys, "needs", "list")
    assert rc == 0 and [n["story_id"] for n in data["needs"] if n["kind"] == "story_failed"] == [sid]


# ---------- calendar ----------

def book(conn, topic, slot, status="scheduled"):  # noqa: F811
    sid = add_story(conn, topic, channel="space")
    add_video(conn, sid)
    return conn.execute("insert into posts (story_id, channel, slot_at, provider, status, title)"
                        " values (%s, 'space', %s, 'x', %s, %s) returning id", (sid, slot, status, topic)).fetchone()["id"]


def test_calendar_data(repo, conn):  # noqa: F811
    from studio.dashboard import calendar
    now = datetime.now(timezone.utc)
    tomorrow = (now + timedelta(days=1)).date()
    at = datetime.combine(tomorrow, datetime.min.time(), tzinfo=timezone.utc).replace(hour=14)
    pid = book(conn, "A day on Venus", at)
    ready = book(conn, "Comets smell like eggs", None, status="ready")
    data = calendar.calendar(conn, channels(repo), tomorrow, tomorrow + timedelta(days=1))
    assert [(p["id"], p["day"], p["time"], p["state"]) for p in data["posts"]] == \
        [(pid, tomorrow.isoformat(), "14:00", "scheduled")]
    assert [p["id"] for p in data["ready"]] == [ready]
    free = [(f["day"], f["time"]) for f in data["free"] if f["day"] == tomorrow.isoformat()]
    assert free == [(tomorrow.isoformat(), "10:30"), (tomorrow.isoformat(), "17:00")]
    assert data["channels"]["space"]["platforms"] == ["YT", "IG"]
    detail = calendar.post_detail(conn, channels(repo), pid)
    assert detail["title"] == "A day on Venus" and len(detail["next_free"]) == 3
    assert detail["history"] == [] and detail["video"]["url"].endswith("/final.mp4")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="needs ffmpeg")
def test_post_frames_cover_caption(repo, capsys, conn):  # noqa: F811
    pid = book(conn, "A day on Venus", datetime.now(timezone.utc) + timedelta(days=1))
    sid = conn.execute("select story_id from posts where id = %s", (pid,)).fetchone()["story_id"]
    folder = repo / "data" / "stories" / str(sid) / "video" / "1"
    folder.mkdir(parents=True)
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=108x192:rate=10:duration=3",
                    str(folder / "final.mp4")], check=True)
    (folder / "cover.jpg").write_bytes(b"render cover")
    conn.execute("update artifacts set meta = '{\"seconds\": 3}' where story_id = %s", (sid,))
    rc, data = run(capsys, "post", "frames", str(pid), "--count", "3")
    assert [f["t"] for f in data["frames"]] == [0.5, 1.5, 2.5]
    assert (folder / "frames" / "1.5.jpg").is_file()
    rc, data = run(capsys, "post", "cover", str(pid), "--frame", "1.5")
    assert rc == 0 and data["cover"]["source"] == "frame" and data["cover"]["frame_s"] == 1.5
    assert (folder / "cover.render.jpg").read_bytes() == b"render cover"
    assert (folder / "cover.jpg").read_bytes()[:2] == b"\xff\xd8"
    files = conn.execute("select files from artifacts where story_id = %s", (sid,)).fetchone()["files"]
    assert {"cover.jpg", "cover.json", "cover.render.jpg"} <= set(files)
    rc, data = run(capsys, "post", "cover", str(pid), "--frame", "99")
    assert rc == 1 and "3.0 s long" in data["error"]
    rc, data = run(capsys, "post", "caption", str(pid), "--text", "One for all #space")
    assert rc == 0 and (folder / "post.txt").read_text() == "One for all #space\n"
    rc, data = run(capsys, "post", "caption", str(pid), "--platform", "instagram", "--text", "IG only")
    assert data["caption"] == {"text": "One for all #space", "platforms": {"instagram": "IG only"}}


# ---------- the HTTP API ----------

SESSION: list[str] = []   # the signed-in cookie every request carries


@pytest.fixture
def server(repo, conn):  # noqa: F811
    from studio.dashboard.server import App, make_handler
    settings = config.load_settings(repo / "studio.yaml")
    from studio.dashboard import auth
    auth.add_user(conn, "owner@example.com", "correct horse battery")   # the studio is set up (else /login)
    SESSION[:] = [f"{auth.COOKIE}={auth.sign_in(conn, 'owner@example.com', 'correct horse battery')}"]
    app = App(settings, config_path=str(repo / "studio.yaml"))
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1], app
    httpd.shutdown()
    httpd.server_close()


def call(port, path, method="GET", body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        data = json.dumps(body).encode() if body is not None else None
        headers = {"Content-Type": "application/json", **(headers or {})}
        headers["Cookie"] = "; ".join(SESSION + [headers[k] for k in ["Cookie"] if k in headers])
        c.request(method, path, body=data, headers=headers)
        r = c.getresponse()
        raw = r.read()
        return r.status, dict(r.getheaders()), (json.loads(raw) if raw[:1] in (b"{", b"[") else raw)
    finally:
        c.close()


def test_write_api_needs_the_token(server, conn):  # noqa: F811
    port, app = server
    code, hdrs, hello = call(port, "/api/hello")
    assert code == 200 and hello["token"] == app.token
    assert "SameSite=Strict" in hdrs["Set-Cookie"] and "HttpOnly" in hdrs["Set-Cookie"]
    good = {"X-Studio-Token": app.token, "Cookie": f"rs_token={app.token}"}
    body = {"name": "Problems only", "filters": {"status": ["failed"]}}
    assert call(port, "/api/views/save", "POST", body)[0] == 403                          # no token
    assert call(port, "/api/views/save", "POST", body, {"X-Studio-Token": app.token})[0] == 403   # no cookie
    assert call(port, "/api/views/save", "POST", body, {**good, "X-Studio-Token": "0" * 32})[0] == 403
    assert call(port, "/api/views/save", "POST", body, {**good, "Origin": "http://evil.example"})[0] == 403
    code, _, out = call(port, "/api/views/save", "POST", body, {**good, "Origin": f"http://127.0.0.1:{port}"})
    assert code == 200 and out["ok"]
    assert call(port, "/api/views")[2]["views"][0]["name"] == "Problems only"
    assert conn.execute("select count(*) as n from saved_views").fetchone()["n"] == 1
    code, _, out = call(port, "/api/ui", "POST", {"key": "first_visit_done", "value": True}, good)
    assert code == 200 and call(port, "/api/ui")[2]["ui"] == {"first_visit_done": True}


def test_bad_host_is_refused(server):
    port, app = server
    for host in ("evil.example", "evil.example:4020", "127.0.0.1.nip.io", "rebind.attacker.com:80"):
        code, _, out = call(port, "/api/status", headers={"Host": host})
        assert code == 403 and "localhost" in out["error"], host
        assert call(port, "/api/hello", headers={"Host": host})[0] == 403
    for host in ("localhost:4020", "127.0.0.1", "[::1]:4020", "studio.localhost"):
        assert call(port, "/api/views", headers={"Host": host})[0] == 200, host
    assert call(port, "/healthz", headers={"Host": "evil.example"})[0] == 200


def test_run_moves_a_post_and_undo(server, conn):  # noqa: F811
    port, app = server
    good = {"X-Studio-Token": app.token, "Cookie": f"rs_token={app.token}"}
    day = (datetime.now(timezone.utc) + timedelta(days=2)).date()
    pid = book(conn, "A day on Venus", datetime.combine(day, datetime.min.time(), tzinfo=timezone.utc).replace(hour=10, minute=30))
    code, _, out = call(port, "/api/run", "POST", {"argv": ["post", "move", str(pid), "--to", f"{day} 17:00"]}, good)
    assert code == 200 and out["ok"] and out["after"]["slot_at"].endswith("17:00:00+00:00")
    change = conn.execute("select by, action from changes where id = %s", (out["change"],)).fetchone()
    assert dict(change) == {"by": "you", "action": "move"}
    code, _, out2 = call(port, "/api/run", "POST", {"argv": ["post", "undo", str(out["change"])]}, good)
    assert code == 200 and out2["after"]["slot_at"].endswith("10:30:00+00:00")
    code, _, bad = call(port, "/api/run", "POST", {"argv": ["auth", "key"]}, good)
    assert code == 409 and "can't run" in bad["error"]
    code, _, bad = call(port, "/api/run", "POST", {"argv": ["post", "list", "--config", "/etc/x"]}, good)
    assert code == 409 and "settings file" in bad["error"]
    code, _, cal = call(port, f"/api/calendar?from={day}&to={day}")
    assert code == 200 and [p["id"] for p in cal["posts"]] == [pid]
    code, _, peek = call(port, f"/api/posts/{pid}")
    assert code == 200 and [h["action"] for h in peek["history"]] == ["move", "undo"]


def test_status_has_figures_needs_and_flags(server, conn):  # noqa: F811
    port, app = server
    add_story(conn, "Moon drift", channel="space", status="failed", stage="render")
    code, _, data = call(port, "/api/status")
    assert code == 200 and data["figures"]["needs"] == 1 and data["figures"]["lines_on"] == 1
    assert data["channels"][0]["flags"] == ["story_failed"]
    code, _, up = call(port, "/api/upnext")
    assert [i["topic"] for i in up["lines"][0]["ideas"]] == ["Neutron spoon", "Saturn floats"]   # Moon drift is used
    code, _, page = call(port, "/api/channels/space")
    assert code == 200 and page["slots"] == SLOTS and page["file"] == "channels/space/channel.yaml"
    assert call(port, "/api/channels/nope")[0] == 404


def test_post_a_finished_video_that_never_got_a_post(server, conn, repo):  # noqa: F811
    """POST /api/stories/<id>/post runs `post add` (owner note 2026-12-06); errors in the page's style."""
    from tests.test_dashboard import add_art
    port, app = server
    good = {"X-Studio-Token": app.token, "Cookie": f"rs_token={app.token}"}
    sid = add_story(conn, "Comets smell like eggs", status="done", stage="done", channel="space",
                    meta={"preview": True})
    add_art(conn, sid, "script", ["script.json"])
    add_video(conn, sid)
    conn.execute("update artifacts set created_at = created_at + interval '1 second' where kind = 'video'")
    code, _, out = call(port, f"/api/stories/{sid}/post", "POST", {"when": "now"}, good)
    assert code == 409 and "publishing is off" in out["error"] and out["hint"]          # PUBLISH_PROVIDER=none
    assert conn.execute("select count(*) as n from posts").fetchone()["n"] == 0

    s = yaml.safe_load((repo / "studio.yaml").read_text())
    s["publish"] = {"provider": "fake"}
    (repo / "studio.yaml").write_text(yaml.safe_dump(s))
    code, _, out = call(port, f"/api/stories/{sid}/post", "POST", {"when": "now"}, good)
    assert code == 200 and out["ok"] and out["post"] and out["stage"] == "publish", out
    assert out["command"].startswith(f"./studio.sh post add {sid} --to now --yes")
    post = conn.execute("select status, provider from posts").fetchone()
    assert dict(post) == {"status": "scheduled", "provider": "fake"}
    assert conn.execute("select by from changes").fetchone()["by"] == "you"
    assert conn.execute("select stage from jobs where story_id = %s and status = 'queued'", (sid,)).fetchone()["stage"] == "publish"
    code, _, again = call(port, f"/api/stories/{sid}/post", "POST", {"when": "next"}, good)
    assert code == 409 and "already has post" in again["error"]


def test_a_handed_direct_post_held_by_youtube_can_move_on_the_calendar(repo, conn):  # noqa: F811
    from studio.dashboard import calendar
    slot = (datetime.now(timezone.utc) + timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
    pid = book(conn, "A day on Venus", slot, status="handed")
    conn.execute("update posts set provider = 'direct' where id = %s", (pid,))
    detail = calendar.post_detail(conn, channels(repo), pid)
    assert detail["can_move"] is False and detail["can_edit"] is False      # no target holds it
    conn.execute("insert into accounts (platform, remote_id, handle, kind, token_ref, status)"
                 " values ('youtube', 'UC1', 'yt', 'channel', 'ref', 'connected')")
    conn.execute("insert into post_targets (post_id, account_id, platform, status, settings)"
                 " select %s, id, 'youtube', 'scheduled', '{\"publish_at\": \"x\"}' from accounts", (pid,))
    detail = calendar.post_detail(conn, channels(repo), pid)
    assert detail["can_move"] is True and detail["can_edit"] is False


def test_plan_percent_and_off_keep_the_comments(tmp_path):
    file = tmp_path / "studio.yaml"
    file.write_text("limits:\n  daily_budget_usd: 100  # usd\n  plan_usage_percent:      # percent\n")
    cli_floor.set_budget(str(file), {}, {}, plan_percent="40")
    cli_floor.set_budget(str(file), {}, {}, daily="off")
    text = file.read_text()
    assert yaml.safe_load(text)["limits"] == {"daily_budget_usd": None, "plan_usage_percent": 40}
    assert "# usd" in text and "# percent" in text
