"""The `direct` publisher (studio/providers/publish_direct.py): one post_targets row per platform,
native scheduling on YouTube and Facebook, Instagram and TikTok at the slot, errors verbatim.
All platform calls go to httpx.MockTransport."""
import json
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs

import httpx
import pytest

from studio.connect import accounts as A
from studio.connect.store import TokenStore, new_key
from studio.contracts import Defer, ProviderError, PublishRequest
from studio.providers.publish_direct import DirectPublisher
from tests.test_connect import ENV, Mock
from tests.test_queue import URL, conn  # noqa: F401 - fixture

pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
SLOT = datetime(2026, 12, 9, 18, 0, tzinfo=timezone.utc)
FAR = (SLOT + timedelta(days=30)).isoformat()


@pytest.fixture
def store(tmp_path):
    return TokenStore(new_key(), tmp_path / "acc")


@pytest.fixture
def files(tmp_path):
    v, c = tmp_path / "final.mp4", tmp_path / "cover.jpg"
    v.write_bytes(b"\x00" * 2048)
    c.write_bytes(b"\xff\xd8jpeg")
    return v, c


def setup(conn, store, platforms, slot=SLOT):
    conn.execute("insert into channels (slug, enabled) values ('space', true) on conflict do nothing")
    secrets = {"youtube": {"access_token": "ya29", "refresh_token": "r", "expires_at": FAR},
               "facebook": {"access_token": "PAGE", "page_id": "P1"},
               "instagram": {"access_token": "PAGE", "page_id": "P1"},
               "tiktok": {"access_token": "act", "refresh_token": "rft", "expires_at": FAR}}
    remote = {"youtube": "UC1", "facebook": "P1", "instagram": "IG1", "tiktok": "OPEN1"}
    for p in platforms:
        A._save(conn, store, {"platform": p, "remote_id": remote[p], "handle": "@spacetok" if p == "tiktok" else p,
                              "kind": "x", "secret": secrets[p]}, "space")
    conn.execute("update channel_accounts set since = now() - interval '1 day'")
    sid = conn.execute("insert into stories (channel, topic) values ('space', 'Venus') returning id").fetchone()["id"]
    conn.execute("insert into posts (story_id, channel, slot_at, provider) values (%s, 'space', %s, 'direct')", (sid, slot))
    return sid


def req(sid, files, platforms, **settings):
    return PublishRequest(story_id=sid, channel="space", title="A day on Venus", caption="Venus spins backwards #space",
                          video=files[0], cover=files[1], when=SLOT,
                          platforms=[{"platform": p, "settings": dict(settings)} for p in platforms])


def pub(conn, store, mock, now):
    return DirectPublisher({}, {}, connect=lambda: conn, store=store, http=mock.client, env=ENV, now=lambda: now)


def targets(conn):
    return {r["platform"]: r for r in conn.execute("select * from post_targets order by id")}


def yt_routes(processing=("processing", "succeeded"), upload_status=200, upload_body=None):
    seen = {"n": 0}

    def listing(req):
        state = processing[min(seen["n"], len(processing) - 1)]
        seen["n"] += 1
        return httpx.Response(200, json={"items": [{"id": "VID", "processingDetails": {"processingStatus": state}}]})
    return {
        "POST www.googleapis.com/upload/youtube/v3/videos": lambda r: httpx.Response(
            upload_status, headers={"Location": "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=U1"},
            json=upload_body or {}),
        "PUT www.googleapis.com/upload/youtube/v3/videos": {"id": "VID"},
        "GET www.googleapis.com/youtube/v3/videos": listing,
        "POST www.googleapis.com/upload/youtube/v3/thumbnails/set": {"items": []},
        "PUT www.googleapis.com/youtube/v3/videos": {"id": "VID"},
    }


FB = {"POST graph.facebook.com/v27.0/P1/video_reels": lambda r: httpx.Response(200, json=(
          {"video_id": "FBV", "upload_url": "https://rupload.facebook.com/video-upload/v27.0/FBV"}
          if b"upload_phase=start" in r.content else {"success": True})),
      "POST rupload.facebook.com/video-upload/v27.0/FBV": {"success": True},
      "POST graph.facebook.com/v27.0/FBV/thumbnails": {"success": True}}


