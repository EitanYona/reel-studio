"""scripts/install-deps.sh against stand-in commands: nothing is downloaded, installed or started.
PATH holds only the stubs and a few plain tools, so a real docker, curl or sudo is never reached."""

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "install-deps.sh"
TOOLS = ("bash", "sh", "grep", "sed", "mktemp", "rm", "mkdir", "cp", "chmod", "cat", "touch")

# a docker that answers from flag files: $S/daemon (running), $S/compose, $S/denied (no permission)
DOCKER = '''if [ "$1" = info ]; then
  [ ! -e "$S/denied" ] || { echo "permission denied while trying to connect" >&2; exit 1; }
  [ -e "$S/daemon" ] || { echo "Cannot connect to the Docker daemon" >&2; exit 1; }
fi
if [ "$1" = compose ]; then [ -e "$S/compose" ]; fi'''


class Box:
    def __init__(self, tmp: Path, os_name: str = "Linux", uid: str = "0"):
        self.bin, self.state, self.apps, self.home = (tmp / n for n in ("bin", "state", "apps", "home"))
        for d in (self.bin, self.state, self.apps, self.home):
            d.mkdir()
        for t in TOOLS:
            (self.bin / t).symlink_to(shutil.which(t))
        self.stub("uname", f'[ "$1" = -m ] && echo x86_64 || echo {os_name}')
        self.stub("id", f'[ "$1" = -u ] && echo {uid} || echo ada')
        self.stub("sleep", "")
        self.stub("sysctl", "echo 0")

    def stub(self, name: str, body: str) -> None:
        p = self.bin / name
        p.write_text(f'#!{shutil.which("bash")}\necho "{name} $*" >> "$S/calls"\n{body}\n')
        p.chmod(0o755)

    def docker(self, *flags: str) -> None:
        self.stub("docker", DOCKER)
        for f in flags:
            (self.state / f).touch()

    def claude(self) -> None:
        self.stub("claude", "")

    def run(self, *args: str, **env: str):
        full = {"PATH": str(self.bin), "S": str(self.state), "HOME": str(self.home),
                "STUDIO_APPS_DIR": str(self.apps), "STUDIO_PROC_VERSION": os.devnull,
                "STUDIO_SYSTEMD_DIR": str(self.state), "STUDIO_WIN_DOCKER": str(self.state / "win"),
                "STUDIO_DOCKER_WAIT": "3", "STUDIO_NO_TTY": "1", "STUDIO_LOG_DIR": str(self.state), **env}
        done = subprocess.run([str(self.bin / "bash"), str(SCRIPT), *args, "--json"], env=full,
                              capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        return done.returncode, json.loads(done.stdout.strip().splitlines()[-1]), done.stderr

    @property
    def calls(self) -> str:
        p = self.state / "calls"
        return p.read_text() if p.exists() else ""


def curl_that_installs(box: Box) -> None:
    """curl writes an "installer" that leaves behind what the real one would."""
    docker = box.state / "docker.stub"
    docker.write_text(f'#!{shutil.which("bash")}\n{DOCKER}\n')
    docker.chmod(0o755)
    box.stub("curl", f'''url="$2"; out="$4"
case "$url" in
  https://get.docker.com) echo 'cp "$S/docker.stub" "{box.bin}/docker"; touch "$S/daemon" "$S/compose"' > "$out" ;;
  https://claude.ai/install.sh) echo 'mkdir -p "$HOME/.local/bin"; touch "$HOME/.local/bin/claude"; chmod +x "$HOME/.local/bin/claude"' > "$out" ;;
  *) touch "$out" ;;
esac''')


def test_ready_machine_changes_nothing(tmp_path):
    box = Box(tmp_path)
    box.docker("daemon", "compose")
    box.claude()
    rc, out, _ = box.run()
    assert (rc, out) == (0, {"ok": True})
    assert "curl" not in box.calls


def test_clean_linux_gets_docker_and_claude_without_asking(tmp_path):
    box = Box(tmp_path)
    curl_that_installs(box)
    rc, out, err = box.run()
    assert (rc, out) == (0, {"ok": True}), err
    assert "curl -fsSL https://claude.ai/install.sh" in box.calls
    assert "curl -fsSL https://get.docker.com" in box.calls
    assert "Installing Docker" in err and "[y/N]" not in err.lower()


def test_installer_failure_gives_the_manual_command(tmp_path):
    box = Box(tmp_path)
    box.stub("curl", "exit 22")
    rc, out, _ = box.run("docker")
    assert rc == 1 and out["error"] == "Docker didn't install"
    assert out["hint"] == "run: curl -fsSL https://get.docker.com | sudo sh"
    rc, out, _ = box.run("claude")
    assert rc == 3 and out["hint"] == "run: curl -fsSL https://claude.ai/install.sh | bash"


def test_stopped_docker_is_started_not_reinstalled(tmp_path):
    box = Box(tmp_path)
    box.docker("compose")
    box.stub("systemctl", '[ "$1" = --user ] && exit 1; touch "$S/daemon"')
    rc, _, err = box.run("docker")
    assert rc == 0, err
    assert "systemctl enable --now docker" in box.calls and "curl" not in box.calls


def test_new_user_is_added_to_the_docker_group(tmp_path):
    box = Box(tmp_path, uid="1000")
    box.docker("daemon", "compose", "denied")
    box.stub("sudo", '[ "$1" = -n ] && exit 0; "$@"')
    box.stub("usermod", "")
    rc, out, _ = box.run("docker")
    assert rc == 4 and "docker group" in out["error"]
    assert "usermod -aG docker ada" in box.calls


def test_password_needed_and_no_terminal(tmp_path):
    box = Box(tmp_path, uid="1000")
    curl_that_installs(box)
    box.stub("sudo", "exit 1")
    rc, out, err = box.run("docker")
    assert rc == 1 and "get.docker.com" in out["hint"]
    assert "no terminal to ask in" in err
    assert "sudo sh" not in box.calls


def test_mac_installs_docker_desktop_and_guides_the_one_step(tmp_path):
    box = Box(tmp_path, os_name="Darwin")
    curl_that_installs(box)
    box.stub("hdiutil", f'''[ "$1" = attach ] || exit 0
mkdir -p "$5/Docker.app/Contents/Resources/bin"
cp "{box.state}/docker.stub" "$5/Docker.app/Contents/Resources/bin/docker"''')
    box.stub("open", 'touch "$S/daemon" "$S/compose"')
    rc, _, err = box.run("docker")
    assert rc == 0, err
    assert "https://desktop.docker.com/mac/main/amd64/Docker.dmg" in box.calls
    assert "open -a Docker" in box.calls and "accept Docker's terms" in err
    assert "--accept-license" not in box.calls and "get.docker.com" not in box.calls


def test_mac_docker_that_never_starts_says_what_to_do(tmp_path):
    box = Box(tmp_path, os_name="Darwin")
    box.docker("compose")
    (box.apps / "Docker.app").mkdir()
    box.stub("open", "")
    rc, out, _ = box.run("docker")
    assert rc == 1 and out["error"] == "Docker is installed but not running"
    assert "open Docker Desktop" in out["hint"]


@pytest.mark.parametrize("os_name,hint", [("Linux", "get.docker.com"), ("Darwin", "mac-install")])
def test_skip_install_only_checks(tmp_path, os_name, hint):
    box = Box(tmp_path, os_name=os_name)
    curl_that_installs(box)
    rc, out, _ = box.run("docker", STUDIO_SKIP_INSTALL="1")
    assert rc == 1 and out["error"] == "Docker is not installed" and hint in out["hint"]
    assert "curl" not in box.calls
