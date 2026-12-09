"""The ready-made image (scripts/image.sh) and the setup chat's waiting for it."""
import os
import subprocess
import time
from pathlib import Path

from studio.onboard import actions, server

ROOT = Path(__file__).resolve().parents[1]


def run(tmp_path, pull_ok: bool, env_text: str = "", dirty: bool = False):
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "image.sh").write_text((ROOT / "scripts" / "image.sh").read_text())
    (repo / "Dockerfile").write_text("FROM scratch\n")
    git = ["git", "-c", "user.email=a@b.c", "-c", "user.name=t"]
    for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "x"]):
        subprocess.run(git + args, cwd=repo, check=True)
    if dirty:
        (repo / "Dockerfile").write_text("FROM scratch\n# mine\n")
    (repo / ".env").write_text(env_text)
    calls = tmp_path / "calls"
    docker = tmp_path / "bin" / "docker"
    docker.parent.mkdir()
    docker.write_text(f'#!/bin/sh\necho "$1" >> {calls}\n'
                      f'[ "$1" = image ] && exit 1\n[ "$1" = pull ] && exit {0 if pull_ok else 1}\nexit 0\n')
    docker.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("STUDIO_")}
    env["PATH"] = f"{docker.parent}{os.pathsep}{env['PATH']}"
    subprocess.run(["bash", "scripts/image.sh", "get"], cwd=repo, env=env, check=True)
    return calls.read_text().split()


def test_downloads_the_ready_made_image(tmp_path):
    assert run(tmp_path, pull_ok=True) == ["image", "image", "pull", "tag"]


def test_builds_when_there_is_none(tmp_path):
    assert run(tmp_path, pull_ok=False)[-2:] == ["pull", "build"]


def test_builds_for_a_claude_token(tmp_path):
    assert run(tmp_path, True, env_text="CLAUDE_CODE_OAUTH_TOKEN=abc\n") == ["image", "build"]


def test_builds_changed_code(tmp_path):
    assert run(tmp_path, True, dirty=True) == ["image", "build"]


def get_existing(tmp_path, env_text: str, published: bool):
    """image.sh get when reel-studio:local is already here; published: it is the downloaded image."""
    repo = tmp_path / "repo"
    (repo / "scripts").mkdir(parents=True)
    (repo / "scripts" / "image.sh").write_text((ROOT / "scripts" / "image.sh").read_text())
    (repo / ".env").write_text(env_text)
    calls = tmp_path / "calls"
    docker = tmp_path / "bin" / "docker"
    docker.parent.mkdir()
    docker.write_text(f'#!/bin/sh\necho "$1" >> {calls}\n'
                      f'[ "$1" = image ] && [ "$2" = inspect ] && echo sha256:local\n'
                      f'[ "$1" = image ] && [ "$2" = ls ] && echo {"sha256:local" if published else "sha256:other"}\n'
                      'exit 0\n')
    docker.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if not k.startswith("STUDIO_")}
    env["PATH"] = f"{docker.parent}{os.pathsep}{env['PATH']}"
    subprocess.run(["bash", "scripts/image.sh", "get"], cwd=repo, env=env, check=True)
    return calls.read_text().split()


def test_a_token_added_after_the_download_builds(tmp_path):
    assert get_existing(tmp_path, "CLAUDE_CODE_OAUTH_TOKEN=abc\n", published=True)[-1] == "build"


def test_an_image_already_built_is_kept(tmp_path):
    assert "build" not in get_existing(tmp_path, "CLAUDE_CODE_OAUTH_TOKEN=abc\n", published=False)


def test_no_token_keeps_the_download(tmp_path):
    assert get_existing(tmp_path, "", published=True) == ["image"]


def test_commands_wait_for_init_and_a_failed_init_is_retried():
    app = server.App(0, fake_mode=True)
    outcomes = [{"ok": False, "error": "boom"}, {"ok": True}]
    order = []

    def init(note):
        time.sleep(0.2)
        order.append("init")
        return outcomes.pop(0)

    app.init_spec = actions.Spec(func=init)
    app.init_job = server.Job(app.init_spec, {}, "init", True)
    spec = actions.Spec(["./studio.sh", "channel", "parse"])
    first = server.Job(actions.Spec(func=lambda note: {"ok": True}), {}, "parse", True,
                       app._stands_on("parse", spec, {}))
    first.thread.join(5)
    assert not first.ok and first.result["error"] == "boom"
    waits = app._stands_on("parse", spec, {})          # asked again: init runs again
    second = server.Job(actions.Spec(func=lambda note: order.append("parse") or {"ok": True}), {}, "parse", True, waits)
    second.thread.join(5)
    assert second.ok and order == ["init", "init", "parse"]
    assert app._stands_on("claude_check", actions.Spec(["./studio.sh", "auth", "claude-code"]), {}) == []
