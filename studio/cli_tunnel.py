"""`tunnel`: the public https address the platforms send your browser back to after you sign in.

YouTube, Facebook, Instagram and TikTok don't accept a localhost address for the sign-in, so each
person points a subdomain they own (or a free fixed ngrok domain) at this computer with a tunnel.
Only the sign-in port (4021, `DASHBOARD_SIGNIN_PORT`) goes through it: it answers the platforms'
callbacks and nothing else, so the dashboard stays on this machine. The address is saved in `.env` as
SIGNIN_PUBLIC_URL; register `<address>/oauth/<youtube|meta|tiktok>/callback` in each developer app.
Steps: docs/providers/direct.md#tunnel. `tunnel auto` makes the tunnel for you (Cloudflare or ngrok),
`tunnel start`/`stop` run it only while you sign in; they run on this computer (studio.tunnelhost).
"""
from __future__ import annotations

from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from studio import envfile
from studio.cli_common import CliError, Out

KEY = "SIGNIN_PUBLIC_URL"
PORT = 4021
APPS = (("youtube", "YouTube"), ("meta", "Facebook and Instagram"), ("tiktok", "TikTok"))
# addresses that change on every start: the redirect registered with the platform would stop working
CHANGING = ("trycloudflare.com",)
PING = "reel-studio sign-in"


def _env(args) -> tuple[Path, dict[str, str]]:
    path = Path(args.env_file)
    if not path.is_file():
        raise CliError(f"no {path} yet", "run ./studio.sh init first")
    return path, envfile.read(path)


def normalise(url: str) -> str:
    """https://host[:port] with no path, or CliError saying what is wrong."""
    url = (url or "").strip().rstrip("/")
    if "://" not in url:
        url = "https://" + url
    u = urlparse(url)
    if u.scheme != "https":
        raise CliError("the address must start with https://", "tunnels give an https address; use that one")
    host = (u.hostname or "").lower()
    if not host or "." not in host:
        raise CliError(f"{url!r} is not a web address", "e.g. https://studio.yourdomain.com")
    if host in ("localhost", "127.0.0.1") or host.endswith(".localhost"):
        raise CliError("the platforms don't accept a localhost address",
                       "point a subdomain at this computer with a tunnel (docs/providers/direct.md#tunnel)")
    if any(host == d or host.endswith("." + d) for d in CHANGING):
        raise CliError("a trycloudflare.com address changes every time the tunnel starts",
                       "use a named Cloudflare tunnel on your own domain, or ngrok's free fixed domain")
    if u.username or u.password or u.query or u.fragment or u.path not in ("", "/"):
        raise CliError("give only the address, like https://studio.yourdomain.com",
                       "no path, user name or ?query")
    return f"https://{host}" + (f":{u.port}" if u.port else "")


def callbacks(url: str) -> dict[str, str]:
    return {app: f"{url}/oauth/{app}/callback" for app, _ in APPS}


def how_to(host: str) -> dict[str, str]:
    """The command that runs a tunnel to the sign-in port, per tool."""
    return {"cloudflare": f"cloudflared tunnel run <tunnel-name>   # with a public hostname {host} → http://localhost:{PORT}",
            "ngrok": f"ngrok http --url={host} {PORT}"}


def check(url: str, http: Any = None) -> dict[str, Any]:
    """Call <url>/oauth/ping from here, the way a platform's redirect will reach it."""
    import httpx
    own = http is None
    http = http or httpx.Client(timeout=15.0, follow_redirects=False)
    try:
        r = http.get(f"{url}/oauth/ping", headers={"User-Agent": "Mozilla/5.0 (Macintosh) reel-studio-tunnel-check"})  # Cloudflare 403s the default one
    except httpx.HTTPError as exc:
        return {"reachable": False, "detail": f"{type(exc).__name__}: {exc}"[:300],
                "fix": f"start the tunnel to port {PORT}, then run ./studio.sh tunnel check"}
    finally:
        if own:
            http.close()
    if r.status_code == 200 and PING in r.text:
        return {"reachable": True, "detail": f"{url} reaches the sign-in port", "fix": ""}
    if r.status_code in (502, 503, 504, 530):
        return {"reachable": False, "detail": f"the tunnel answered {r.status_code}: it can't reach this computer",
                "fix": f"point the tunnel at http://localhost:{PORT} and check the studio is up (./studio.sh up)"}
    return {"reachable": False, "detail": f"{url}/oauth/ping answered {r.status_code}, not reel-studio",
            "fix": f"the tunnel must go to port {PORT} (the sign-in port), not {r.status_code == 404 and 'another app' or 'elsewhere'}"}


def cmd_set(args, out: Out) -> int:
    path, env = _env(args)
    url = normalise(args.url)
    changed = envfile.set_keys(path, {KEY: url})
    host = urlparse(url).netloc
    out.set(url=url, changed=bool(changed), callbacks=callbacks(url), port=PORT, run=how_to(host),
            next="./studio.sh tunnel check")
    out.say(f"saved {KEY}={url}" + ("" if changed else " (unchanged)"))
    out.say(f"the tunnel must send {url} to http://localhost:{PORT} (the sign-in port only)")
    for app, name in APPS:
        out.say(f"  {name}: register {url}/oauth/{app}/callback")
    out.say("next: start the tunnel, then ./studio.sh tunnel check")
    return 0


def cmd_check(args, out: Out) -> int:
    _, env = _env(args)
    url = (env.get(KEY) or "").strip()
    if not url:
        raise CliError("no tunnel address saved", "./studio.sh tunnel set https://<your-address>")
    res = check(url)
    out.set(url=url, **res)
    out.say(res["detail"])
    if not res["reachable"]:
        raise CliError(res["detail"], res["fix"])
    return 0