def test_has_target_needs_an_account_for_the_channel(conn, store):  # noqa: F811
    setup(conn, store, ["youtube"])
    p = pub(conn, store, Mock({}), SLOT)
    assert p.has_target(conn, "space", [{"platform": "youtube"}])
    assert not p.has_target(conn, "space", [{"platform": "tiktok"}])
    assert not p.has_target(conn, "other", [{"platform": "youtube"}])
    conn.execute("update accounts set status = 'disconnected'")
    assert not p.has_target(conn, "space", [{"platform": "youtube"}])


def held_on_youtube(conn, at=SLOT, cover="set"):
    """The YouTube target as a video uploaded before 2026-12-07 left it: private, publishAt = `at`."""
    conn.execute("update post_targets set status = %s, remote_id = 'VID',"
                 " url = 'https://www.youtube.com/shorts/VID', run_after = null,"
                 " settings = settings || %s::jsonb where platform = 'youtube'",
                 ("processing" if cover == "pending" else "scheduled",
                  json.dumps({"publish_at": youtube_iso(at), "cover": cover})))


def held_on_facebook(conn, at=SLOT):
    """The Facebook target as a Reel uploaded before 2026-12-07 left it: scheduled for `at`."""
    conn.execute("update post_targets set status = 'scheduled', remote_id = 'FBV', run_after = null,"
                 " url = 'https://www.facebook.com/reel/FBV', settings = settings || %s::jsonb"
                 " where platform = 'facebook'", (json.dumps({"publish_at": int(at.timestamp())}),))


def youtube_iso(at):
    from studio.connect.youtube import iso
    return iso(at)


def test_youtube_and_facebook_post_at_the_slot(conn, store, files):  # noqa: F811
    """Owner 2026-12-07: never schedule on the platform; we post it, public, at its time."""
    sid = setup(conn, store, ["youtube", "facebook"])
    m = Mock({**yt_routes(), **FB})
    early = SLOT - timedelta(hours=6)
    r = req(sid, files, ["youtube", "facebook"])
    with pytest.raises(Defer) as d:
        pub(conn, store, m, early).publish(r)
    assert d.value.until == SLOT - timedelta(minutes=1)
    assert not m.calls                                             # nothing on either platform yet
    t = targets(conn)
    assert t["facebook"]["status"] == "queued" and t["youtube"]["status"] == "queued"
    at = SLOT - timedelta(minutes=1)
    with pytest.raises(Defer):                                     # uploaded, YouTube still processing
        pub(conn, store, m, at).publish(r)
    body = json.loads(m.hit("POST www.googleapis.com/upload/youtube/v3/videos")[0].content)
    assert body["status"] == {"privacyStatus": "public", "selfDeclaredMadeForKids": False,
                              "containsSyntheticMedia": True}
    assert body["snippet"]["title"] == "A day on Venus"
    finish = parse_qs(m.hit("POST graph.facebook.com/v27.0/P1/video_reels")[1].content.decode())
    assert finish["video_state"] == ["PUBLISHED"] and "scheduled_publish_time" not in finish
    assert m.hit("POST rupload.facebook.com")[0].headers["file_size"] == "2048"
    t = targets(conn)
    assert t["facebook"]["status"] == "live" and t["facebook"]["settings"]["cover"] == "set"
    assert t["youtube"]["status"] == "processing"
    with pytest.raises(Defer):
        pub(conn, store, m, at + timedelta(minutes=2)).publish(r)
    assert not m.hit("POST www.googleapis.com/upload/youtube/v3/thumbnails/set")
    res = pub(conn, store, m, at + timedelta(minutes=4)).publish(r)
    assert m.hit("POST www.googleapis.com/upload/youtube/v3/thumbnails/set")
    assert not m.hit("PUT www.googleapis.com/youtube/v3/videos")                  # never videos.update
    assert res.ref == "youtube:VID,facebook:FBV"
    assert [x["status"] for x in res.detail["targets"]] == ["live", "live"]
    assert len(m.hit("POST www.googleapis.com/upload/youtube/v3/videos")) == 1        # never uploaded twice


def test_a_moved_post_uploads_at_its_new_time_with_no_youtube_call(conn, store, files):  # noqa: F811
    sid = setup(conn, store, ["youtube"])
    m = Mock(yt_routes(processing=("succeeded",)))
    r = req(sid, files, ["youtube"])
    with pytest.raises(Defer):
        pub(conn, store, m, SLOT - timedelta(hours=6)).publish(r)
    new = SLOT + timedelta(hours=2)
    conn.execute("update posts set slot_at = %s", (new,))
    with pytest.raises(Defer) as d:                                # the old time: still waits
        pub(conn, store, m, SLOT - timedelta(minutes=1)).publish(r)
    assert d.value.until == new - timedelta(minutes=1) and not m.calls
    with pytest.raises(Defer):
        pub(conn, store, m, new - timedelta(minutes=1)).publish(r)
    assert len(m.hit("POST www.googleapis.com/upload/youtube/v3/videos")) == 1


