"""Dashboard: the status buckets, the Postiz status cache and the read-only HTTP server.
Bucket and server tests need Postgres (TEST_DATABASE_URL); the Postiz cache tests do not."""
import http.client
import json
import threading
from datetime import datetime, timedelta, timezone
from http.server import ThreadingHTTPServer

import httpx
import psycopg
import pytest
from psycopg.types.json import Jsonb

from studio.dashboard import status
from studio.dashboard.postiz import PostizStatus
from studio.providers.storage_local import LocalStorage
from tests.test_queue import URL, conn  # noqa: F401 - fixture

needs_db = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
PIPELINE = [{"stage": s} for s in ("script", "review", "voice", "render", "publish")]


# ---------- helpers ----------

class FakePostiz:
    def __init__(self, posts=None, ok=True, enabled=True):
        self.posts, self.ok, self.enabled, self.calls = posts or {}, ok, enabled, []

    def snapshot(self, start, end):
        self.calls.append((start, end))
        return {"enabled": self.enabled, "ok": self.ok, "checked_at": None,
                "error": None if self.ok else "down", "posts": self.posts}


def make_channel(tmp_path, slug="demo", topics=("A", "B", "C", "D"), enabled=True, **extra):
    folder = tmp_path / "channels" / slug
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "topics.txt").write_text("# ideas\n" + "\n".join(topics) + "\n")
    ch = {"slug": slug, "name": slug.title(), "enabled": enabled, "dir": str(folder),
          "topics_file": "topics.txt", "pipeline": PIPELINE, "stories_in_flight": 1,
          "max_per_day": 1, "review": {"max_rounds": 3}}
    ch.update(extra)
    return ch


def add_channel(conn, slug="demo", enabled=True):
    conn.execute("insert into channels (slug, enabled) values (%s, %s) on conflict do nothing", (slug, enabled))


def add_story(conn, topic, status="active", stage=None, meta=None, channel="demo", note=None,
              updated=None):
    return conn.execute(
        "insert into stories (channel, topic, status, stage, meta, note, updated_at)"
        " values (%s, %s, %s, %s, %s, %s, coalesce(%s, now())) returning id",
        (channel, topic, status, stage, Jsonb(meta or {}), note, updated)).fetchone()["id"]


def add_art(conn, sid, kind, files, version=1, meta=None):
    conn.execute("insert into artifacts (story_id, kind, key_prefix, files, meta, version)"
                 " values (%s, %s, %s, %s, %s, %s)",
                 (sid, kind, f"stories/{sid}/{kind}/{version}/", Jsonb(files), Jsonb(meta or {}), version))


def add_video(conn, sid):
    add_art(conn, sid, "video", ["final.mp4", "cover.jpg"], meta={"seconds": 30})


def add_post(conn, sid, slot, ref, plats=("instagram",), posted_at=None, channel="demo"):
    integs = [{"platform": p, "id": f"i-{p}", "name": f"{p} account"} for p in plats]
    conn.execute("insert into posts (story_id, channel, slot_at, provider, ref, detail, posted_at)"
                 " values (%s, %s, %s, 'postiz', %s, %s, %s)",
                 (sid, channel, slot, ref, Jsonb({"integrations": integs}), posted_at))


def add_job(conn, sid, stage, role="llm", status="queued", attempts=0, last_error=None, run_after=None,
            locked=False):
    conn.execute("insert into jobs (story_id, stage, role, status, attempts, last_error, run_after, locked_at)"
                 " values (%s, %s, %s, %s, %s, %s, coalesce(%s, now()), %s)",
                 (sid, stage, role, status, attempts, last_error, run_after,
                  datetime.now(timezone.utc) if locked else None))


def run_overview(conn, tmp_path, channels, postiz=None, settings=None, now=None):
    scripts = status.Scripts(LocalStorage(tmp_path / "data"))
    return status.overview(conn, settings or {"limits": {}}, channels, scripts, postiz or FakePostiz(),
                           now=now or datetime.now(timezone.utc))


def ids(items, kind=None):
    return [i["id"] for i in items if kind is None or i.get("kind") == kind]


@pytest.fixture
def db(conn, tmp_path):  # noqa: F811
    add_channel(conn)
    (tmp_path / "data").mkdir(exist_ok=True)
    return conn


NOW = lambda: datetime.now(timezone.utc)  # noqa: E731


# ---------- buckets ----------

