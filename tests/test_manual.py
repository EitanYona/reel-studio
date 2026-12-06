"""`video add` (studio/manual.py, owner note 2026-12-06): a video made by hand becomes a finished story,
never counted toward the pace, booked like `post add`; and the `post` commands on a handed post.
Needs TEST_DATABASE_URL and ffmpeg."""
import json
import shutil
import subprocess

import pytest
import yaml

from studio import manual, pipeline, scheduler
from studio.cli_common import CliError
from tests.test_publish_flow import channel_with_publish
from tests.test_queue import URL, StubStorage, conn  # noqa: F401 - fixture
from tests.test_scheduler import PUB_SETTINGS, needs_db

pytestmark = [needs_db, pytest.mark.skipif(not shutil.which("ffmpeg") or not shutil.which("ffprobe"),
                                           reason="ffmpeg not installed")]


def _video(path, size="180x320"):
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=c=black:s={size}:d=2",
                    "-f", "lavfi", "-i", "anullsrc", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(path)], check=True, capture_output=True)
    return path


@pytest.fixture
def tall(tmp_path):
    return _video(tmp_path / "mine.mp4")


@pytest.fixture
def world(tmp_path, conn):  # noqa: F811
    from studio.orchestrator import sync_channels
    channels = channel_with_publish(tmp_path)
    sync_channels(conn, channels)
    (tmp_path / "store").mkdir()
    return channels, StubStorage(tmp_path / "store")


def test_add_video_makes_a_done_story_with_every_step(conn, world, tall):  # noqa: F811
    channels, st = world
    res = manual.add_video(conn, PUB_SETTINGS, channels, st, "demo", tall, title="My own Venus", caption="made by me")
    assert res["warnings"] == [] and res["seconds"] > 0 and (res["width"], res["height"]) == (180, 320)
    s = scheduler.get_story(conn, res["story"])
    assert s["status"] == "active" and s["stage"] == "publish"          # booked: add_post hands it to publish
    assert s["meta"]["manual"] is True and s["topic"] == "My own Venus"
    arts = conn.execute("select * from artifacts where story_id = %s order by created_at", (res["story"],)).fetchall()
    steps = [e for e in channels["demo"]["pipeline"] if e["role"] != "publish"]
    want = list(dict.fromkeys(["video", "script"][::-1] + [pipeline.artifact_kind(e) for e in steps]))
    assert sorted(a["kind"] for a in arts) == sorted(want)
    assert [a["kind"] for a in arts][-1] == "video"            # pipeline order: render is the last step
    times = [a["created_at"] for a in arts]
    assert times == sorted(times) and len(set(times)) == len(times)
    video = next(a for a in arts if a["kind"] == "video")
    assert set(video["files"]) == {"final.mp4", "cover.jpg", "post.txt"}
    assert (st.root / video["key_prefix"] / "post.txt").read_text() == "made by me"
    script = next(a for a in arts if a["kind"] == "script")
    assert json.loads((st.root / script["key_prefix"] / "script.json").read_text())["title"] == "My own Venus"
    post = scheduler.get(conn, res["post"])
    assert post["status"] == "scheduled" and post["slot_at"] is not None and post["story_id"] == res["story"]


def test_ready_leaves_no_post_and_manual_never_counts(conn, world, tall):  # noqa: F811
    channels, st = world
    before = pipeline.produced_counts(conn, channels["demo"], None)
    res = manual.add_video(conn, PUB_SETTINGS, channels, st, "demo", tall, title="Kept", when=None)
    assert res["post"] is None
    s = scheduler.get_story(conn, res["story"])
    assert s["status"] == "done" and s["stage"] == "done" and s["meta"]["manual"] is True
    assert conn.execute("select count(*) as n from posts").fetchone()["n"] == 0
    assert pipeline.produced_counts(conn, channels["demo"], None) == before
    n = conn.execute(f"select count(*) as n from stories where {pipeline.COUNTED}", ("demo", None)).fetchone()["n"]
    assert n == 0
    pipeline.add_story(conn, "demo", "made here")             # a story made here does count
    assert pipeline.produced_counts(conn, channels["demo"], None)["today"] == before["today"] + 1


def test_refusals(conn, world, tall, tmp_path):  # noqa: F811
    channels, st = world
    text = tmp_path / "notes.txt"
    text.write_text("hello")
    with pytest.raises(CliError, match="not a video file"):
        manual.add_video(conn, PUB_SETTINGS, channels, st, "demo", text, title="T")
    fake = tmp_path / "fake.mp4"
    fake.write_text("not really a video")
    with pytest.raises(CliError, match="not a video ffprobe can read"):
        manual.add_video(conn, PUB_SETTINGS, channels, st, "demo", fake, title="T")
    with pytest.raises(CliError, match="title"):
        manual.add_video(conn, PUB_SETTINGS, channels, st, "demo", tall, title="  ")
    with pytest.raises(CliError, match="unknown channel"):
        manual.add_video(conn, PUB_SETTINGS, channels, st, "nope", tall, title="T")
    assert conn.execute("select count(*) as n from stories").fetchone()["n"] == 0


