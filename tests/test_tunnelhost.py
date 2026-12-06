"""tunnel auto / start / stop and connect check (studio.tunnelhost), with every tool and network faked."""
import io
import json
import subprocess
import urllib.error

import pytest

from studio import cli_tunnel, envfile, hostcli
from studio import tunnelhost as T


def test_constants_match_the_sign_in_port():
    assert T.PING == cli_tunnel.PING and T.PORT == cli_tunnel.PORT


@pytest.mark.parametrize("bad", ["", "nodot", "https://x.trycloudflare.com", "a b.com", "x.com/path"])
def test_host_refuses_bad_names(bad):
    with pytest.raises(T.HostError):
        T._host(bad)


def test_host_strips_scheme():
    assert T._host("https://Studio.Example.com/") == "studio.example.com"


class FakeRun:
    """Records commands; answers cloudflared the way the real one does."""
    def __init__(self, home, exists=False, dns_err=""):
        self.home, self.exists, self.dns_err, self.calls = home, exists, dns_err, []

    def __call__(self, cmd, **kw):
        self.calls.append(cmd[1:])
        args = cmd[1:]
        out, code, err = "", 0, ""
        if args[:2] == ["tunnel", "login"]:
            (self.home / ".cloudflared").mkdir(exist_ok=True)
            (self.home / ".cloudflared" / "cert.pem").write_text("x")
        elif args[:2] == ["tunnel", "list"]:
            out = json.dumps([{"id": "abc-123", "name": "reel-studio"}] if self.exists else [])
        elif args[:2] == ["tunnel", "create"]:
            self.exists = True
            (self.home / ".cloudflared" / "abc-123.json").write_text("{}")
        elif args[:3] == ["tunnel", "route", "dns"] and self.dns_err:
            code, err = 1, self.dns_err
        return subprocess.CompletedProcess(cmd, code, out, err)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("PUBLISH_PROVIDER=direct\n")
    monkeypatch.setattr(T, "STATE", tmp_path / ".tunnel")
    monkeypatch.setattr(T.shutil, "which", lambda name: f"/bin/{name}")
    return tmp_path


def test_auto_cloudflare_logs_in_creates_routes_and_saves(repo):
    home = repo / "home"
    home.mkdir()
    run = FakeRun(home)
    res = T.auto("cloudflare", hostname="studio.example.com", run=run, home=home, env_file=repo / ".env")
    assert res["url"] == "https://studio.example.com"
    assert res["callbacks"]["meta"] == "https://studio.example.com/oauth/meta/callback"
    assert ["tunnel", "login"] in run.calls and ["tunnel", "create", "reel-studio"] in run.calls
    assert ["tunnel", "route", "dns", "reel-studio", "studio.example.com"] in run.calls
    cfg = (repo / ".tunnel" / "cloudflared.yml").read_text()
    assert "hostname: studio.example.com" in cfg and "localhost:4021" in cfg and "abc-123" in cfg
    env = envfile.read(repo / ".env")
    assert env["SIGNIN_PUBLIC_URL"] == "https://studio.example.com" and env["SIGNIN_TUNNEL"] == "cloudflare"
    # again: no second login or create
    run2 = FakeRun(home, exists=True)
    T.auto("cloudflare", hostname="studio.example.com", run=run2, home=home, env_file=repo / ".env")
    assert ["tunnel", "login"] not in run2.calls and not any(c[:2] == ["tunnel", "create"] for c in run2.calls)


def test_auto_cloudflare_dns_record_elsewhere_is_a_note_not_an_overwrite(repo):
    home = repo / "home"
    (home / ".cloudflared").mkdir(parents=True)
    (home / ".cloudflared" / "cert.pem").write_text("x")
    (home / ".cloudflared" / "abc-123.json").write_text("{}")
    run = FakeRun(home, exists=True, dns_err="record with that host already exists")
    res = T.auto("cloudflare", hostname="studio.example.com", run=run, home=home, env_file=repo / ".env")
    assert "already has a DNS record" in res["note"]
    assert not any("--overwrite-dns" in c for c in run.calls)


def test_auto_needs_the_right_name(repo):
    with pytest.raises(T.HostError, match="--hostname"):
        T.auto("cloudflare", env_file=repo / ".env")
    with pytest.raises(T.HostError, match="--domain"):
        T.auto("ngrok", env_file=repo / ".env")


