"""What the setup chat may run. Each action checks its parameters and builds one fixed command line
(`./studio.sh ... --json`), or is a small host-side function (the Claude sign-in, the skill list).
Anything else is refused with ValueError, so nothing from the page reaches a shell."""
from __future__ import annotations

import json
import os
import pty
import re
import select
import shlex
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,29}$")
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
ELEVEN_ID = re.compile(r"^[A-Za-z0-9]{16,40}$")          # an ElevenLabs voice id, e.g. 21m00Tcm4TlvDq8ikWAM
PREVIEW_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")         # a designed-voice preview id
LANGUAGE = re.compile(r"^[a-z]{2}(-[A-Za-z]{2,4})?$")    # what `channel create --language` accepts
PLATFORMS = ("youtube", "tiktok", "instagram", "facebook", "x", "linkedin", "threads", "pinterest")
TELLINGS = {"narrator", "dialogue", "both"}
TOKEN = re.compile(r"(sk-ant-oat\d\d-[A-Za-z0-9_-]+)")
TOKEN_CONT = re.compile(r"^[\s│┃|]*([A-Za-z0-9_-]{8,})[\s│┃|]*$")
ESC = re.compile(r"\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b[()][0-9A-Za-z]|\r")
WORDS_PER_SECOND = 2.6
LOGIN_TIMEOUT = 600.0


@dataclass
class Spec:
    argv: List[str] = field(default_factory=list)
    env: Dict[str, str] = field(default_factory=dict)
    parse: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None
    func: Optional[Callable[[Callable[[str], None]], Dict[str, Any]]] = None


def text(params: Dict[str, Any], key: str, limit: int = 300, required: bool = True) -> str:
    v = params.get(key)
    v = "" if v is None else str(v).strip()
    v = re.sub(r"[\x00-\x1f\x7f]", " ", v)
    if required and not v:
        raise ValueError(f"{key} is empty")
    if len(v) > limit:
        raise ValueError(f"{key} is too long (at most {limit} characters)")
    if v.startswith("-"):
        raise ValueError(f"{key} can't start with '-'")
    return v


def choice(params: Dict[str, Any], key: str, allowed) -> Any:
    v = params.get(key)
    if v not in allowed:
        raise ValueError(f"{key} must be one of {sorted(allowed, key=str)}")
    return v


def describe(params: Dict[str, Any]) -> str:
    v = text(params, "describe", 1000)
    if len(v) < 20:
        raise ValueError("describe the voice in a few more words (at least 20 characters)")
    return v


def slug(params: Dict[str, Any]) -> str:
    v = str(params.get("slug") or "")
    if not SLUG.match(v):
        raise ValueError("bad channel name")
    return v


def studio(*args: str) -> List[str]:
    return ["./studio.sh", *args, "--json"]


def dashboard_port(root: Path) -> str:
    try:
        for line in (root / ".env").read_text().splitlines():
            if line.startswith("DASHBOARD_PORT="):
                return line.split("=", 1)[1].strip().strip('"') or "4020"
    except OSError:
        pass
    return "4020"


def host_timezone() -> str:
    try:
        target = os.readlink("/etc/localtime")
        if "zoneinfo/" in target:
            return target.split("zoneinfo/", 1)[1]
    except OSError:
        pass
    return os.environ.get("TZ") or "UTC"


def make_slug(niche: str, root: Path) -> str:
    base = re.sub(r"[^a-z0-9]+", "-", niche.lower())[:30].strip("-") or "my-channel"
    s, n = base, 2
    while (root / "channels" / s).exists():
        s = f"{base[:27]}-{n}"
        n += 1
    return s


# ---- results the chat reads -------------------------------------------------------------------

def sample_rows(data: Dict[str, Any]) -> Dict[str, Any]:
    script = data.get("script") or {}
    rows, t = [], 0.0
    for line in script.get("lines") or []:
        say = str(line.get("say") or "")
        dur = max(1.0, len(say.split()) / WORDS_PER_SECOND)
        rows.append({"beat": line.get("beat") or "", "say": say, "screen": line.get("screen") or "",
                     "time": f"{int(t)}–{int(t + dur)} s"})
        t += dur
    data["rows"] = rows
    data["seconds"] = int(t)
    return data


# ---- host-side jobs ----------------------------------------------------------------------------

