import pytest


@pytest.fixture(autouse=True)
def _no_telemetry(monkeypatch):
    """Tests never send usage counts (tests/test_telemetry.py turns them back on with a fake sender)."""
    monkeypatch.setenv("STUDIO_TELEMETRY", "0")
