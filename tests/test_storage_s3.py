import pytest

boto3 = pytest.importorskip("boto3")
moto = pytest.importorskip("moto")
from moto import mock_aws  # noqa: E402

from studio.contracts import ProviderError  # noqa: E402
from studio.providers import make_storage  # noqa: E402
from studio.providers.storage_s3 import S3Storage, make_config  # noqa: E402

CONF = {"bucket": "reels", "region": "us-east-1",
        "access_key_id": "test-access-id", "secret_access_key": "test-secret-not-real"}


@pytest.fixture
def s3(monkeypatch):
    for var in ("AWS_PROFILE", "AWS_ENDPOINT_URL", "AWS_ENDPOINT_URL_S3"):
        monkeypatch.delenv(var, raising=False)
    with mock_aws():
        boto3.client("s3", region_name="us-east-1",
                     aws_access_key_id="test-access-id",
                     aws_secret_access_key="test-secret-not-real").create_bucket(Bucket="reels")
        yield


def test_round_trip(s3, tmp_path):
    st = S3Storage(CONF)
    src = tmp_path / "a.txt"
    src.write_text("hello")
    assert not st.exists("stories/1/a.txt")
    st.put("stories/1/a.txt", src)
    assert st.exists("stories/1/a.txt")
    back = tmp_path / "deep" / "dir" / "b.txt"
    st.get("stories/1/a.txt", back)
    assert back.read_text() == "hello"


def test_prefix(s3, tmp_path):
    st = S3Storage({**CONF, "prefix": "/reel-studio/"})
    src = tmp_path / "a.txt"
    src.write_text("x")
    st.put("k/a.txt", src)
    keys = [o["Key"] for o in st.client.list_objects_v2(Bucket="reels")["Contents"]]
    assert keys == ["reel-studio/k/a.txt"]
    assert st.exists("k/a.txt") and not S3Storage(CONF).exists("k/a.txt")
    assert "prefix 'reel-studio/'" in st.check()


def test_missing_key(s3, tmp_path):
    with pytest.raises(FileNotFoundError):
        S3Storage(CONF).get("nope.txt", tmp_path / "x")


@pytest.mark.parametrize("key", ["", "/abs", "a/../b", "..", "a\\b"])
def test_bad_key(key):
    st = S3Storage(CONF, client=object())
    with pytest.raises(ValueError):
        st.exists(key)


def test_check_ok_and_missing_bucket(s3):
    assert S3Storage(CONF).check() == "s3 bucket 'reels' at AWS us-east-1"
    with pytest.raises(ProviderError) as e:
        S3Storage({**CONF, "bucket": "gone"}).check()
    assert e.value.retryable is False and "gone" in str(e.value)
    assert "test-secret-not-real" not in str(e.value)


def test_put_to_missing_bucket_is_not_retryable(s3, tmp_path):
    src = tmp_path / "a.txt"
    src.write_text("x")
    with pytest.raises(ProviderError) as e:
        S3Storage({**CONF, "bucket": "gone"}).put("a.txt", src)
    assert e.value.retryable is False


def test_empty_bucket_rejected():
    with pytest.raises(ProviderError, match="S3_BUCKET"):
        S3Storage({"bucket": ""})


def test_config_and_defaults():
    cfg = make_config("")
    assert cfg.request_checksum_calculation == "when_required"
    assert cfg.response_checksum_validation == "when_required"
    assert cfg.s3 == {"addressing_style": "path"} and cfg.signature_version == "s3v4"
    st = S3Storage({**CONF, "endpoint": "https://example.r2.cloudflarestorage.com", "region": ""})
    assert st.region == "auto"
    assert st.client.meta.config.request_checksum_calculation == "when_required"
    assert st.client.meta.endpoint_url == "https://example.r2.cloudflarestorage.com"
    assert S3Storage({**CONF, "region": ""}).region == "us-east-1"


def test_factory():
    st = make_storage({"storage": {"provider": "s3", "s3": CONF}})
    assert isinstance(st, S3Storage)
