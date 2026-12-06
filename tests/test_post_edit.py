"""Every calendar action as a command (owner note 2026-12-06): post swap, shift, retry, platforms,
settings, preview, duplicate and delete. Needs TEST_DATABASE_URL."""
from datetime import datetime, timedelta, timezone

import pytest

from studio import post_edit, scheduler
from studio.cli_common import CliError
from studio.scheduler import SchedulerError
from tests.test_publish_flow import StubPublisher
from tests.test_queue import SETTINGS, conn  # noqa: F401 - fixture
from tests.test_scheduler import CONF, NOW, PUB_SETTINGS, _finished, booked, make_story, needs_db

pytestmark = needs_db


def test_parse_delta():
    assert scheduler.parse_delta("+2h") == timedelta(hours=2)
    assert scheduler.parse_delta("-30m") == timedelta(minutes=-30)
    assert scheduler.parse_delta("1h30m") == timedelta(minutes=90)
    assert scheduler.parse_delta("1d") == timedelta(days=1)
    with pytest.raises(SchedulerError):
        scheduler.parse_delta("soon")


def _confs(*rows):
    return {r["id"]: CONF for r in rows}


def test_swap_trades_times_and_refuses_bad_ones(conn):
    a, b = booked(conn, "A day on Venus"), booked(conn, "A day on Mars")
    ta, tb = a["slot_at"], b["slot_at"]
    a, b = scheduler.get(conn, a["id"]), scheduler.get(conn, b["id"])
    dry = scheduler.swap(conn, a, b, _confs(a, b), dry_run=True, now=NOW)
    assert dry["dry_run"] and scheduler.get(conn, a["id"])["slot_at"] == ta
    res = scheduler.swap(conn, a, b, _confs(a, b), by="claude", now=NOW)
    assert [m["after"]["slot_at"] for m in res["moves"]] == [tb.isoformat(), ta.isoformat()]
    assert scheduler.get(conn, a["id"])["slot_at"] == tb and scheduler.get(conn, b["id"])["slot_at"] == ta
    with pytest.raises(SchedulerError, match="swap"):
        scheduler.undo(conn, res["moves"][0]["change"])
    with pytest.raises(SchedulerError, match="same post"):
        scheduler.swap(conn, a, a, _confs(a), now=NOW)
    conn.execute("update posts set status = 'handed' where id = %s", (b["id"],))
    with pytest.raises(SchedulerError, match="handed"):
        scheduler.swap(conn, scheduler.get(conn, a["id"]), scheduler.get(conn, b["id"]), _confs(a, b), now=NOW)


def test_shift_moves_a_day_all_or_none(conn):
    rows = [booked(conn, t) for t in ("One", "Two", "Three")]      # the next three free times
    rows = [scheduler.get(conn, r["id"]) for r in rows]
    day = rows[0]["slot_at"].date()
    same = [r for r in rows if r["slot_at"].date() == day]
    res = scheduler.shift(conn, same, _confs(*same), timedelta(minutes=20), by="claude", now=NOW)
    assert [scheduler.get(conn, r["id"])["slot_at"] for r in same] == [r["slot_at"] + timedelta(minutes=20) for r in same]
    assert all(m["change"] for m in res["moves"])
    # posts that trade places inside the set are fine; a clash outside it stops everything
    other = booked(conn, "Four")
    moved = [scheduler.get(conn, r["id"]) for r in same]
    gap = scheduler.get(conn, other["id"])["slot_at"] - moved[-1]["slot_at"]
    with pytest.raises(SchedulerError, match="nothing was shifted"):
        scheduler.shift(conn, moved, _confs(*moved), gap, now=NOW)
    assert [scheduler.get(conn, r["id"])["slot_at"] for r in moved] == [r["slot_at"] for r in moved]
    with pytest.raises(SchedulerError, match="too soon"):
        scheduler.shift(conn, moved, _confs(*moved), -timedelta(days=3), now=NOW)


