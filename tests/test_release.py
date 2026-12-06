"""A handed post stays changeable until it is live (studio/release.py, owner note 2026-12-06): the
window, what each platform still allows, and the Direct publisher's update/remove. Needs TEST_DATABASE_URL."""
import json
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from studio import release, scheduler
from studio.cli_common import CliError
from tests.test_connect_publish import (  # noqa: F401
    FB,
    SLOT,
    files,
    handed_youtube,
    pub,
    setup,
    store,
    targets,
    yt_routes,
)
from tests.test_queue import URL, conn  # noqa: F401 - fixture
from tests.test_scheduler import NOW, booked, needs_db

pytestmark = needs_db


def _handed(conn, row, provider="direct", slot=None):  # noqa: F811
    conn.execute("update posts set status = 'handed', provider = %s, slot_at = coalesce(%s, slot_at) where id = %s",
                 (provider, slot, row["id"]))
    return scheduler.get(conn, row["id"])


def _target(conn, row, platform, status, remote_id=None):  # noqa: F811
    acc = conn.execute("insert into accounts (platform, remote_id, handle, token_ref) values (%s, %s, '@a', %s)"
                       " returning id", (platform, f"r-{platform}-{status}", f"t-{platform}-{status}")).fetchone()
    conn.execute("insert into post_targets (post_id, account_id, platform, status, remote_id) values (%s, %s, %s, %s, %s)",
                 (row["id"], acc["id"], platform, status, remote_id))


# ---------- the window ----------

def test_our_post_is_open(conn):  # noqa: F811
    row = booked(conn, "A day on Venus")
    w = release.window(conn, row, now=NOW)
    assert w["open"] and not w["handed"] and w["why"] is None


def test_handed_post_past_its_slot_is_closed(conn):  # noqa: F811
    row = _handed(conn, booked(conn, "A day on Venus"), slot=NOW - timedelta(hours=1))
    _target(conn, row, "youtube", "scheduled", "VID")
    w = release.window(conn, row, now=NOW)
    assert not w["open"] and w["handed"] and "live" in w["why"]
    row = _handed(conn, row, slot=datetime.now(UTC) - timedelta(minutes=5))
    with pytest.raises(CliError, match="can't change any more: it is live"):
        release.need_open(conn, row)                 # need_open checks against the real clock


def test_direct_handed_youtube_scheduled_is_open(conn):  # noqa: F811
    row = _handed(conn, booked(conn, "A day on Venus"))
    _target(conn, row, "youtube", "scheduled", "VID")
    w = release.window(conn, row, now=NOW - timedelta(days=1))
    assert w["open"] and w["handed"]
    assert w["targets"] == [{"platform": "youtube", "status": "scheduled", "can": ["caption", "settings", "remove"],
                             "why": None}]


def test_tiktok_sent_is_locked_with_a_reason(conn):  # noqa: F811
    can, why = release.target_can({"platform": "tiktok", "status": "sent", "remote_id": "PUB1"})
    assert can == [] and "TikTok" in why
    can, why = release.target_can({"platform": "tiktok", "status": "queued", "remote_id": None})
    assert can == ["caption", "settings", "remove"] and why is None
    assert release.target_can({"platform": "facebook", "status": "scheduled", "remote_id": "FBV"}) == (
        ["caption", "remove"], None)
    row = _handed(conn, booked(conn, "A day on Venus"))
    _target(conn, row, "tiktok", "sent", "PUB1")
    w = release.window(conn, row, now=NOW - timedelta(days=1))
    assert not w["open"] and "TikTok" in w["why"]


def test_direct_with_only_live_targets_is_closed(conn):  # noqa: F811
    row = _handed(conn, booked(conn, "A day on Venus"))
    _target(conn, row, "youtube", "live", "VID")
    _target(conn, row, "facebook", "skipped", "FBV")
    w = release.window(conn, row, now=NOW - timedelta(days=1))
    assert not w["open"] and w["handed"] and "live on youtube" in w["why"]


def test_unknown_provider_handed_is_closed_and_postiz_open(conn):  # noqa: F811
    row = _handed(conn, booked(conn, "A day on Venus"), provider="stub")
    assert not release.window(conn, row, now=NOW - timedelta(days=1))["open"]
    row = _handed(conn, row, provider="postiz")
    assert release.window(conn, row, now=NOW - timedelta(days=1))["open"]


# ---------- DirectPublisher.update / remove ----------

def _yt_get_with_snippet(req):
    return httpx.Response(200, json={"items": [{
        "id": "VID", "processingDetails": {"processingStatus": "succeeded"},
        "snippet": {"title": "A day on Venus", "description": "old", "tags": ["old"], "categoryId": "28",
                    "publishedAt": "2026-12-09T12:00:00Z", "channelId": "UC1", "thumbnails": {}}}]})


