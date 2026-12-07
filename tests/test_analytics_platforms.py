"""YouTube Analytics reading (yt-analytics.readonly, owner 2026-12-07): no database, a fake HTTP client."""
from datetime import datetime, timezone

import httpx

from studio import analytics as A
from studio.connect import youtube


class FakeHttp:
    def __init__(self):
        self.calls = []

    def get(self, url, params=None, headers=None):
        self.calls.append((url, dict(params or {})))
        p = params or {}
        if url.endswith("/channels"):
            return httpx.Response(200, json={"items": [{"statistics": {"subscriberCount": "10", "viewCount": "500"}}]})
        if url.endswith("/videos"):
            return httpx.Response(200, json={"items": [{"id": "v1", "statistics": {"viewCount": "100"}}]})
        dim = p.get("dimensions")
        rows = {
            "video": (["video", "views", "averageViewPercentage", "averageViewDuration", "subscribersGained",
                       "estimatedMinutesWatched"], [["v1", 90, 71.5, 30, 3, 45]]),
            "elapsedVideoTimeRatio": (["elapsedVideoTimeRatio", "audienceWatchRatio"], [[0.0, 1.0], [0.5, 0.6], [1.0, 0.3]]),
            "insightTrafficSourceType": (["insightTrafficSourceType", "views"], [["SHORTS", 80], ["YT_SEARCH", 10]]),
            "country": (["country", "views"], [["US", 50]]),
            "ageGroup": (["ageGroup", "viewerPercentage"], [["age25-34", 60.0]]),
        }[dim]
        return httpx.Response(200, json={"columnHeaders": [{"name": n} for n in rows[0]], "rows": rows[1]})


ACC = {"remote_id": "UC1", "platform": "youtube", "scopes": list(youtube.SCOPES)}
T = {"id": 7, "remote_id": "v1", "posted": datetime(2026, 12, 1, tzinfo=timezone.utc), "today": None}


def test_reads_watch_and_deep_reports():
    http = FakeHttp()
    acc, out = A._youtube(http, ACC, {"access_token": "x"}, [T])
    raw = out[7]["raw"]
    assert raw["watch"] == {"avg_pct": 71.5, "avg_secs": 30, "subs_gained": 3, "minutes": 45}
    assert raw["deep"]["retention"][-1] == [1.0, 0.3]
    assert raw["deep"]["sources"][0] == ["SHORTS", 80]
    assert raw["deep"]["countries"] == [["US", 50]]
    summary = [p for u, p in http.calls if p.get("dimensions") == "video"][0]
    assert summary["startDate"] == "2026-12-01" and summary["filters"] == "video==v1"


def test_deep_is_read_once_a_day():
    http = FakeHttp()
    today = A._now().date().isoformat()
    t = dict(T, today={"deep": {"day": today, "sources": [["SHORTS", 1]]}})
    _, out = A._youtube(http, ACC, {"access_token": "x"}, [t])
    assert out[7]["raw"]["deep"]["sources"] == [["SHORTS", 1]]
    assert not [p for u, p in http.calls if p.get("dimensions") == "country"]


def test_without_the_scope_only_basic_numbers():
    http = FakeHttp()
    acc = dict(ACC, scopes=list(youtube.SCOPES[:2]))
    _, out = A._youtube(http, acc, {"access_token": "x"}, [T])
    assert "watch" not in out[7]["raw"] and not [u for u, p in http.calls if "youtubeanalytics" in u]
    gap = A.missing(acc)
    assert gap["scope"] == "yt-analytics.readonly" and gap["ready"] is True


def test_sign_in_keeps_the_scopes_google_granted():
    class H:
        def get(self, *a, **k):
            return httpx.Response(200, json={"items": [{"id": "UC1", "snippet": {"title": "c"}}]})
    tok = {"access_token": "x", "scope": f"{youtube.SCOPES[0]} {youtube.SCOPES[1]}"}
    c = youtube.candidates(H(), tok, "youtube")[0]
    assert A.YTA_SCOPE not in c["scopes"]


def test_analytics_refusal_is_kept_not_raised():
    class Refuse(FakeHttp):
        def get(self, url, params=None, headers=None):
            if "youtubeanalytics" in url:
                return httpx.Response(403, json={"error": {"code": 403, "message": "YouTube Analytics API has not been used"}})
            return super().get(url, params, headers)
    acc, out = A._youtube(Refuse(), ACC, {"access_token": "x"}, [T])
    assert "has not been used" in acc["raw"]["analytics_error"]
    assert out[7]["views"] == 100


# ---------- Instagram, Facebook, TikTok (owner 2026-12-07: all platforms) ----------

