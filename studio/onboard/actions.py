"""What the setup chat may run. Each action checks its parameters and builds one fixed command line
(`./studio.sh ... --json`), or is a small host-side function (a key typed in the Terminal, opening
Claude Code in a Terminal). Anything else is refused with ValueError, so nothing from the page
reaches a shell. No Claude token is ever captured by the chat: the user logs in to their own
`claude`, and `auth claude-code` only reports whether that login works. One exception: a channel
whose videos a skill makes runs `claude` inside the agent workers, which that login can't reach, so
they need a token of their own, kept in .env. The Claude step makes it once for every install (owner
2026-12-07): `./studio.sh auth claude --create` runs the user's own `claude setup-token` in a
terminal (TERMINAL_AUTH["claude_new"]) and saves the token itself; the chat never sees it."""
from __future__ import annotations

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,29}$")
NAME = re.compile(r"^[a-z0-9][a-z0-9_-]{0,40}$")
ELEVEN_ID = re.compile(r"^[A-Za-z0-9]{16,40}$")          # an ElevenLabs voice id, e.g. 21m00Tcm4TlvDq8ikWAM
PREVIEW_ID = re.compile(r"^[A-Za-z0-9_-]{1,80}$")         # a designed-voice preview id
LANGUAGE = re.compile(r"^[a-z]{2}(-[A-Za-z]{2,4})?$")    # what `channel create --language` accepts
PLATFORMS = ("youtube", "tiktok", "instagram", "facebook", "x", "linkedin", "threads", "pinterest")
TELLINGS = {"narrator", "dialogue", "both"}
ACCOUNT_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")        # an account id or a pending sign-in from `account ...`
REMOTE_ID = re.compile(r"^[A-Za-z0-9_@][A-Za-z0-9_.:@-]{0,127}$")      # a YouTube channel / Page / IG account id to pick
SITE = re.compile(r"^https?://[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)+(:\d+)?(/[\w./%~+-]*)?$")
CONNECT_PLATFORMS = ("youtube", "instagram", "facebook", "tiktok")
ENDINGS = {"follow", "link", "product", "none"}
ENDING_MODES = {"voice+screen", "screen"}
REFINE_STYLES = {"clearer", "shorter", "punchier", "detail", "spelling"}
ROLES = ("hook", "picture", "who", "rehook", "how", "turn", "cliffhanger", "payoff", "loop")
WORDS_PER_SECOND = 2.6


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


def dashboard_public_url(root: Path) -> str:
    """The dashboard's own address on the creator's domain (`tunnel dashboard`), or ""."""
    try:
        for line in (root / ".env").read_text().splitlines():
            if line.startswith("DASHBOARD_PUBLIC_URL="):
                url = line.split("=", 1)[1].strip().strip('"').rstrip("/")
                return url if url.startswith(("https://", "http://")) else ""
    except OSError:
        pass
    return ""


def ssh_forward(*ports: str) -> str:
    """On a server reached over SSH: the command that brings these ports to the creator's own computer,
    so localhost:4019 and the dashboard open there. "" on the creator's own computer."""
    parts = (os.environ.get("SSH_CONNECTION") or "").split()
    if len(parts) < 3:
        return ""
    import getpass
    host = parts[2] if ":" not in parts[2] else f"[{parts[2]}]"
    forwards = " ".join(f"-L {p}:localhost:{p}" for p in ports)
    return f"ssh {forwards} {getpass.getuser()}@{host}"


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

def clock(seconds: float) -> str:
    s = max(0, int(seconds))
    return f"{s // 60}:{s % 60:02d}"


def role_of(beat: str) -> str:
    """A line's job in the story model, from its beat name when `topics sample` gave no role."""
    b = (beat or "").lower()
    for key, role in (("rehook", "rehook"), ("hook", "hook"), ("picture", "picture"), ("who", "who"),
                      ("how", "how"), ("turn", "turn"), ("cliff", "cliffhanger"), ("payoff", "payoff"),
                      ("loop", "loop")):
        if key in b:
            return role
    return "picture"