def claude_login(root: Path) -> Callable[[Callable[[str], None]], Dict[str, Any]]:
    """`claude setup-token` in a pseudo-terminal (it needs one): Claude Code opens the browser, the
    person approves, and the token it prints is saved with `auth claude --from-env`. The token is
    never logged, returned or written to disk here."""
    def run(note: Callable[[str], None]) -> Dict[str, Any]:
        exe = shutil.which("claude")
        if not exe:
            return {"ok": False, "error": "Claude Code is not installed on this Mac",
                    "hint": "use an API key instead, or install Claude Code and try again"}
        note("Opening Claude in your browser. Approve it there, then come back.")
        master, slave = pty.openpty()
        proc = subprocess.Popen([exe, "setup-token"], stdin=slave, stdout=slave, stderr=slave,
                                cwd=str(root), close_fds=True, start_new_session=True)
        os.close(slave)
        buf, token, deadline = "", None, time.time() + LOGIN_TIMEOUT
        try:
            while time.time() < deadline:
                r, _, _ = select.select([master], [], [], 0.5)
                if r:
                    try:
                        chunk = os.read(master, 65536)
                    except OSError:
                        chunk = b""
                    if not chunk:
                        break
                    buf += chunk.decode("utf-8", "replace")
                    token = find_token(buf) or token
                elif proc.poll() is not None:
                    break
        finally:
            if proc.poll() is None:
                proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
            os.close(master)
        token = find_token(buf) or token
        buf = ""
        if not token:
            return {"ok": False, "error": "I didn't get a sign-in from Claude",
                    "hint": "try again, or use an API key"}
        env = dict(os.environ, STUDIO_SECRET=token)
        out = subprocess.run(studio("auth", "claude", "--from-env", "STUDIO_SECRET"), cwd=str(root), env=env,
                             stdin=subprocess.DEVNULL, capture_output=True, text=True)
        token = None
        if out.returncode != 0:
            return {"ok": False, "error": "signed in, but could not save it",
                    "hint": "try again, or run ./studio.sh auth claude in a terminal"}
        return {"ok": True, "how": "plan"}
    return run


def find_token(raw: str) -> Optional[str]:
    lines = ESC.sub("", raw).split("\n")
    found = None
    for i, line in enumerate(lines):
        m = TOKEN.search(line)
        if not m:
            continue
        tok = m.group(1)
        for nxt in lines[i + 1:]:
            c = TOKEN_CONT.match(nxt)
            if not c:
                break
            tok += c.group(1)
        found = tok
    return found if found and len(found) >= 60 else None


def local_skills(_root: Path) -> Callable[[Callable[[str], None]], Dict[str, Any]]:
    def run(_note: Callable[[str], None]) -> Dict[str, Any]:
        home = Path.home() / ".claude" / "skills"
        skills = []
        try:
            for d in sorted(home.iterdir()):
                if (d / "SKILL.md").is_file() and "video" in (d / "SKILL.md").read_text(errors="ignore")[:4000].lower():
                    skills.append({"name": d.name, "path": str(d.resolve())})
        except OSError:
            pass
        return {"ok": True, "skills": skills[:12]}
    return run


def skill_source(v: str) -> str:
    """A skill the chat accepts: a folder with a SKILL.md, a GitHub/GitLab link, or a GitHub Pages
    address (https://<owner>.github.io/<repo>/..., sent on as it is: channel create finds the repo)."""
    from studio.skills import resolve_pages
    v = v.strip()
    if resolve_pages(v)[1] is not None or resolve_pages(v)[0] != v:
        return v
    if re.match(r"^https://(github\.com|gitlab\.com)/[\w.-]+/[\w.-]+(/[\w./#-]*)?$", v):
        return v
    p = Path(os.path.expanduser(v))
    if p.is_dir() and (p / "SKILL.md").is_file():
        return str(p.resolve())
    raise ValueError("I can't use that: give the folder of a skill (the one with SKILL.md in it), or a"
                     " GitHub link to the skill (github.com/... or a ...github.io page)")


# ---- keys: typed in the Terminal, never in the browser -----------------------------------------

# which key -> (the auth command, the .env variable it sets, the words the chat and the prompt use)
TERMINAL_AUTH = {
    "anthropic": (["auth", "key"], "ANTHROPIC_API_KEY", "Anthropic API key"),
    "elevenlabs": (["auth", "elevenlabs"], "ELEVENLABS_API_KEY", "ElevenLabs API key"),
    "postiz": (["auth", "postiz"], "POSTIZ_API_KEY", "Postiz API key"),
}
TERMINAL_WAIT = 15 * 60        # seconds the chat waits for a key typed in a new Terminal window
_terminal_lock = threading.Lock()


def web_url(p: Dict[str, Any]) -> str:
    url = str(p.get("url") or "").strip()
    if not re.match(r"^https?://[\w.-]+(:\d+)?(/[\w./-]*)?$", url):
        raise ValueError("that is not a web address")
    return url


