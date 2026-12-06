"""Tunnel and sign-in checks that need this computer itself (stdlib only, Python 3.9+), run by
./studio.sh through studio.hostcli:

    tunnel auto --tool cloudflare --hostname studio.yourdomain.com   # or --tool ngrok --domain x.ngrok-free.app
    tunnel start | tunnel stop                                        # only while signing in (always, with tunnel dashboard)
    tunnel dashboard [--off]                                          # the dashboard on that address, with a login
    connect check meta|youtube|tiktok                                 # everything a sign-in needs, with fixes

`tunnel auto` installs the tool with Homebrew when it is missing, does the one-time login (Cloudflare
opens the browser; ngrok asks for its authtoken in a hidden prompt), creates the tunnel to the
sign-in port and saves the address in .env (SIGNIN_PUBLIC_URL), like `tunnel set`. `tunnel dashboard`
puts the dashboard (port 4020) on the same address of the Cloudflare tunnel: /oauth/... still goes to the
sign-in port, every other page asks for the dashboard's email-and-password login (studio/dashboard/auth.py). Secrets are never
printed: checks report booleans. The /connect skill (.claude/skills/connect) drives these.
"""
from __future__ import annotations

import getpass
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Callable, Optional

from studio import envfile

REPO = Path(__file__).resolve().parents[1]
STATE = REPO / ".tunnel"            # pid, log and the cloudflared config; gitignored
PORT = 4021                         # the sign-in port (cli_tunnel.PORT)
DASH_PORT = 4020                    # the dashboard (tunnel dashboard: with its own login there)
UA = "Mozilla/5.0 (Macintosh) reel-studio-tunnel-check"   # see ping()
PING = "reel-studio sign-in"        # what <address>/oauth/ping answers (cli_tunnel.PING)
NAME = "reel-studio"                # the Cloudflare tunnel's name
GRAPH = "https://graph.facebook.com/v27.0"
APP_KEYS = {"youtube": ("YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET"),
            "meta": ("META_APP_ID", "META_APP_SECRET"),
            "tiktok": ("TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET")}
BINARY = {"cloudflare": "cloudflared", "ngrok": "ngrok"}
HOST_RE = re.compile(r"^(?=.{4,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$")

Run = Callable[..., subprocess.CompletedProcess]


class HostError(ValueError):
    def __init__(self, msg: str, hint: str = ""):
        super().__init__(msg)
        self.hint = hint


def _env_path(env_file: Optional[Path] = None) -> Path:
    path = env_file or REPO / ".env"
    if not path.is_file():
        raise HostError(f"no {path.name} yet", "run ./studio.sh init first")
    return path


def _host(value: str) -> str:
    h = (value or "").strip().lower()
    h = re.sub(r"^https?://", "", h).rstrip("/")
    if not HOST_RE.match(h):
        raise HostError(f"{value!r} is not a host name", "e.g. studio.yourdomain.com (no https://, no path)")
    if h.endswith("trycloudflare.com"):
        raise HostError("a trycloudflare.com address changes every start", "use your own domain, or ngrok")
    return h


