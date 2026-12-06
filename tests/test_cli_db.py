"""CLI commands that need Postgres (TEST_DATABASE_URL): status, doctor, channel, preview, export."""
import json

import pytest

from studio import cli
from tests.test_cli import run, write_settings
from tests.test_queue import URL, conn  # noqa: F401 - fixture

pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


@pytest.fixture
def repo(tmp_path, monkeypatch, conn):  # noqa: F811
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STUDIO_CONFIG", str(write_settings(tmp_path, URL)))
    return tmp_path


def make_channel(capsys, slug="space", fmt="shorts"):
    rc, data, _ = run(capsys, "channel", "create", slug, "--niche", "space facts", "--audience", "teens",
                      "--format", fmt, "--json")
    assert rc == 0, data


def test_preview_then_export(repo, capsys, conn):  # noqa: F811
    make_channel(capsys)
    rc, data, _ = run(capsys, "preview", "space", "--json")
    assert rc == 1 and "no unused topics" in data["error"] and "topics generate" in data["hint"]
    run(capsys, "topics", "add", "space", "Saturn's rings", "Comets")
    rc, data, cap = run(capsys, "preview", "space", "--json")
    assert rc == 0, cap.err
    assert data["status"] == "done" and data["format"] == "shorts" and data["topic"] == "Saturn's rings"
    assert data["video_key"].endswith("/final.mp4") and data["seconds"] is None
    story = conn.execute("select * from stories where id = %s", (data["story_id"],)).fetchone()
    assert story["meta"]["preview"] is True and story["format"] == "shorts"
    assert conn.execute("select count(*) as n from posts").fetchone()["n"] == 0
    # a preview does not use up the topic: the next preview picks the same one
    from studio import config
    from studio.cli_channels import unused_topics
    ch = config.load_channels(config.load_settings(repo / "studio.yaml"))["space"]
    assert unused_topics(conn, ch, "shorts")[0] == "Saturn's rings"

    rc, out, _ = run(capsys, "export", str(data["story_id"]), "--out", "previews", "--json")
    assert rc == 0 and out["files"][0] == f"previews/space-{data['story_id']}.mp4"
    assert (repo / out["files"][0]).stat().st_size > 1000
    assert any(f.endswith(".jpg") or f.endswith(".png") for f in out["files"][1:])
    rc, out, _ = run(capsys, "export", "999999", "--out", "previews", "--json")
    assert rc == 1 and "no story" in out["error"]


def test_preview_rejects_a_format_the_channel_lacks(repo, capsys):
    make_channel(capsys)
    rc, data, _ = run(capsys, "preview", "space", "--format", "long", "--topic", "x", "--json")
    assert rc == 1 and "no long format" in data["error"]


def test_status_and_channel_commands(repo, capsys, conn):  # noqa: F811
    make_channel(capsys, fmt="both")
    rc, data, _ = run(capsys, "channel", "list", "--json")
    assert rc == 0 and data["channels"] == [{"slug": "space", "enabled": False, "in_config": True}]
    rc, data, _ = run(capsys, "channel", "on", "space", "--json")
    assert rc == 0 and data["enabled"] is True
    rc, data, _ = run(capsys, "channel", "show", "space", "--json")
    assert data["database"] is True and data["enabled"] is True
    assert data["produced_counts"] == {"shorts": {"today": 0, "week": 0}, "long": {"today": 0, "week": 0}}
    rc, data, _ = run(capsys, "story", "add", "space", "long one", "--format", "long", "--json")
    assert rc == 0 and conn.execute("select format from stories where id = %s",
                                    (data["story_id"],)).fetchone()["format"] == "long"
    conn.execute("delete from stories")
    conn.execute("insert into stories (channel, topic, format) values ('space', 't', 'shorts')")
    rc, data, cap = run(capsys, "status", "--json")
    assert rc == 0, cap.err
    rows = {(c["channel"], c["format"]): c for c in data["channels"]}
    assert rows[("space", "shorts")]["produced"] == {"today": 1, "week": 1}
    assert rows[("space", "shorts")]["limits"] == {"per_day": 3, "per_week": None}
    assert rows[("space", "long")]["limits"] == {"per_day": None, "per_week": 2}
    assert data["stories"][0]["topic"] == "t" and data["costs"] == {"today_usd": 0.0, "total_usd": 0.0}
    rc, _, cap = run(capsys, "status")
    assert "produced (today / last 7 days, limit):" in cap.out and "space" in cap.out


