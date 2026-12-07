from datetime import datetime, timedelta, timezone

import pytest

from studio.contracts import ProviderError, PublishRequest
from studio.providers import make_publisher
from studio.providers.publish_fake import FakePublisher


def make_req(tmp_path, platforms):
    video = tmp_path / "final.mp4"
    video.write_bytes(b"not really a video")
    when = datetime(2026, 12, 2, 18, 30, tzinfo=timezone(timedelta(hours=2)))
    return PublishRequest(story_id=7, channel="demo", title="T" * 120, caption="hello #tag",
                          video=video, cover=None, when=when, platforms=platforms)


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