def test_retry_sends_failed_platforms_again(conn):
    row = booked(conn, "A day on Venus")
    acc = conn.execute("insert into accounts (platform, remote_id, handle, token_ref) values"
                       " ('youtube', 'yt1', '@a', 't1'), ('tiktok', 'tt1', '@a', 't2') returning id").fetchall()
    conn.execute("update posts set status = 'handed', provider = 'direct' where id = %s", (row["id"],))
    conn.execute("insert into post_targets (post_id, account_id, platform, status, error) values"
                 " (%s, %s, 'youtube', 'scheduled', null), (%s, %s, 'tiktok', 'failed', 'token expired')",
                 (row["id"], acc[0]["id"], row["id"], acc[1]["id"]))
    conn.execute("insert into jobs (story_id, stage, role, status, finished_at) values (%s, 'publish', 'llm', 'done', now())",
                 (row["story_id"],))
    post = scheduler.get(conn, row["id"])
    res = scheduler.retry(conn, post, CONF, by="claude", now=NOW)
    assert res["platforms"] == ["tiktok"] and res["errors"] == {"tiktok": "token expired"}
    after = scheduler.get(conn, row["id"])
    assert after["status"] == "scheduled" and after["slot_at"] == row["slot_at"]
    t = {r["platform"]: r["status"] for r in conn.execute("select platform, status from post_targets")}
    assert t == {"youtube": "scheduled", "tiktok": "queued"}
    assert conn.execute("select status from jobs where story_id = %s", (row["story_id"],)).fetchone()["status"] == "queued"
    with pytest.raises(SchedulerError, match="no platform that failed"):
        scheduler.retry(conn, after, CONF, now=NOW)
    with pytest.raises(SchedulerError, match="can't be undone"):
        scheduler.undo(conn, res["change"])


def test_platforms_and_settings_reach_the_publisher(conn, tmp_path):
    from studio.cli_posts import add_post
    from studio.worker import run_worker
    story, channels, prov = _finished(conn, tmp_path, preview=True)
    channels["demo"]["publish"]["platforms"] = [{"platform": "youtube"}, {"platform": "tiktok"}]
    res = add_post(conn, PUB_SETTINGS, channels, str(story["id"]), "now")
    row = scheduler.get(conn, res["post"])
    st, conf = prov["storage"], channels["demo"]["publish"]

    with pytest.raises(CliError, match="doesn't post to facebook"):
        post_edit.set_platforms(conn, st, row, conf, add=["facebook"])
    assert post_edit.set_platforms(conn, st, row, conf, remove=["tiktok"]) == {"platforms": ["youtube"], "own": True}
    with pytest.raises(CliError, match="has to go somewhere"):
        post_edit.set_platforms(conn, st, row, conf, remove=["youtube"])
    post_edit.set_settings(conn, st, row, "youtube", {"title": "Venus, slowly", "privacy": "unlisted", "tags": "space, venus",
                                                      "made_for_kids": "off"})
    with pytest.raises(CliError, match="privacy is one of"):
        post_edit.set_settings(conn, st, row, "youtube", {"privacy": "secret"})
    with pytest.raises(CliError, match="has no setting"):
        post_edit.set_settings(conn, st, row, "youtube", {"duet": "on"})
    pv = post_edit.preview(conn, st, row, conf, row["title"])
    assert [p["platform"] for p in pv["platforms"]] == ["youtube"] and pv["platforms"][0]["title"] == "Venus, slowly"

    pub = prov["publisher"] = StubPublisher()
    run_worker("publish", once=True, settings=SETTINGS, channels=channels, conn=conn, providers=prov)
    (req,) = pub.calls
    assert req.platforms == [{"platform": "youtube", "settings": {"title": "Venus, slowly", "privacy": "unlisted",
                                                                  "tags": ["space", "venus"], "made_for_kids": False}}]
    handed = scheduler.get(conn, row["id"])
    assert handed["status"] == "handed"
    # handed posts stay changeable until live (studio/release.py), but only through a publisher that can
    # change a post it has: "stub" can't, so this one is locked
    with pytest.raises(CliError, match="can't change any more: handed to the publisher"):
        post_edit.set_settings(conn, st, handed, "youtube", {"title": "x"})

    # a copy of a handed post: a new finished story with its files, booked on its own
    new = post_edit.duplicate(conn, st, handed)
    copy = add_post(conn, PUB_SETTINGS, channels, str(new), "next")
    assert copy["post"] != row["id"] and scheduler.get_story(conn, new)["meta"]["duplicate_of"] == story["id"]
    assert post_edit.read(conn, st, scheduler.get(conn, copy["post"]))["platforms"] == ["youtube"]