@needs_db
def test_production_stage_and_job_states(db, tmp_path):
    ch = {"demo": make_channel(tmp_path)}
    running = add_story(db, "A", stage="voice")
    add_job(db, running, "voice", role="tts", status="running", locked=True)
    queued = add_story(db, "B", stage="script")
    add_job(db, queued, "script")
    waiting = add_story(db, "C", stage="render")
    add_job(db, waiting, "render", role="render", last_error="waiting: budget reached")
    retrying = add_story(db, "D", stage="review")
    add_job(db, retrying, "review", attempts=1, last_error="Traceback\nProviderError: timeout")
    add_art(db, retrying, "review", ["review.json"], version=1)

    out = run_overview(db, tmp_path, ch)
    prod = {p["id"]: p for p in out["production"]}
    assert set(prod) == {running, queued, waiting, retrying}
    assert prod[running]["stage"] == "voice" and prod[running]["stage_index"] == 2
    assert prod[running]["stages"] == ["script", "review", "voice", "render", "publish"]
    assert prod[running]["job"]["status"] == "running" and prod[running]["job"]["since"]
    assert prod[queued]["job"]["status"] == "queued" and prod[queued]["stage_index"] == 0
    assert prod[waiting]["job"]["status"] == "waiting" and prod[waiting]["job"]["reason"] == "budget reached"
    assert prod[retrying]["job"]["status"] == "retrying"
    assert prod[retrying]["job"]["reason"] == "ProviderError: timeout"
    assert prod[retrying]["review_round"] == 2 and prod[retrying]["review_max"] == 3
    assert not out["ready"] and not out["scheduled"] and not out["live"]


@needs_db
def test_ready_and_not_posted(db, tmp_path):
    ch = {"demo": make_channel(tmp_path)}
    ready = add_story(db, "A", stage="publish")
    add_video(db, ready)
    add_job(db, ready, "publish", role="publish")
    done = add_story(db, "B", status="done")
    add_video(db, done)

    out = run_overview(db, tmp_path, ch)
    got = {r["id"]: r for r in out["ready"]}
    assert set(got) == {ready, done}
    assert got[ready]["waiting"] == "Taking the next free slot" and got[ready]["slot_at"] is None
    assert got[ready]["cover"] == f"/media/{ready}/cover.jpg"
    assert got[done]["waiting"].startswith("Not posted") and "PUBLISH_PROVIDER=none" in got[done]["waiting"]
    assert not out["production"]


@needs_db
def test_scheduled_live_failed_late(db, tmp_path):
    ch = {"demo": make_channel(tmp_path)}
    now = NOW()
    sched = add_story(db, "A", status="done")
    add_video(db, sched)
    add_post(db, sched, now + timedelta(hours=2), "p1")
    live = add_story(db, "B", status="done")
    add_video(db, live)
    add_post(db, live, now - timedelta(hours=1), "p2")
    failed = add_story(db, "C", status="done")
    add_video(db, failed)
    add_post(db, failed, now - timedelta(hours=2), "p3")
    late = add_story(db, "D", status="done")
    add_video(db, late)
    add_post(db, late, now - timedelta(minutes=30), "p4")
    postiz = FakePostiz({"p1": {"state": "queued"},
                         "p2": {"state": "published", "url": "https://ig/p2", "platform": "instagram"},
                         "p3": {"state": "failed", "error": "token expired"},
                         "p4": {"state": "queued"}})

    out = run_overview(db, tmp_path, ch, postiz=postiz, now=now)
    assert ids(out["scheduled"]) == [late, sched]            # sorted by slot
    assert ids(out["live"]) == [live]
    assert out["live"][0]["platforms"][0]["url"] == "https://ig/p2"
    assert out["live"][0]["platforms"][0]["label"] == "IG"
    assert ids(out["attention"], "post_failed") == [failed]
    assert out["attention"][ids(out["attention"]).index(failed)]["reason"] == "token expired"
    assert failed not in ids(out["live"]) and failed not in ids(out["scheduled"])
    assert ids(out["attention"], "post_late") == [late]
    start, end = postiz.calls[0]
    assert start < end and start <= now - timedelta(hours=2) and end >= now + timedelta(hours=2)