def test_a_moved_slot_moves_a_video_youtube_already_holds(conn, store, files):  # noqa: F811
    sid = setup(conn, store, ["youtube"])
    m = Mock(yt_routes(processing=("succeeded",)))
    early = SLOT - timedelta(hours=6)
    r = req(sid, files, ["youtube"])
    with pytest.raises(Defer):
        pub(conn, store, m, early).publish(r)
    held_on_youtube(conn)                                          # uploaded under the old rule
    new = SLOT + timedelta(days=1)
    conn.execute("update posts set slot_at = %s", (new,))
    pub(conn, store, m, early + timedelta(minutes=5)).publish(r)
    upd = json.loads(m.hit("PUT www.googleapis.com/youtube/v3/videos")[0].content)
    assert upd["status"]["publishAt"] == "2026-12-10T18:00:00Z" and upd["id"] == "VID"
    assert targets(conn)["youtube"]["settings"]["publish_at"] == "2026-12-10T18:00:00Z"


def test_instagram_and_tiktok_wait_for_the_slot(conn, store, files):  # noqa: F811
    sid = setup(conn, store, ["instagram", "tiktok"])
    def ig_status(r):
        return httpx.Response(200, json={"status_code": "FINISHED"})

    def tt_status(r):
        return httpx.Response(200, json={"data": {"status": "PUBLISH_COMPLETE", "publicaly_available_post_id": [77]},
                                         "error": {"code": "ok"}})
    ok = {"code": "ok", "message": ""}
    m = Mock({
        "POST graph.facebook.com/v27.0/IG1/media": {"id": "CONT"},
        "POST rupload.facebook.com/ig-api-upload/v27.0/CONT": {"success": True},
        "GET graph.facebook.com/v27.0/CONT": ig_status,
        "GET graph.facebook.com/v27.0/IG1/content_publishing_limit": {"data": [{"quota_usage": 3, "config": {"quota_total": 50}}]},
        "POST graph.facebook.com/v27.0/IG1/media_publish": {"id": "MEDIA"},
        "GET graph.facebook.com/v27.0/MEDIA": {"permalink": "https://www.instagram.com/reel/abc/"},
        "POST open.tiktokapis.com/v2/post/publish/creator_info/query/": {
            "data": {"creator_nickname": "Space", "privacy_level_options": ["SELF_ONLY"]}, "error": ok},
        "POST open.tiktokapis.com/v2/post/publish/video/init/": {
            "data": {"publish_id": "v_pub_1", "upload_url": "https://open-upload.tiktokapis.com/video/?upload_id=1"}, "error": ok},
        "PUT open-upload.tiktokapis.com/video/": {},
        "POST open.tiktokapis.com/v2/post/publish/status/fetch/": tt_status})
    r = req(sid, files, ["instagram", "tiktok"], cover_frame_s=3)
    early = SLOT - timedelta(hours=6)
    with pytest.raises(Defer) as d:
        pub(conn, store, m, early).publish(r)
    assert d.value.until == early + timedelta(minutes=1)          # container still processing
    cont = parse_qs(m.hit("POST graph.facebook.com/v27.0/IG1/media")[0].content.decode())
    assert cont["media_type"] == ["REELS"] and cont["upload_type"] == ["resumable"] and cont["thumb_offset"] == ["3000"]
    assert not m.hit("POST open.tiktokapis.com")                  # TikTok waits for the slot
    with pytest.raises(Defer) as d:
        pub(conn, store, m, early + timedelta(minutes=1)).publish(r)
    assert d.value.until == SLOT - timedelta(minutes=1)
    assert targets(conn)["instagram"]["status"] == "ready" and not m.hit("POST graph.facebook.com/v27.0/IG1/media_publish")
    with pytest.raises(Defer):                                     # at the slot: IG live, TikTok uploaded
        pub(conn, store, m, SLOT - timedelta(seconds=30)).publish(r)
    t = targets(conn)
    assert t["instagram"]["status"] == "live" and t["instagram"]["url"] == "https://www.instagram.com/reel/abc/"
    assert t["tiktok"]["status"] == "processing" and t["tiktok"]["remote_id"] == "v_pub_1"
    init = json.loads(m.hit("POST open.tiktokapis.com/v2/post/publish/video/init/")[0].content)
    assert init["post_info"]["privacy_level"] == "SELF_ONLY" and init["post_info"]["video_cover_timestamp_ms"] == 3000
    assert init["source_info"] == {"source": "FILE_UPLOAD", "video_size": 2048, "chunk_size": 2048, "total_chunk_count": 1}
    assert m.hit("PUT open-upload")[0].headers["Content-Range"] == "bytes 0-2047/2048"
    res = pub(conn, store, m, SLOT + timedelta(minutes=1)).publish(r)
    assert targets(conn)["tiktok"]["url"] == "https://www.tiktok.com/@spacetok/video/77"
    assert res.ref == "instagram:MEDIA,tiktok:v_pub_1"