def test_youtube_update_rewrites_snippet_and_keeps_category(conn, store, files):  # noqa: F811
    _, m, early, row = handed_youtube(conn, store, files)
    m.routes["GET www.googleapis.com/youtube/v3/videos"] = _yt_get_with_snippet
    puts_before = len(m.hit("PUT www.googleapis.com/youtube/v3/videos"))
    res = pub(conn, store, m, early).update(
        row, title="Venus, slowly", caption="Venus spins backwards",
        platforms=[{"platform": "youtube", "settings": {"tags": ["space", "venus"]}}])
    assert res == {"changed": [{"platform": "youtube"}], "kept": []}
    get = m.hit("GET www.googleapis.com/youtube/v3/videos")[-1]
    assert get.url.params["id"] == "VID" and get.url.params["part"] == "snippet,status"
    puts = m.hit("PUT www.googleapis.com/youtube/v3/videos")
    assert len(puts) == puts_before + 1
    put = puts[-1]
    assert put.url.params["part"] == "snippet,status"
    body = json.loads(put.content)
    sn = body["snippet"]
    assert body["id"] == "VID" and sn["categoryId"] == "28" and sn["title"] == "Venus, slowly"
    assert sn["description"] == "Venus spins backwards" and sn["tags"] == ["space", "venus"]
    assert not {"publishedAt", "channelId", "thumbnails"} & set(sn)
    assert body["status"]["publishAt"] == "2026-12-09T18:00:00Z"          # still held for its slot
    t = targets(conn)["youtube"]
    assert t["status"] == "scheduled" and t["settings"]["tags"] == ["space", "venus"]


def test_youtube_remove_deletes_and_skips_the_target(conn, store, files):  # noqa: F811
    _, m, early, row = handed_youtube(conn, store, files)
    m.routes["DELETE www.googleapis.com/youtube/v3/videos"] = lambda r: httpx.Response(204)
    res = pub(conn, store, m, early).remove(row)
    assert res == {"removed": [{"platform": "youtube"}], "kept": []}
    (d,) = m.hit("DELETE www.googleapis.com/youtube/v3/videos")
    assert d.url.params["id"] == "VID"
    t = targets(conn)["youtube"]
    assert t["status"] == "skipped" and "taken off" in t["error"]


def test_an_http_error_is_kept_not_raised(conn, store, files):  # noqa: F811
    _, m, early, row = handed_youtube(conn, store, files)
    m.routes["GET www.googleapis.com/youtube/v3/videos"] = (403, {"error": {"message": "forbidden"}})
    m.routes["DELETE www.googleapis.com/youtube/v3/videos"] = (403, {"error": {"message": "forbidden"}})
    p = pub(conn, store, m, early)
    res = p.update(row, title="T", caption="C", platforms=[{"platform": "youtube", "settings": {}}])
    assert res["changed"] == [] and res["kept"][0]["platform"] == "youtube" and "videos.list" in res["kept"][0]["reason"]
    res = p.remove(row)
    assert res["removed"] == [] and res["kept"][0]["platform"] == "youtube"
    assert targets(conn)["youtube"]["status"] == "scheduled"           # left as it was


def test_instagram_ready_container_is_dropped_on_update(conn, store, files):  # noqa: F811
    from studio.providers.publish_direct import DirectPublisher  # noqa: F401 - pub() builds it
    from tests.test_connect import Mock
    sid = setup(conn, store, ["instagram"])
    post = conn.execute("update posts set status = 'handed' where story_id = %s returning id", (sid,)).fetchone()
    acc = conn.execute("select id from accounts where platform = 'instagram'").fetchone()
    conn.execute("insert into post_targets (post_id, account_id, platform, status, remote_id, settings)"
                 " values (%s, %s, 'instagram', 'ready', 'CONT1', %s)",
                 (post["id"], acc["id"], json.dumps({"container_at": "2026-12-09T12:00:00Z", "caption": "old"})))
    row = scheduler.get(conn, post["id"])
    m = Mock({})
    early = SLOT - timedelta(hours=6)
    res = pub(conn, store, m, early).update(row, title="T", caption="new",
                                            platforms=[{"platform": "instagram", "settings": {"caption": "new"}}])
    assert res == {"changed": [{"platform": "instagram"}], "kept": []}
    t = targets(conn)["instagram"]
    assert t["status"] == "queued" and t["remote_id"] is None and t["run_after"] == early
    assert t["settings"]["caption"] == "new" and "container_at" not in t["settings"]
    assert m.calls == []                                               # nothing to send: the next step makes a new one


def test_instagram_processing_can_only_be_removed():
    can, why = release.target_can({"platform": "instagram", "status": "processing", "remote_id": "CONT"})
    assert can == ["remove"] and "Instagram" in why


def test_youtube_uploaded_early_while_tiktok_waits_locks_the_cover(conn, store, files):  # noqa: F811
    """Direct Connect uploads to YouTube hours early; the post stays 'scheduled' until TikTok goes at its
    minute. It is already uploaded: still open for caption/settings, but the cover is fixed."""
    from studio.cli_posts import set_cover
    from studio.contracts import Defer
    from tests.test_connect import Mock
    from tests.test_connect_publish import req
    sid = setup(conn, store, ["youtube", "tiktok"])
    m = Mock(yt_routes(processing=("succeeded",)))
    early = SLOT - timedelta(hours=6)
    r = req(sid, files, ["youtube", "tiktok"])
    for at in (early, early + timedelta(minutes=3)):
        with pytest.raises(Defer):                                 # TikTok waits for the slot
            pub(conn, store, m, at).publish(r)
    t = targets(conn)
    assert t["youtube"]["status"] == "scheduled" and t["youtube"]["remote_id"] == "VID"
    assert t["tiktok"]["status"] == "queued" and not m.hit("POST open.tiktokapis.com")
    row = scheduler.get(conn, conn.execute("select id from posts where story_id = %s", (sid,)).fetchone()["id"])
    assert row["status"] == "scheduled"
    w = release.window(conn, row, now=early)
    assert w["uploaded"] and w["open"] and not w["handed"]
    assert release.needs_sync(conn, row)
    with pytest.raises(CliError, match="cover is fixed"):
        set_cover(conn, None, row, frame_s=1.0)