def test_doctor_json_checks_have_fixes(repo, capsys):
    rc, data, cap = run(capsys, "doctor", "--json")
    checks = {c["name"]: c for c in data["checks"]}
    assert set(checks) >= {"settings", "database", "channels", "storage", "llm", "tts", "publish", "notify"}
    assert all(set(c) == {"name", "ok", "detail", "fix"} for c in data["checks"])
    assert checks["database"]["ok"] and checks["llm"]["ok"]
    assert (rc == 0) == all(c["ok"] for c in data["checks"]) == data["ok"]
    rc, _, cap = run(capsys, "doctor")
    assert "OK    database" in cap.out


def test_doctor_failure_has_a_fix(repo, capsys, monkeypatch, tmp_path):
    monkeypatch.setenv("STUDIO_CONFIG", str(write_settings(tmp_path, "postgresql://nobody@127.0.0.1:1/x")))
    rc, data, cap = run(capsys, "doctor", "--json")
    db = next(c for c in data["checks"] if c["name"] == "database")
    assert rc == 1 and data["ok"] is False and not db["ok"] and db["fix"]
    rc, _, cap = run(capsys, "doctor")
    assert "FAIL  database" in cap.out and "      fix: " in cap.out


def test_run_once_keeps_its_line(repo, capsys):
    make_channel(capsys)
    rc = cli.main(["run-once", "space", "Smoke topic"])
    out = capsys.readouterr().out
    assert rc == 0 and out.startswith("story ") and ": done" in out.splitlines()[0]
    rc, data, _ = run(capsys, "run-once", "space", "Other", "--json")
    assert rc == 0 and data["status"] == "done" and json.dumps(data)


def test_doctor_wants_an_agent_worker_for_a_skill_channel(repo, capsys):
    import psycopg
    skill = repo / "my-skill"
    skill.mkdir()
    (skill / "SKILL.md").write_text("---\nname: mine\n---\nMake videos.\n")
    rc, data, _ = run(capsys, "channel", "create", "space", "--niche", "space facts", "--audience", "teens",
                      "--skill", str(skill), "--json")
    assert rc == 0 and data["skill"]["name"] == "mine", data
    rc, data, _ = run(capsys, "doctor", "--json")
    check = next(c for c in data["checks"] if c["name"] == "agent workers")
    assert not check["ok"] and "channel space uses a skill but no agent worker is running" in check["detail"]
    assert "compose.agent.yaml" in check["fix"]
    with psycopg.connect(URL, autocommit=True) as worker:       # what an agent worker's listener looks like
        worker.execute("select set_config('application_name', 'studio-worker-agent', false)")
        rc, data, _ = run(capsys, "doctor", "--json")
        assert next(c for c in data["checks"] if c["name"] == "agent workers")["ok"]


def test_preview_queue_returns_at_once(repo, capsys, conn):  # noqa: F811
    from studio.cli_channels import preview_state
    make_channel(capsys)
    run(capsys, "topics", "add", "space", "Saturn's rings")
    rc, data, cap = run(capsys, "preview", "space", "--queue", "--json")
    assert rc == 0, cap.err
    assert data["queued"] and data["seconds"] == 10 and data["look"]["kind"] == "builtin"
    story = conn.execute("select * from stories where id = %s", (data["story_id"],)).fetchone()
    assert story["status"] == "active" and story["meta"] == {"preview": True, "look_test": True, "preview_seconds": 10.0}
    assert conn.execute("select count(*) as n from jobs where story_id = %s", (story["id"],)).fetchone()["n"] == 1
    st = preview_state(conn, story["id"])
    assert st["status"] == "active" and st["video"] is None and st["topic"] == "Saturn's rings"
    rc, data, _ = run(capsys, "preview", "space", "--queue", "--seconds", "3", "--json")
    assert rc == 1 and "at least 5" in data["error"]