def test_wide_video_on_a_shorts_channel_warns(conn, world, tmp_path):  # noqa: F811
    channels, st = world
    channels["demo"]["formats"] = {"shorts": {}}
    wide = _video(tmp_path / "wide.mp4", "320x180")
    dry = manual.add_video(conn, PUB_SETTINGS, channels, st, "demo", wide, title="Wide", dry_run=True)
    assert dry["dry_run"] and dry["format"] == "shorts" and "not vertical" in dry["warnings"][0]
    assert conn.execute("select count(*) as n from stories").fetchone()["n"] == 0
    res = manual.add_video(conn, PUB_SETTINGS, channels, st, "demo", wide, title="Wide", when=None)
    assert any("not vertical" in w for w in res["warnings"])
    assert scheduler.get_story(conn, res["story"])["format"] == "shorts"
    assert manual.warnings_for({"width": 1080, "height": 1920, "seconds": 30, "sound": False}, "long") == [
        "it is vertical, and this is the channel's long format", "it has no sound"]


# ---------- the CLI ----------

@pytest.fixture
def repo(tmp_path, monkeypatch, conn):  # noqa: F811
    from tests.test_cli import write_settings
    monkeypatch.chdir(tmp_path)
    path = write_settings(tmp_path, URL)
    data = yaml.safe_load(path.read_text())
    data["publish"] = {"provider": "fake"}
    path.write_text(yaml.safe_dump(data))
    monkeypatch.setenv("STUDIO_CONFIG", str(path))
    monkeypatch.delenv("PUBLISH_PROVIDER", raising=False)
    return tmp_path


def _space(capsys):
    from tests.test_cli import run
    rc, data, _ = run(capsys, "channel", "create", "space", "--niche", "space facts", "--audience", "teens", "--json")
    assert rc == 0, data


def test_video_add_cli_round_trip(repo, conn, capsys, tall):  # noqa: F811
    from tests.test_cli import run
    _space(capsys)
    rc, data, _ = run(capsys, "video", "add", "space", "--file", str(tall), "--title", "Mine", "--dry-run", "--json")
    assert rc == 0 and data["dry_run"] and "story" not in data
    rc, data, _ = run(capsys, "video", "add", "space", "--file", str(tall), "--title", "Mine", "--ready", "--json")
    assert rc == 0, data
    assert data["post"] is None and data["story"]
    s = scheduler.get_story(conn, data["story"])
    assert s["status"] == "done" and s["meta"]["manual"]
    rc, data, _ = run(capsys, "post", "add", str(data["story"]), "--json")         # booked later, like any video
    assert rc == 0 and data["post"], data


def test_post_caption_and_delete_on_a_handed_fake_post(repo, conn, capsys, tall):  # noqa: F811
    from tests.test_cli import run
    _space(capsys)
    rc, data, _ = run(capsys, "video", "add", "space", "--file", str(tall), "--title", "Mine", "--caption", "first",
                      "--json")
    assert rc == 0 and data["post"], data
    pid = data["post"]
    conn.execute("update posts set status = 'handed', provider = 'fake' where id = %s", (pid,))

    rc, data, _ = run(capsys, "post", "caption", str(pid), "--text", "second", "--json")
    assert rc == 0, data
    assert data["caption"]["text"] == "second" and data["synced"]["changed"]
    rc, data, _ = run(capsys, "post", "cover", str(pid), "--frame", "0.5", "--json")
    assert rc == 1 and "cover is fixed" in data["error"]                 # the cover stays locked after handoff

    rc, data, _ = run(capsys, "post", "delete", str(pid), "--json")
    assert rc == 1 and "--yes" in data["hint"] and "takes it off the platforms" in data["error"]
    rc, data, _ = run(capsys, "post", "delete", str(pid), "--yes", "--json")
    assert rc == 0, data
    assert data["taken_off"] and data["freed_post"] == pid
    assert conn.execute("select count(*) as n from posts where id = %s", (pid,)).fetchone()["n"] == 0


def test_caption_no_send_then_post_send(repo, conn, capsys, tall, monkeypatch):  # noqa: F811
    from studio.providers.publish_fake import FakePublisher
    from tests.test_cli import run
    calls = []
    real = FakePublisher.update

    def spy(self, post, **kw):
        calls.append((post["id"], kw["caption"]))
        return real(self, post, **kw)
    monkeypatch.setattr(FakePublisher, "update", spy)
    _space(capsys)
    rc, data, _ = run(capsys, "video", "add", "space", "--file", str(tall), "--title", "Mine", "--json")
    assert rc == 0 and data["post"], data
    pid = data["post"]
    conn.execute("update posts set status = 'handed', provider = 'fake' where id = %s", (pid,))
    rc, data, _ = run(capsys, "post", "caption", str(pid), "--text", "saved only", "--no-send", "--json")
    assert rc == 0 and data["synced"] == {} and data["caption"]["text"] == "saved only", data
    assert calls == []
    rc, data, _ = run(capsys, "post", "send", str(pid), "--json")
    assert rc == 0 and data["synced"]["changed"], data
    assert calls == [(pid, "saved only")]
