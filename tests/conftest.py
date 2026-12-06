import pytest


@pytest.fixture(autouse=True)
def _no_telemetry(monkeypatch):
    """Tests never send usage counts (tests/test_telemetry.py turns them back on with a fake sender)."""
    monkeypatch.setenv("STUDIO_TELEMETRY", "0")


@pytest.fixture(autouse=True)
def _fake_llm_ok(monkeypatch):
    """Tests run Claude features on the fake LLM (tests/test_ideas.py turns this off to check the refusal)."""
    monkeypatch.setenv("STUDIO_FAKE_LLM", "1")