@needs_db
def test_postiz_down_slot_passed_is_live(db, tmp_path):
    ch = {"demo": make_channel(tmp_path)}
    now = NOW()
    passed = add_story(db, "A", status="done")
    add_post(db, passed, now - timedelta(hours=1), "p1")
    ahead = add_story(db, "B", status="done")
    add_post(db, ahead, now + timedelta(hours=1), "p2")
    out = run_overview(db, tmp_path, ch, postiz=FakePostiz(ok=False), now=now)
    assert ids(out["live"]) == [passed] and ids(out["scheduled"]) == [ahead]
    assert out["live"][0]["platforms"][0]["state"] == "unknown"
    assert not [a for a in out["attention"] if a["id"]]
    assert {"name": "Postiz", "state": "down", "note": "status unavailable"} in out["services"]


@needs_db
def test_postiz_missing_only_when_checked_after_scheduling(db, tmp_path):
    ch = {"demo": make_channel(tmp_path)}
    now = NOW()
    old = add_story(db, "A", status="done")
    add_post(db, old, now + timedelta(hours=1), "gone", posted_at=now - timedelta(hours=1))
    fresh = add_story(db, "B", status="done")
    add_post(db, fresh, now + timedelta(hours=3), "new", posted_at=now)

    class Snap(FakePostiz):
        def snapshot(self, start, end):
            return dict(super().snapshot(start, end), checked=now - timedelta(minutes=5),
                        range=(now - timedelta(days=1), now + timedelta(days=1)))

    out = run_overview(db, tmp_path, ch, postiz=Snap({}), now=now)
    assert ids(out["attention"], "post_missing") == [old]
    assert ids(out["scheduled"]) == [fresh]
    assert out["scheduled"][0]["platforms"][0]["state"] == "unknown"


@needs_db
def test_parked_failed_and_previews(db, tmp_path):
    ch = {"demo": make_channel(tmp_path)}
    parked = add_story(db, "A", status="parked", note="review failed 3 times")
    failed = add_story(db, "B", status="failed", note="render crashed")
    preview = add_story(db, "C", meta={"preview": True})
    add_video(db, preview)
    out = run_overview(db, tmp_path, ch)
    assert ids(out["attention"], "parked") == [parked] and ids(out["attention"], "failed") == [failed]
    assert out["attention"][0]["reason"] == "review failed 3 times"
    every = [i["id"] for k in ("attention", "production", "ready", "scheduled", "live") for i in out[k]]
    assert preview not in every and parked not in ids(out["production"])
    # a preview does not use up its topic either
    assert out["upnext"][0]["topics"] == ["C", "D"]


@needs_db
def test_old_stories_drop_off(db, tmp_path):
    ch = {"demo": make_channel(tmp_path)}
    old = add_story(db, "A", status="parked", updated=NOW() - timedelta(days=8))
    out = run_overview(db, tmp_path, ch)
    assert old not in ids(out["attention"])


@needs_db
def test_upnext(db, tmp_path):
    add_channel(db, "off", enabled=False)
    add_channel(db, "low")
    chans = {"demo": make_channel(tmp_path, topics=("A", "B", "C", "D", "E")),
             "off": make_channel(tmp_path, "off", enabled=False),
             "low": make_channel(tmp_path, "low", topics=("Only",), max_per_day=1)}
    add_story(db, "B")                       # active: 1 of 1 in production
    add_story(db, "D", status="done")
    out = run_overview(db, tmp_path, chans)
    up = {g["channel"]: g for g in out["upnext"]}
    assert up["demo"]["topics"] == ["A", "C", "E"] and up["demo"]["left"] == 3
    assert up["demo"]["why"] == "1 of 1 already in production"
    assert up["off"]["why"] == "Channel is off" and up["off"]["enabled"] is False
    assert up["low"]["why"] == "Starts at the orchestrator's next check"
    warn = [a for a in out["attention"] if a["kind"] in ("topics_low", "topics_out")]
    assert [(w["channel"], w["kind"]) for w in warn] == [("low", "topics_low")]
    assert warn[0]["title"] == "Low: 1 topics left"


@needs_db
def test_on_off_comes_from_the_database_not_the_yaml(db, tmp_path):
    add_channel(db, "paused", enabled=False)
    chans = {"demo": make_channel(tmp_path, topics=("A",), enabled=False),    # switched on after setup
             "paused": make_channel(tmp_path, "paused", topics=("A",))}       # switched off after setup
    out = run_overview(db, tmp_path, chans)
    assert {c["slug"]: c["enabled"] for c in out["channels"]} == {"demo": True, "paused": False}
    up = {g["channel"]: g for g in out["upnext"]}
    assert up["demo"]["enabled"] and up["demo"]["why"] != "Channel is off"
    assert up["paused"]["why"] == "Channel is off"
    assert [a["channel"] for a in out["attention"] if a["kind"] == "topics_low"] == ["demo"]