def test_auto_ngrok_without_token_and_no_terminal_says_run_it_yourself(repo, monkeypatch):
    monkeypatch.delenv("NGROK_AUTHTOKEN", raising=False)
    monkeypatch.setattr(T.sys, "stdin", io.StringIO(""))
    run = lambda cmd, **kw: subprocess.CompletedProcess(cmd, 0, "", "")   # noqa: E731
    with pytest.raises(T.HostError, match="hidden prompt"):
        T.auto("ngrok", domain="x.ngrok-free.app", run=run, env_file=repo / ".env")


def test_auto_ngrok_with_token_saves(repo, monkeypatch):
    monkeypatch.setenv("NGROK_AUTHTOKEN", "t")
    res = T.auto("ngrok", domain="x.ngrok-free.app", run=lambda c, **k: None, env_file=repo / ".env")
    assert res["url"] == "https://x.ngrok-free.app"
    assert envfile.read(repo / ".env")["SIGNIN_TUNNEL"] == "ngrok"


def test_missing_tool_without_brew_gives_the_download_link(monkeypatch):
    monkeypatch.setattr(T.shutil, "which", lambda name: None)
    with pytest.raises(T.HostError) as e:
        T.ensure_tool("ngrok")
    assert "ngrok.com/download" in e.value.hint


class Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def opener_for(ping_body="reel-studio sign-in", app=None, app_code=200):
    def opener(url, timeout=0):
        if not isinstance(url, str):          # ping() sends a Request with a browser-like User-Agent
            assert "Mozilla" in (url.get_header("User-agent") or "")
            url = url.full_url
        if url.endswith("/oauth/ping"):
            if isinstance(ping_body, int):
                raise urllib.error.HTTPError(url, ping_body, "x", {}, io.BytesIO(b""))
            return Resp(ping_body.encode())
        if app_code != 200:
            raise urllib.error.HTTPError(url, app_code, "x", {},
                                         io.BytesIO(json.dumps({"error": {"message": "Invalid OAuth"}}).encode()))
        return Resp(json.dumps(app).encode())
    return opener


def test_connect_check_all_good(repo):
    (repo / ".env").write_text("SIGNIN_PUBLIC_URL=https://s.example.com\nMETA_APP_ID=42\nMETA_APP_SECRET=shh\n")
    res = T.connect_check("meta", repo / ".env", opener_for(app={"id": "42", "name": "My studio"}))
    assert res["ready"] and res["redirect_uri"] == "https://s.example.com/oauth/meta/callback"
    assert res["next"] == "./studio.sh account connect facebook"
    assert "shh" not in json.dumps(res)


def test_connect_check_names_the_first_fix(repo):
    (repo / ".env").write_text("SIGNIN_PUBLIC_URL=https://s.example.com\n")
    res = T.connect_check("meta", repo / ".env", opener_for(ping_body=502))
    assert not res["ready"] and "./studio.sh up" in res["next"]
    names = {c["name"]: c for c in res["checks"]}
    assert not names["meta app keys saved"]["ok"] and "auth meta-app" in names["meta app keys saved"]["fix"]


def test_connect_check_wrong_secret(repo):
    (repo / ".env").write_text("SIGNIN_PUBLIC_URL=https://s.example.com\nMETA_APP_ID=42\nMETA_APP_SECRET=bad\n")
    res = T.connect_check("meta", repo / ".env", opener_for(app_code=400))
    bad = [c for c in res["checks"] if not c["ok"]]
    assert [c["name"] for c in bad] == ["meta app keys valid"] and "Invalid OAuth" in bad[0]["detail"]


def test_connect_check_no_tunnel_yet(repo):
    res = T.connect_check("youtube", repo / ".env", opener_for())
    assert not res["ready"] and "tunnel auto" in res["next"] and res["redirect_uri"] is None


def test_hostcli_json_for_a_failed_check(repo, monkeypatch, capsys):
    monkeypatch.setattr(T, "REPO", repo)
    assert hostcli.main(["connect", "check", "tiktok", "--json"]) == 1
    data = json.loads(capsys.readouterr().out)
    assert data["ok"] is False and data["hint"] and data["checks"]


def test_stop_when_nothing_runs(repo):
    assert T.stop() == {"stopped": False}


# ---------- tunnel dashboard ----------

def _with_tunnel(repo):
    home = repo / "home"
    home.mkdir()
    T.auto("cloudflare", hostname="studio.example.com", run=FakeRun(home), home=home, env_file=repo / ".env")
    return home


