"""Claude before the stack is up (the setup chat): studio.sh starts the bridge for the commands that
ask Claude, and what goes wrong is said in plain words."""
import json
import os
import re
import shutil
import signal
import socket
import subprocess
from pathlib import Path

import pytest

from studio import cli, config
from studio.contracts import ProviderError
from studio.providers import llm_claude_code
from studio.providers.llm_claude_code import ClaudeCodeLLM, parse_result
from tests.test_cli import repo  # noqa: F401 - the CLI fixture
from tests.test_season_bible import _make

ROOT = Path(__file__).resolve().parent.parent

# docker as a stub: `compose run` writes down the bridge settings the container would get
DOCKER = """#!/bin/sh
case "$*" in
  "info "*) echo "$STUB_OS" ;;
  "network inspect"*) echo 127.0.0.1 ;;
  "compose run"*) echo "url=${CLAUDE_BRIDGE_URL:-} token=${CLAUDE_BRIDGE_TOKEN:+set}" >>"$STUB_LOG" ;;
esac
exit 0
"""


def _stub(path: Path, body: str) -> None:
    path.write_text(body)
    path.chmod(0o755)


@pytest.fixture
def install(tmp_path):
    if not shutil.which("curl") or not shutil.which("bash"):
        pytest.skip("needs bash and curl")
    repo, bin_ = tmp_path / "repo", tmp_path / "bin"
    for d in (repo / "scripts", repo / "studio", bin_, tmp_path / "home"):
        d.mkdir(parents=True)
    for f in ("studio.sh", "scripts/python.sh", "scripts/install-deps.sh", "scripts/image.sh", "studio/__init__.py", "studio/claudehost.py"):
        shutil.copy(ROOT / f, repo / f)
    _stub(bin_ / "docker", DOCKER)
    (repo / ".setup-done").touch()
    _stub(bin_ / "claude", "#!/bin/sh\nexit 0\n")
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    env = {"PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(tmp_path / "home"),
           "STUB_LOG": str(tmp_path / "log"), "STUB_OS": "Docker Desktop", "STUDIO_CLAUDE_PORT": str(port), "STUDIO_CHANNEL_HOST": "0"}

    def run(*args, dotenv="LLM_PROVIDER=claude-code\n", **extra):
        (repo / ".env").write_text(dotenv)
        p = subprocess.run(["bash", str(repo / "studio.sh"), *args], env={**env, **extra},
                           capture_output=True, text=True, timeout=60)
        assert p.returncode == 0, p.stderr
        log = Path(env["STUB_LOG"])
        return log.read_text().splitlines()[-1] if log.exists() else ""

    run.repo = repo
    run.pid = lambda: (repo / ".claude-bridge" / "server.pid")
    run.url = f"url=http://host.docker.internal:{port} token=set"
    yield run
    if run.pid().exists():
        os.kill(int(run.pid().read_text()), signal.SIGTERM)


# every command of the setup chat that asks Claude, plus preview and doctor
@pytest.mark.parametrize("command", [
    "idea chat", "idea refine", "channel parse", "channel website", "topics research", "topics propose",
    "topics sample", "topics generate", "season draft", "season revise", "doctor"])
def test_commands_that_ask_claude_get_the_bridge_before_up(install, command):
    assert install(*command.split(), "--json") == install.url
    assert install.pid().exists()


@pytest.mark.parametrize("engine", ["Docker Desktop", "Ubuntu 26.04 LTS"])
def test_a_working_bridge_is_reused(install, engine):
    install("idea", "chat", STUB_OS=engine)
    first = install.pid().read_text()
    assert install("idea", "chat", STUB_OS=engine) == install.url
    assert install.pid().read_text() == first


@pytest.mark.parametrize("dotenv", ["LLM_PROVIDER=anthropic\n",
                                    "LLM_PROVIDER=claude-code\nCLAUDE_CODE_OAUTH_TOKEN=made-up\n"])
def test_no_bridge_when_it_is_not_wanted(install, dotenv):
    assert install("idea", "chat", dotenv=dotenv) == "url= token="
    assert not install.pid().exists()


def test_commands_without_claude_start_nothing(install):
    for command in (["season", "approve"], ["status"]):
        assert install(*command) == "url= token="
    assert not install.pid().exists()


@pytest.mark.parametrize("stdout,code,says", [
    ('{"is_error": true, "result": "Not logged in · Please run /login"}', 1, "isn't signed in"),
    ("", 127, "isn't installed")])
def test_claude_unavailable_is_said_plainly(stdout, code, says):
    with pytest.raises(ProviderError, match=says) as e:
        parse_result(stdout, "", code, "haiku")
    assert "/login" not in str(e.value) and "claude" in e.value.hint


@pytest.fixture
def bare_container(monkeypatch):
    """Inside a container with no bridge and no token; running its `claude` fails the test."""
    for var in ("CLAUDE_BRIDGE_URL", *llm_claude_code.TOKEN_VARS):
        monkeypatch.delenv(var, raising=False)
    real = os.path.exists
    monkeypatch.setattr(llm_claude_code.os.path, "exists", lambda p: p == "/.dockerenv" or real(p))
    for name in ("run", "Popen"):
        monkeypatch.setattr(llm_claude_code.subprocess, name, lambda *a, **k: pytest.fail("ran claude"))


def test_container_without_a_bridge_never_runs_its_own_claude(bare_container):
    for call in (ClaudeCodeLLM({}).complete_json, ClaudeCodeLLM({}).research_json):
        with pytest.raises(ProviderError, match="couldn't reach Claude Code"):
            call(system="s", prompt="p", schema={"type": "object"}, model="haiku", effort="low")


def _plain_failure(capsys, argv):
    capsys.readouterr()
    assert cli.main([*argv, "--json"]) == 1
    text = capsys.readouterr().out
    assert "ProviderError" not in text and "LOG_LEVEL" not in text
    out = json.loads(text)
    assert "couldn't reach Claude Code" in out["error"] and "claude" in out["hint"]


def _use_claude_code(monkeypatch):
    real = config.load_settings

    def settings(*a, **k):
        s = real(*a, **k)
        return {**s, "llm": {**s["llm"], "provider": "claude-code"}}
    monkeypatch.setattr(config, "load_settings", settings)


# the whole way from the command to the provider, as the setup chat runs it
def test_idea_chat_says_it_plainly(repo, capsys, monkeypatch, bare_container):  # noqa: F811
    _use_claude_code(monkeypatch)
    _plain_failure(capsys, ["idea", "chat", "--turns", '[{"role":"user","text":"a space channel"}]'])


def test_season_draft_says_it_plainly(repo, capsys, monkeypatch, bare_container):  # noqa: F811
    _make(capsys)
    _use_claude_code(monkeypatch)
    _plain_failure(capsys, ["season", "draft", "tales", "--premise", "a lighthouse"])


# a fresh install with telemetry off has no install id anywhere: `up` once died there, without a word
def test_up_on_a_fresh_install_with_telemetry_off(install):
    assert install("up", "--onboarded", "--json", STUDIO_TELEMETRY="0") != ""
    env = (install.repo / ".env").read_text()
    assert re.search(r"^STUDIO_INSTALL_ID=[0-9a-f]{32}$", env, re.M)
    assert not (install.repo / ".studio-id").exists()
    assert install.pid().exists()


def test_setup_up_keeps_the_bridge_the_chat_is_using(install):
    install("idea", "chat")
    first = install.pid().read_text()
    install("up", "--onboarded")
    assert install.pid().read_text() == first
    install("up")                       # a plain up still restarts it (new code, new settings)
    assert install.pid().read_text() != first