class Graph:
    def __init__(self, refuse_all=False):
        self.refuse_all, self.calls = refuse_all, []

    def get(self, url, params=None, headers=None):
        p = params or {}
        self.calls.append((url, p))
        if url.endswith("/insights") or url.endswith("/video_insights"):
            ms = p["metric"].split(",")
            if self.refuse_all and len(ms) > 1:
                return httpx.Response(400, json={"error": {"code": 100, "message": "invalid metric"}})
            vals = {"views": 500, "reach": 400, "saved": 7, "shares": 3, "ig_reels_avg_watch_time": 6500,
                    "blue_reels_play_count": 900, "post_video_avg_time_watched": 4000,
                    "post_video_social_actions": {"SHARE": 5}, "post_video_followers": 2,
                    "post_video_retention_graph": {"0": 1.0, "20": 0.5, "40": 0.2}}
            if self.refuse_all and ms[0] == "fb_reels_total_plays":
                return httpx.Response(400, json={"error": {"code": 100, "message": "invalid metric"}})
            return httpx.Response(200, json={"data": [{"name": m, "values": [{"value": vals[m]}]} for m in ms if m in vals]})
        return httpx.Response(200, json={"followers_count": 10, "like_count": 4, "comments_count": 1,
                                         "likes": {"summary": {"total_count": 4}}, "comments": {"summary": {"total_count": 1}}})


def test_instagram_reads_views_and_watch_time():
    acc = {"remote_id": "ig1", "platform": "instagram", "scopes": ["instagram_manage_insights"]}
    _, out = A._instagram(Graph(), acc, {"access_token": "x"}, [{"id": 1, "remote_id": "m1"}])
    assert out[1]["views"] == 500 and out[1]["saves"] == 7 and out[1]["raw"]["watch"]["avg_secs"] == 6.5


def test_facebook_reads_reel_plays_and_drop_off_even_if_a_metric_is_refused():
    acc = {"remote_id": "pg", "platform": "facebook", "scopes": ["read_insights"]}
    _, out = A._facebook(Graph(refuse_all=True), acc, {"access_token": "x"}, [{"id": 2, "remote_id": "r1"}])
    r = out[2]
    assert r["views"] == 900 and r["shares"] == 5
    assert r["raw"]["watch"]["avg_secs"] == 4.0 and r["raw"]["watch"]["subs_gained"] == 2
    assert r["raw"]["deep"]["retention"] == [[0.0, 1.0], [0.5, 0.5], [1.0, 0.2]]


class TT:
    def __init__(self):
        self.calls = []

    def request(self, method, url, headers=None, params=None, json=None):
        self.calls.append((method, url, json))
        if url.endswith("/user/info/"):
            return httpx.Response(200, json={"data": {"user": {"follower_count": 42}}, "error": {"code": "ok"}})
        return httpx.Response(200, json={"data": {"videos": [{"id": "735", "view_count": 1200, "like_count": 30,
                                                              "comment_count": 2, "share_count": 4}]},
                                         "error": {"code": "ok"}})


def test_tiktok_reads_videos_by_the_id_in_their_address():
    acc = {"remote_id": "o1", "platform": "tiktok", "scopes": ["user.info.basic", "video.list", "user.info.stats"]}
    t = {"id": 3, "remote_id": "publish_x", "url": "https://www.tiktok.com/@me/video/735"}
    a, out = A._tiktok(TT(), acc, {"access_token": "x"}, [t, {"id": 4, "remote_id": "p2", "url": None}])
    assert a["followers"] == 42
    assert out == {3: {"views": 1200, "likes": 30, "comments": 2, "shares": 4, "raw": {"video": {
        "id": "735", "view_count": 1200, "like_count": 30, "comment_count": 2, "share_count": 4}}}}


def test_tiktok_without_the_scopes_reads_nothing():
    http = TT()
    a, out = A._tiktok(http, {"remote_id": "o1", "platform": "tiktok", "scopes": ["user.info.basic"]},
                       {"access_token": "x"}, [{"id": 3, "remote_id": "p", "url": "https://www.tiktok.com/@me/video/1"}])
    assert out == {} and not http.calls and A.missing({"platform": "tiktok", "scopes": []})["ready"] is False


def test_meta_and_tiktok_ask_analytics_permissions_only_when_on():
    from studio.connect import analytics_on, meta, tiktok
    assert "read_insights" not in meta.auth_url("id", "r", "s", "c", "facebook")
    assert "read_insights" in meta.auth_url("id", "r", "s", "c", "facebook", analytics=True)
    assert "video.list" not in tiktok.auth_url("id", "r", "s", "c", "tiktok")
    assert "video.list" in tiktok.auth_url("id", "r", "s", "c", "tiktok", analytics=True)
    assert analytics_on("youtube", {}) and not analytics_on("meta", {}) and analytics_on("meta", {"META_ANALYTICS": "1"})


def test_meta_learns_the_accepted_metrics_on_the_first_video():
    class Count(Graph):
        def get(self, url, params=None, headers=None):
            p = params or {}
            if url.endswith("/video_insights") and "total_video_views" in p.get("metric", "").split(","):
                self.calls.append((url, p))
                return httpx.Response(400, json={"error": {"code": 100, "message": "invalid metric"}})
            return super().get(url, params, headers)
    http = Count()
    acc = {"remote_id": "pg", "platform": "facebook", "scopes": ["read_insights"]}
    _, out = A._facebook(http, acc, {"access_token": "x"}, [{"id": 1, "remote_id": "a"}, {"id": 2, "remote_id": "b"}])
    second = [p for u, p in http.calls if u.endswith("b/video_insights")]
    assert len(second) == 1 and "total_video_views" not in second[0]["metric"]
    assert out[2]["views"] == 900
