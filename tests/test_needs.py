"""What needs you (studio/needs.py), the review gate and the story commands behind its buttons
(studio/cli_floor.py). Needs TEST_DATABASE_URL."""
from datetime import datetime, timedelta, timezone

import pytest
from psycopg.types.json import Jsonb

from studio import cli_floor, needs
from studio.cli_common import CliError
from tests.test_dashboard import add_art, add_channel, add_job, add_story, add_video, make_channel
from tests.test_publish_flow import StubPublisher, channel_with_publish, prov_with
from tests.test_queue import SETTINGS, URL, conn  # noqa: F401 - fixture

pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


@pytest.fixture
def db(conn, tmp_path):  # noqa: F811
    add_channel(conn)
    return conn


def kinds(items):
    return [n["kind"] for n in items]


def test_nothing_needs_you(db, tmp_path):
    chans = {"demo": make_channel(tmp_path, topics=[f"t{i}" for i in range(10)])}
    assert needs.needs(db, {}, chans) == []


def test_held_for_review_then_approved(db, tmp_path):
    ch = make_channel(tmp_path, review={"human": True, "max_rounds": 2})
    sid = add_story(db, "Why octopuses have three hearts")
    add_video(db, sid)
    items = needs.needs(db, {}, {"demo": ch})
    held = [n for n in items if n["kind"] == "review"]
    assert len(held) == 1 and held[0]["story_id"] == sid and "Demo" in held[0]["what"]
    assert [a["command"] for a in held[0]["actions"]][0] == f"./studio.sh story approve {sid}"
    add_job(db, sid, "publish", role="publish", run_after=datetime.now(timezone.utc) + timedelta(days=1))
    assert cli_floor.approve(db, {"demo": ch}, sid)["approved"] is True
    assert "review" not in kinds(needs.needs(db, {}, {"demo": ch}))
    job = db.execute("select run_after from jobs where story_id = %s", (sid,)).fetchone()
    assert job["run_after"] <= datetime.now(timezone.utc)        # the publish job looks again now


def test_failed_story_retry_and_stop(db, tmp_path):
    chans = {"demo": make_channel(tmp_path, topics=[f"t{i}" for i in range(10)])}
    sid = add_story(db, "The coldest place we know", status="failed", stage="render", note="skill stopped")
    add_job(db, sid, "render", role="render", status="failed", attempts=2)
    item = next(n for n in needs.needs(db, {}, chans) if n["kind"] == "story_failed")
    assert item["title"] == "Render failed twice" and "skill stopped" in item["what"]
    assert item["actions"][0]["command"] == f"./studio.sh story retry {sid}"
    db.execute("insert into costs (story_id, provider, usd) values (%s, 'fake', 0.42)", (sid,))
    res = cli_floor.stop(db, sid, dry_run=True)
    assert res["spent_usd"] == 0.42 and res["dry_run"]
    res = cli_floor.stop(db, sid)
    assert res["spent_usd"] == 0.42
    assert needs.needs(db, {}, chans) == []                       # stopped: not a need any more
    with pytest.raises(CliError, match="stopped"):
        cli_floor.retry(db, chans, {}, sid)


def test_stop_frees_a_booked_time(db, tmp_path):
    sid = add_story(db, "Pluto has a heart")
    add_video(db, sid)
    slot = datetime.now(timezone.utc) + timedelta(days=1)
    db.execute("insert into posts (story_id, channel, slot_at, provider, status) values (%s, 'demo', %s, 'x', 'scheduled')",
               (sid, slot))
    res = cli_floor.stop(db, sid)
    assert res["freed_post"] and db.execute("select count(*) as n from posts").fetchone()["n"] == 0
    st = db.execute("select status, meta from stories where id = %s", (sid,)).fetchone()
    assert st["status"] == "failed" and st["meta"]["stopped"] is True