@needs_db
def test_upnext_added_topics_and_season_channels(db, tmp_path):
    db.execute("insert into channel_topics (channel, topic) values ('demo', 'Added by the stack')")
    demo = make_channel(tmp_path, topics=("A",))
    out = run_overview(db, tmp_path, {"demo": demo})
    assert out["upnext"][0]["topics"] == ["A", "Added by the stack"]
    saga = make_channel(tmp_path, slug="saga", topics=(), series={"bible": True})
    out = run_overview(db, tmp_path, {"saga": saga})
    assert out["upnext"] == []
    assert not [a for a in out["attention"] if a.get("kind") in ("topics_out", "topics_low")]


@needs_db
def test_upnext_out_of_topics_and_daily_limit(db, tmp_path):
    chans = {"demo": make_channel(tmp_path, topics=("A",))}
    add_story(db, "A", status="done")
    out = run_overview(db, tmp_path, chans)
    assert out["upnext"][0]["why"] == "Out of topics"
    assert [a["kind"] for a in out["attention"]] == ["topics_out"]


@needs_db
def test_stalled_queue_and_services(db, tmp_path):
    ch = {"demo": make_channel(tmp_path)}
    sid = add_story(db, "A", stage="voice")
    add_job(db, sid, "voice", role="tts", run_after=NOW() - timedelta(minutes=20))
    out = run_overview(db, tmp_path, ch)
    stalled = [a for a in out["attention"] if a["kind"] == "stalled"]
    assert len(stalled) == 1 and "worker-tts" in stalled[0]["reason"]
    svc = {s["name"]: s for s in out["services"]}
    assert svc["Voice"] == {"name": "Voice", "state": "warn", "note": "1 queued"}
    assert svc["Script & review"]["state"] == "ok" and "Agent" not in svc
    assert "Postiz" in svc and svc["Postiz"]["state"] == "ok"   # fake: enabled and ok


@needs_db
def test_fresh_queue_is_not_stalled(db, tmp_path):
    ch = {"demo": make_channel(tmp_path)}
    sid = add_story(db, "A", stage="voice")
    add_job(db, sid, "voice", role="tts")
    out = run_overview(db, tmp_path, ch)
    assert not [a for a in out["attention"] if a["kind"] == "stalled"]


@needs_db
def test_script_title_and_video_detail(db, tmp_path):
    ch = {"demo": make_channel(tmp_path)}
    now = NOW()
    sid = add_story(db, "topic text", status="done")
    add_art(db, sid, "script", ["script.json"])
    script_dir = tmp_path / "data" / "stories" / str(sid) / "script" / "1"
    script_dir.mkdir(parents=True)
    (script_dir / "script.json").write_text(json.dumps({"title": "Nice title", "caption": "Hi",
                                                        "hashtags": ["space", "#mars"]}))
    add_video(db, sid)
    add_post(db, sid, now + timedelta(hours=1), "p1,p2", plats=("instagram", "youtube"))
    postiz = FakePostiz({"p1": {"state": "queued"}, "p2": {"state": "failed", "error": "quota"}})
    scripts = status.Scripts(LocalStorage(tmp_path / "data"))

    out = status.overview(db, {"limits": {}}, ch, scripts, postiz, now=now)
    assert out["scheduled"][0]["title"] == "Nice title"
    assert [p["label"] for p in out["scheduled"][0]["platforms"]] == ["IG", "YT"]

    v = status.video(db, {}, ch, scripts, postiz, sid, now=now)
    assert v["bucket"] == "attention" and v["title"] == "Nice title"
    assert v["caption"] == "Hi\n\n#space #mars"
    assert v["video"] == f"/media/{sid}/final.mp4" and v["seconds"] == 30
    assert [s["state"] for s in v["steps"]][:1] == ["done"]
    assert status.video(db, {}, ch, scripts, postiz, 999999) is None
    assert status.media_key(db, sid, "final.mp4") == f"stories/{sid}/video/1/final.mp4"
    assert status.media_key(db, sid, "script.json") is None


# ---------- per channel: cards, seasons, factory log ----------