def _say(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def _sh(cmd: list[str], run: Run = subprocess.run, interactive: bool = False) -> subprocess.CompletedProcess:
    """Run a tool. Interactive ones (logins) write to stderr so --json stdout stays one object."""
    if interactive:
        return run(cmd, stdout=sys.stderr, stderr=sys.stderr, text=True)
    return run(cmd, capture_output=True, text=True)


def ensure_tool(tool: str, install: bool = True, run: Run = subprocess.run) -> str:
    exe = shutil.which(BINARY[tool])
    if exe:
        return exe
    brew = shutil.which("brew")
    link = {"cloudflare": "https://developers.cloudflare.com/cloudflare-one/connections/connect-networks/downloads/",
            "ngrok": "https://ngrok.com/download"}[tool]
    if not (install and brew):
        raise HostError(f"{BINARY[tool]} is not installed", f"install it ({link}), then run this again")
    _say(f"installing {BINARY[tool]} with Homebrew…")
    r = _sh([brew, "install", BINARY[tool]], run, interactive=True)
    exe = shutil.which(BINARY[tool])
    if r.returncode != 0 or not exe:
        raise HostError(f"brew install {BINARY[tool]} failed", f"install it yourself: {link}")
    return exe


# ---------- tunnel auto ----------

def _cloudflare(exe: str, host: str, run: Run, home: Path, dashboard: bool = False) -> dict[str, Any]:
    cert = home / ".cloudflared" / "cert.pem"
    if not cert.is_file():
        _say("Cloudflare login: a browser window opens; pick the domain and press Authorize.")
        if _sh([exe, "tunnel", "login"], run, interactive=True).returncode != 0 or not cert.is_file():
            raise HostError("the Cloudflare login did not finish",
                            "run ./studio.sh tunnel auto again and press Authorize in the browser")

    def find() -> Optional[dict[str, Any]]:
        r = _sh([exe, "tunnel", "list", "--output", "json", "--name", NAME], run)
        try:
            items = json.loads(r.stdout or "[]") or []
        except json.JSONDecodeError:
            items = []
        return next((t for t in items if t.get("name") == NAME), None)

    tun = find()
    if not tun:
        r = _sh([exe, "tunnel", "create", NAME], run)
        if r.returncode != 0:
            raise HostError("cloudflared could not create the tunnel", (r.stderr or r.stdout).strip()[-300:])
        tun = find()
        if not tun:
            raise HostError("the new tunnel does not show in cloudflared tunnel list", "run this again")
    tid = tun["id"]
    creds = home / ".cloudflared" / f"{tid}.json"
    if not creds.is_file():
        raise HostError(f"the tunnel's credentials file is missing ({creds.name})",
                        f"delete the tunnel (cloudflared tunnel delete {NAME}) and run this again")
    r = _sh([exe, "tunnel", "route", "dns", NAME, host], run)
    note = ""
    if r.returncode != 0:
        msg = (r.stderr or r.stdout or "").strip()
        if "already" not in msg.lower():
            raise HostError(f"could not point {host} at the tunnel", msg[-300:] or "is the domain on this Cloudflare account?")
        note = f"{host} already has a DNS record; if it is not this tunnel, change it in Cloudflare → DNS"
    _write_config(tid, str(creds), host, dashboard)
    return {"tunnel_id": tid, "note": note}


def _write_config(tid: str, creds: str, host: str, dashboard: bool = False) -> None:
    """cloudflared's config. The sign-in callbacks (/oauth/...) go to port 4021; with `tunnel dashboard`
    everything else on the same address goes to the dashboard (port 4020), which asks for a login there."""
    if dashboard:
        rules = (f"  - hostname: {host}\n    path: ^/oauth/\n    service: http://localhost:{PORT}\n"
                 f"  - hostname: {host}\n    service: http://localhost:{DASH_PORT}\n")
    else:
        rules = f"  - hostname: {host}\n    service: http://localhost:{PORT}\n"
    STATE.mkdir(exist_ok=True)
    (STATE / "cloudflared.yml").write_text(
        f"tunnel: {tid}\ncredentials-file: {creds}\ningress:\n{rules}  - service: http_status:404\n")


def _read_config() -> dict[str, str]:
    try:
        text = (STATE / "cloudflared.yml").read_text()
    except OSError:
        return {}
    out = {}
    for key in ("tunnel", "credentials-file"):
        m = re.search(rf"^{key}:\s*(.+)$", text, re.M)
        if m:
            out[key] = m.group(1).strip()
    return out


def _ngrok_has_token(exe: str, run: Run) -> bool:
    if os.environ.get("NGROK_AUTHTOKEN"):
        return True
    r = _sh([exe, "config", "check"], run)
    m = re.search(r"at (\S+\.yml)", (r.stdout or "") + (r.stderr or ""))
    if not m:
        return False
    try:
        return bool(re.search(r"^\s*authtoken:\s*\S+", Path(m.group(1)).read_text(), re.M))
    except OSError:
        return False


def _ngrok(exe: str, run: Run) -> dict[str, Any]:
    if _ngrok_has_token(exe, run):
        return {"note": ""}
    if not sys.stdin.isatty():
        raise HostError("ngrok needs your authtoken once (a hidden prompt), and this is not a terminal",
                        "run the same ./studio.sh tunnel auto command in your own Terminal")
    _say("Your ngrok authtoken: dashboard.ngrok.com → Your Authtoken (it stays hidden).")
    tok = getpass.getpass("ngrok authtoken: ").strip()
    if not tok or any(c.isspace() for c in tok):
        raise HostError("the authtoken is empty or has spaces", "copy it again from dashboard.ngrok.com")
    if _sh([exe, "config", "add-authtoken", tok], run).returncode != 0:
        raise HostError("ngrok did not accept the authtoken", "copy it again from dashboard.ngrok.com")
    return {"note": ""}


def auto(tool: str, hostname: str = "", domain: str = "", install: bool = True, run: Run = subprocess.run,
         home: Optional[Path] = None, env_file: Optional[Path] = None, dashboard: bool = True) -> dict[str, Any]:
    """Make the tunnel and save its address. With Cloudflare the same address also opens the dashboard
    (behind its login) unless dashboard=False: one address for the dashboard and the platforms' callbacks."""
    path = _env_path(env_file)
    if tool == "cloudflare":
        if not hostname:
            raise HostError("--hostname is needed for Cloudflare", "a subdomain on your Cloudflare domain, e.g. studio.yourdomain.com")
        host = _host(hostname)
    elif tool == "ngrok":
        if not domain:
            raise HostError("--domain is needed for ngrok",
                            "claim your free static domain at dashboard.ngrok.com/domains, e.g. x.ngrok-free.app")
        host = _host(domain)
    else:
        raise HostError(f"unknown tool {tool!r}", "--tool cloudflare or --tool ngrok")
    exe = ensure_tool(tool, install, run)
    dash = tool == "cloudflare" and dashboard
    extra = _cloudflare(exe, host, run, home or Path.home(), dash) if tool == "cloudflare" else _ngrok(exe, run)
    url = f"https://{host}"
    keys = {"SIGNIN_PUBLIC_URL": url, "SIGNIN_TUNNEL": tool}
    keys["DASHBOARD_PUBLIC_URL"] = url if dash else ""   # only the Cloudflare tunnel carries the dashboard
    changed = envfile.set_keys(path, keys)
    return {"url": url, "tool": tool, "changed": bool(changed), "port": PORT, "dashboard": url if dash else None,
            "callbacks": {a: f"{url}/oauth/{a}/callback" for a in APP_KEYS},
            "note": extra.get("note", ""), "next": "./studio.sh tunnel start"}


# ---------- tunnel dashboard: the dashboard on the sign-in address, behind its own login ----------

def _dash_url(env: dict[str, str]) -> str:
    url = (env.get("DASHBOARD_PUBLIC_URL") or "").strip()
    return url if url.lower().startswith("https://") else ""


def login_check(url: str, opener: Callable = urllib.request.urlopen) -> dict[str, Any]:
    """Does <url> answer with the dashboard's login? GET /auth/state: {users, local, signed_in}."""
    try:
        req = urllib.request.Request(f"{url}/auth/state", headers={"User-Agent": UA})
        with opener(req, timeout=10) as r:
            state = json.loads(r.read(4000).decode("utf-8", "replace"))
    except urllib.error.HTTPError as e:
        if e.code in (502, 503, 504, 530):
            return {"reachable": False, "users": None, "detail": f"the tunnel answered {e.code}: it can't reach this computer",
                    "fix": "start the studio (./studio.sh up), then ./studio.sh tunnel start"}
        if e.code == 403:   # the running dashboard was started before the address was saved
            return {"reachable": False, "users": None,
                    "detail": "the studio is picking up the new address (it restarts as this command ends)",
                    "fix": "run ./studio.sh tunnel dashboard again in a moment"}
        return {"reachable": False, "users": None, "detail": f"{url}/auth/state answered {e.code}",
                "fix": "update the studio (docs/upgrading.md) and ./studio.sh up"}
    except (urllib.error.URLError, OSError, ValueError) as e:
        return {"reachable": False, "users": None, "detail": f"{url} is not reachable ({getattr(e, 'reason', e)})",
                "fix": "./studio.sh tunnel start"}
    if state.get("local"):
        return {"reachable": False, "users": None, "detail": f"{url} reached the dashboard as if it were this computer",
                "fix": "run ./studio.sh tunnel dashboard again and ./studio.sh up"}
    users = int(state.get("users") or 0)
    if not users:
        return {"reachable": True, "users": 0, "detail": f"{url} shows the login, but there is no account yet",
                "fix": "make one: open http://localhost:4020/login on this computer (or ./studio.sh users add <email>)"}
    return {"reachable": True, "users": users, "detail": f"{url} asks for the email and password", "fix": ""}


def dashboard(off: bool = False, run: Run = subprocess.run, env_file: Optional[Path] = None,
              check: Callable[[str], dict[str, Any]] = login_check) -> dict[str, Any]:
    """Open the dashboard on the sign-in address of the Cloudflare tunnel `tunnel auto` made. The
    platforms' callbacks (/oauth/...) still go to the sign-in port; every other page asks for the
    dashboard's login (studio/dashboard/auth.py). --off: back to this computer only."""
    path = _env_path(env_file)
    env = envfile.read(path)
    sign = urllib.parse.urlparse(env.get("SIGNIN_PUBLIC_URL", "")).hostname or ""
    if env.get("SIGNIN_TUNNEL", "").strip() != "cloudflare" or not sign:
        raise HostError("the dashboard needs the Cloudflare tunnel first",
                        "./studio.sh tunnel auto --tool cloudflare --hostname studio.yourdomain.com")
    cfg = _read_config()
    if not cfg.get("tunnel") or not cfg.get("credentials-file"):
        raise HostError("the tunnel's config is missing (.tunnel/cloudflared.yml)",
                        f"run ./studio.sh tunnel auto --tool cloudflare --hostname {sign} again")
    _write_config(cfg["tunnel"], cfg["credentials-file"], sign, dashboard=not off)
    url = f"https://{sign}"
    changed = envfile.set_keys(path, {"DASHBOARD_PUBLIC_URL": "" if off else url})
    restarted = _restart()
    if off:
        return {"url": None, "changed": bool(changed), "restarted": restarted,
                "detail": "the dashboard is on this computer only again (http://localhost:4020)"}
    res = check(url) if _pid() else {"reachable": False, "users": None, "detail": "the tunnel is not running",
                                     "fix": "./studio.sh tunnel start"}
    return {"url": url, "changed": bool(changed), "restarted": restarted, **res,
            "next": f"open {url} and sign in" if res["reachable"] and res["users"] else res["fix"]}


def _restart() -> bool:
    """cloudflared reads its config at start: a running tunnel restarts to pick up the change."""
    if not _pid():
        return False
    stop()
    start()
    return True


# ---------- tunnel start / stop ----------

def _pid() -> Optional[int]:
    try:
        pid = int((STATE / "pid").read_text().strip())
        os.kill(pid, 0)
        return pid
    except (OSError, ValueError):
        return None


def ping(url: str, opener: Callable = urllib.request.urlopen) -> dict[str, Any]:
    try:
        # a browser-like User-Agent: Cloudflare's bot check answers 403 to Python's default one, while the
        # platforms' redirects (a real browser) pass, so without it the check fails a working tunnel
        req = urllib.request.Request(f"{url}/oauth/ping", headers={"User-Agent": UA})
        with opener(req, timeout=10) as r:
            body = r.read(2000).decode("utf-8", "replace")
            if PING in body:
                return {"reachable": True, "detail": f"{url} reaches the sign-in port", "fix": ""}
            return {"reachable": False, "detail": f"{url} answered, but not from reel-studio",
                    "fix": f"the tunnel must go to http://localhost:{PORT}"}
    except urllib.error.HTTPError as e:
        if e.code in (502, 503, 504, 530):
            return {"reachable": False, "detail": f"the tunnel answered {e.code}: it can't reach this computer",
                    "fix": "start the studio (./studio.sh up), then ./studio.sh tunnel start"}
        return {"reachable": False, "detail": f"{url}/oauth/ping answered {e.code}",
                "fix": f"the tunnel must go to http://localhost:{PORT}"}
    except (urllib.error.URLError, OSError) as e:
        return {"reachable": False, "detail": f"{url} is not reachable ({getattr(e, 'reason', e)})",
                "fix": "./studio.sh tunnel start"}


def start(wait: float = 25.0, env_file: Optional[Path] = None) -> dict[str, Any]:
    env = envfile.read(_env_path(env_file))
    url, tool = env.get("SIGNIN_PUBLIC_URL", "").strip(), env.get("SIGNIN_TUNNEL", "").strip()
    if not url or tool not in BINARY:
        raise HostError("no tunnel made by tunnel auto yet",
                        "./studio.sh tunnel auto --tool cloudflare --hostname studio.yourdomain.com "
                        "(or --tool ngrok --domain x.ngrok-free.app); a tunnel you run yourself needs no start")
    pid = _pid()
    if not pid:
        exe = ensure_tool(tool, install=False)
        host = urllib.parse.urlparse(url).hostname
        cmd = ([exe, "tunnel", "--config", str(STATE / "cloudflared.yml"), "run", NAME] if tool == "cloudflare"
               else [exe, "http", f"--url={host}", str(PORT), "--log", "stdout"])
        STATE.mkdir(exist_ok=True)
        log = open(STATE / "tunnel.log", "ab")
        proc = subprocess.Popen(cmd, stdout=log, stderr=log, stdin=subprocess.DEVNULL, start_new_session=True)
        (STATE / "pid").write_text(str(proc.pid))
        pid = proc.pid
    res: dict[str, Any] = {}
    deadline = time.time() + wait
    while True:
        res = ping(url)
        if res["reachable"] or time.time() > deadline or not _pid():
            break
        time.sleep(2)
    if not _pid():
        raise HostError("the tunnel stopped right after starting", f"see {STATE / 'tunnel.log'}")
    return {"url": url, "tool": tool, "pid": pid, "log": str(STATE / "tunnel.log"), **res,
            "next": "./studio.sh tunnel stop when the sign-in is done"}


def stop() -> dict[str, Any]:
    pid = _pid()
    if pid:
        try:
            os.killpg(pid, signal.SIGTERM)
        except OSError:
            os.kill(pid, signal.SIGTERM)
    (STATE / "pid").unlink(missing_ok=True)
    return {"stopped": bool(pid)}


# ---------- connect check ----------

def _meta_app_ok(app_id: str, secret: str, opener: Callable = urllib.request.urlopen) -> tuple[bool, str]:
    """Ask Graph for the app with an app token. Nothing secret is returned or printed."""
    q = urllib.parse.urlencode({"access_token": f"{app_id}|{secret}", "fields": "id,name"})
    try:
        with opener(f"{GRAPH}/app?{q}", timeout=15) as r:
            data = json.loads(r.read().decode())
        if str(data.get("id")) == app_id:
            return True, f"app “{data.get('name') or app_id}” accepts the saved keys"
        return False, "Facebook answered for a different app"
    except urllib.error.HTTPError as e:
        try:
            err = json.loads(e.read().decode()).get("error", {})
        except (ValueError, OSError):
            err = {}
        return False, f"Facebook refused the App ID / App Secret ({err.get('message', e.code)})"[:200]
    except (urllib.error.URLError, OSError) as e:
        raise HostError(f"could not reach Facebook ({getattr(e, 'reason', e)})", "check the internet, then run this again")


def connect_check(app: str, env_file: Optional[Path] = None, opener: Callable = urllib.request.urlopen) -> dict[str, Any]:
    if app not in APP_KEYS:
        raise HostError(f"unknown app {app!r}", "meta, youtube or tiktok")
    env = envfile.read(_env_path(env_file))
    checks: list[dict[str, Any]] = []

    def add(name: str, ok: bool, detail: str, fix: str = "", warning: bool = False) -> bool:
        checks.append({"name": name, "ok": ok or warning, "warning": warning and not ok, "detail": detail,
                       "fix": "" if ok else fix})
        return ok

    url = env.get("SIGNIN_PUBLIC_URL", "").strip()
    redirect = f"{url}/oauth/{app}/callback" if url else ""
    if add("tunnel address", bool(url), url or "not saved",
           "./studio.sh tunnel auto --tool cloudflare --hostname studio.yourdomain.com "
           "(or --tool ngrok --domain x.ngrok-free.app)"):
        if env.get("SIGNIN_TUNNEL") in BINARY:
            add("tunnel running", bool(_pid()), "running" if _pid() else "not running", "./studio.sh tunnel start",
                warning=True)
        r = ping(url, opener)
        add("tunnel reaches this studio", r["reachable"], r["detail"], r["fix"])
    id_key, secret_key = APP_KEYS[app]
    cid, secret = env.get(id_key, "").strip(), env.get(secret_key, "").strip()
    if add(f"{app} app keys saved", bool(cid and secret), "saved" if cid and secret else "not saved",
           f"the user runs ./studio.sh auth {app}-app in their own Terminal (hidden prompt)") and app == "meta":
        ok, detail = _meta_app_ok(cid, secret, opener)
        add("meta app keys valid", ok, detail, "copy App ID and App Secret again (App settings → Basic), "
            "then the user runs ./studio.sh auth meta-app")
    bad = [c for c in checks if not c["ok"]]
    return {"app": app, "ready": not bad, "checks": checks, "redirect_uri": redirect or None,
            "next": bad[0]["fix"] if bad else f"./studio.sh account connect {'facebook' if app == 'meta' else app}"}