def test_platform_errors_are_kept_verbatim_and_one_failure_doesnt_stop_the_rest(conn, store, files):  # noqa: F811
    sid = setup(conn, store, ["youtube", "facebook"])
    fb_err = {"error": {"message": "(#100) The video is too short", "code": 100, "error_subcode": 1363019}}
    m = Mock({**yt_routes(processing=("succeeded",)),
              "POST graph.facebook.com/v27.0/P1/video_reels": (400, fb_err)})
    early = SLOT - timedelta(minutes=1)
    r = req(sid, files, ["youtube", "facebook"])
    with pytest.raises(Defer):
        pub(conn, store, m, early).publish(r)
    res = pub(conn, store, m, early + timedelta(minutes=3)).publish(r)
    fb = targets(conn)["facebook"]
    assert fb["status"] == "failed" and fb["error"] == ("Facebook Reels start: (#100) The video is too short "
                                                        "(code 100, subcode 1363019)")
    assert res.ref == "youtube:VID"


def test_every_platform_refusing_fails_the_post(conn, store, files):  # noqa: F811
    sid = setup(conn, store, ["youtube"])
    m = Mock(yt_routes(upload_status=400, upload_body={"error": {"code": 400, "message": "Invalid title",
                                                                  "errors": [{"reason": "invalidTitle"}]}}))
    with pytest.raises(ProviderError) as e:
        pub(conn, store, m, SLOT - timedelta(minutes=1)).publish(req(sid, files, ["youtube"]))
    assert not e.value.retryable and "400 invalidTitle: Invalid title" in str(e.value)


def test_a_server_error_retries_through_the_job(conn, store, files):  # noqa: F811
    sid = setup(conn, store, ["facebook"])
    m = Mock({"POST graph.facebook.com/v27.0/P1/video_reels": (500, {"error": {"message": "Service unavailable", "code": 2}})})
    with pytest.raises(ProviderError) as e:
        pub(conn, store, m, SLOT - timedelta(minutes=1)).publish(req(sid, files, ["facebook"]))
    assert e.value.retryable and targets(conn)["facebook"]["attempts"] == 1


def test_expired_account_parks_the_target_until_reconnect(conn, store, files):  # noqa: F811
    sid = setup(conn, store, ["youtube"])
    conn.execute("update accounts set token_ref = token_ref")
    ref = conn.execute("select token_ref from accounts").fetchone()["token_ref"]
    store.put(ref, {"access_token": "old", "refresh_token": "r", "expires_at": (SLOT - timedelta(days=1)).isoformat()})
    m = Mock({"POST oauth2.googleapis.com/token": (400, {"error": "invalid_grant",
                                                         "error_description": "Token has been expired or revoked."})})
    with pytest.raises(Defer) as d:
        pub(conn, store, m, SLOT - timedelta(hours=6)).publish(req(sid, files, ["youtube"]))
    assert "account reconnect" in d.value.reason
    t = targets(conn)["youtube"]
    assert t["status"] == "waiting_account" and "Token has been expired or revoked." in t["error"]
    assert conn.execute("select status from accounts").fetchone()["status"] == "expired"


def test_instagram_daily_limit_waits(conn, store, files):  # noqa: F811
    sid = setup(conn, store, ["instagram"])
    conn.execute("insert into post_targets (post_id, account_id, platform, status, remote_id, settings)"
                 " select p.id, a.id, 'instagram', 'ready', 'CONT', %s from posts p, accounts a",
                 (json.dumps({"container_at": (SLOT - timedelta(hours=1)).isoformat()}),))
    m = Mock({"GET graph.facebook.com/v27.0/IG1/content_publishing_limit":
              {"data": [{"quota_usage": 50, "config": {"quota_total": 50}}]}})
    with pytest.raises(Defer) as d:
        pub(conn, store, m, SLOT).publish(req(sid, files, ["instagram"]))
    assert d.value.until == SLOT + timedelta(hours=1)
    assert "limit of 50" in targets(conn)["instagram"]["error"]


