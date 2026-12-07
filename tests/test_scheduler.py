"""Our own schedule (studio/scheduler.py): booking, waiting for the time, and the changes the
`post` commands make. Time parsing runs without a database; the rest needs TEST_DATABASE_URL."""
from datetime import date, datetime, timedelta, timezone

import pytest

from studio import scheduler
from studio.scheduler import SchedulerError
from tests.test_publish_flow import PUBLISH, StubPublisher, channel_with_publish, prov_with
from tests.test_queue import SETTINGS, URL, conn  # noqa: F401 - fixture

needs_db = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
CONF = {"timezone": "Europe/London", "slots": ["10:30", "14:00", "17:00"], "days_ahead": 7, "lead_minutes": 15}
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)        # a Wednesday, 12:00 in London


# ---------- reading a time ----------

@pytest.mark.parametrize("text,kind,expect", [
    ("next", "next", None),
    ("sat", "day", date(2026, 12, 12)),
    ("Saturday", "day", date(2026, 12, 12)),
    ("wed", "day", date(2026, 12, 9)),                          # today counts
    ("tomorrow", "day", date(2026, 12, 10)),
    ("2026-12-20", "day", date(2026, 12, 20)),
    ("sat 10:30", "at", "2026-12-12T10:30:00+00:00"),
    ("tomorrow at 9:05", "at", "2026-12-10T09:05:00+00:00"),
    ("2026-12-12 17:00", "at", "2026-12-12T17:00:00+00:00"),
    ("2026-12-12T17:00+01:00", "at", "2026-12-12T17:00:00+01:00"),
    ("10:30", "at", "2026-12-10T10:30:00+00:00"),               # a bare time that has passed: tomorrow
    ("14:00", "at", "2026-12-09T14:00:00+00:00"),
])
def test_parse_when(text, kind, expect):
    k, v = scheduler.parse_when(text, CONF, NOW)
    assert k == kind
    if kind == "at":
        assert v.isoformat() == expect
    else:
        assert v == expect


@pytest.mark.parametrize("text", ["someday", "sat 25:00", "2026-13-40", ""])
def test_parse_when_refuses(text):
    with pytest.raises(SchedulerError):
        scheduler.parse_when(text, CONF, NOW)


# ---------- with a database ----------

def make_story(conn, topic="A day on Venus", channel="demo"):
    from studio import pipeline
    from studio.orchestrator import sync_channels
    sync_channels(conn, {channel: {"enabled": True}})
    sid = pipeline.add_story(conn, channel, topic)
    return conn.execute("select * from stories where id = %s", (sid,)).fetchone()


def booked(conn, topic, conf=CONF, now=NOW):
    s = make_story(conn, topic)
    row = scheduler.book(conn, s, conf, "stub", title=topic, now=now)
    return scheduler.get(conn, row["id"])


@needs_db
def test_book_takes_next_free_slot_and_logs_it(conn):
    a, b = booked(conn, "A day on Venus"), booked(conn, "Pluto has a heart")
    assert a["status"] == b["status"] == "scheduled"
    assert a["slot_at"].isoformat() == "2026-12-09T14:00:00+00:00"
    assert b["slot_at"].isoformat() == "2026-12-09T17:00:00+00:00"
    assert scheduler.book(conn, {"id": a["story_id"]}, CONF, "stub")["id"] == a["id"]     # same post again
    log = conn.execute("select by, action, before from changes order by id").fetchall()
    assert [(r["by"], r["action"], r["before"]) for r in log] == [("auto", "book", None)] * 2


@needs_db
def test_hold_for_me_books_without_a_time(conn):
    row = booked(conn, "Held one", conf=dict(CONF, auto=False))
    assert row["status"] == "ready" and row["slot_at"] is None


@needs_db
def test_move_to_a_day_takes_its_first_free_time(conn):
    a, b = booked(conn, "A day on Venus"), booked(conn, "Pluto has a heart")
    scheduler.move(conn, b, CONF, "sat 10:30", by="claude", now=NOW)
    res = scheduler.move(conn, scheduler.get(conn, a["id"]), CONF, "sat", by="claude", now=NOW)
    assert res["after"]["slot_at"] == "2026-12-12T14:00:00+00:00" and res["local"] == "Sat 12 Dec 14:00"
    ch = conn.execute("select by, action from changes where post_id = %s order by id desc", (a["id"],)).fetchone()
    assert ch == {"by": "claude", "action": "move"}


@needs_db
def test_move_to_a_taken_time_names_the_post_and_offers_free_ones(conn):
    a, b = booked(conn, "A day on Venus"), booked(conn, "Pluto has a heart")
    with pytest.raises(SchedulerError, match="taken by post") as e:
        scheduler.move(conn, a, CONF, "2026-12-09 17:00", now=NOW)
    assert e.value.candidates and "2026-12-10T10:30" in e.value.candidates[0]


