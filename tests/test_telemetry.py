"""Anonymous usage counts (studio/telemetry.py, docs/telemetry.md)."""
from __future__ import annotations

import pytest

from studio import telemetry


@pytest.fixture
def sent(monkeypatch, tmp_path):
    for k in ("STUDIO_TELEMETRY", "DO_NOT_TRACK", "POSTHOG_KEY", "POSTHOG_HOST", "STUDIO_INSTALL_ID"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("POSTHOG_KEY", "phc_test")
    monkeypatch.chdir(tmp_path)
    telemetry._env_cache.clear()
    calls = []
    monkeypatch.setattr(telemetry, "_send", lambda url, body: calls.append((url, body)))
    yield calls
    telemetry._env_cache.clear()


def test_ensure_install_id_writes_env_once(sent, tmp_path):
    env = tmp_path / ".env"
    first, created = telemetry.ensure_install_id(env)
    assert created and telemetry.ID.match(first)
    assert f"STUDIO_INSTALL_ID={first}" in env.read_text()
    again, created = telemetry.ensure_install_id(env)
    assert again == first and not created


def test_setup_id_file_is_reused_by_init(sent, tmp_path):
    env = tmp_path / ".env"
    early, made = telemetry.ensure_id_file(env)
    assert made and not env.exists()                  # the setup chat never creates .env
    later, created = telemetry.ensure_install_id(env)
    assert later == early and created                 # same id; counted as installed once


def test_capture_sends_only_allowed_props(sent, tmp_path):
    env = tmp_path / ".env"
    telemetry.ensure_install_id(env)
    assert telemetry.capture("video_created", {"stage": "render", "topic": "secret topic",
                                               "path": "x" * 200}, env_file=env, wait=True)
    url, body = sent[0]
    assert url == "https://us.i.posthog.com/i/v0/e/"
    props = body["properties"]
    assert "topic" not in props and props["stage"] == "render" and len(props["path"]) == 80
    assert props["$process_person_profile"] is False and props["$geoip_disable"] is True
    assert body["distinct_id"] == telemetry.install_id(env)


@pytest.mark.parametrize("var,value", [("STUDIO_TELEMETRY", "0"), ("STUDIO_TELEMETRY", "off"), ("DO_NOT_TRACK", "1")])
def test_off_switches(sent, tmp_path, monkeypatch, var, value):
    env = tmp_path / ".env"
    telemetry.ensure_install_id(env)
    monkeypatch.setenv(var, value)
    assert not telemetry.capture("studio_started", env_file=env)
    assert sent == []


def test_off_switch_in_dotenv(sent, tmp_path):
    env = tmp_path / ".env"
    env.write_text("STUDIO_TELEMETRY=0\n")
    telemetry.ensure_install_id(env)
    assert not telemetry.capture("studio_started", env_file=env)


def test_no_key_or_no_id_sends_nothing(sent, tmp_path, monkeypatch):
    env = tmp_path / ".env"
    assert not telemetry.capture("studio_started", env_file=env)     # no id yet
    telemetry.ensure_install_id(env)
    monkeypatch.delenv("POSTHOG_KEY")
    monkeypatch.setattr(telemetry, "DEFAULT_KEY", "")
    assert not telemetry.capture("studio_started", env_file=env)
    assert sent == []


def test_page_events_are_checked(sent, tmp_path):
    env = tmp_path / ".env"
    telemetry.ensure_install_id(env)
    assert not telemetry.page_event("dashboard", {"event": "video_created"}, env_file=env)   # not a page event
    assert not telemetry.page_event("dashboard", "nope", env_file=env)
    assert telemetry.page_event("setup", {"event": "onboarding_step", "props": {"step": "about", "answer": "my niche"}},
                                env_file=env)
    telemetry.flush()
    props = sent[0][1]["properties"]
    assert props["page"] == "setup" and props["step"] == "about" and "answer" not in props


def test_send_failure_is_swallowed(monkeypatch, tmp_path):
    monkeypatch.delenv("STUDIO_TELEMETRY", raising=False)
    monkeypatch.setenv("POSTHOG_KEY", "phc_test")
    monkeypatch.setenv("POSTHOG_HOST", "http://127.0.0.1:9")     # nothing listens there
    telemetry._env_cache.clear()
    env = tmp_path / ".env"
    telemetry.ensure_install_id(env)
    assert telemetry.capture("studio_started", env_file=env, wait=True)
