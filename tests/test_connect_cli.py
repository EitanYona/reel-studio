"""`auth youtube-app|meta-app|tiktok-app`, `account ...` and the dashboard routes (studio/connect/web.py).
Platform calls go to httpx.MockTransport."""
import json
from urllib.parse import parse_qs, urlparse

import pytest

from studio import envfile
from studio.connect import web
from studio.connect.store import TokenStore, new_key
from tests.test_cli import run, write_settings
from tests.test_connect import ENV, Mock, google_routes, meta_routes
from tests.test_queue import URL, conn  # noqa: F401 - fixture


def test_auth_app_saves_keys_creates_accounts_key_and_prints_redirect(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("DASHBOARD_PUBLIC_URL", raising=False)
    monkeypatch.setenv("SIGNIN_PUBLIC_URL", "https://studio.example.test")
    (tmp_path / ".env").write_text("PUBLISH_PROVIDER=none\nSIGNIN_PUBLIC_URL=https://studio.example.test\n")
    monkeypatch.setenv("MY_SECRET", "GOCSPX-secret")
    rc, data, cap = run(capsys, "auth", "youtube-app", "--client-id", "123.apps.googleusercontent.com",
                        "--from-env", "MY_SECRET", "--json")
    assert rc == 0, cap.err
    assert data["saved"] == ["ACCOUNTS_KEY", "PUBLISH_PROVIDER", "YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET"]
    assert data["redirect_uri"] == "https://studio.example.test/oauth/youtube/callback"
    assert "GOCSPX" not in cap.out
    env = envfile.read(tmp_path / ".env")
    assert env["YOUTUBE_CLIENT_SECRET"] == "GOCSPX-secret" and env["PUBLISH_PROVIDER"] == "direct"
    key = env["ACCOUNTS_KEY"]
    TokenStore(key, tmp_path / "s")                       # a usable key
    monkeypatch.setenv("MY_SECRET", "meta-secret")
    rc, data, _ = run(capsys, "auth", "meta-app", "--client-id", "998877", "--from-env", "MY_SECRET", "--json")
    assert rc == 0 and data["saved"] == ["META_APP_ID", "META_APP_SECRET"]
    assert envfile.read(tmp_path / ".env")["ACCOUNTS_KEY"] == key        # never replaced


needs_db = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


@pytest.fixture
def repo(tmp_path, monkeypatch, conn):  # noqa: F811
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STUDIO_CONFIG", str(write_settings(tmp_path, URL)))
    monkeypatch.setenv("ACCOUNTS_KEY", new_key())
    monkeypatch.setenv("ACCOUNTS_DIR", str(tmp_path / "acc"))
    monkeypatch.delenv("DASHBOARD_PUBLIC_URL", raising=False)
    monkeypatch.setenv("SIGNIN_PUBLIC_URL", "https://studio.example.test")
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    for slug in ("space", "ocean"):
        conn.execute("insert into channels (slug, enabled) values (%s, true)", (slug,))
    return tmp_path


@needs_db
def test_account_commands_end_to_end(repo, capsys, monkeypatch, conn):  # noqa: F811
    from studio import cli_accounts
    monkeypatch.setattr(cli_accounts, "http_client", lambda: Mock(google_routes()).client)
    rc, data, cap = run(capsys, "account", "connect", "youtube", "--channel", "space", "--no-wait", "--json")
    assert rc == 0, cap.err
    assert data["url"].startswith("https://accounts.google.com/") and data["pending"]
    back = f"https://studio.example.test/oauth/youtube/callback?state={data['pending']}&code=4/abc&scope=x"
    rc, done, cap = run(capsys, "account", "finish", data["pending"], "--url", back, "--json")
    assert rc == 0, cap.err
    assert done["status"] == "done" and done["account"]["handle"] == "@spacefacts"
    aid = str(done["account"]["id"])
    rc, data, _ = run(capsys, "account", "list", "--json")
    assert [a["channels"] for a in data["accounts"]] == [["space"]]
    rc, data, _ = run(capsys, "account", "assign", aid, "ocean", "--json")
    assert rc == 0 and data["channels"] == ["ocean", "space"]
    rc, data, _ = run(capsys, "account", "unassign", aid, "ocean", "--json")
    assert data["channels"] == ["space"]
    rc, data, _ = run(capsys, "account", "pause", aid, "--json")
    assert data["account"]["status"] == "paused"
    rc, data, _ = run(capsys, "account", "resume", aid, "--json")
    assert data["account"]["status"] == "connected"
    rc, data, _ = run(capsys, "account", "assign", aid, "nope", "--json")
    assert rc == 1 and "no channel" in data["error"]
    rc, data, _ = run(capsys, "account", "disconnect", aid, "--json")
    assert rc == 1 and data["booked"] == 0 and "--yes" in data["hint"]
    rc, data, _ = run(capsys, "account", "disconnect", aid, "--yes", "--json")
    assert rc == 0 and data["account"]["status"] == "disconnected"
    # the same channel can be connected again after a disconnect
    rc, data, _ = run(capsys, "account", "connect", "youtube", "--no-wait", "--json")
    rc, done, _ = run(capsys, "account", "finish", data["pending"], "--url",
                      f"https://studio.example.test/oauth/youtube/callback?state={data['pending']}&code=x", "--json")
    assert done["status"] == "done" and done["account"]["status"] == "connected"


@needs_db
def test_account_connect_errors_are_typed(repo, capsys, monkeypatch, conn):  # noqa: F811
    from studio import cli_accounts
    monkeypatch.setattr(cli_accounts, "http_client", lambda: Mock(meta_routes(pages=[])).client)
    rc, data, _ = run(capsys, "account", "connect", "instagram", "--no-wait", "--json")
    back = f"https://studio.example.test/oauth/meta/callback?error=access_denied&error_reason=user_denied&state={data['pending']}"
    rc, out, _ = run(capsys, "account", "finish", data["pending"], "--url", back, "--json")
    assert rc == 1 and out["kind"] == "cancelled" and out["hint"]
    rc, data, _ = run(capsys, "account", "connect", "facebook", "--no-wait", "--json")
    rc, out, _ = run(capsys, "account", "finish", data["pending"], "--url",
                     f"https://studio.example.test/oauth/meta/callback?code=c&state={data['pending']}", "--json")
    assert rc == 1 and out["kind"] == "no_page"
    rc, out, _ = run(capsys, "account", "finish", data["pending"], "--json")      # the failure is kept
    assert rc == 1 and "no Page" in out["error"]
    monkeypatch.delenv("TIKTOK_CLIENT_KEY")
    rc, out, _ = run(capsys, "account", "connect", "tiktok", "--no-wait", "--json")
    assert rc == 1 and out["kind"] == "no_app" and "auth tiktok-app" in out["hint"]


@needs_db
def test_dashboard_routes(tmp_path, conn):  # noqa: F811
    conn.execute("insert into channels (slug, enabled) values ('space', true)")
    store = TokenStore(new_key(), tmp_path / "acc")
    web.configure(connect=lambda: conn, store=store, http=Mock(meta_routes()).client, settings={}, env=ENV)
    try:
        st, _, body = web.handle("POST", "/api/accounts/connect", {}, b'{"platform": "facebook"}', False)
        assert st == 403
        st, _, body = web.handle("POST", "/api/accounts/connect", {}, b'{"platform": "facebook", "channel": "space"}', True)
        res = json.loads(body)
        assert st == 200 and res["ok"] and "facebook.com" in res["url"]
        assert parse_qs(urlparse(res["url"]).query)["redirect_uri"] == ["https://studio.example.test/oauth/meta/callback"]
        st, h, page = web.handle("GET", "/oauth/meta/callback", {"state": [res["pending"]], "code": ["C"]}, None, False)
        assert st == 200 and h["Content-Type"].startswith("text/html")
        assert b"PAGE1" not in page and b"LONG" not in page and b"choose" in page
        st, _, body = web.handle("GET", f"/api/accounts/pending/{res['pending']}", {}, None, False)
        view = json.loads(body)
        assert view["status"] == "candidates" and len(view["candidates"]) == 2 and "PAGE1" not in body.decode()
        st, _, body = web.handle("POST", "/api/accounts/pick", {}, {"pending": res["pending"], "remote_id": "P1"}, True)
        acc = json.loads(body)["account"]
        assert acc["handle"] == "Space Page" and acc["channels"] == ["space"]
        st, _, body = web.handle("GET", "/api/accounts", {}, None, False)
        assert [a["id"] for a in json.loads(body)["accounts"]] == [acc["id"]]
        st, _, body = web.handle("POST", f"/api/accounts/{acc['id']}/disconnect", {}, {}, True)
        assert st == 400 and json.loads(body)["kind"] == "confirm"
        st, _, body = web.handle("POST", f"/api/accounts/{acc['id']}/pause", {}, None, True)
        assert json.loads(body)["account"]["status"] == "paused"
        st, _, page = web.handle("GET", "/oauth/meta/callback", {"state": "unknown", "code": "C"}, None, False)
        assert st == 400 and b"Not connected" in page
        st, _, _ = web.handle("GET", "/api/elsewhere", {}, None, True)
        assert st == 404
    finally:
        web.configure()


def test_callback_query_accepts_the_raw_string_from_the_signin_port():
    # the sign-in port (4021) passes the query as text; the dashboard port passes it parsed
    from studio.connect import web
    assert web._q("state=abc&code=xyz", "state") == "abc"
    assert web._q(b"code=xyz", "code") == "xyz"
    assert web._q({"state": ["abc"]}, "state") == "abc"
    assert web._q("", "state") is None
