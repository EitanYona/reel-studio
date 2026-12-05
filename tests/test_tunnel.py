"""The sign-in address (./studio.sh tunnel) and the sign-in-only port a tunnel points at."""
import http.client

import httpx
import pytest

from studio import cli_tunnel, envfile
from studio.cli_common import CliError
from studio.dashboard import server
from tests.test_cli import run


@pytest.mark.parametrize("given,want", [
    ("studio.example.com", "https://studio.example.com"),
    ("https://studio.example.com/", "https://studio.example.com"),
    ("https://abc.ngrok-free.app", "https://abc.ngrok-free.app"),
])
def test_normalise_takes_https_addresses(given, want):
    assert cli_tunnel.normalise(given) == want


@pytest.mark.parametrize("bad", ["http://studio.example.com", "https://localhost:4021",
                                 "https://random-words.trycloudflare.com", "https://x.example.com/oauth", "nodot"])
def test_normalise_refuses_what_wont_work(bad):
    with pytest.raises(CliError):
        cli_tunnel.normalise(bad)


def test_set_status_clear(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text("PUBLISH_PROVIDER=direct\n")
    rc, data, _ = run(capsys, "tunnel", "set", "studio.example.com", "--json")
    assert rc == 0 and data["url"] == "https://studio.example.com"
    assert data["callbacks"]["meta"] == "https://studio.example.com/oauth/meta/callback"
    assert "4021" in data["run"]["ngrok"]
    assert envfile.read(tmp_path / ".env")["SIGNIN_PUBLIC_URL"] == "https://studio.example.com"
    rc, data, _ = run(capsys, "tunnel", "status", "--json")
    assert rc == 0 and data["url"] == "https://studio.example.com"
    rc, data, _ = run(capsys, "tunnel", "clear", "--json")
    assert rc == 0 and data["changed"] and not envfile.read(tmp_path / ".env").get("SIGNIN_PUBLIC_URL")


def test_check_reads_the_ping():
    def answer(text, code=200):
        return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(code, text=text)))
    assert cli_tunnel.check("https://s.example.com", answer(cli_tunnel.PING))["reachable"]
    res = cli_tunnel.check("https://s.example.com", answer("bad gateway", 502))
    assert not res["reachable"] and "4021" in res["fix"]
    assert not cli_tunnel.check("https://s.example.com", answer("<html>my other app</html>"))["reachable"]


def _get(port, path, method="GET"):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        c.request(method, path)
        r = c.getresponse()
        return r.status, r.read()
    finally:
        c.close()


def test_signin_port_answers_only_the_callbacks(monkeypatch):
    calls = []

    class FakeWeb:
        @staticmethod
        def handle(method, path, query, body, token_ok):
            calls.append((method, path, query, token_ok))
            return 200, {"Content-Type": "text/html; charset=utf-8"}, b"<p>Connected</p>"

    monkeypatch.setattr(server, "_connect_web", lambda: FakeWeb)
    srv = server._serve_callbacks("127.0.0.1", 0)
    port = srv.server_address[1]
    try:
        assert _get(port, "/oauth/ping") == (200, b"reel-studio sign-in\n")
        assert _get(port, "/oauth/meta/callback?code=c&state=s")[0] == 200
        assert calls == [("GET", "/oauth/meta/callback", "code=c&state=s", False)]
        for path in ("/", "/api/status", "/api/hello", "/static/app.js", "/api/accounts", "/oauth/evil/callback"):
            assert _get(port, path)[0] == 404, path       # the dashboard never goes through the tunnel
        assert _get(port, "/oauth/meta/callback", "POST")[0] == 405
        assert len(calls) == 1
    finally:
        srv.shutdown()
        srv.server_close()

