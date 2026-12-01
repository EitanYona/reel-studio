import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from studio.contracts import ProviderError, PublishRequest
from studio.providers import make_publisher
from studio.providers.publish_fake import FakePublisher
from studio.providers.publish_postiz import PostizPublisher

KEY = "test-key-not-real"
URL = "http://postiz.test/api"

INTEGRATIONS = [
    {"id": "yt1", "name": "My channel", "identifier": "youtube", "disabled": False},
    {"id": "yt2", "name": "Other channel", "identifier": "youtube", "disabled": False},
    {"id": "ig1", "name": "insta", "identifier": "instagram-standalone", "disabled": False},
    {"id": "tt0", "name": "old tiktok", "identifier": "tiktok", "disabled": True},
    {"id": "tt1", "name": "tok", "identifier": "tiktok", "disabled": False},
]


def make_req(tmp_path, platforms):
    video = tmp_path / "final.mp4"
    video.write_bytes(b"not really a video")
    when = datetime(2026, 12, 2, 18, 30, tzinfo=timezone(timedelta(hours=2)))
    return PublishRequest(story_id=7, channel="demo", title="T" * 120, caption="hello #tag",
                          video=video, cover=None, when=when, platforms=platforms)


class Server:
    """Records requests; answers like Postiz."""

    def __init__(self, integrations=INTEGRATIONS, posts_status=200, posts_body=None):
        self.integrations = integrations
        self.posts_status = posts_status
        self.posts_body = posts_body
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if request.headers.get("authorization") != KEY:
            return httpx.Response(401, json={"msg": "Invalid API key"})
        if path == "/api/public/v1/is-connected":
            return httpx.Response(200, json={"connected": True})
        if path == "/api/public/v1/integrations":
            return httpx.Response(200, json=self.integrations)
        if path == "/api/public/v1/upload":
            return httpx.Response(200, json={"id": "m1", "path": "http://postiz.test/uploads/a.mp4"})
        if path == "/api/public/v1/posts":
            if self.posts_status != 200:
                return httpx.Response(self.posts_status, text=self.posts_body or "nope")
            body = json.loads(request.content)
            return httpx.Response(200, json=[{"postId": f"p{i}", "integration": p["integration"]["id"]}
                                             for i, p in enumerate(body["posts"])])
        return httpx.Response(404, text="not found")

    def posts_body_sent(self):
        r = [r for r in self.requests if r.url.path.endswith("/posts")][-1]
        return json.loads(r.content)


def pub(server, url=URL, key=KEY):
    return PostizPublisher({"url": url, "api_key": key},
                           client=httpx.Client(transport=httpx.MockTransport(server)))


def test_publish_posts_exact_body(tmp_path):
    s = Server()
    platforms = [
        {"platform": "youtube", "account": "Other channel", "settings": {"type": "unlisted"}},
        {"platform": "instagram"},
        {"platform": "tiktok", "settings": {"comment": False}},
        {"platform": "x"},
    ]
    s.integrations = INTEGRATIONS + [{"id": "x1", "name": "me", "identifier": "x"}]
    res = pub(s).publish(make_req(tmp_path, platforms))

    body = s.posts_body_sent()
    assert body["type"] == "schedule"
    assert body["date"] == "2026-12-02T16:30:00.000Z"
    assert body["shortLink"] is False and body["tags"] == []
    image = [{"id": "m1", "path": "http://postiz.test/uploads/a.mp4"}]
    yt, ig, tt, x = body["posts"]
    assert yt["integration"] == {"id": "yt2"}
    assert yt["value"] == [{"content": "hello #tag", "image": image}]
    assert yt["settings"] == {"title": "T" * 100, "type": "unlisted", "__type": "youtube"}
    assert ig["integration"] == {"id": "ig1"}
    assert ig["settings"] == {"post_type": "post", "__type": "instagram-standalone"}
    assert tt["integration"] == {"id": "tt1"}  # disabled tt0 skipped
    assert tt["settings"]["comment"] is False and tt["settings"]["duet"] is False
    assert tt["settings"]["privacy_level"] == "PUBLIC_TO_EVERYONE"
    assert tt["settings"]["content_posting_method"] == "DIRECT_POST"
    assert tt["settings"]["__type"] == "tiktok"
    assert x["settings"] == {"who_can_reply_post": "everyone", "__type": "x"}

    uploads = [r for r in s.requests if r.url.path.endswith("/upload")]
    assert len(uploads) == 1 and b'name="file"' in uploads[0].content
    assert all(r.headers["authorization"] == KEY for r in s.requests)
    assert res.ref == "p0,p1,p2,p3"
    assert res.detail["date"] == "2026-12-02T16:30:00.000Z"
    assert res.detail["integrations"][0] == {"platform": "youtube", "id": "yt2", "name": "Other channel"}


