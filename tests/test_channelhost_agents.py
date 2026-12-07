"""A channel that gets a skill through the channel helper starts the agent workers (studio.channelhost)."""
import json
import os
import subprocess
import threading
import urllib.request
from http.server import ThreadingHTTPServer
from pathlib import Path

import pytest

from studio import channelhost

TOKEN = "t" * 24
ROOT = Path(__file__).resolve().parent.parent


class FakeUpper:
    def __init__(self):
        self.starts = 0

    def start(self):
        self.starts += 1
        return True

    def running(self):
        return self.starts > 0

    def failed(self):
        return False


@pytest.fixture
def helper():
    def make(result, agents_up):
        upper = FakeUpper()
        handler = channelhost.make_handler(TOKEN, "/r", run=lambda repo, argv: dict(result),
                                           agents=lambda: agents_up, upper=upper)
        httpd = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()

        def post(argv):
            req = urllib.request.Request(f"http://127.0.0.1:{httpd.server_port}/v1/run",
                                         data=json.dumps({"argv": argv}).encode(),
                                         headers={"X-Channel-Token": TOKEN, "Content-Type": "application/json"})
            return json.loads(urllib.request.urlopen(req, timeout=5).read())
        servers.append(httpd)
        return post, upper
    servers = []
    yield make
    for s in servers:
        s.shutdown()


def test_skill_look_starts_the_agent_workers_when_none_run(helper):
    post, upper = helper({"ok": True}, agents_up=False)
    res = post(["channel", "look", "space", "--skill", "lemo"])
    assert res["ok"] and res["agent_workers"] == "starting" and upper.starts == 1


def test_no_second_start_when_they_run(helper):
    post, upper = helper({"ok": True}, agents_up=True)
    assert "agent_workers" not in post(["channel", "look", "space", "--skill=lemo"]) and upper.starts == 0


@pytest.mark.parametrize("argv,result", [
    (["channel", "look", "space", "--look", "ocean"], {"ok": True}),          # no skill
    (["channel", "look", "space", "--skill", "lemo"], {"ok": False, "error": "x"}),  # the change failed
    (["channel", "edit", "space", "--per-day", "2"], {"ok": True}),
])
def test_other_changes_start_nothing(helper, argv, result):
    post, upper = helper(result, agents_up=False)
    post(argv)
    assert upper.starts == 0


def test_skill_switch():
    assert channelhost.skill_switch(["channel", "look", "s", "--skill", "x"])
    assert channelhost.skill_switch(["channel", "look", "s", "--skill=x"])
    assert not channelhost.skill_switch(["channel", "look", "s", "--no-skill"])
    assert not channelhost.skill_switch(["channel", "edit", "s", "--skill", "x"])


def test_helper_runs_tell_studio_sh_to_leave_the_start_to_it(monkeypatch):
    seen = {}

    def fake_run(args, **kw):
        seen.update(kw["env"])
        return subprocess.CompletedProcess(args, 0, stdout='{"ok": true}\n', stderr="")
    monkeypatch.setattr(channelhost.subprocess, "run", fake_run)
    assert channelhost.run_studio("/r", ["channel", "look", "s"])["ok"]
    assert seen["STUDIO_AGENT_FOLLOW"] == "0"


# ---------- studio.sh agent_workers_follow, with docker and up stubbed ----------

def follow(tmp_path, *, running, skill, agents, caller_starts=False):
    """Run studio.sh's agent_workers_follow alone; returns (did it start up, what it said)."""
    script = (ROOT / "studio.sh").read_text()
    body = script[script.index("agent_workers_follow() {"):]
    body = body[:body.index("\n}\n") + 3]
    (tmp_path / "studio.sh").write_text("#!/bin/sh\necho up >started\n")
    os.chmod(tmp_path / "studio.sh", 0o755)
    sh = "\n".join([
        "set -euo pipefail",
        'say() { printf "%s\\n" "$*" >&2; }',
        f"stack_running() {{ {'true' if running else 'false'}; }}",
        f"uses_skill() {{ {'true' if skill else 'false'}; }}",
        f"agent_running() {{ {'true' if agents else 'false'}; }}",
        body, "agent_workers_follow", "wait", "echo done"])
    env = dict(os.environ, STUDIO_AGENT_FOLLOW="0" if caller_starts else "1")
    out = subprocess.run(["bash", "-c", sh], cwd=tmp_path, capture_output=True, text=True, env=env, timeout=20)
    assert out.returncode == 0 and out.stdout.strip() == "done", out.stderr
    return (tmp_path / "started").exists(), out.stderr