def test_spend_claude_and_ideas(db, tmp_path):
    chans = {"demo": make_channel(tmp_path, topics=["only one"], budget={"daily_usd": 0.5})}
    sid = add_story(db, "x", status="done")
    db.execute("insert into costs (story_id, provider, usd) values (%s, 'fake', 1.0)", (sid,))
    add_job(db, add_story(db, "y"), "script", attempts=1, last_error="claude -p failed: You've hit your limit")
    items = needs.needs(db, {"limits": {"daily_budget_usd": 1}}, chans)
    assert kinds(items).count("spend_limit") == 2
    assert "claude_limit" in kinds(items) and "ideas_low" in kinds(items)
    raise_ = next(n for n in items if n["kind"] == "spend_limit" and n["channel"] == "demo")["actions"][0]
    assert raise_["template"] == "./studio.sh budget set --daily {value} --channel demo"
    # "Wait for tomorrow" hides it until tomorrow
    cli_floor.dismiss(db, next(n for n in items if n["kind"] == "claude_limit")["key"])
    assert "claude_limit" not in kinds(needs.needs(db, {"limits": {"daily_budget_usd": 1}}, chans))


def test_season_plan_waits_for_approval(db, tmp_path):
    from studio import bible
    ch = make_channel(tmp_path, series={"bible": True})
    bible.save(ch, 3, {"title": "Hoaxes", "arcs": [{"title": "a", "episodes": [{"title": "e1"}, {"title": "e2"}]}]})
    item = next(n for n in needs.needs(db, {}, {"demo": ch}) if n["kind"] == "season_plan")
    assert item["title"] == "Season 3 plan is ready" and "2 episodes" in item["what"]
    assert item["actions"][1]["command"] == "./studio.sh season approve demo 3"


def test_redo_remakes_from_the_script_with_notes(db, tmp_path):
    ch = make_channel(tmp_path)
    ch["pipeline"] = [{"stage": s, "role": r} for s, r in
                      (("script", "llm"), ("review", "llm"), ("voice", "tts"), ("render", "render"))]
    sid = add_story(db, "z")
    for k in ("script", "review", "voice"):
        add_art(db, sid, k, [f"{k}.json"])
    add_video(db, sid)
    res = cli_floor.redo(db, {"demo": ch}, {}, sid, "shorter hook")
    assert res["from"] == "script" and res["next"] == "script"
    assert db.execute("select count(*) as n from artifacts where story_id = %s", (sid,)).fetchone()["n"] == 0
    meta = db.execute("select meta from stories where id = %s", (sid,)).fetchone()["meta"]
    assert meta["redo_notes"] == ["shorter hook"]
    assert db.execute("select stage from jobs where story_id = %s and status = 'queued'", (sid,)).fetchone()["stage"] == "script"


def test_review_gate_holds_until_approved(conn, tmp_path):  # noqa: F811
    from studio.worker import drive_story
    channels = channel_with_publish(tmp_path)
    channels["demo"]["review"] = {"human": True}
    prov = prov_with(tmp_path, StubPublisher())
    story = drive_story(conn, SETTINGS, channels, "demo", "x", providers=prov)
    assert story["status"] == "active"                            # finished, but waits for a person
    assert conn.execute("select count(*) as n from posts").fetchone()["n"] == 0
    job = conn.execute("select last_error from jobs where story_id = %s and status = 'queued'", (story["id"],)).fetchone()
    assert "held for your review" in job["last_error"]
    assert "review" in kinds(needs.needs(conn, {}, channels))
    cli_floor.approve(conn, channels, story["id"])
    from studio.worker import run_worker
    run_worker("publish", once=True, settings=SETTINGS, channels=channels, conn=conn, providers=prov, worker_id="t")
    post = conn.execute("select * from posts where story_id = %s", (story["id"],)).fetchone()
    assert post is not None and post["status"] in ("scheduled", "handed")


def test_redo_notes_reach_the_writer(conn, tmp_path):  # noqa: F811
    from types import SimpleNamespace

    from studio import stages
    ctx = SimpleNamespace(channel={"pipeline": [{"stage": "script"}]}, stage={"stage": "script"},
                          story={"meta": {"redo_notes": ["say the number early"]}}, load_artifact=lambda k: None)
    assert stages._gate_notes(ctx, "script") == ["say the number early"]
    ctx.stage = {"stage": "review"}
    assert stages._gate_notes(ctx, "review") == []


def test_story_source_column(db):
    sid = add_story(db, "mine")
    db.execute("update stories set source = 'user', meta = %s where id = %s", (Jsonb({}), sid))
    assert db.execute("select source from stories where id = %s", (sid,)).fetchone()["source"] == "user"