def sample_rows(data: Dict[str, Any]) -> Dict[str, Any]:
    """`topics sample --json` -> rows the page shows as they are: each line with its role (hook,
    picture, who, rehook, how, turn, cliffhanger, payoff, loop), its start time and a clock label.
    Uses the command's own `rows` (with `role`, and `start`/`at` when given) and `checks`; for an
    older studio without them, rows come from `script.lines`, timed by word count."""
    script = data.get("script") or {}
    given = data.get("rows") if isinstance(data.get("rows"), list) else None
    lines = given if given else (script.get("lines") or [])
    rows, t = [], 0.0
    for line in lines:
        if not isinstance(line, dict):
            continue
        say = str(line.get("say") or line.get("text") or "")
        dur = max(1.0, len(say.split()) / WORDS_PER_SECOND)
        start = line.get("start", line.get("at"))
        start = float(start) if isinstance(start, (int, float)) else t
        role = str(line.get("role") or "")
        rows.append({"role": role if role in ROLES else role_of(str(line.get("beat") or role)),
                     "beat": str(line.get("beat") or ""), "say": say, "screen": str(line.get("screen") or ""),
                     "at": int(start), "time": clock(start)})
        t = start + dur
    data["rows"] = rows
    data["seconds"] = int(data.get("seconds") or t)
    if not isinstance(data.get("checks"), dict):
        data["checks"] = None
    return data


# ---- host-side jobs ----------------------------------------------------------------------------

def local_bin_on_path() -> None:
    """Make sure this process (and what it runs) finds what setup installed: `claude` in ~/.local/bin,
    and Docker Desktop's `docker` before a new login puts it on PATH."""
    parts = os.environ.get("PATH", "").split(os.pathsep)
    local = Path.home() / ".local" / "bin"
    if local.is_dir() and str(local) not in parts:
        parts.insert(0, str(local))
    for d in (Path.home() / ".docker" / "bin", Path("/Applications/Docker.app/Contents/Resources/bin")):
        if d.is_dir() and str(d) not in parts:
            parts.append(str(d))
    os.environ["PATH"] = os.pathsep.join(parts)


def install_deps(*what: str) -> Spec:
    """scripts/install-deps.sh: Docker and Claude Code with their vendors' installers, when missing.
    Its progress lines are the job's log; no password is asked (there is no terminal to ask in)."""
    return Spec(["bash", "scripts/install-deps.sh", *what, "--json"])


def can_open_window() -> bool:
    """Only macOS can be asked to open a Terminal window; on a Linux server the page shows the command."""
    return sys.platform == "darwin" and bool(shutil.which("osascript"))


def claude_command() -> str:
    """How to type `claude` in any shell: by its full path, because Claude Code's installer does not
    put ~/.local/bin on PATH."""
    path = shutil.which("claude")
    return shlex.quote(path) if path else "claude"


def terminal_info(root: Path, argv: List[str]) -> Callable[[Callable[[str], None]], Dict[str, Any]]:
    """Where a step that needs a terminal happens, and the command to copy when the user must run it."""
    def run(note: Callable[[str], None]) -> Dict[str, Any]:
        out = {"ok": True, "window": can_open_window(), "here": bool(sys.stdin is not None and sys.stdin.isatty()),
               "claude": claude_command()}
        if argv:
            out["command"] = f"cd {shlex.quote(str(root))} && {' '.join(shlex.quote(a) for a in argv)}"
        return out
    return run