def _applescript_str(text: str) -> str:
    return '"' + text.replace("\\", "\\\\").replace('"', '\\"') + '"'


def _front_terminal() -> None:
    """Bring the Terminal app this setup runs in to the front (macOS; best effort)."""
    app = {"Apple_Terminal": "Terminal", "iTerm.app": "iTerm"}.get(os.environ.get("TERM_PROGRAM", ""))
    if sys.platform == "darwin" and app and shutil.which("osascript"):
        subprocess.run(["osascript", "-e", f'tell application "{app}" to activate'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)


def terminal_auth(root: Path, which: str, extra: List[str]) -> Callable[[Callable[[str], None]], Dict[str, Any]]:
    """Ask for a key with `./studio.sh auth ...`'s own hidden prompt in a terminal, so the key never
    passes through the browser. In the terminal that runs ./setup.sh when there is one; else (macOS)
    in a new Terminal window, then wait until .env has the key."""
    args, var, words = TERMINAL_AUTH[which]
    argv = ["./studio.sh", *args, *extra]

    def run(note: Callable[[str], None]) -> Dict[str, Any]:
        if sys.stdin is not None and sys.stdin.isatty():
            with _terminal_lock:
                note(f"Waiting for your {words} in the Terminal")
                sys.stderr.write(f"\n=== Rocco needs your {words}. Paste it below and press Enter "
                                 "(it stays hidden, and never goes to the browser) ===\n")
                sys.stderr.flush()
                _front_terminal()
                rc = subprocess.run(argv, cwd=str(root), check=False).returncode
                sys.stderr.write("=== Back to the browser. ===\n\n")
            if rc != 0:
                return {"ok": False, "error": f"the {words} was not saved; the Terminal says why. Try again."}
            return {"ok": True, "where": "this terminal"}
        if sys.platform != "darwin" or not shutil.which("osascript"):
            return {"ok": False, "error": "no terminal to ask in", "command": " ".join(argv)}
        env_file = root / ".env"
        before = env_file.stat().st_mtime if env_file.is_file() else 0.0
        cmd = f"cd {shlex.quote(str(root))} && clear && {' '.join(shlex.quote(a) for a in argv)}"
        subprocess.run(["osascript", "-e", f"tell application \"Terminal\" to do script {_applescript_str(cmd)}",
                        "-e", 'tell application "Terminal" to activate'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        note(f"Opened a Terminal window: paste your {words} there")
        deadline = time.time() + TERMINAL_WAIT
        while time.time() < deadline:
            time.sleep(2)
            if env_file.is_file() and env_file.stat().st_mtime > before and _secret_set(root, var):
                return {"ok": True, "where": "a new Terminal window"}
        return {"ok": False, "error": f"no {words} arrived in 15 minutes"}
    return run


def _secret_set(root: Path, var: str) -> bool:
    out = subprocess.run(["./studio.sh", "auth", "status", "--json"], cwd=str(root), capture_output=True,
                         text=True, check=False).stdout
    m = re.search(r"\{.*\}", out, re.S)
    try:
        return bool(json.loads(m.group(0))["secrets"].get(var)) if m else False
    except (ValueError, KeyError):
        return False


# ---- the table -------------------------------------------------------------------------------

def build(name: str, params: Dict[str, Any], root: Path) -> Spec:
    p = params if isinstance(params, dict) else {}
    if name == "detect":
        return Spec(studio("detect"))
    if name == "auth_status":
        return Spec(studio("auth", "status"))
    if name == "init":
        llm = choice(p, "llm", {"claude-code", "anthropic"})
        return Spec(studio("init", "--llm", llm, "--tts", "kokoro", "--publish", "none", "--no-start"))
    if name == "claude_login":
        return Spec(func=claude_login(root))
    if name == "key_in_terminal":
        which = choice(p, "which", set(TERMINAL_AUTH))
        extra: List[str] = []
        if which == "elevenlabs" and p.get("language"):
            lang = str(p["language"])
            if not LANGUAGE.match(lang):
                raise ValueError("bad language")
            extra = ["--language", lang.split("-")[0]]
        if which == "postiz":
            extra = ["--url", web_url(p)]
        return Spec(func=terminal_auth(root, which, extra))
    if name == "up":
        return Spec(studio("up"))
    if name == "looks":
        return Spec(studio("looks", "list"))
    if name == "skills":
        return Spec(func=local_skills(root))
    if name == "skill_check":
        src = skill_source(text(p, "skill", 400))
        return Spec(func=lambda _note: {"ok": True, "skill": src})
    if name == "voices":
        return Spec(studio("voices", "list"))
    if name == "voice_sample":
        names = p.get("voices") or []
        if not isinstance(names, list) or not 1 <= len(names) <= 8:
            raise ValueError("bad voices list")
        for v in names:
            if not isinstance(v, str) or not NAME.match(v):
                raise ValueError("bad voice")
        return Spec(studio("voices", "sample", *names))
    if name == "voice_design":
        return Spec(studio("voices", "design", "--describe", describe(p)))
    if name == "voice_save":
        vid = str(p.get("id") or "")
        if not PREVIEW_ID.match(vid):
            raise ValueError("bad voice preview id")
        return Spec(studio("voices", "save", vid, "--name", text(p, "name", 60), "--describe", describe(p)))
    if name == "channel_create":
        niche = text(p, "niche")
        again = str(p.get("slug") or "")
        update = bool(SLUG.match(again)) and (root / "channels" / again).is_dir()
        s = again if update else make_slug(niche, root)
        language = str(p.get("language") or "en")
        if not LANGUAGE.match(language):
            raise ValueError("bad language")
        telling = p.get("telling") or "narrator"
        if telling not in TELLINGS:
            raise ValueError(f"telling must be one of {sorted(TELLINGS)}")
        argv = ["channel", "create", s, *(["--update"] if update else []), "--niche", niche, "--audience", text(p, "audience", 200),
                "--telling", telling, "--timezone", host_timezone(), "--language", language]
        fmt = choice(p, "format", {"series", "shorts", "both", "long"})
        argv += ["--format", fmt]
        if fmt != "long":
            argv += ["--per-day", str(choice(p, "per_day", {1, 2, 3, 5}))]
        if fmt in ("both", "long"):
            argv += ["--per-week", str(choice(p, "per_week", {1, 2, 3}))]
        if fmt == "series":
            argv += ["--episodes", str(choice(p, "episodes", {6, 10, 20, 30}))]
        if p.get("platforms"):
            plats = p["platforms"]
            if fmt == "long" or not isinstance(plats, list) or not 1 <= len(plats) <= len(PLATFORMS) \
                    or any(x not in PLATFORMS for x in plats):
                raise ValueError("bad platforms")
            argv += ["--platforms", ",".join(dict.fromkeys(plats))]
        if p.get("skill"):
            argv += ["--look", "midnight", "--skill", skill_source(text(p, "skill", 400))]
        else:
            look = str(p.get("look") or "midnight")
            if not NAME.match(look):
                raise ValueError("bad look")
            argv += ["--look", look]
        if p.get("voice"):
            v = str(p["voice"])
            if not (NAME.match(v) or ELEVEN_ID.match(v)):
                raise ValueError("bad voice")
            argv += ["--voice", v]
        if p.get("idea"):
            argv += ["--idea", text(p, "idea", 300)]
        return Spec(studio(*argv))
    if name == "research":
        return Spec(studio("topics", "research", slug(p)))
    if name == "propose":
        count = choice(p, "count", {1, 3, 7})
        argv = ["topics", "propose", slug(p), "--count", str(count)]
        if p.get("add"):
            argv.append("--add")
        avoid = p.get("avoid") or []
        if not isinstance(avoid, list) or len(avoid) > 40:
            raise ValueError("bad avoid list")
        for t in avoid:
            argv += ["--avoid", text({"t": t}, "t", 300)]
        return Spec(studio(*argv))
    if name == "topics_add":
        topics = p.get("topics") or []
        if not isinstance(topics, list) or not 1 <= len(topics) <= 10:
            raise ValueError("bad topics")
        return Spec(studio("topics", "add", slug(p), *[text({"t": t}, "t", 300) for t in topics]))
    if name == "season_draft":
        return Spec(studio("season", "draft", slug(p), "--premise", text(p, "premise", 600)))
    if name == "season_revise":
        return Spec(studio("season", "revise", slug(p), "--notes", text(p, "notes", 800)))
    if name == "season_approve":
        return Spec(studio("season", "approve", slug(p)))
    if name == "sample":
        return Spec(studio("topics", "sample", slug(p), text(p, "topic", 600)), parse=sample_rows)
    if name == "channel_on":
        return Spec(studio("channel", "on", slug(p)))
    if name == "postiz_bundled":
        return Spec(studio("publish", "connect", "--bundled"))
    if name == "postiz_start":
        if not (root / "postiz.env").is_file():
            raise ValueError("the bundled Postiz is not configured")
        return Spec(["docker", "compose", "-f", "compose.postiz.yml", "-p", "postiz", "--env-file", "postiz.env",
                     "up", "-d"])
    if name == "postiz_own":      # the address only; the key goes in through key_in_terminal
        return Spec(studio("publish", "connect", "--url", web_url(p)))
    raise ValueError(f"unknown action {name!r}")
