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
    assert raw["yta"] == {"avg_pct": 71.5, "avg_secs": 30, "subs_gained": 3, "minutes": 45}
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
    assert "yta" not in out[7]["raw"] and not [u for u, p in http.calls if "youtubeanalytics" in u]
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