@needs_db
def test_channel_cards(db, tmp_path):
    add_channel(db, "kids")
    kids = make_channel(tmp_path, "kids", topics=("A", "B", "C"), name="Kids", niche="dinosaurs",
                        look={"colors": "midnight", "skill": "skill", "source": "/x/skills/stickman"},
                        formats={"shorts": {"per_day": 2, "publish": {"slots": ["09:00", "18:00"],
                                 "platforms": [{"platform": "youtube"}, {"platform": "tiktok"}]}}})
    demo = make_channel(tmp_path, topics=("A",))
    sid = add_story(db, "A", channel="kids")
    db.execute("update stories set format = 'shorts' where id = %s", (sid,))
    db.execute("insert into costs (story_id, provider, usd) values (%s, 'x', 0.25)", (sid,))
    cards = {c["slug"]: c for c in run_overview(db, tmp_path, {"kids": kids, "demo": demo})["channels"]}
    k = cards["kids"]
    assert (k["name"], k["niche"], k["kind"], k["look"], k["skill"]) == ("Kids", "dinosaurs", "videos", "midnight", "stickman")
    f = k["formats"][0]
    assert (f["format"], f["per_day"], f["made_today"], f["slots"], f["platforms"]) == \
        ("shorts", 2, 1, ["09:00", "18:00"], ["YouTube", "TikTok"])
    assert k["topics_left"] == 2 and k["season"] is None and k["spend_week"] == 0.25
    assert k["stages"] == ["script", "review", "voice", "render", "publish"]
    assert cards["demo"]["formats"][0]["per_day"] == 1 and cards["demo"]["topics_left"] == 1


@needs_db
def test_season_grid(db, tmp_path):
    saga = make_channel(tmp_path, "saga", topics=(), series={"bible": True})
    add_channel(db, "saga")
    folder = tmp_path / "channels" / "saga" / "seasons" / "01"
    folder.mkdir(parents=True)
    eps = [{"title": f"Ep {n}", "beats": "b", "cliffhanger": "c"} for n in range(1, 6)]
    (folder / "bible.json").write_text(json.dumps({"title": "Six Seats", "approved_at": "2026-12-01",
                                                   "arcs": [{"title": "One", "summary": "s", "episodes": eps}]}))
    now = NOW()

    def ep(n, status="active"):
        sid = add_story(db, f"ep{n}", status=status, channel="saga", meta={"season": 1})
        db.execute("update stories set episode = %s where id = %s", (n, sid))
        return sid
    add_post(db, ep(1, "done"), now - timedelta(hours=2), "r1", channel="saga")
    add_post(db, ep(2, "done"), now + timedelta(hours=2), "r2", channel="saga")
    add_video(db, ep(3))
    ep(4)
    s = {c["slug"]: c for c in run_overview(db, tmp_path, {"saga": saga}, now=now)["channels"]}["saga"]
    assert s["kind"] == "series" and s["topics_left"] is None
    season = s["season"]
    assert (season["n"], season["title"], season["total"], season["posted"]) == (1, "Six Seats", 5, 1)
    assert [e["state"] for e in season["episodes"]] == ["posted", "scheduled", "ready", "production", "todo"]


@needs_db
def test_factory_log(db, tmp_path):
    ch = {"demo": make_channel(tmp_path)}
    sid = add_story(db, "Topic A")
    old = add_story(db, "Old")
    pre = add_story(db, "Preview", meta={"preview": True})
    now = NOW()
    for story, stage, st, start, end, err in (
            (sid, "script", "done", now - timedelta(minutes=30), now - timedelta(minutes=29), None),
            (sid, "voice", "failed", now - timedelta(minutes=20), now - timedelta(minutes=19), "boom\nkokoro died"),
            (sid, "render", "running", now - timedelta(minutes=5), None, None),
            (old, "script", "done", now - timedelta(days=3), now - timedelta(days=3), None),
            (pre, "script", "done", now - timedelta(minutes=3), now - timedelta(minutes=2), None)):
        db.execute("insert into jobs (story_id, stage, role, status, attempts, last_error, locked_at, finished_at)"
                   " values (%s, %s, 'llm', %s, 1, %s, %s, %s)", (story, stage, st, err, start, end))
    log = run_overview(db, tmp_path, ch, now=now)["activity"]
    assert [(a["stage"], a["status"]) for a in log] == [("render", "running"), ("voice", "failed"), ("script", "done")]
    assert log[0]["seconds"] is None and log[2]["seconds"] == 60 and log[2]["title"] == "Topic A"
    assert log[1]["error"] == "kokoro died" and log[2]["error"] is None


