"""Publish stage, slots, deferral and budgets against a real Postgres (TEST_DATABASE_URL)."""
from datetime import datetime, timedelta, timezone

import pytest

from studio.contracts import ProviderError, PublishResult
from tests.test_queue import SETTINGS, URL, conn, make_channel, providers  # noqa: F401 - fixtures

pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")

# handoff_minutes: hand every booked post to the publisher at once (these tests are about publishing;
# tests/test_scheduler.py covers waiting for the time)
# lead_minutes: more than a minute, or a slot booked just before its time is moved to now + 1 minute
PUBLISH = {"timezone": "UTC", "slots": ["00:00", "06:00", "12:00", "18:00"], "days_ahead": 2,
           "lead_minutes": 5, "handoff_minutes": 10 ** 6, "platforms": [{"platform": "youtube"}]}


class StubPublisher:
    def __init__(self, fail=None):
        self.calls, self.fail = [], list(fail or [])

    def publish(self, req):
        self.calls.append(req)
        if self.fail:
            raise self.fail.pop(0)
        return PublishResult(ref=f"post-{req.story_id}", detail={"n": len(self.calls)})


def channel_with_publish(tmp_path, **pub):
    channels = make_channel(tmp_path)
    ch = channels["demo"]
    ch["pipeline"].append({"stage": "publish", "role": "publish"})
    ch["publish"] = dict(PUBLISH, **pub)
    return channels


def prov_with(tmp_path, publisher, reviews=(True,)):
    p = providers(tmp_path, list(reviews))
    p["publisher"] = publisher
    return p


def test_story_goes_render_to_publish(conn, tmp_path):
    from studio.worker import drive_story
    sent = []
    prov = prov_with(tmp_path, StubPublisher())
    prov["notify"] = lambda event, text, video=None: sent.append((event, video is not None))
    story = drive_story(conn, SETTINGS, channel_with_publish(tmp_path), "demo", "x", providers=prov)
    assert story["status"] == "done", story
    post = conn.execute("select * from posts").fetchone()
    assert post["ref"] == f"post-{story['id']}" and post["slot_at"] > datetime.now(timezone.utc)
    req = prov["publisher"].calls[0]
    assert req.caption.startswith("cap") and req.video.name == "final.mp4" and req.when == post["slot_at"]
    art = conn.execute("select meta from artifacts where kind = 'publish'").fetchone()
    assert art["meta"]["posted"] is True and art["meta"]["ref"] == post["ref"]
    assert sent == [("produced", True), ("uploaded", False)]


def test_no_publisher_records_not_posted(conn, tmp_path):
    from studio.worker import drive_story
    story = drive_story(conn, SETTINGS, channel_with_publish(tmp_path), "demo", "x",
                        providers=prov_with(tmp_path, None))
    assert story["status"] == "done"
    art = conn.execute("select meta from artifacts where kind = 'publish'").fetchone()
    assert art["meta"] == {"posted": False, "reason": "no publisher configured"}
    assert conn.execute("select count(*) as n from posts").fetchone()["n"] == 0


def test_no_connected_account_holds_and_warns_once(conn, tmp_path):
    """direct with no account for the channel: the video is held (not failed, not "done"), the owner
    gets one ⚠️ problem message, and it posts once an account is connected."""
    from studio.worker import drive_story, run_worker
    pub = StubPublisher()
    pub.has_target = lambda c, channel, platforms: False
    prov = prov_with(tmp_path, pub)
    sent = []
    prov["notify"] = lambda event, text, video=None: sent.append((event, text))
    channels = channel_with_publish(tmp_path)
    story = drive_story(conn, SETTINGS, channels, "demo", "x", providers=prov)
    assert story["status"] == "active" and not pub.calls
    job = conn.execute("select * from jobs where story_id = %s and stage = 'publish'", (story["id"],)).fetchone()
    assert job["status"] == "queued" and job["run_after"] > datetime.now(timezone.utc)
    assert conn.execute("select count(*) as n from posts").fetchone()["n"] == 0
    problems = [t for e, t in sent if e == "problem"]
    assert len(problems) == 1 and "account connect" in problems[0]

    def look_again():
        conn.execute("update jobs set run_after = now() where id = %s", (job["id"],))
        run_worker("publish", once=True, settings=SETTINGS, channels=channels, conn=conn, providers=prov,
                   worker_id="t")

    look_again()                                   # still unconnected: held, no second warning
    assert len([e for e, _ in sent if e == "problem"]) == 1 and not pub.calls
    # a held story is not in flight, so the channel keeps making videos
    from studio import pipeline
    from studio.orchestrator import BOOKED
    in_flight = conn.execute(f"select count(*) as n from stories where {pipeline.COUNTED} and status = 'active'"
                             f"{BOOKED}", ("demo", None)).fetchone()["n"]
    assert in_flight == 0
    # a second video on the same unconnected channel: held too, but no second message
    other = drive_story(conn, SETTINGS, channels, "demo", "y", providers=prov)
    assert other["status"] == "active" and len([e for e, _ in sent if e == "problem"]) == 1
    conn.execute("update jobs set run_after = now() + interval '1 day' where story_id = %s", (other["id"],))
    pub.has_target = lambda c, channel, platforms: True
    look_again()                                   # connected: the held video goes out
    assert pub.calls and conn.execute("select count(*) as n from posts").fetchone()["n"] == 1