@needs_db
def test_dry_run_changes_nothing(conn):
    a = booked(conn, "A day on Venus")
    res = scheduler.move(conn, a, CONF, "sat 10:30", dry_run=True, now=NOW)
    assert res["dry_run"] and scheduler.get(conn, a["id"])["slot_at"] == a["slot_at"]
    assert conn.execute("select count(*) as n from changes").fetchone()["n"] == 1    # only the booking


@needs_db
def test_unschedule_then_fill_then_undo(conn):
    a = booked(conn, "A day on Venus")
    res = scheduler.unschedule(conn, a, by="you")
    assert scheduler.get(conn, a["id"])["status"] == "ready"
    filled = scheduler.fill(conn, [scheduler.get(conn, a["id"])], {a["id"]: CONF}, now=NOW)
    assert filled["booked"][0]["after"]["slot_at"] == "2026-12-09T14:00:00+00:00"
    with pytest.raises(SchedulerError, match="changed again"):
        scheduler.undo(conn, res["change"])            # the fill came after it
    scheduler.undo(conn, filled["booked"][0]["change"])
    assert scheduler.get(conn, a["id"])["status"] == "ready"


@needs_db
def test_handed_post_cannot_change(conn):
    a = booked(conn, "A day on Venus")
    conn.execute("update posts set status = 'handed' where id = %s", (a["id"],))
    with pytest.raises(SchedulerError, match="already handed"):
        scheduler.move(conn, scheduler.get(conn, a["id"]), CONF, "next", now=NOW)


@needs_db
def test_resolve_by_id_story_and_words(conn):
    a, b = booked(conn, "A day on Venus"), booked(conn, "A day on Mars")
    assert scheduler.resolve(conn, f"#{a['id']}")["id"] == a["id"]
    assert scheduler.resolve(conn, f"story:{b['story_id']}")["id"] == b["id"]
    assert scheduler.resolve(conn, "venus")["id"] == a["id"]
    with pytest.raises(SchedulerError, match="2 posts match") as e:
        scheduler.resolve(conn, "a day")
    assert {c["id"] for c in e.value.candidates} == {a["id"], b["id"]}
    with pytest.raises(SchedulerError, match="no post matches"):
        scheduler.resolve(conn, "jupiter")


@needs_db
def test_series_episode_stays_after_the_previous_one(conn):
    from studio import pipeline
    root = make_story(conn, "Emu war")
    conn.execute("update stories set series_id = id, episode = 1 where id = %s", (root["id"],))
    ep2 = pipeline.add_story(conn, "demo", "Emu war 2", series_id=root["id"], episode=2)
    p1 = scheduler.book(conn, scheduler.get_story(conn, root["id"]), CONF, "stub", now=NOW)
    p2 = scheduler.book(conn, scheduler.get_story(conn, ep2), CONF, "stub", now=NOW)
    assert p2["slot_at"] > p1["slot_at"]
    with pytest.raises(SchedulerError, match="before episode 1"):
        scheduler.move(conn, scheduler.get(conn, p2["id"]), CONF, "2026-12-09 14:00", now=NOW)


# ---------- the publish job waits for the time ----------

# These tests run on the real clock. A lead longer than the handoff keeps the booked slot far enough
# ahead that the publish job always waits, even just before one of PUBLISH's slots.
WAITING = {"handoff_minutes": 10, "lead_minutes": 30}

@needs_db
def test_publish_job_waits_and_a_move_wakes_it(conn, tmp_path):
    from studio.worker import drive_story, run_worker
    channels = channel_with_publish(tmp_path, **WAITING)
    pub = StubPublisher()
    prov = prov_with(tmp_path, pub)
    story = drive_story(conn, SETTINGS, channels, "demo", "x", providers=prov)
    assert story["status"] == "active" and pub.calls == []        # booked, waiting for its time
    post = conn.execute("select * from posts").fetchone()
    job = conn.execute("select * from jobs where stage = 'publish'").fetchone()
    assert post["status"] == "scheduled" and job["run_after"] == post["slot_at"] - timedelta(minutes=10)
    assert "booked for" in job["last_error"]

    scheduler.post_now(conn, scheduler.get(conn, post["id"]), by="claude")
    assert conn.execute("select run_after from jobs where id = %s", (job["id"],)).fetchone()["run_after"] \
        <= datetime.now(timezone.utc)
    run_worker("publish", once=True, settings=SETTINGS, channels=channels, conn=conn, providers=prov)
    post = conn.execute("select * from posts").fetchone()
    assert len(pub.calls) == 1 and post["status"] == "handed" and post["ref"]
    assert conn.execute("select status from stories").fetchone()["status"] == "done"