def test_follow_starts_up_when_a_running_stack_has_no_agent_workers(tmp_path):
    started, said = follow(tmp_path, running=True, skill=True, agents=False)
    assert started and "starting the agent workers" in said


@pytest.mark.parametrize("kw", [dict(running=False, skill=True, agents=False),   # up starts them later
                                dict(running=True, skill=False, agents=False),   # no skill channel
                                dict(running=True, skill=True, agents=True),     # already running
                                dict(running=True, skill=True, agents=False, caller_starts=True)])  # helper, setup chat
def test_follow_does_nothing_otherwise(tmp_path, kw):
    started, said = follow(tmp_path, **kw)
    assert not started and said == ""



def fn(script, name):
    body = script[script.index(f"{name}() {{"):]
    return body[:body.index("\n}\n") + 3]


def channel_cmd(tmp_path, argv, ok=True):
    """Run studio.sh's cmd_channel_with_skill with the CLI, fetching and docker stubbed; did it start up?"""
    script = (ROOT / "studio.sh").read_text()
    (tmp_path / "studio.sh").write_text("#!/bin/sh\necho up >started\n")
    os.chmod(tmp_path / "studio.sh", 0o755)
    sh = "\n".join([
        "set -euo pipefail",
        'say() { printf "%s\\n" "$*" >&2; }',
        'has_flag() { local f="$1" a; shift; for a in "$@"; do [ "$a" = "$f" ] && return 0; done; return 1; }',
        f"run_plain() {{ {'true' if ok else 'false'}; }}",
        "ensure_image() { :; }", 'fetch_skill() { mkdir -p "$2"; }', "cleanup_skill_stage() { :; }",
        "stack_running() { true; }", "uses_skill() { true; }", "agent_running() { false; }",
        fn(script, "cmd_channel_with_skill"), fn(script, "agent_workers_follow"),
        "cmd_channel_with_skill " + " ".join(argv) + " || exit 3", "wait", "echo done"])
    env = dict(os.environ, STUDIO_AGENT_FOLLOW="1")
    out = subprocess.run(["bash", "-c", sh], cwd=tmp_path, capture_output=True, text=True, env=env, timeout=20)
    assert out.stdout.strip() == ("done" if ok else ""), out.stderr
    return (tmp_path / "started").exists()


@pytest.mark.parametrize("argv", [["create", "space", "--skill", "./lemo"], ["look", "space", "--skill=./lemo"],
                                  ["look", "space", "--skill", "x", "--skill-from", "stage/src"]])
def test_a_skill_change_starts_the_agent_workers(tmp_path, argv):
    assert channel_cmd(tmp_path, argv)


def test_no_skill_starts_nothing(tmp_path):
    assert not channel_cmd(tmp_path, ["look", "space", "--look", "ocean"])


def test_a_failed_change_starts_nothing(tmp_path):
    assert not channel_cmd(tmp_path, ["create", "space", "--skill", "./lemo"], ok=False)


class FakeProc:
    def __init__(self, rc):
        self.rc = rc

    def poll(self):
        return self.rc

    def wait(self):
        return self.rc


@pytest.mark.parametrize("rc, running, failed", [(None, True, False), (0, False, False), (1, False, True)])
def test_upper_says_when_the_background_up_failed(tmp_path, rc, running, failed):
    (tmp_path / ".channel-host").mkdir()
    upper = channelhost.Upper(str(tmp_path), popen=lambda *a, **k: FakeProc(rc))
    assert not upper.failed() and upper.start()
    assert (upper.running(), upper.failed()) == (running, failed)


def test_upper_runs_once_more_when_asked_while_running(tmp_path):
    (tmp_path / ".channel-host").mkdir()
    gate, calls = threading.Event(), []

    class Proc:
        def poll(self):
            return None if not gate.is_set() else 0

        def wait(self):
            gate.wait(5)
            return 0

    def popen(argv, **kw):
        calls.append(argv)
        return Proc()
    upper = channelhost.Upper(str(tmp_path), popen=popen)
    assert upper.start() and not upper.start() and not upper.start()   # two asks while running: one more run
    gate.set()
    for _ in range(50):
        if len(calls) == 2:
            break
        threading.Event().wait(0.05)
    assert len(calls) == 2 and calls[0][1:] == ["up", "--onboarded"]
