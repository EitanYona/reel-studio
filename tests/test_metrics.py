"""Post numbers: Postiz label mapping, the fake source, and (with TEST_DATABASE_URL) the due logic."""
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from psycopg.types.json import Jsonb

from studio.contracts import ProviderError, PublishedPost
from studio.providers import make_metrics
from studio.providers.metrics_fake import FakeMetrics
from studio.providers.publish_postiz import PostizPublisher

KEY = "test-key-not-real"
URL = "http://postiz.test/api"
DB = os.environ.get("TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not DB, reason="TEST_DATABASE_URL not set")
SLOT = datetime(2026, 12, 1, 18, 0, tzinfo=timezone.utc)

DETAIL = {"posts": [{"postId": "p-yt", "integration": "yt1"}, {"postId": "p-ig", "integration": "ig1"},
                    {"postId": "p-tt", "integration": "tt1"}],
          "integrations": [{"platform": "youtube", "id": "yt1", "name": "My channel"},
                           {"platform": "instagram-standalone", "id": "ig1", "name": "insta"},
                           {"platform": "tiktok", "id": "tt1", "name": "tok"}]}


def postiz(answers: dict[str, object], seen: list | None = None) -> PostizPublisher:
    def handler(request: httpx.Request) -> httpx.Response:
        if seen is not None:
            seen.append(request)
        assert request.headers["authorization"] == KEY
        return httpx.Response(200, json=answers[request.url.path.rsplit("/", 1)[-1]])
    return PostizPublisher({"url": URL, "api_key": KEY}, client=httpx.Client(transport=httpx.MockTransport(handler)))


def post(detail=DETAIL, platforms=None) -> PublishedPost:
    return PublishedPost(story_id=7, channel="demo", provider="postiz", ref="p-yt,p-ig,p-tt", detail=detail,
                         slot_at=SLOT, platforms=platforms or ["youtube", "instagram", "tiktok"])


# ---------- Postiz ----------

def test_postiz_maps_labels_per_platform():
    seen: list = []
    p = postiz({
        "p-yt": [{"label": "Views", "data": [{"total": "100", "date": "d1"}, {"total": "20", "date": "d2"}]},
                 {"label": "likes", "data": [], "total": 9},
                 {"label": "Average Seconds Watched", "data": [{"total": "12.345", "date": "d"}]}],
        "p-ig": [{"label": "Plays", "data": [{"total": "50", "date": "d"}]},
                 {"label": "Reactions", "data": [{"total": "abc", "date": "d"}]},
                 {"label": "Saves", "total": "4", "data": []}, {"label": "Follows", "total": 2, "data": []},
                 {"label": "Something new", "total": 1, "data": []}, "garbage"],
        "p-tt": [],
    }, seen)
    out = p.fetch_metrics(post())
    assert [m.platform for m in out] == ["youtube", "instagram"]   # tiktok not live yet
    yt, ig = out
    assert (yt.views, yt.likes, yt.avg_watch_seconds, yt.comments) == (120, 9, 12.35, None)
    assert yt.raw == {"Views": 120.0, "likes": 9.0, "Average Seconds Watched": 12.345}
    assert (ig.views, ig.likes, ig.saves, ig.follower_delta) == (50, None, 4, 2)
    assert ig.raw["Something new"] == 1.0
    assert all(r.url.params["date"] == "7" for r in seen)
    assert [r.url.path for r in seen] == ["/api/public/v1/analytics/post/p-yt", "/api/public/v1/analytics/post/p-ig",
                                          "/api/public/v1/analytics/post/p-tt"]


def test_postiz_missing_release_is_skipped_and_errors_raise():
    p = postiz({"p-yt": {"missing": True}, "p-ig": [], "p-tt": []})
    assert p.fetch_metrics(post()) == []

    def boom(request):
        return httpx.Response(503, text="down")
    p = PostizPublisher({"url": URL, "api_key": KEY}, client=httpx.Client(transport=httpx.MockTransport(boom)))
    with pytest.raises(ProviderError) as e:
        p.fetch_metrics(post())
    assert e.value.retryable


def test_postiz_dict_integration_and_unknown_id_fall_back_to_platforms():
    detail = {"posts": [{"postId": "p-yt", "integration": {"id": "zz"}}], "integrations": []}
    p = postiz({"p-yt": [{"label": "Views", "total": "3", "data": []}]})
    out = p.fetch_metrics(post(detail, ["youtube"]))
    assert out[0].platform == "youtube" and out[0].views == 3


# ---------- fake + factory ----------

def test_fake_metrics_scale_by_checkpoint_and_overrides():
    f = FakeMetrics({"by_story": {7: {"views": 1000, "likes": 100}}})
    p = post(platforms=["youtube", "tiktok"])
    f.now = SLOT + timedelta(hours=2)
    early = f.fetch_metrics(p)
    f.now = SLOT + timedelta(days=7, hours=1)
    late = f.fetch_metrics(p)
    assert [m.platform for m in late] == ["youtube", "tiktok"]
    assert (early[0].views, early[0].likes) == (100, 10)
    assert (late[0].views, late[0].likes) == (1000, 100)
    f2 = FakeMetrics()
    f2.now = f.now
    assert f2.fetch_metrics(post(platforms=[]))[0].platform == "youtube"
    assert f2.fetch_metrics(p)[0].views == f2.fetch_metrics(p)[0].views   # repeatable
    assert "fake" in f.check()


def test_make_metrics():
    assert make_metrics({}) is None                                    # auto, no publisher
    assert make_metrics({"publish": {"provider": "fake"}}) is None     # fake publisher reads no numbers
    assert isinstance(make_metrics({"metrics": {"provider": "fake"}}), FakeMetrics)
    pz = make_metrics({"publish": {"provider": "postiz", "postiz": {"url": URL, "api_key": KEY}}})
    assert isinstance(pz, PostizPublisher)
    assert make_metrics({"metrics": {"provider": "none"},
                         "publish": {"provider": "postiz", "postiz": {"url": URL, "api_key": KEY}}}) is None
    with pytest.raises(ValueError):
        make_metrics({"metrics": {"provider": "nope"}})


# ---------- database ----------

@pytest.fixture
def conn():
    from studio import db
    c = db.connect(DB)
    c.execute("drop schema public cascade; create schema public")
    db.migrate(c)
    c.execute("insert into channels (slug, enabled) values ('demo', true)")
    yield c
    c.close()


def add_post(conn, slot=SLOT, ref="fake-1", detail=None, fmt=None) -> int:
    sid = conn.execute("insert into stories (channel, topic, format) values ('demo', 't', %s) returning id",
                       (fmt,)).fetchone()["id"]
    conn.execute("insert into posts (story_id, channel, slot_at, provider, ref, detail) values"
                 " (%s, 'demo', %s, 'fake', %s, %s)", (sid, slot, ref, Jsonb(detail or {"platforms": ["youtube"]})))
    return sid


def ctx(conn, now, settings=None, channel=None):
    from studio.tasks import TaskContext
    channel = channel or {"slug": "demo", "publish": {"platforms": [{"platform": "youtube"}, {"platform": "tiktok"}]}}
    return TaskContext(task={"id": 0}, channel=channel, settings={"metrics": {"provider": "fake"}} if settings is None else settings,
                       conn=conn, workdir=Path("."), now=now)


def mark(conn, sid, checkpoint):
    conn.execute("insert into post_metrics (story_id, channel, platform, checkpoint) values (%s, 'demo', 'youtube', %s)",
                 (sid, checkpoint))


@needs_db
def test_due_at_each_checkpoint(conn):
    from studio import metrics
    sid = add_post(conn)
    add_post(conn, slot=SLOT + timedelta(hours=1), ref=None)   # not scheduled with the provider: never due

    def at(delta):
        return [cp for _, cp in metrics.due_posts(conn, "demo", SLOT + delta)]
    assert at(timedelta(minutes=59)) == []
    assert at(timedelta(hours=1)) == ["1h"]
    assert at(timedelta(hours=23)) == ["1h"]            # empty fetch: retried hourly
    assert at(timedelta(hours=24)) == ["24h"]           # 1h given up
    mark(conn, sid, "24h")
    assert at(timedelta(hours=30)) == []
    assert at(timedelta(hours=72)) == ["72h"]
    assert at(timedelta(days=7)) == ["7d"]
    assert at(timedelta(days=7, hours=23)) == ["7d"]
    assert at(timedelta(days=8)) == []                  # 7d given up
    mark(conn, sid, "7d")
    assert not metrics.due(conn, "demo", SLOT + timedelta(days=7, hours=2))
    assert metrics.due(conn, "demo", SLOT + timedelta(hours=3))
    assert metrics.due_posts(conn, "other", SLOT + timedelta(hours=3)) == []


@needs_db
def test_run_task_inserts_once(conn):
    from studio import metrics
    sid = add_post(conn)
    now = SLOT + timedelta(hours=2)
    assert metrics.run_task(ctx(conn, now)) == {"posts": 1, "rows": 2, "errors": 0}
    got = conn.execute("select platform, checkpoint, views, raw from post_metrics where story_id = %s order by platform",
                       (sid,)).fetchall()
    assert [(r["platform"], r["checkpoint"]) for r in got] == [("tiktok", "1h"), ("youtube", "1h")]
    assert got[0]["views"] > 0 and got[0]["raw"]["fake"] is True
    assert not metrics.due(conn, "demo", now)
    assert metrics.run_task(ctx(conn, now)) == {"posts": 0, "rows": 0, "errors": 0}
    assert metrics.run_task(ctx(conn, SLOT + timedelta(days=1, hours=1)))["rows"] == 2   # the 24h checkpoint


@needs_db
def test_run_task_uses_format_platforms(conn):
    from studio import metrics
    sid = add_post(conn, fmt="long")
    channel = {"slug": "demo", "publish": {"platforms": [{"platform": "tiktok"}]},
               "formats": {"long": {"publish": {"platforms": [{"platform": "youtube"}]}}}}
    metrics.run_task(ctx(conn, SLOT + timedelta(hours=2), channel=channel))
    assert [r["platform"] for r in conn.execute("select platform from post_metrics where story_id = %s",
                                                (sid,))] == ["youtube"]


@needs_db
def test_run_task_no_source_and_errors(conn, monkeypatch):
    from studio import metrics
    add_post(conn)
    now = SLOT + timedelta(hours=2)
    assert metrics.run_task(ctx(conn, now, settings={})) == {"skipped": "no metrics source"}

    def fail(retryable):
        def fetch(self, p):
            raise ProviderError("nope", retryable=retryable)
        return fetch
    monkeypatch.setattr(FakeMetrics, "fetch_metrics", fail(True))
    with pytest.raises(ProviderError):                  # the only post, retryable: the task retries
        metrics.run_task(ctx(conn, now))
    add_post(conn, slot=SLOT + timedelta(minutes=30), ref="fake-2")
    assert metrics.run_task(ctx(conn, now)) == {"posts": 2, "rows": 0, "errors": 2}
    monkeypatch.setattr(FakeMetrics, "fetch_metrics", fail(False))
    conn.execute("delete from posts where ref = 'fake-2'")
    assert metrics.run_task(ctx(conn, now)) == {"posts": 1, "rows": 0, "errors": 1}