def cmd_status(args, out: Out) -> int:
    _, env = _env(args)
    url = (env.get(KEY) or "").strip()
    out.set(url=url or None, port=PORT, callbacks=callbacks(url) if url else {},
            run=how_to(urlparse(url).netloc) if url else {})
    out.say(f"tunnel address: {url}" if url else "no tunnel address yet: ./studio.sh tunnel set https://<your-address>")
    return 0


def cmd_clear(args, out: Out) -> int:
    path, env = _env(args)
    changed = envfile.set_keys(path, {KEY: ""}) if envfile.is_set(env, KEY) else []
    out.set(url=None, changed=bool(changed))
    out.say("tunnel address removed" if changed else "no tunnel address was saved")
    return 0


def _host(fn):
    """tunnel auto/start/stop and connect check run on this computer (./studio.sh routes them there)."""
    def cmd(args, out: Out) -> int:
        from studio import tunnelhost as T
        try:
            data = fn(T, args)
        except ValueError as e:
            raise CliError(str(e), getattr(e, "hint", "")) from None
        out.set(**data)
        for k in ("url", "detail", "note", "next"):
            if data.get(k):
                out.say(f"{k}: {data[k]}")
        if data.get("ready") is False:
            bad = next(c for c in data["checks"] if not c["ok"])
            raise CliError(f"{bad['name']}: {bad['detail']}", bad["fix"])
        return 0
    return cmd


def add_parsers(sub, leaf) -> None:
    t = sub.add_parser("tunnel", help="The public https address for signing in to YouTube, Meta and TikTok",
                       description=__doc__.split("\n\n")[1] if __doc__ else None)
    tsub = t.add_subparsers(dest="tunnel_cmd", required=True, metavar="{auto,start,stop,dashboard,set,check,status,clear}")
    a = leaf(tsub, "auto", _host(lambda T, a: T.auto(a.tool, a.hostname, a.domain, install=not a.no_install)),
             "Make the tunnel for you: Cloudflare (your domain) or ngrok (free fixed domain) (host)",
             "Installs cloudflared or ngrok with Homebrew if missing, does the one-time login (Cloudflare opens "
             "the browser; ngrok asks for its authtoken in a hidden prompt), points the address at port 4021 "
             "and saves it like `tunnel set`.")
    a.add_argument("--tool", required=True, choices=("cloudflare", "ngrok"))
    a.add_argument("--hostname", default="", help="Cloudflare: a subdomain on your domain, e.g. studio.yourdomain.com")
    a.add_argument("--domain", default="", help="ngrok: your free static domain, e.g. x.ngrok-free.app")
    a.add_argument("--no-install", action="store_true", help="don't install the tool with Homebrew")
    leaf(tsub, "start", _host(lambda T, a: T.start()),
         "Run the tunnel made by `tunnel auto` in the background and wait until it answers (host)", "")
    leaf(tsub, "stop", _host(lambda T, a: T.stop()), "Stop that tunnel (host)", "")
    a = leaf(tsub, "dashboard", _host(lambda T, a: T.dashboard(a.hostname, a.team, a.aud, off=a.off)),
             "Open the dashboard on your domain, behind a Cloudflare Access sign-in (host)",
             "Adds <hostname> to the Cloudflare tunnel made by `tunnel auto`, pointed at the dashboard (port 4020), "
             "and saves DASHBOARD_PUBLIC_URL, CF_ACCESS_TEAM and CF_ACCESS_AUD. The dashboard has no login of its "
             "own: first add a Self-hosted Access application for <hostname> in Cloudflare Zero Trust, with a policy "
             "naming who may sign in; the dashboard then refuses any request on that address without Access's "
             "signed token. Keep the tunnel running (`tunnel start`). --off takes it off the domain.")
    a.add_argument("--hostname", default="", help="a subdomain for the dashboard, e.g. app.yourdomain.com")
    a.add_argument("--team", default="", help="your Zero Trust team domain, e.g. yourteam.cloudflareaccess.com")
    a.add_argument("--aud", default="", help="the Access application's Audience (AUD) tag")
    a.add_argument("--off", action="store_true", help="take the dashboard off the domain")
    a = leaf(tsub, "set", cmd_set, "Save the tunnel's https address (SIGNIN_PUBLIC_URL)",
             "The platforms refuse localhost: point a subdomain (or a fixed ngrok domain) at port 4021 with a "
             "tunnel and save its address here. Refuses trycloudflare.com: it changes every start.")
    a.add_argument("url", help="e.g. https://studio.yourdomain.com")
    leaf(tsub, "check", cmd_check, "Call the address from here and confirm it reaches the sign-in port",
         "GET <address>/oauth/ping must answer from this studio.")
    leaf(tsub, "status", cmd_status, "The saved address and the callback addresses to register", "")
    leaf(tsub, "clear", cmd_clear, "Forget the tunnel address", "")
    for n, p in tsub.choices.items():
        if n in ("set", "check", "status", "clear"):
            p.add_argument("--env-file", default=".env", help="the .env file")
    c = sub.add_parser("connect", help="Is everything ready to sign in to a platform? (host)")
    csub = c.add_subparsers(dest="connect_cmd", required=True, metavar="{check}")
    a = leaf(csub, "check", _host(lambda T, a: T.connect_check(a.app)),
             "Check the tunnel and the developer app before signing in, with a fix per failed check (host)",
             "Tunnel address saved, tunnel running, the address reaches this studio, the app's keys saved and, "
             "for meta, accepted by Facebook. Prints the redirect URI to register. Never prints a secret.")
    a.add_argument("app", choices=("meta", "youtube", "tiktok"))
