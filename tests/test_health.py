import time

from studio import health


def test_health_check_fresh_stale_missing(tmp_path, monkeypatch):
    hb = tmp_path / "hb"
    monkeypatch.setattr(health, "HEARTBEAT", hb)
    assert health.check()[0] is False
    hb.write_text(str(time.time()))
    assert health.check()[0] is True
    hb.write_text(str(time.time() - 500))
    ok, detail = health.check()
    assert ok is False and "old" in detail