def test_provider_settings_speak_each_publisher():
    yt = {"title": "T", "privacy": "private", "tags": ["a"], "made_for_kids": True}
    assert post_edit.provider_settings("youtube", yt, "postiz") == {
        "title": "T", "type": "private", "tags": [{"value": "a", "label": "a"}], "selfDeclaredMadeForKids": "yes"}
    tt = {"privacy": "friends", "comments": False, "duet": True}
    assert post_edit.provider_settings("tiktok", tt, "direct") == {
        "privacy_level": "MUTUAL_FOLLOW_FRIENDS", "disable_comment": True, "disable_duet": False}
    assert post_edit.provider_settings("tiktok", tt, "postiz") == {
        "privacy_level": "MUTUAL_FOLLOW_FRIENDS", "comment": False, "duet": True}


def test_cli_round_trip(conn, tmp_path, monkeypatch, capsys):
    from tests.test_cli import run
    from tests.test_scheduler import cli_booked, repo  # noqa: F401
    from tests.test_cli import write_settings
    from tests.test_queue import URL
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STUDIO_CONFIG", str(write_settings(tmp_path, URL)))
    a, b = cli_booked(conn, capsys, "A day on Venus", "A day on Mars")
    rc, data, _ = run(capsys, "post", "swap", f"#{a['id']}", f"#{b['id']}", "--by", "claude", "--json")
    assert rc == 0 and len(data["moves"]) == 2
    when = a["slot_at"].strftime("%Y-%m-%d %H:%M")
    rc, data, _ = run(capsys, "post", "list", "--at", when, "--json")
    assert rc == 0 and [p["id"] for p in data["posts"]] == [b["id"]]
    day = a["slot_at"].strftime("%Y-%m-%d")
    rc, data, _ = run(capsys, "post", "shift", "--day", day, "--amount", "+5m", "--dry-run", "--json")
    assert rc == 0 and data["dry_run"] and data["moves"]
    rc, data, _ = run(capsys, "post", "delete", f"#{a['id']}", "--json")
    assert rc == 1 and "--yes" in data["hint"]
    rc, data, _ = run(capsys, "post", "delete", f"#{a['id']}", "--yes", "--json")
    assert rc == 0 and scheduler.get(conn, a["id"]) is None
    rc, data, _ = run(capsys, "post", "show", f"#{b['id']}", "--json")
    assert rc == 0 and "delete" in data["post"]["can"]


def test_retry_one_platform_and_skip(conn):
    row = booked(conn, "A day on Venus")
    acc = conn.execute("insert into accounts (platform, remote_id, handle, token_ref) values"
                       " ('youtube', 'yt2', '@a', 't1'), ('tiktok', 'tt2', '@a', 't2') returning id").fetchall()
    conn.execute("update posts set status = 'handed', provider = 'direct' where id = %s", (row["id"],))
    conn.execute("insert into post_targets (post_id, account_id, platform, status, error) values"
                 " (%s, %s, 'youtube', 'failed', 'quota'), (%s, %s, 'tiktok', 'failed', 'token expired')",
                 (row["id"], acc[0]["id"], row["id"], acc[1]["id"]))
    post = scheduler.get(conn, row["id"])
    with pytest.raises(SchedulerError, match="has not failed on facebook"):
        scheduler.skip(conn, post, "facebook")
    assert scheduler.skip(conn, post, "tiktok")["skipped"] == "tiktok"
    res = scheduler.retry(conn, post, CONF, platform="youtube", now=NOW)
    assert res["platforms"] == ["youtube"]
    t = {r["platform"]: r["status"] for r in conn.execute("select platform, status from post_targets")}
    assert t == {"youtube": "queued", "tiktok": "skipped"}
