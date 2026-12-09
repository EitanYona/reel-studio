"""`./studio.sh report`: one text file to send when something doesn't work.

What this computer has, whether Claude Code answers, and the end of every log reel-studio writes.
Runs on a broken install (no .env, no Docker, no `claude`) and never reads .env. Every line goes
through redact(), so tokens, keys and passwords don't end up in a mailed report.
"""
from __future__ import annotations

import datetime as dt
import os
import platform
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]      # studio.sh runs host commands from the user's folder
LOG_DIR = ROOT / ".setup-logs"
LOG_GLOBS = (".setup-logs/*.log", ".claude-bridge/*.log", ".channel-host/*.log", ".gpu-render/*.log", ".tunnel/*.log")
TAIL = 80

SECRETS = [
    (re.compile(r"sk-ant-[A-Za-z0-9_-]+"), "sk-ant-[hidden]"),
    (re.compile(r"\bsk-[A-Za-z0-9_-]{16,}"), "sk-[hidden]"),
    (re.compile(r"\bya29\.[A-Za-z0-9_.-]+"), "ya29.[hidden]"),
    (re.compile(r"\bGOCSPX-[A-Za-z0-9_-]+"), "GOCSPX-[hidden]"),
    (re.compile(r"\b\d{6,}:[A-Za-z0-9_-]{30,}"), "[telegram token hidden]"),
    (re.compile(r"(?i)\b(bearer)\s+[A-Za-z0-9._~+/=-]+"), r"\1 [hidden]"),
    (re.compile(r"://([^/\s:@]+):[^/\s@]+@"), r"://\1:[hidden]@"),
    (re.compile(r"(?i)([?&](?:code|token|access_token|refresh_token|secret|client_secret|key|state)=)[^&\s\"']+"),
     r"\1[hidden]"),
    (re.compile(r"(?i)\b([A-Z0-9_]*(?:TOKEN|SECRET|PASSWORD|API_KEY|APIKEY)[A-Z0-9_]*)\s*([=:])\s*\"?[^\s\",]{6,}"),
     r"\1\2[hidden]"),
    (re.compile(r"\b(?:eyJ[A-Za-z0-9_-]{10,}\.){2}[A-Za-z0-9_-]+"), "[jwt hidden]"),
    (re.compile(r"\beyJ[A-Za-z0-9+/=_-]{20,}"), "[token hidden]"),              # Cloudflare tunnel token
    (re.compile(r"\bEAA[A-Za-z0-9]{20,}"), "EAA[hidden]"),                      # Meta
    (re.compile(r"\bA(?:KIA|SIA)[A-Z0-9]{16}\b"), "AKIA[hidden]"),              # AWS access key
    (re.compile(r"\bsk_[A-Za-z0-9]{20,}"), "sk_[hidden]"),                      # ElevenLabs
    (re.compile(r"[A-Za-z0-9+_-]{40,}={0,2}"), "[long value hidden]"),          # anything else key-shaped
]


def redact(text: str) -> str:
    for pat, sub in SECRETS:
        text = pat.sub(sub, text)
    home = str(Path.home())
    return text.replace(home, "~") if len(home) > 1 else text


def _run(argv: list[str], timeout: float = 15) -> str:
    try:
        p = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        out = (p.stdout + p.stderr).strip()
        return out if p.returncode == 0 else f"(exit {p.returncode}) {out}"
    except subprocess.TimeoutExpired:
        return f"(no answer in {timeout:.0f} s)"
    except OSError as e:
        return f"(could not run: {e})"


def _tail(path: Path, n: int = TAIL) -> str:
    try:
        lines = path.read_text(errors="replace").splitlines()
    except OSError as e:
        return f"(could not read: {e})"
    return "\n".join(lines[-n:])


def build(claude_check=None) -> str:
    from studio import claudehost
    out: list[str] = []
    sec = lambda title: out.append(f"\n===== {title} =====")  # noqa: E731
    out.append(f"reel-studio support report, {dt.datetime.now().isoformat(timespec='seconds')}")
    sec("this computer")
    out.append(f"os: {platform.platform()} ({platform.machine()})")
    out.append(f"python: {sys.version.split()[0]} at {sys.executable}")
    out.append(f"PATH: {os.environ.get('PATH', '')}")
    out.append(f"reel-studio: {_run(['git', '-C', str(ROOT), 'rev-parse', '--short', 'HEAD'])}, "
               f"{len(_run(['git', '-C', str(ROOT), 'status', '--porcelain']).splitlines())} changed files")
    sec("tools")
    for tool, args in (("claude", ["--version"]), ("docker", ["--version"]), ("codex", ["--version"]),
                       ("git", ["--version"]), ("curl", ["--version"]), ("ffmpeg", ["-version"])):
        exe = shutil.which(tool)
        out.append(f"{tool}: {exe} {(_run([exe, *args]).splitlines() or [''])[0]}" if exe else f"{tool}: not found")
    local = Path.home() / ".local" / "bin" / "claude"
    out.append(f"~/.local/bin/claude exists: {local.exists()}")
    if shutil.which("docker"):
        out.append(f"docker engine: {_run(['docker', 'info', '--format', '{{.ServerVersion}}'])}")
        out.append(f"compose: {_run(['docker', 'compose', 'version', '--short'])}")
    sec("setup")
    out.append(f".env present: {(ROOT / '.env').exists()}   .setup-done: {(ROOT / '.setup-done').exists()}")
    chans = sorted(p.name for p in (ROOT / "channels").glob("*") if p.is_dir())
    out.append(f"channels: {', '.join(chans) or 'none'}")
    sec("claude code check")
    r = (claude_check or claudehost.check)(timeout=30)
    out.append(f"signed_in: {r.get('signed_in')}   installed: {r.get('installed')}")
    out.append(f"detail: {r.get('detail')}")
    if r.get("fix"):
        out.append(f"fix: {r['fix']}")
    if shutil.which("docker") and (ROOT / ".env").exists():
        sec("stack")
        compose = ["docker", "compose", "--project-directory", str(ROOT)]
        out.append(_run([*compose, "ps"], timeout=20))
        out.append(_run([*compose, "logs", "--tail", "40", "--no-color"], timeout=30))
    for pattern in LOG_GLOBS:
        for f in sorted(ROOT.glob(pattern)):
            if not f.name.startswith("report-"):
                sec(f"log: {f.relative_to(ROOT)} (last {TAIL} lines)")
                out.append(_tail(f))
    return redact("\n".join(out)) + "\n"


def main(argv: list[str] | None = None) -> int:
    text = build()
    LOG_DIR.mkdir(exist_ok=True)
    path = LOG_DIR / f"report-{dt.datetime.now():%Y%m%d-%H%M%S}.txt"
    path.write_text(text)
    if "--json" in (argv if argv is not None else sys.argv[1:]):
        import json
        print(json.dumps({"ok": True, "file": str(path.resolve())}))
    else:
        sys.stdout.write(text)
        print(f"\nSaved: {path.resolve()}\nSend this file to whoever helps you (tokens and passwords are hidden).",
              file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