def test_no_connected_account_is_a_clear_error(conn, store, files):  # noqa: F811
    sid = setup(conn, store, [])
    with pytest.raises(ProviderError) as e:
        pub(conn, store, Mock({}), SLOT).publish(req(sid, files, ["youtube"]))
    assert not e.value.retryable and "no connected account" in str(e.value)


def test_make_publisher_direct():
    from studio.providers import make_publisher
    p = make_publisher({"publish": {"provider": "direct"}, "database_url": "postgresql://x"})
    assert isinstance(p, DirectPublisher) and p.handoff_minutes == 360


# ---------- a post that moves after it was handed (post move / post now; owner note 2026-12-06) ----------

def handed_youtube(conn, store, files, platforms=("youtube",)):  # noqa: F811
    """A post handed six hours early whose YouTube video was uploaded under the old rule (before
    2026-12-07): YouTube holds it private with publishAt = SLOT."""
    from studio import scheduler
    plats = list(platforms)
    sid = setup(conn, store, plats)
    m = Mock({**yt_routes(processing=("succeeded",)), **FB})
    early = SLOT - timedelta(hours=6)
    r = req(sid, files, plats)
    try:
        pub(conn, store, m, early).publish(r)
    except Defer:
        pass
    if "youtube" in plats:
        held_on_youtube(conn)
    if "facebook" in plats:
        held_on_facebook(conn)
    res = pub(conn, store, m, early + timedelta(minutes=3)).publish(r)
    post = conn.execute("update posts set status = 'handed', ref = %s returning id", (res.ref,)).fetchone()
    return sid, m, early, scheduler.get(conn, post["id"])


def test_post_now_while_the_cover_waits_makes_the_video_public(conn, store, files):  # noqa: F811
    """The 2026-12-06 bug: post now came while YouTube processed the video for its cover, and the
    cover step kept the old publishAt. Now the cover step follows the moved slot too."""
    sid = setup(conn, store, ["youtube"])
    m = Mock(yt_routes(processing=("succeeded",)))
    early = SLOT - timedelta(hours=6)
    r = req(sid, files, ["youtube"])
    with pytest.raises(Defer):
        pub(conn, store, m, early).publish(r)
    held_on_youtube(conn, cover="pending")                        # uploaded under the old rule, cover pending
    assert targets(conn)["youtube"]["status"] == "processing"
    now = early + timedelta(minutes=3)
    conn.execute("update posts set slot_at = %s", (now + timedelta(minutes=1),))     # post now
    pub(conn, store, m, now).publish(r)
    upd = json.loads(m.hit("PUT www.googleapis.com/youtube/v3/videos")[0].content)
    assert upd["status"]["privacyStatus"] == "public" and "publishAt" not in upd["status"]
    t = targets(conn)["youtube"]
    assert t["status"] == "live" and t["settings"]["publish_at"] is None and t["settings"]["cover"] == "set"


def test_a_handed_post_moves_on_youtube(conn, store, files):  # noqa: F811
    from studio import scheduler
    _, m, early, row = handed_youtube(conn, store, files)
    assert scheduler.held(conn, row, early) == ["youtube"]
    p = pub(conn, store, m, early)
    conf = {"timezone": "UTC", "slots": ["18:00"], "days_ahead": 7, "lead_minutes": 15}
    res = scheduler.move(conn, row, conf, "2026-12-10 18:00", by="claude", now=early,
                         resync=lambda r, at: p.resync(r["id"], at))
    upd = json.loads(m.hit("PUT www.googleapis.com/youtube/v3/videos")[0].content)
    assert upd["status"]["publishAt"] == "2026-12-10T18:00:00Z" and upd["status"]["privacyStatus"] == "private"
    post = scheduler.get(conn, row["id"])
    assert post["status"] == "handed" and post["slot_at"].isoformat() == "2026-12-10T18:00:00+00:00"
    assert res["platforms"] == ["youtube"] and res["change"]
    assert targets(conn)["youtube"]["settings"]["publish_at"] == "2026-12-10T18:00:00Z"
    # and back: undo asks YouTube for the old time
    scheduler.undo(conn, res["change"], resync=lambda r, at: pub(conn, store, m, early).resync(r["id"], at))
    assert targets(conn)["youtube"]["settings"]["publish_at"] == "2026-12-09T18:00:00Z"