@needs_db
def test_booked_story_does_not_block_the_next_one(conn, tmp_path):
    from studio.orchestrator import _fill
    from studio.worker import drive_story
    channels = channel_with_publish(tmp_path, **WAITING)
    drive_story(conn, SETTINGS, channels, "demo", "x", providers=prov_with(tmp_path, StubPublisher()))
    ch = channels["demo"]
    assert _fill(conn, ch, ch, None, SETTINGS, channels)            # a new story starts


@needs_db
def test_missed_time_is_rebooked(conn, tmp_path):
    from studio.worker import drive_story, run_worker
    channels = channel_with_publish(tmp_path, **WAITING)
    pub = StubPublisher()
    prov = prov_with(tmp_path, pub)
    drive_story(conn, SETTINGS, channels, "demo", "x", providers=prov)
    old = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(hours=5)
    conn.execute("update posts set slot_at = %s", (old,))
    conn.execute("update jobs set run_after = now() where stage = 'publish'")
    run_worker("publish", once=True, settings=SETTINGS, channels=channels, conn=conn, providers=prov)
    post = conn.execute("select * from posts").fetchone()
    assert pub.calls == [] and post["status"] == "scheduled" and post["slot_at"] > old
    assert conn.execute("select by, action from changes order by id desc").fetchone() == {"by": "auto", "action": "move"}



# ---------- the `post` commands ----------

@pytest.fixture
def repo(tmp_path, monkeypatch, conn):  # noqa: F811
    from tests.test_cli import write_settings
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STUDIO_CONFIG", str(write_settings(tmp_path, URL)))
    return tmp_path


def cli_booked(conn, capsys, *topics):
    from studio import config
    from tests.test_cli import run
    rc, data, _ = run(capsys, "channel", "create", "space", "--niche", "space facts", "--audience", "teens",
                      "--json")
    assert rc == 0, data
    settings = config.load_settings("studio.yaml")
    channels = config.load_channels(settings)
    from studio import pipeline
    from studio.orchestrator import sync_channels
    sync_channels(conn, channels)
    conf = pipeline.story_channel(channels, {"channel": "space"})["publish"]
    out = []
    for t in topics:
        sid = pipeline.add_story(conn, "space", t)
        out.append(scheduler.book(conn, scheduler.get_story(conn, sid), conf, "none", title=t))
    return out


@needs_db
def test_post_commands_round_trip(repo, conn, capsys):
    from tests.test_cli import run
    a, b = cli_booked(conn, capsys, "A day on Venus", "A day on Mars")
    rc, data, _ = run(capsys, "post", "list", "--free", "--json")
    assert rc == 0 and [p["id"] for p in data["posts"]] == [a["id"], b["id"]] and data["free"]

    rc, data, _ = run(capsys, "post", "move", "a day", "--to", "next", "--json")
    assert rc == 1 and data["error"] == "2 posts match 'a day'" and len(data["candidates"]) == 2

    free = scheduler.free_slots(conn, "space", {"timezone": "UTC", "slots": ["10:30", "14:00", "17:00"],
                                                "days_ahead": 7, "lead_minutes": 15})[-1]
    when = free.strftime("%Y-%m-%d %H:%M")
    rc, data, _ = run(capsys, "post", "move", "venus", "--to", when, "--by", "claude", "--dry-run", "--json")
    assert rc == 0 and data["dry_run"] and "change" not in data
    rc, data, _ = run(capsys, "post", "move", "venus", "--to", when, "--by", "claude", "--json")
    assert rc == 0 and data["after"]["slot_at"] == free.isoformat()
    change = data["change"]

    rc, data, _ = run(capsys, "post", "changes", "--json")
    assert data["changes"][0]["by"] == "claude" and data["changes"][0]["action"] == "move"
    rc, data, _ = run(capsys, "post", "undo", str(change), "--json")
    assert rc == 0 and data["after"]["slot_at"] == a["slot_at"].isoformat()

    rc, data, _ = run(capsys, "post", "now", f"#{b['id']}", "--json")
    assert rc == 1 and "--yes" in data["hint"]
    rc, data, _ = run(capsys, "post", "unschedule", f"{b['id']}", "--json")
    assert rc == 0 and data["after"] == {"status": "ready", "slot_at": None}
    rc, data, _ = run(capsys, "post", "fill", "--json")
    assert rc == 0 and len(data["booked"]) == 1
    rc, data, _ = run(capsys, "post", "show", f"story:{b['story_id']}", "--json")
    assert rc == 0 and [h["action"] for h in data["post"]["history"]] == ["book", "unschedule", "book"]


# ---------- post add: a finished video that never got a post (owner note 2026-12-06) ----------