def test_postiz_never_asked_is_not_down():
    snap = {"enabled": True, "ok": None}
    from studio.dashboard.status import _services

    class NoRows:
        def execute(self, *a, **k):
            return []
    services, stalled = _services(NoRows(), {}, NOW(), snap, None)
    assert {s["name"]: s["state"] for s in services}["Postiz"] == "ok" and not stalled


# ---------- Postiz status cache ----------

POSTIZ_SETTINGS = {"publish": {"provider": "postiz", "postiz": {"url": "http://postiz.test/api",
                                                               "api_key": "k"}}}


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def postiz_client(handler):
    return httpx.Client(transport=httpx.MockTransport(handler))


def test_postiz_one_request_per_window_and_state_mapping():
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, json={"posts": [
            {"id": "a", "state": "QUEUE", "integration": {"providerIdentifier": "tiktok", "name": "TT acc"}},
            {"id": "b", "state": "PUBLISHED", "releaseURL": "https://x/b"},
            {"id": "c", "state": "ERROR", "error": {"message": "boom"}},
            {"id": "d", "state": "DRAFT"}, {"state": "QUEUE"}]})

    clock = Clock()
    pz = PostizStatus(POSTIZ_SETTINGS, refresh=300, client=postiz_client(handler), clock=clock)
    now = NOW()
    assert pz.snapshot(None, None)["ok"] is None and not seen   # nothing scheduled: no request
    for _ in range(5):
        snap = pz.snapshot(now, now + timedelta(hours=3))
    assert len(seen) == 1
    req = seen[0]
    assert req.url.path == "/api/public/v1/posts" and req.headers["Authorization"] == "k"
    assert set(req.url.params) >= {"startDate", "endDate"}
    assert req.url.params["startDate"].endswith(".000Z") and req.url.params["startDate"] < req.url.params["endDate"]
    assert snap["ok"] is True and snap["error"] is None and snap["checked_at"]
    posts = snap["posts"]
    assert posts["a"] == {"state": "queued", "error": None, "url": None, "platform": "tiktok", "account": "TT acc"}
    assert posts["b"]["state"] == "published" and posts["b"]["url"] == "https://x/b"
    assert posts["c"]["state"] == "failed" and posts["c"]["error"] == "boom"
    assert posts["d"]["state"] == "draft" and len(posts) == 4
    clock.t += 301
    pz.snapshot(now, now)
    assert len(seen) == 2


def test_postiz_failure_keeps_last_posts():
    answers = [httpx.Response(200, json=[{"id": "a", "state": "PUBLISHED"}]),
               httpx.Response(500, text="oops")]

    def handler(req):
        return answers.pop(0)

    clock = Clock()
    pz = PostizStatus(POSTIZ_SETTINGS, refresh=60, client=postiz_client(handler), clock=clock)
    now = NOW()
    assert pz.snapshot(now, now)["ok"] is True
    clock.t += 61
    snap = pz.snapshot(now, now)
    assert snap["ok"] is False and "500" in snap["error"] and snap["posts"]["a"]["state"] == "published"
    assert pz.snapshot(now, now)["ok"] is False      # waits the window before asking again
    assert not answers


def test_postiz_disabled():
    for settings in ({"publish": {"provider": "none"}},
                     {"publish": {"provider": "postiz", "postiz": {"url": "", "api_key": "k"}}}, {}):
        pz = PostizStatus(settings, client=postiz_client(lambda r: pytest.fail("no request")))
        snap = pz.snapshot(NOW(), NOW())
        assert snap["enabled"] is False and snap["posts"] == {}


# ---------- read-only connection ----------

@needs_db
def test_read_only_connection_refuses_writes(db):
    from studio import db as studio_db
    ro = studio_db.connect(URL, read_only=True)
    try:
        assert ro.execute("select count(*) as n from stories").fetchone()["n"] == 0
        with pytest.raises(psycopg.errors.ReadOnlySqlTransaction):
            ro.execute("insert into channels (slug) values ('nope')")
    finally:
        ro.close()


# ---------- HTTP server ----------

SESSION: list[str] = []   # the signed-in cookie every request carries