def test_dashboard_needs_the_cloudflare_tunnel(repo):
    with pytest.raises(T.HostError, match="Cloudflare tunnel first"):
        T.dashboard(run=FakeRun(repo), env_file=repo / ".env")


def test_dashboard_shares_the_sign_in_address(repo):
    home = _with_tunnel(repo)
    res = T.dashboard(env_file=repo / ".env")
    cfg = (repo / ".tunnel" / "cloudflared.yml").read_text()
    oauth = "  - hostname: studio.example.com\n    path: ^/oauth/\n    service: http://localhost:4021\n"
    rest = "  - hostname: studio.example.com\n    service: http://localhost:4020\n"
    assert oauth in cfg and rest in cfg and cfg.index(oauth) < cfg.index(rest)   # callbacks first
    assert envfile.read(repo / ".env")["DASHBOARD_PUBLIC_URL"] == "https://studio.example.com"
    assert res["url"] == "https://studio.example.com" and res["next"] == "./studio.sh tunnel start"
    # tunnel auto again (even to a new address) keeps the dashboard, on the new address
    T.auto("cloudflare", hostname="new.example.com", run=FakeRun(home, exists=True), home=home, env_file=repo / ".env")
    cfg = (repo / ".tunnel" / "cloudflared.yml").read_text()
    assert "path: ^/oauth/" in cfg and "hostname: new.example.com\n    service: http://localhost:4020" in cfg
    assert envfile.read(repo / ".env")["DASHBOARD_PUBLIC_URL"] == "https://new.example.com"
    # --off: only the sign-in port again
    T.dashboard(off=True, env_file=repo / ".env")
    cfg = (repo / ".tunnel" / "cloudflared.yml").read_text()
    assert "4020" not in cfg and "path:" not in cfg and "localhost:4021" in cfg
    assert envfile.read(repo / ".env").get("DASHBOARD_PUBLIC_URL", "") == ""


def test_ngrok_takes_the_dashboard_off(repo, monkeypatch):
    _with_tunnel(repo)
    T.dashboard(env_file=repo / ".env")
    monkeypatch.setattr(T, "_ngrok", lambda exe, run: {})
    T.auto("ngrok", domain="x.ngrok-free.app", env_file=repo / ".env")
    assert envfile.read(repo / ".env").get("DASHBOARD_PUBLIC_URL", "") == ""


class _Resp:
    def __init__(self, body):
        self.body = body

    def read(self, n=-1):
        return self.body

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _answer(state):
    return lambda req, timeout=10: _Resp(json.dumps(state).encode())


def test_login_check():
    ok = T.login_check("https://s.example.com", _answer({"ok": True, "users": 2, "local": False}))
    assert ok["reachable"] and ok["users"] == 2 and not ok["fix"]
    none = T.login_check("https://s.example.com", _answer({"ok": True, "users": 0, "local": False}))
    assert none["reachable"] and none["users"] == 0 and "localhost:4020/login" in none["fix"]
    local = T.login_check("https://s.example.com", _answer({"ok": True, "users": 1, "local": True}))
    assert not local["reachable"]

    def down(req, timeout=10):
        raise urllib.error.HTTPError(req.full_url, 530, "x", {}, io.BytesIO())
    assert T.login_check("https://s.example.com", down)["reachable"] is False


def test_auto_puts_the_dashboard_on_the_same_address(repo):
    home = repo / "home"
    home.mkdir()
    res = T.auto("cloudflare", hostname="studio.example.com", run=FakeRun(home), home=home, env_file=repo / ".env")
    cfg = (repo / ".tunnel" / "cloudflared.yml").read_text()
    assert res["dashboard"] == "https://studio.example.com"
    assert "path: ^/oauth/\n    service: http://localhost:4021" in cfg and "localhost:4020" in cfg
    assert envfile.read(repo / ".env")["DASHBOARD_PUBLIC_URL"] == "https://studio.example.com"
    res = T.auto("cloudflare", hostname="studio.example.com", run=FakeRun(home, exists=True), home=home,
                 env_file=repo / ".env", dashboard=False)
    assert res["dashboard"] is None and "4020" not in (repo / ".tunnel" / "cloudflared.yml").read_text()
    assert envfile.read(repo / ".env")["DASHBOARD_PUBLIC_URL"] == ""
