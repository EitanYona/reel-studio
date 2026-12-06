"""skills list and channel skill-check (host commands; the same code runs in `studio`)."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from studio import cli, hostcli, skills
from tests.test_cli import write_settings

ROOT = Path(__file__).resolve().parent.parent


def skill(root: Path, name: str, body: str) -> Path:
    d = root / name
    d.mkdir(parents=True)
    (d / "SKILL.md").write_text(body)
    return d


def test_list_local_finds_video_skills(tmp_path):
    skill(tmp_path, "reels", "---\nname: my-reels\ndescription: Makes a 9:16 video reel.\n---\n# x\n")
    skill(tmp_path, "notes", "---\nname: notes\ndescription: Writes notes.\n---\n")
    skill(tmp_path, "plain", "# Plain\n\nAnimation shots for a video, without front matter.\n")
    (tmp_path / "empty").mkdir()
    got = skills.list_local([tmp_path])
    assert [s["name"] for s in got] == ["plain", "my-reels"]
    assert got[1]["description"] == "Makes a 9:16 video reel." and got[1]["path"] == str((tmp_path / "reels").resolve())
    assert got[0]["description"] == "Animation shots for a video, without front matter."
    assert len(skills.list_local([tmp_path], video_only=False)) == 3
    assert skills.list_local([tmp_path / "missing"]) == []


LOGGED_IN = lambda: (True, "the agent workers have a Claude login")      # noqa: E731


def by_name(res):
    return {c["name"]: c for c in res["checks"]}


def test_check_a_good_folder(tmp_path):
    d = skill(tmp_path, "s", "---\nname: s\n---\nRenders a vertical 1080x1920 video.\n")
    res = skills.check(str(d), "shorts", docker=lambda: (True, "running"), login=LOGGED_IN)
    c = by_name(res)
    assert res["passed"] and res["skill"]["name"] == "s"
    assert c["skill_md"]["ok"] and c["agent_workers"]["ok"] and c["format"]["ok"]
    assert c["follows_folder"]["required"] is False and "--update" in c["follows_folder"]["fix"]
    long = skills.check(str(d), "long", docker=lambda: (True, "running"), login=LOGGED_IN)
    assert by_name(long)["format"]["ok"] is False and long["passed"]          # format is a note, not a blocker


def test_check_failures(tmp_path):
    res = skills.check(str(tmp_path / "nope"), docker=lambda: (False, "Docker is not installed"), login=LOGGED_IN)
    c = by_name(res)
    assert not res["passed"] and res["skill"] is None
    assert not c["skill_md"]["ok"] and c["skill_md"]["fix"]
    assert not c["agent_workers"]["ok"] and "Docker" in c["agent_workers"]["fix"]
    with pytest.raises(skills.SkillError):
        skills.check(str(tmp_path), "square")


def test_cli_commands(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STUDIO_CONFIG", str(write_settings(tmp_path)))
    home = tmp_path / "home"
    skill(home / ".claude" / "skills", "r", "---\nname: r\ndescription: video reels\n---\n")
    monkeypatch.setenv("HOME", str(home))
    assert cli.main(["skills", "list", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] and [s["name"] for s in data["skills"]] == ["r"]
    monkeypatch.setattr(skills, "_docker_status", lambda: (True, "ok"))
    assert cli.main(["channel", "skill-check", str(home / ".claude/skills/r"), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)                  # no .env here: the workers have no login
    assert data["ok"] and not data["passed"] and len(data["checks"]) == 5
    (tmp_path / ".env").write_text("LLM_PROVIDER=claude-code\nCLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat01-x\n")
    assert cli.main(["channel", "skill-check", str(home / ".claude/skills/r"), "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["passed"] and {c["name"]: c for c in data["checks"]}["agent_login"]["ok"]
    assert hostcli.main(["skills", "list", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["skills"][0]["name"] == "r"
    assert hostcli.main(["channel", "skill-check", str(home / ".claude/skills/r"), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["passed"] is True


def test_host_modules_import_without_third_party_packages(tmp_path):
    """./studio.sh runs them with the host's python3: only the standard library may be imported."""
    code = ("import sys, builtins\nreal = builtins.__import__\n"
            "def guard(name, *a, **k):\n"
            "    if name.split('.')[0] in ('yaml', 'httpx', 'psycopg', 'anthropic', 'PIL'):\n"
            "        raise ImportError(name)\n"
            "    return real(name, *a, **k)\nbuiltins.__import__ = guard\n"
            "import studio.hostcli, studio.skills, studio.claudehost, studio.tunnelhost\n"
            "studio.hostcli.skills_list(); print('ok')")
    env = dict(os.environ, HOME=str(tmp_path), PYTHONPATH=str(ROOT))
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env, cwd=tmp_path)
    assert out.stdout.strip() == "ok", out.stderr


def test_check_needs_a_login_for_the_agent_workers(tmp_path):
    """Your own `claude` login (the bridge) can't run a skill: without a token or key in .env the check fails."""
    d = skill(tmp_path, "s", "---\nname: s\n---\nRenders a vertical 1080x1920 video.\n")
    res = skills.check(str(d), "shorts", docker=lambda: (True, "running"),
                       login=lambda: (False, "the agent workers need a Claude token of their own"))
    c = by_name(res)
    assert not res["passed"] and c["agent_login"]["required"] and not c["agent_login"]["ok"]
    assert "claude setup-token" in c["agent_login"]["fix"] and "auth claude" in c["agent_login"]["fix"]


def test_agent_login_status_reads_only_whether_keys_are_set(tmp_path):
    env = tmp_path / ".env"
    ok, detail = skills._agent_login_status(env)
    assert not ok and "init" in detail
    env.write_text("LLM_PROVIDER=claude-code\nPOSTGRES_PASSWORD=x\n")
    ok, detail = skills._agent_login_status(env)
    assert not ok and "token" in detail
    env.write_text("LLM_PROVIDER=claude-code\nCLAUDE_CODE_OAUTH_TOKEN=sk-ant-oat01-secretvalue\n")
    ok, detail = skills._agent_login_status(env)
    assert ok and "secretvalue" not in detail
    env.write_text("ANTHROPIC_API_KEY=sk-ant-api03-x\n")
    assert skills._agent_login_status(env)[0]
    assert skills.agent_login({"CLAUDE_CODE_OAUTH_TOKEN": "  "}) is False