def test_two_stories_take_different_slots(conn, tmp_path):
    from studio.worker import drive_story
    channels = channel_with_publish(tmp_path)
    prov = prov_with(tmp_path, StubPublisher(), reviews=(True, True))
    a = drive_story(conn, SETTINGS, channels, "demo", "a", providers=prov)
    b = drive_story(conn, SETTINGS, channels, "demo", "b", providers=prov)
    rows = conn.execute("select story_id, slot_at from posts order by slot_at").fetchall()
    assert [r["story_id"] for r in rows] == [a["id"], b["id"]]
    assert rows[1]["slot_at"] - rows[0]["slot_at"] == timedelta(hours=6)


def test_slot_race_unique(conn, tmp_path):
    from studio import pipeline
    from studio.orchestrator import sync_channels
    sync_channels(conn, {"demo": {"enabled": True}})
    s1, s2 = pipeline.add_story(conn, "demo", "a"), pipeline.add_story(conn, "demo", "b")
    slot = datetime.now(timezone.utc) + timedelta(hours=1)
    q = ("insert into posts (story_id, channel, slot_at, provider) values (%s, 'demo', %s, 'x')"
         " on conflict do nothing returning id")
    assert conn.execute(q, (s1, slot)).fetchone() is not None
    assert conn.execute(q, (s2, slot)).fetchone() is None


def test_retried_publish_posts_once(conn, tmp_path):
    from studio.worker import drive_story
    pub = StubPublisher(fail=[ProviderError("publisher 503")])
    channels = channel_with_publish(tmp_path)
    prov = prov_with(tmp_path, pub)
    story = drive_story(conn, SETTINGS, channels, "demo", "x", providers=prov)
    assert story["status"] == "active"                     # publish job waits out its backoff
    job = conn.execute("select * from jobs where stage = 'publish'").fetchone()
    assert job["status"] == "queued" and job["max_attempts"] == 8
    slot = conn.execute("select slot_at, ref from posts").fetchone()
    assert slot["ref"] is None                             # slot kept for the retry
    conn.execute("update jobs set run_after = now() where id = %s", (job["id"],))
    from studio.worker import run_worker
    run_worker("publish", once=True, settings=SETTINGS, channels=channels, conn=conn, providers=prov)
    run_worker("publish", once=True, settings=SETTINGS, channels=channels, conn=conn, providers=prov)
    assert len(pub.calls) == 2 and pub.calls[1].when == slot["slot_at"]
    assert conn.execute("select status from stories").fetchone()["status"] == "done"


def test_non_retryable_publish_frees_slot(conn, tmp_path):
    from studio.worker import drive_story
    pub = StubPublisher(fail=[ProviderError("no tiktok account", retryable=False)])
    story = drive_story(conn, SETTINGS, channel_with_publish(tmp_path), "demo", "x",
                        providers=prov_with(tmp_path, pub))
    assert story["status"] == "failed" and "no tiktok" in story["note"]
    assert conn.execute("select count(*) as n from posts").fetchone()["n"] == 0


def test_full_slots_defer_without_using_attempts(conn, tmp_path):
    from studio.worker import drive_story
    # one slot in the one-day window, hours past the lead whatever the time of day
    slot = f"{datetime.now(timezone.utc) + timedelta(hours=3):%H:%M}"
    channels = channel_with_publish(tmp_path, slots=[slot], days_ahead=1)
    prov = prov_with(tmp_path, StubPublisher(), reviews=(True, True))
    a = drive_story(conn, SETTINGS, channels, "demo", "a", providers=prov)
    b = drive_story(conn, SETTINGS, channels, "demo", "b", providers=prov)
    assert [r["story_id"] for r in conn.execute("select story_id from posts")] == [a["id"]]   # a took it
    assert b["status"] == "active"
    job = conn.execute("select * from jobs where story_id = %s and stage = 'publish'", (b["id"],)).fetchone()
    assert job["status"] == "queued" and job["attempts"] == 0 and job["run_after"] > datetime.now(timezone.utc)
    assert "no free slot" in job["last_error"]


def test_channel_budget_defers_llm_jobs(conn, tmp_path):
    from studio import orchestrator, pipeline
    channels = make_channel(tmp_path)
    channels["demo"]["budget"] = {"daily_usd": 1.0}
    settings = dict(SETTINGS, limits={})
    orchestrator.tick(conn, settings, channels)
    story = conn.execute("select id from stories").fetchone()["id"]
    conn.execute("insert into costs (story_id, provider, usd) values (%s, 'x', 2)", (story,))
    assert "channel demo" in pipeline.over_budget(conn, settings, channels["demo"])
    assert pipeline.over_budget(conn, settings) is None
    from studio.worker import run_worker
    job = conn.execute("select id from jobs").fetchone()["id"]
    assert run_worker("llm", once=True, settings=settings, channels=channels, conn=conn,
                      providers=providers(tmp_path, [])) is True
    row = conn.execute("select status, attempts, run_after > now() + interval '1 minute' as later"
                       " from jobs where id = %s", (job,)).fetchone()
    assert row == {"status": "queued", "attempts": 0, "later": True}
    assert conn.execute("select count(*) as n from costs").fetchone()["n"] == 1   # no LLM call made
