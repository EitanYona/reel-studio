"""scripts/python.sh: setup never picks a Python without hashlib.scrypt (macOS's own /usr/bin/python3),
because the setup chat hashes the account password with it."""
import hashlib
import shlex
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from studio import channelhost

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def run(tmp_path):
    if not shutil.which("bash"):
        pytest.skip("needs bash")
    # this Python with scrypt taken away
    site = tmp_path / "site"
    site.mkdir()
    (site / "sitecustomize.py").write_text("import hashlib\nhashlib.__dict__.pop('scrypt', None)\n")
    stub = tmp_path / "python-noscrypt"
    stub.write_text(f'#!/bin/sh\nPYTHONPATH={shlex.quote(str(site))} exec {shlex.quote(sys.executable)} "$@"\n')
    stub.chmod(0o755)

    def sh(script, python=stub):
        env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "STUDIO_PYTHON": str(python), "STUB": str(stub)}
        return subprocess.run(["bash", "-c", f". scripts/python.sh; {script}"], cwd=ROOT, env=env,
                              capture_output=True, text=True, timeout=60)

    sh.stub = str(stub)
    return sh


def test_a_python_without_scrypt_is_not_ok_for_setup(run):
    assert run('studio_python_ok "$STUB"').returncode == 1
    assert run('studio_python_ok "$STUB" any').returncode == 0
    # even when STUDIO_PYTHON names it: another one, or none
    assert run("studio_find_python").stdout.strip() != run.stub


def test_a_python_with_scrypt_is_picked(run):
    assert run("studio_find_python", python=sys.executable).stdout.strip() == sys.executable


def test_helpers_that_need_no_scrypt_can_still_use_it(run):
    assert run("studio_find_python any").stdout.strip() == run.stub


def test_the_dashboard_does_not_start_the_chat_without_scrypt(monkeypatch, tmp_path):
    monkeypatch.delattr(hashlib, "scrypt")
    started = []
    chat = channelhost.SetupChat(str(tmp_path), popen=lambda *a, **k: started.append(a), answers=lambda port: False)
    got = chat.start()
    assert not got["ok"] and "scrypt" in got["error"] and not started