def test_account_matches_id_and_url_with_public_v1(tmp_path):
    s = Server()
    p = pub(s, url=URL + "/public/v1/")
    p.publish(make_req(tmp_path, [{"platform": "youtube", "account": "yt2"}]))
    assert s.posts_body_sent()["posts"][0]["integration"] == {"id": "yt2"}
    assert not any("/public/v1/public/v1" in str(r.url) for r in s.requests)


def test_missing_platform_is_not_retryable(tmp_path):
    s = Server()
    with pytest.raises(ProviderError, match="linkedin") as e:
        pub(s).publish(make_req(tmp_path, [{"platform": "youtube"}, {"platform": "linkedin"}]))
    assert not e.value.retryable
    with pytest.raises(ProviderError, match="Nope"):
        pub(s).publish(make_req(tmp_path, [{"platform": "youtube", "account": "Nope"}]))
    assert not any(r.url.path.endswith(("/upload", "/posts")) for r in s.requests)


def test_only_disabled_match_fails(tmp_path):
    s = Server(integrations=[{"id": "tt0", "name": "t", "identifier": "tiktok", "disabled": True}])
    with pytest.raises(ProviderError, match="tiktok"):
        pub(s).publish(make_req(tmp_path, [{"platform": "tiktok"}]))


@pytest.mark.parametrize("status,retryable", [(429, True), (500, True), (503, True),
                                              (400, False), (403, False), (404, False), (413, False)])
def test_status_retryable(tmp_path, status, retryable):
    s = Server(posts_status=status, posts_body="something went wrong")
    with pytest.raises(ProviderError) as e:
        pub(s).publish(make_req(tmp_path, [{"platform": "youtube"}]))
    assert e.value.retryable is retryable
    assert str(status) in str(e.value) and "something went wrong" in str(e.value)


def test_network_error_retryable_and_key_hidden(tmp_path):
    def boom(request):
        raise httpx.ConnectError(f"refused {request.headers.get('authorization')}")
    p = PostizPublisher({"url": URL, "api_key": KEY},
                        client=httpx.Client(transport=httpx.MockTransport(boom)))
    with pytest.raises(ProviderError) as e:
        p.check()
    assert e.value.retryable and KEY not in str(e.value) and "unreachable" in str(e.value)


def test_key_never_in_error_text(tmp_path):
    s = Server(posts_status=400, posts_body=f"bad request, your key {KEY} is fine")
    with pytest.raises(ProviderError) as e:
        pub(s).publish(make_req(tmp_path, [{"platform": "youtube"}]))
    assert KEY not in str(e.value) and "***" in str(e.value)


def test_check_messages():
    s = Server()
    msg = pub(s).check()
    assert msg == f"postiz at {URL}, 4 channels: youtube, youtube, instagram-standalone, tiktok"
    assert [r.url.path for r in s.requests] == ["/api/public/v1/is-connected", "/api/public/v1/integrations"]

    with pytest.raises(ProviderError, match="401") as e:
        pub(Server(), key="wrong-test-key").check()
    assert not e.value.retryable and "wrong-test-key" not in str(e.value)

    for conf in ({"url": URL}, {"api_key": KEY}, {}):
        with pytest.raises(ProviderError, match="not set") as e:
            PostizPublisher(conf, client=httpx.Client(transport=httpx.MockTransport(Server()))).check()
        assert not e.value.retryable


def test_fake_publisher(tmp_path):
    req = make_req(tmp_path, [{"platform": "youtube"}, {"platform": "tiktok"}])
    f = FakePublisher({"fail_times": 2})
    assert f.check() == "fake publisher (nothing is posted)"
    for _ in range(2):
        with pytest.raises(ProviderError) as e:
            f.publish(req)
        assert e.value.retryable
    res = f.publish(req)
    assert res.ref == f"fake-7-{int(req.when.timestamp())}"
    assert res.detail == {"platforms": ["youtube", "tiktok"], "date": "2026-12-02T16:30:00.000Z"}
    assert f.published == [req]


def test_factory():
    assert make_publisher({}) is None
    assert isinstance(make_publisher({"publish": {"provider": "fake"}}), FakePublisher)
    p = make_publisher({"publish": {"provider": "postiz", "postiz": {"url": URL, "api_key": KEY}}})
    assert isinstance(p, PostizPublisher) and p.api == URL + "/public/v1"


def test_exact_identifier_preferred_over_alias(tmp_path):
    s = Server(integrations=[{"id": "a", "name": "s", "identifier": "instagram-standalone"},
                             {"id": "b", "name": "i", "identifier": "instagram"}])
    pub(s).publish(make_req(tmp_path, [{"platform": "instagram"}]))
    assert s.posts_body_sent()["posts"][0]["settings"]["__type"] == "instagram"