def test_post_now_on_a_handed_post_makes_it_public_on_youtube(conn, store, files):  # noqa: F811
    from studio import scheduler
    _, m, early, row = handed_youtube(conn, store, files)
    now = early + timedelta(minutes=10)
    res = scheduler.post_now(conn, row, by="claude", now=now,
                             resync=lambda r, at: pub(conn, store, m, now).resync(r["id"], at))
    upd = json.loads(m.hit("PUT www.googleapis.com/youtube/v3/videos")[0].content)
    assert upd["status"]["privacyStatus"] == "public"
    assert targets(conn)["youtube"]["status"] == "live"
    post = scheduler.get(conn, row["id"])
    assert post["status"] == "handed" and post["slot_at"] == now.replace(second=0, microsecond=0) + timedelta(minutes=1)
    assert res["synced"][0]["publish_at"] is None
    assert scheduler.held(conn, post, now) == []                 # out: nothing holds it any more
    with pytest.raises(scheduler.SchedulerError, match="none of them holds it"):
        scheduler.post_now(conn, post, now=now, resync=lambda r, at: {"changed": [], "kept": []})


def test_facebook_cant_post_a_scheduled_reel_now_and_says_so(conn, store, files):  # noqa: F811
    from studio import scheduler
    _, m, early, row = handed_youtube(conn, store, files, platforms=("facebook",))
    before = scheduler.get(conn, row["id"])["slot_at"]
    with pytest.raises(scheduler.SchedulerError, match="Facebook kept the old time") as e:
        scheduler.post_now(conn, row, now=early, resync=lambda r, at: pub(conn, store, m, early).resync(r["id"], at))
    assert "stays as it was" in e.value.hint
    assert scheduler.get(conn, row["id"])["slot_at"] == before                   # the DB did not move alone
    assert conn.execute("select count(*) as n from changes where action = 'now'").fetchone()["n"] == 0


def test_youtube_moves_and_facebook_keeps_its_time_is_a_warning(conn, store, files):  # noqa: F811
    from studio import scheduler
    _, m, early, row = handed_youtube(conn, store, files, platforms=("youtube", "facebook"))
    res = scheduler.post_now(conn, row, now=early, resync=lambda r, at: pub(conn, store, m, early).resync(r["id"], at))
    assert res["platforms"] == ["youtube"] and res["kept"][0]["platform"] == "facebook"
    assert any("facebook kept the old time" in w for w in res["warnings"])


def test_a_handed_post_of_another_publisher_still_cannot_move(conn, store, files):  # noqa: F811
    from studio import scheduler
    _, _, early, row = handed_youtube(conn, store, files)
    conn.execute("update posts set provider = 'stub'")
    row = scheduler.get(conn, row["id"])
    with pytest.raises(scheduler.SchedulerError, match="already handed"):
        scheduler.post_now(conn, row, now=early, resync=lambda r, at: pytest.fail("no platform call"))


def test_a_handed_post_youtube_does_not_have_yet_moves_here_only(conn, store, files):  # noqa: F811
    """The 2026-12-07 403: moving needs no YouTube call while the video waits for its time."""
    from studio import scheduler
    sid = setup(conn, store, ["youtube"])
    m = Mock(yt_routes(processing=("succeeded",)))
    early = SLOT - timedelta(hours=6)
    r = req(sid, files, ["youtube"])
    with pytest.raises(Defer):
        pub(conn, store, m, early).publish(r)
    row = scheduler.get(conn, conn.execute("update posts set status = 'handed' returning id").fetchone()["id"])
    assert scheduler.held(conn, row, early) == ["youtube"]
    conf = {"timezone": "UTC", "slots": ["18:00"], "days_ahead": 7, "lead_minutes": 15}
    res = scheduler.move(conn, row, conf, "2026-12-10 18:00", by="claude", now=early,
                         resync=lambda x, at: pub(conn, store, m, early).resync(x["id"], at))
    assert res["platforms"] == ["youtube"] and not m.calls
    post = scheduler.get(conn, row["id"])
    assert post["status"] == "handed" and post["slot_at"].isoformat() == "2026-12-10T18:00:00+00:00"
    with pytest.raises(Defer) as d:
        pub(conn, store, m, SLOT - timedelta(minutes=1)).publish(r)
    assert d.value.until == post["slot_at"] - timedelta(minutes=1) and not m.calls