def open_claude(root: Path) -> Callable[[Callable[[str], None]], Dict[str, Any]]:
    """Open a Terminal window running the user's own `claude`, so they can log in there (macOS).
    The chat never sees, reads or stores a Claude token: `auth claude-code` only asks whether the
    login works (owner decision 2026-12-05). Skill channels are the exception: see TERMINAL_AUTH."""
    def run(note: Callable[[str], None]) -> Dict[str, Any]:
        if not shutil.which("claude"):
            return {"ok": False, "error": "Claude Code is not installed on this computer",
                    "hint": "run ./setup.sh again (it installs Claude Code), or use an API key"}
        if not can_open_window():
            return {"ok": False, "error": "I can't open a Terminal here: open one on this computer (or ssh in) and run this",
                    "command": claude_command()}
        cmd = f"cd {shlex.quote(str(root))} && clear && {claude_command()}"
        subprocess.run(["osascript", "-e", f"tell application \"Terminal\" to do script {_applescript_str(cmd)}",
                        "-e", 'tell application "Terminal" to activate'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        note("Opened Claude Code in a Terminal window")
        return {"ok": True, "opened": True}
    return run


def open_codex(root: Path) -> Callable[[Callable[[str], None]], Dict[str, Any]]:
    """Open a Terminal window running `codex login` (macOS), the Codex twin of open_claude: the user
    signs in to their own Codex there, the chat never sees the token."""
    def run(note: Callable[[str], None]) -> Dict[str, Any]:
        exe = shutil.which("codex")
        if not exe:
            return {"ok": False, "error": "Codex is not installed on this computer",
                    "hint": "press Try again to install it, or use Claude Code"}
        login = f"{shlex.quote(exe)} login"
        if not can_open_window():
            return {"ok": False, "error": "I can't open a Terminal here: open one on this computer (or ssh in) and run this",
                    "command": login}
        cmd = f"cd {shlex.quote(str(root))} && clear && {login}"
        subprocess.run(["osascript", "-e", f"tell application \"Terminal\" to do script {_applescript_str(cmd)}",
                        "-e", 'tell application "Terminal" to activate'],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
        note("Opened `codex login` in a Terminal window")
        return {"ok": True, "opened": True}
    return run


def install_codex() -> Spec:
    """Codex with OpenAI's npm package (needs Node's npm; Codex has no curl installer)."""
    if not shutil.which("npm"):
        return Spec(func=lambda note: {"ok": False, "error": "Codex needs Node.js to install (npm isn't on this computer)",
                                       "hint": "install Node.js from nodejs.org, then press Try again; or use Claude Code"})
    return Spec(["npm", "install", "-g", "@openai/codex@0.175.0"])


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
    # only for a channel whose videos a skill makes: the agent workers need a token of their own
    "claude": (["auth", "claude"], "CLAUDE_CODE_OAUTH_TOKEN", "Claude token (from `claude setup-token`)"),
    # the same token, made by `claude setup-token` in the terminal and saved without a paste
    "claude_new": (["auth", "claude", "--create"], "CLAUDE_CODE_OAUTH_TOKEN", "Claude sign-in"),
    "anthropic": (["auth", "key"], "ANTHROPIC_API_KEY", "Anthropic API key"),
    # LLM_PROVIDER=codex: a skill channel's agent workers run `codex` and sign in with this key
    "codex_key": (["auth", "codex-key"], "CODEX_API_KEY", "Codex API key"),
    "elevenlabs": (["auth", "elevenlabs"], "ELEVENLABS_API_KEY", "ElevenLabs API key"),
    "telegram": (["auth", "telegram"], "TELEGRAM_BOT_TOKEN", "Telegram bot token"),
    "meta": (["auth", "meta-app"], "META_APP_SECRET", "Meta App ID and App Secret"),
    "youtube": (["auth", "youtube-app"], "YOUTUBE_CLIENT_SECRET", "Google client id and secret"),
    "tiktok": (["auth", "tiktok-app"], "TIKTOK_CLIENT_SECRET", "TikTok client key and secret"),
}
TERMINAL_WAIT = 15 * 60        # seconds the chat waits for a key typed in a new Terminal window
_terminal_lock = threading.Lock()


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
    passes through the browser. In the terminal that runs ./setup.sh when there is one; else in a new
    Terminal window (macOS) or one the user opens and runs the shown command in, then wait until .env
    has the key."""
    args, var, words = TERMINAL_AUTH[which]
    argv = ["./studio.sh", *args, *extra]

    def run(note: Callable[[str], None]) -> Dict[str, Any]:
        if sys.stdin is not None and sys.stdin.isatty():
            with _terminal_lock:
                note(f"Waiting for your {words} in the Terminal")
                sys.stderr.write(f"\n=== Rocco needs your {words}. " + (
                    "Approve it in the browser that opens; the token is saved here by itself ===\n"
                    if which == "claude_new" else
                    "Paste it below and press Enter (it stays hidden, and never goes to the browser) ===\n"))
                sys.stderr.flush()
                _front_terminal()
                rc = subprocess.run(argv, cwd=str(root), check=False).returncode
                sys.stderr.write("=== Back to the browser. ===\n\n")
            if rc != 0:
                # The command's own words (e.g. Anthropic's "invalid x-api-key") are in the Terminal: its
                # output can't be captured without taking the terminal away from the hidden prompt.
                return {"ok": False, "refused": True, "error": f"the {words} was not saved",
                        "hint": "the Terminal says why. " + ("Try once more." if which == "claude_new"
                                         else "Copy the whole key again and try once more.")}
            return {"ok": True, "where": "this terminal"}
        env_file = root / ".env"
        before = env_file.stat().st_mtime if env_file.is_file() else 0.0
        window = can_open_window()
        if window:
            cmd = f"cd {shlex.quote(str(root))} && clear && {' '.join(shlex.quote(a) for a in argv)}"
            subprocess.run(["osascript", "-e", f"tell application \"Terminal\" to do script {_applescript_str(cmd)}",
                            "-e", 'tell application "Terminal" to activate'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            note("Opened a Terminal window: approve the Claude sign-in in the browser" if which == "claude_new"
                 else f"Opened a Terminal window: paste your {words} there")
        else:
            note(f"Waiting for your {words}: run the command below in a terminal")
        deadline = time.time() + TERMINAL_WAIT
        while time.time() < deadline:
            time.sleep(2)
            if env_file.is_file() and env_file.stat().st_mtime > before and _secret_set(root, var):
                return {"ok": True, "where": "a new Terminal window"}
        return {"ok": False, "error": f"no {words} arrived in 15 minutes",
                **({} if window else {"command": f"cd {shlex.quote(str(root))} && {' '.join(shlex.quote(a) for a in argv)}"})}
    return run


# ---- the sign-in address (tunnel) for direct posting: ./studio.sh tunnel auto|start|stop -----------

HOSTNAME = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")
CONNECT_APPS = {"facebook": "meta", "instagram": "meta", "youtube": "youtube", "tiktok": "tiktok"}


def studio_address(root: Path) -> Callable[[Callable[[str], None]], Dict[str, Any]]:
    def run(note: Callable[[str], None]) -> Dict[str, Any]:
        from studio import envfile
        path = root / ".env"
        url = (envfile.read(path).get("DASHBOARD_PUBLIC_URL") or "").strip() if path.is_file() else ""
        return {"ok": True, "url": url if url.startswith("https://") else None}
    return run


def account_hold(root: Path, email: str, password: str) -> Callable[[Callable[[str], None]], Dict[str, Any]]:
    """Keep the studio account (email + scrypt hash, .studio-account) for `up` to save in the database.
    The password itself is never written anywhere."""
    def run(note: Callable[[str], None]) -> Dict[str, Any]:
        from studio.dashboard import auth
        try:
            held = auth.hold(root, email, password)
        except auth.AuthError as e:
            return {"ok": False, "error": str(e), "hint": e.hint}
        note("Account kept for the studio")
        if import_now(root):
            note("Account saved in the running studio")
        return {"ok": True, "email": held}
    return run


def import_now(root: Path, runner: Callable[..., Any] = subprocess.run) -> bool:
    """When the stack already runs (the dashboard sent you here), save the held account in it now, so
    leaving the chat early doesn't land back in it. Otherwise `./studio.sh up` imports it later."""
    from studio.dashboard import auth
    held = root / auth.HELD
    try:
        up = runner(["docker", "compose", "ps", "--status", "running", "-q", "orchestrator"], cwd=root,
                    capture_output=True, text=True, timeout=20)
        if up.returncode != 0 or not up.stdout.strip() or not held.is_file():
            return False
        with held.open("rb") as f:
            done = runner(["docker", "compose", "exec", "-T", "orchestrator", "studio", "users", "import", "--json"],
                          cwd=root, stdin=f, capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False
    if done.returncode != 0:
        return False
    held.unlink(missing_ok=True)
    return True


def held_email(root: Path) -> Optional[str]:
    """The email of the account made earlier and still waiting in .studio-account for the studio to
    start. Only the email is ever read out of that file for the page, never the password hash."""
    from studio.dashboard import auth
    try:
        return auth.email_ok(str(json.loads((root / auth.HELD).read_text())["email"]))
    except (OSError, ValueError, KeyError, TypeError, auth.AuthError):
        return None


def studio_accounts(root: Path, runner: Callable[..., Any] = subprocess.run) -> Dict[str, Any]:
    """`emails`: who can already sign in. `held`: the account this setup made before (a refresh or a
    restart must not ask for it again)."""
    return {**_stack_accounts(root, runner), "held": held_email(root)}


def _stack_accounts(root: Path, runner: Callable[..., Any]) -> Dict[str, Any]:
    """The emails that can already sign in, when the stack runs (the account may have been made in the
    dashboard first): the setup chat then offers to keep it instead of making a second one.
    `emails` is None when that can't be known (the stack isn't running yet)."""
    import json
    try:
        up = runner(["docker", "compose", "ps", "--status", "running", "-q", "orchestrator"], cwd=root,
                    capture_output=True, text=True, timeout=20)
        if up.returncode != 0 or not up.stdout.strip():
            return {"ok": True, "emails": None}
        done = runner(["docker", "compose", "exec", "-T", "orchestrator", "studio", "users", "list", "--json"],
                      cwd=root, capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        if done.returncode != 0:
            return {"ok": True, "emails": None}
        users = json.loads((done.stdout or "").strip().splitlines()[-1]).get("users") or []
    except (OSError, subprocess.SubprocessError, ValueError, IndexError, AttributeError):
        return {"ok": True, "emails": None}
    return {"ok": True, "emails": [str(u.get("email")) for u in users if isinstance(u, dict) and u.get("email")]}


def hostname(params: Dict[str, Any], key: str) -> str:
    v = re.sub(r"^https?://", "", str(params.get(key) or "").strip().lower()).rstrip("/")
    if not HOSTNAME.match(v):
        raise ValueError("that is not an address like studio.yourdomain.com")
    return v


def tunnel_ngrok(root: Path, domain: str) -> Callable[[Callable[[str], None]], Dict[str, Any]]:
    """`tunnel auto --tool ngrok`. The first time, ngrok's authtoken is needed: then the same command
    runs in the terminal (its hidden prompt), like keys do, and the chat waits for the address in .env."""
    argv = ["./studio.sh", "tunnel", "auto", "--tool", "ngrok", "--domain", domain]

    def saved() -> bool:
        from studio import envfile
        env = envfile.read(root / ".env")         # only the two address keys are looked at
        return env.get("SIGNIN_PUBLIC_URL") == f"https://{domain}" and env.get("SIGNIN_TUNNEL") == "ngrok"

    def run(note: Callable[[str], None]) -> Dict[str, Any]:
        note("Setting up ngrok (installing it first if needed)")
        proc = subprocess.run(argv + ["--json"], cwd=str(root), capture_output=True, text=True, check=False)
        m = re.search(r"\{.*\}", proc.stdout or "", re.S)
        try:
            data = json.loads(m.group(0)) if m else {}
        except ValueError:
            data = {}
        if data.get("ok"):
            return data
        if "hidden prompt" not in str(data.get("error", "")):
            return data or {"ok": False, "error": (proc.stderr or "ngrok setup failed").strip()[-300:]}
        if sys.stdin is not None and sys.stdin.isatty():
            with _terminal_lock:
                note("Waiting for your ngrok authtoken in the Terminal")
                sys.stderr.write("\n=== Rocco needs your ngrok authtoken (dashboard.ngrok.com -> Your Authtoken). "
                                 "Paste it below and press Enter (it stays hidden) ===\n")
                sys.stderr.flush()
                _front_terminal()
                rc = subprocess.run(argv, cwd=str(root), check=False).returncode
                sys.stderr.write("=== Back to the browser. ===\n\n")
            if rc != 0 or not saved():
                return {"ok": False, "error": "the ngrok address was not saved", "hint": "the Terminal says why"}
            return {"ok": True, "url": f"https://{domain}", "where": "this terminal"}
        if can_open_window():
            cmd = f"cd {shlex.quote(str(root))} && clear && {' '.join(shlex.quote(a) for a in argv)}"
            subprocess.run(["osascript", "-e", f"tell application \"Terminal\" to do script {_applescript_str(cmd)}",
                            "-e", 'tell application "Terminal" to activate'],
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            note("Opened a Terminal window: paste your ngrok authtoken there")
        else:
            note("Waiting for your ngrok authtoken: run the command below in a terminal")
        deadline = time.time() + TERMINAL_WAIT
        while time.time() < deadline:
            time.sleep(2)
            if saved():
                return {"ok": True, "url": f"https://{domain}", "where": "a new Terminal window"}
        return {"ok": False, "error": "no ngrok authtoken arrived in 15 minutes"}
    return run


def _secret_set(root: Path, var: str) -> bool:
    out = subprocess.run(["./studio.sh", "auth", "status", "--json"], cwd=str(root), capture_output=True,
                         text=True, check=False).stdout
    m = re.search(r"\{.*\}", out, re.S)
    try:
        return bool(json.loads(m.group(0))["secrets"].get(var)) if m else False
    except (ValueError, KeyError):
        return False


# ---- more checked parameters ---------------------------------------------------------------------

def site_url(params: Dict[str, Any], key: str = "url") -> str:
    """A public website the way people type it (strangehistory.co, or with https://)."""
    v = str(params.get(key) or "").strip()
    if v and not re.match(r"^https?://", v, re.I):
        v = "https://" + v
    if len(v) > 300 or not SITE.match(v):
        raise ValueError("that is not a web address")
    return v


def account_id(params: Dict[str, Any], key: str = "id") -> str:
    v = str(params.get(key) or "")
    if not ACCOUNT_ID.match(v):
        raise ValueError(f"bad {key}")
    return v


def slugs(params: Dict[str, Any]) -> List[str]:
    v = params.get("slugs")
    if not isinstance(v, list) or not 1 <= len(v) <= 20 or any(not isinstance(x, str) or not SLUG.match(x) for x in v):
        raise ValueError("bad channel list")
    return list(dict.fromkeys(v))


def turns(params: Dict[str, Any]) -> str:
    """The side chat so far, as the JSON `idea chat --turns` takes: [{role: user|claude, text}]."""
    v = params.get("turns")
    if not isinstance(v, list) or not 1 <= len(v) <= 30:
        raise ValueError("bad chat turns")
    out = []
    for t in v:
        if not isinstance(t, dict) or t.get("role") not in ("user", "claude"):
            raise ValueError("bad chat turn")
        out.append({"role": t["role"], "text": text(t, "text", 2000)})
    if out[-1]["role"] != "user":
        raise ValueError("the last turn must be yours")
    return json.dumps(out, ensure_ascii=False)


def onoff(params: Dict[str, Any], key: str) -> List[str]:
    v = params.get(key)
    if v is None:
        return []
    if not isinstance(v, bool):
        raise ValueError(f"{key} must be true or false")
    return [f"--{key}", "on" if v else "off"]


def ending_flags(p: Dict[str, Any]) -> List[str]:
    kind = choice(p, "kind", ENDINGS)
    argv = ["--ending", kind]
    if kind != "none":
        argv += ["--ending-mode", choice(p, "mode", ENDING_MODES)]
        if p.get("line"):
            argv += ["--ending-line", text(p, "line", 200)]
        if p.get("url"):
            argv += ["--ending-url", site_url(p)]
    return argv


def key_params(p: Dict[str, Any]) -> Tuple[str, List[str]]:
    """Which key is asked for, and the checked extra arguments of its auth command."""
    which = choice(p, "which", set(TERMINAL_AUTH))
    extra: List[str] = []
    if which == "elevenlabs" and p.get("language"):
        lang = str(p["language"])
        if not LANGUAGE.match(lang):
            raise ValueError("bad language")
        extra = ["--language", lang.split("-")[0]]
    return which, extra


# ---- the table -------------------------------------------------------------------------------

def build(name: str, params: Dict[str, Any], root: Path) -> Spec:
    p = params if isinstance(params, dict) else {}
    # -- the machine and Claude
    if name == "detect":
        return Spec(studio("detect"))
    if name == "auth_status":
        return Spec(studio("auth", "status"))
    if name == "init":
        llm = choice(p, "llm", {"claude-code", "codex", "anthropic"})
        return Spec(studio("init", "--llm", llm, "--no-start"))   # only the LLM: keep the voice and publisher
    if name == "claude_check":          # is the user's own `claude` login usable? (no token is read)
        return Spec(studio("auth", "claude-code"))
    if name == "open_claude":
        return Spec(func=open_claude(root))
    if name == "codex_check":           # is the user's own `codex login` usable? (`codex login status`)
        return Spec(studio("auth", "codex"))
    if name == "open_codex":
        return Spec(func=open_codex(root))
    if name == "install_codex":
        return install_codex()
    if name == "install_deps":          # on the welcome screen, without asking, when something is missing
        return install_deps("docker", "claude")
    if name == "install_claude":        # the Claude screen's retry
        return install_deps("claude")
    if name == "key_in_terminal":
        which, extra = key_params(p)
        return Spec(func=terminal_auth(root, which, extra))
    if name == "terminal_info":         # for the page: can I open a Terminal, and what to type if not
        argv: List[str] = []
        if p.get("which"):
            which, extra = key_params(p)
            argv = ["./studio.sh", *TERMINAL_AUTH[which][0], *extra]
        elif p.get("domain"):
            argv = ["./studio.sh", "tunnel", "auto", "--tool", "ngrok", "--domain", hostname(p, "domain")]
        return Spec(func=terminal_info(root, argv))
    if name == "studio_address":        # where the studio opens with the account (`tunnel auto` on Cloudflare)
        return Spec(func=studio_address(root))
    if name == "account_state":         # an account made before setup (in the dashboard): keep it
        return Spec(func=lambda note: studio_accounts(root))
    if name == "account_held":
        return Spec(func=lambda note: {"ok": True, "held": (root / ".studio-account").is_file()})
    if name == "up":                    # the database and the dashboard; up_rest starts the rest
        return Spec(studio("up", "--onboarded", "--fast"))
    if name == "up_all":                # setup's early start, while the chat goes on: Kokoro is needed for samples
        return Spec(studio("up", "--onboarded", "--fast", "--rest"))
    if name == "up_rest":
        return Spec(studio("up", "--onboarded", "--rest"))
    if name == "status":
        return Spec(studio("status"))
    # -- the channel description (screen 03)
    if name == "channel_parse":
        return Spec(studio("channel", "parse", "--text", text(p, "text", 2000)))
    if name == "idea_refine":
        return Spec(studio("idea", "refine", "--text", text(p, "text", 2000), "--style", choice(p, "style", REFINE_STYLES)))
    if name == "idea_chat":
        lang = str(p.get("language") or "")
        if lang and not LANGUAGE.match(lang):
            raise ValueError("bad language")
        return Spec(studio("idea", "chat", "--turns", turns(p), *(["--language", lang] if lang else [])))
    if name == "channel_website":
        argv = ["channel", "website", slug(p), site_url(p)]
        if p.get("no_promote"):
            argv.append("--no-promote")
        return Spec(studio(*argv))
    if name == "channel_ending":
        return Spec(studio("channel", "ending", slug(p), *ending_flags(p)))
    # -- the video skill and looks (05/06)
    if name == "looks":
        return Spec(studio("looks", "list"))
    if name == "skills_list":
        return Spec(studio("skills", "list"))
    if name == "skill_check":
        src = skill_source(text(p, "skill", 400))
        return Spec(studio("channel", "skill-check", src, "--format", choice(p, "format", {"shorts", "long"})))
    # -- the voice (07-09)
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
    # -- making and changing the channel (every screen that changes it runs this again, with --update)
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
            argv += ["--per-day", str(choice(p, "per_day", {1, 2, 3, 4, 5, 6}))]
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
        else:                           # the voice screen comes after the first save
            argv += ["--voice-later"]
        if p.get("idea"):
            argv += ["--idea", text(p, "idea", 2000)]
        # first setup: the chat's own up at the end starts the agent workers a skill needs, not studio.sh
        return Spec(studio(*argv), env={"STUDIO_AGENT_FOLLOW": "0"} if p.get("up_later") else {})
    # -- the first story (10/10b) and the sample (11/11b)
    if name == "research":
        return Spec(studio("topics", "research", slug(p)))
    if name == "propose":
        count = choice(p, "count", {1, 2, 3, 4, 7})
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
    if name == "sample":                # a new sample, or the one on screen edited by hand (+ a change for Claude)
        argv = ["topics", "sample", slug(p), text(p, "topic", 600)]
        if p.get("script") is not None:
            from studio import topics
            script = json.dumps(topics.edited_script(p.get("script")), ensure_ascii=False)
            if len(script) > 24000:
                raise ValueError("the script is too long")
            argv.append(f"--script={script}")
            change = text(p, "change", 600, required=False)
            if change:
                argv.append(f"--change={change}")
        return Spec(studio(*argv), parse=sample_rows)
    if name == "sample_keep":           # "Looks good" on the sample: the first video starts from it
        return Spec(studio("topics", "keep-sample", slug(p)))
    if name == "channel_on":
        return Spec(studio("channel", "on", slug(p)))
    # -- go live (12): accounts connected directly
    if name == "account_list":
        return Spec(studio("account", "list"))
    if name == "account_connect":
        argv = ["account", "connect", choice(p, "platform", set(CONNECT_PLATFORMS))]
        if p.get("slug"):
            argv += ["--channel", slug(p)]
        return Spec(studio(*argv))
    if name == "connect_check":         # the address and the app, before a sign-in (fails with checks)
        return Spec(studio("connect", "check", CONNECT_APPS[choice(p, "platform", set(CONNECT_APPS))]))
    if name == "tunnel_auto":
        if choice(p, "tool", {"cloudflare", "ngrok"}) == "cloudflare":
            return Spec(studio("tunnel", "auto", "--tool", "cloudflare", "--hostname", hostname(p, "hostname")))
        return Spec(func=tunnel_ngrok(root, hostname(p, "domain")))
    if name == "tunnel_start":
        return Spec(studio("tunnel", "start"))
    if name == "tunnel_stop":
        return Spec(studio("tunnel", "stop"))
    if name == "account_pick":
        rid = str(p.get("remote_id") or "")
        if not REMOTE_ID.match(rid):
            raise ValueError("bad remote_id")
        return Spec(studio("account", "pick", account_id(p, "pending"), rid))
    if name == "account_assign":
        return Spec(studio("account", "assign", account_id(p), *slugs(p)))
    # -- updates on Telegram (12b); the bot token goes in through key_in_terminal which=telegram
    if name == "notify_status":
        return Spec(studio("notify", "status"))
    if name == "notify_events":
        argv = onoff(p, "made") + onoff(p, "posted") + onoff(p, "problem")
        return Spec(studio("notify", "events", *argv))
    if name == "telegram_link":
        return Spec(studio("notify", "telegram", "link", "--start"))
    if name == "telegram_wait":
        return Spec(studio("notify", "telegram", "link", "--wait", "--timeout", "600"))
    raise ValueError(f"unknown action {name!r}")
