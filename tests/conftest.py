import pytest


@pytest.fixture(autouse=True)
def _no_setup_logs_in_repo(monkeypatch, tmp_path):
    """Tests write the setup chat's log and the installer's log to a temp folder, not .setup-logs/."""
    monkeypatch.setenv("STUDIO_LOG_DIR", str(tmp_path / "setup-logs"))


@pytest.fixture(autouse=True)
def _no_telemetry(monkeypatch):
    """Tests never send usage counts (tests/test_telemetry.py turns them back on with a fake sender)."""
    monkeypatch.setenv("STUDIO_TELEMETRY", "0")


@pytest.fixture(autouse=True)
def _no_browser(monkeypatch):
    """Tests never open a real browser: `account connect` used to open fake Google and Facebook
    sign-in pages in the owner's Chrome on every test run (owner, 2026-12-06)."""
    import webbrowser
    for name in ("open", "open_new", "open_new_tab"):
        monkeypatch.setattr(webbrowser, name, lambda *a, **k: True)


@pytest.fixture(autouse=True)
def _fake_llm_ok(monkeypatch):
    """Tests run Claude features on the fake LLM (tests/test_ideas.py turns this off to check the refusal)."""
    monkeypatch.setenv("STUDIO_FAKE_LLM", "1")