PUB_SETTINGS = {**SETTINGS, "publish": {"provider": "stub"}}


def _finished(conn, tmp_path, *, preview=False, publisher=None):
    from studio.worker import drive_story
    channels = channel_with_publish(tmp_path, handoff_minutes=10)
    prov = prov_with(tmp_path, publisher)
    story = drive_story(conn, SETTINGS, channels, "demo", "x", providers=prov,
                        publish=not preview, preview_seconds=1 if preview else None)
    assert story["status"] == "done" and conn.execute("select count(*) as n from posts").fetchone()["n"] == 0
    return story, channels, prov


@needs_db
@pytest.mark.parametrize("preview", [True, False])
def test_post_add_books_an_unposted_video_and_it_goes_out(conn, tmp_path, preview):
    from studio.cli_posts import add_post
    from studio.worker import run_worker
    story, channels, prov = _finished(conn, tmp_path, preview=preview)   # a look test / made with no publisher
    if not preview:
        assert conn.execute("select meta from artifacts where kind = 'publish'").fetchone()["meta"]["posted"] is False
    with pytest.raises(SchedulerError, match="has no post yet") as e:
        scheduler.resolve(conn, f"story:{story['id']}")
    assert f"post add {story['id']}" in e.value.hint

    dry = add_post(conn, PUB_SETTINGS, channels, str(story["id"]), "now", by="claude", dry_run=True)
    assert dry["dry_run"] and conn.execute("select count(*) as n from posts").fetchone()["n"] == 0

    res = add_post(conn, PUB_SETTINGS, channels, f"story:{story['id']}", "now", by="claude")
    assert res["post"] and res["stage"] == "publish" and res["was_preview"] is preview
    s = scheduler.get_story(conn, story["id"])
    assert s["status"] == "active" and not s["meta"].get("preview") and bool(s["meta"].get("was_preview")) is preview
    assert conn.execute("select count(*) as n from artifacts where kind = 'publish'").fetchone()["n"] == 0
    ch = conn.execute("select by, action, before from changes").fetchone()
    assert ch == {"by": "claude", "action": "book", "before": None}

    pub = prov["publisher"] = StubPublisher()
    run_worker("publish", once=True, settings=SETTINGS, channels=channels, conn=conn, providers=prov)
    post = conn.execute("select * from posts").fetchone()
    assert len(pub.calls) == 1 and post["status"] == "handed" and post["provider"] == "stub"
    assert scheduler.get_story(conn, story["id"])["status"] == "done"

    with pytest.raises(SchedulerError, match="already has post"):
        add_post(conn, PUB_SETTINGS, channels, str(story["id"]), "next")


@needs_db
def test_post_add_takes_the_next_free_time(conn, tmp_path):
    from studio.cli_posts import add_post
    story, channels, _ = _finished(conn, tmp_path, preview=True)
    res = add_post(conn, PUB_SETTINGS, channels, str(story["id"]))
    post = scheduler.get(conn, res["post"])
    assert post["status"] == "scheduled" and post["slot_at"] > datetime.now(timezone.utc)
    assert any("look test" in w for w in res["warnings"])


@needs_db
def test_post_add_refuses_clearly(conn, tmp_path):
    from studio.cli_common import CliError
    from studio.cli_posts import add_post
    story, channels, _ = _finished(conn, tmp_path, preview=True)
    with pytest.raises(CliError, match="publishing is off"):
        add_post(conn, {**SETTINGS, "publish": {"provider": "none"}}, channels, str(story["id"]), "now")
    with pytest.raises(CliError, match="no story 999"):
        add_post(conn, PUB_SETTINGS, channels, "999", "now")
    no_plats = {**channels, "demo": {**channels["demo"], "publish": {**channels["demo"]["publish"], "platforms": []}}}
    with pytest.raises(SchedulerError, match="posts nowhere"):
        add_post(conn, PUB_SETTINGS, no_plats, str(story["id"]), "now")
    conn.execute("update stories set status = 'active' where id = %s", (story["id"],))
    with pytest.raises(SchedulerError, match="still being made"):
        add_post(conn, PUB_SETTINGS, channels, str(story["id"]), "now")
    assert conn.execute("select count(*) as n from posts").fetchone()["n"] == 0


@needs_db
def test_post_add_cli_needs_yes_for_now(repo, conn, capsys):
    from tests.test_cli import run
    rc, data, _ = run(capsys, "post", "add", "story:1", "--to", "now", "--json")
    assert rc == 1 and "--yes" in data["hint"]
    rc, data, _ = run(capsys, "post", "add", "1", "--json")
    assert rc == 1 and data["error"] in ("no story 1", "publishing is off (PUBLISH_PROVIDER=none), so nothing can post it")