@pytest.fixture
def server(db, tmp_path):
    from studio.dashboard.server import App, make_handler
    settings = {"database_url": URL, "channels_dir": str(tmp_path / "channels"),
                "storage": {"provider": "local", "path": str(tmp_path / "data")},
                "publish": {"provider": "none"}, "tts": {"provider": "fake"}, "limits": {}}
    (tmp_path / "channels").mkdir(exist_ok=True)
    from studio.dashboard import auth
    auth.add_user(db, "owner@example.com", "correct horse battery")   # the studio is set up (else /login)
    SESSION[:] = [f"{auth.COOKIE}={auth.sign_in(db, 'owner@example.com', 'correct horse battery')}"]
    app = App(settings)
    app._channels, app._channels_at = {"demo": make_channel(tmp_path)}, float("inf")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def get(port, path, method="GET", headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        headers = dict(headers or {})
        headers["Cookie"] = "; ".join(SESSION + [headers[k] for k in ["Cookie"] if k in headers])
        c.request(method, path, headers=headers)
        r = c.getresponse()
        return r.status, dict(r.getheaders()), r.read()
    finally:
        c.close()


@needs_db
def test_server(server, db, tmp_path):
    port = server
    sid = add_story(db, "A", status="done")
    add_video(db, sid)
    folder = tmp_path / "data" / "stories" / str(sid) / "video" / "1"
    folder.mkdir(parents=True)
    body = bytes(range(256)) * 4
    (folder / "final.mp4").write_bytes(body)

    code, _, data = get(port, "/healthz")
    assert code == 200 and data == b"ok\n"

    code, hdrs, data = get(port, "/api/status")
    out = json.loads(data)
    assert code == 200 and hdrs["Cache-Control"] == "no-store"
    assert ids(out["ready"]) == [sid] and out["postiz"]["enabled"] is False

    assert get(port, "/api/videos/999999")[0] == 404
    code, _, data = get(port, f"/api/videos/{sid}")
    assert code == 200 and json.loads(data)["bucket"] == "ready"

    code, hdrs, data = get(port, f"/media/{sid}/final.mp4", headers={"Range": "bytes=10-19"})
    assert code == 206 and hdrs["Content-Range"] == f"bytes 10-19/{len(body)}" and data == body[10:20]
    code, hdrs, data = get(port, f"/media/{sid}/final.mp4", headers={"Range": "bytes=-5"})
    assert code == 206 and data == body[-5:] and hdrs["Content-Range"] == f"bytes {len(body) - 5}-{len(body) - 1}/{len(body)}"
    code, hdrs, data = get(port, f"/media/{sid}/final.mp4")
    assert code == 200 and data == body and hdrs["Accept-Ranges"] == "bytes" and hdrs["Content-Type"] == "video/mp4"
    assert get(port, f"/media/{sid}/final.mp4", headers={"Range": "bytes=5000-"})[0] == 416
    assert get(port, f"/media/{sid}/cover.jpg")[0] == 404          # listed, but not in storage
    assert get(port, "/media/999999/final.mp4")[0] == 404
    assert get(port, f"/media/{sid}/script.json")[0] == 404

    code, hdrs, data = get(port, "/")
    assert code == 200 and b"<html" in data.lower() and "frame-ancestors 'none'" in hdrs["Content-Security-Policy"]
    assert get(port, "/static/app.js")[0] == 200
    for bad in ("/static/../server.py", "/static/..%2fserver.py", "/static/status.py", "/../studio.yaml"):
        assert get(port, bad)[0] == 404, bad
    for method in ("POST", "PUT", "DELETE"):
        assert get(port, "/api/status", method=method)[0] >= 400
    assert db.execute("select count(*) as n from stories").fetchone()["n"] == 1


@needs_db
def test_shipped_demo_is_listed_only_once_used(conn, tmp_path):  # noqa: F811
    """A new studio lists its own channels, not the sample `demo` it ships with, until the demo is used."""
    chans = {"demo": make_channel(tmp_path, enabled=False), "mine": make_channel(tmp_path, slug="mine")}
    assert list(status.shown(conn, chans)) == ["mine"]                 # off, never used: hidden
    add_channel(conn, "demo", enabled=True)
    assert list(status.shown(conn, chans)) == ["demo", "mine"]         # switched on: listed
    conn.execute("update channels set enabled = false where slug = 'demo'")
    add_story(conn, "Octopus hearts", status="done")
    assert list(status.shown(conn, chans)) == ["demo", "mine"]         # off but has videos: still listed
    assert status.shown(conn, {"mine": chans["mine"]}) == {"mine": chans["mine"]}
