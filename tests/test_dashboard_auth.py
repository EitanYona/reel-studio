"""The studio's login (studio/dashboard/auth.py, the dashboard's gate, the setup chat's, users CLI).
The database parts need TEST_DATABASE_URL."""
import http.client
import json
import threading
import time
from http.server import ThreadingHTTPServer

import pytest

from studio.dashboard import auth
from tests.test_queue import URL, conn  # noqa: F401 - fixture

needs_db = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
PUBLIC = "studio.example.com"
PW = "correct horse battery"


# ---------- no database ----------

def test_password_hash_round_trip():
    h = auth.hash_password(PW)
    assert h.startswith("scrypt$") and PW not in h
    assert auth.check_password(PW, h) and not auth.check_password(PW + "x", h)
    assert auth.hash_password(PW) != h                       # a new salt each time
    assert not auth.check_password(PW, "garbage") and not auth.check_password(PW, "")


@pytest.mark.parametrize("bad", ["", "nobody", "a@b", "a b@c.com", "@x.com"])
def test_email_refused(bad):
    with pytest.raises(auth.AuthError):
        auth.email_ok(bad)


def test_email_and_password_rules():
    assert auth.email_ok("  You@Example.COM ") == "you@example.com"
    with pytest.raises(auth.AuthError, match="10 characters"):
        auth.password_ok("short")


def test_limiter_blocks_after_five_and_forgets():
    t = [0.0]
    lim = auth.Limiter(now=lambda: t[0])
    for _ in range(auth.MAX_FAILS):
        assert not lim.blocked("ip:1")
        lim.fail("ip:1", "email:a")
    assert lim.blocked("ip:1") and lim.blocked("ip:2", "email:a") and not lim.blocked("ip:2")
    t[0] += auth.WINDOW + 1
    assert not lim.blocked("ip:1")
    lim.fail("ip:3")
    lim.clear("ip:3")
    assert lim._fails.get("ip:3") is None


def test_cookie_and_token():
    c = auth.cookie("abc" * 10)
    assert "HttpOnly" in c and "Secure" in c and "SameSite=Lax" in c and f"Max-Age={24 * 3600}" in c
    assert "Secure" not in auth.cookie("abc" * 10, secure=False)         # http://localhost
    assert auth.token_from(f"x=1; {auth.COOKIE}={'a' * 40}; y=2") == "a" * 40
    assert auth.token_from(f"{auth.COOKIE}=short") == "" and auth.token_from("") == ""


def test_public_host():
    assert auth.public_host({"DASHBOARD_PUBLIC_URL": "https://Studio.Example.com"}) == PUBLIC
    assert auth.public_host({"DASHBOARD_PUBLIC_URL": "http://studio.example.com"}) == ""
    assert auth.public_host({}) == ""


# ---------- accounts and sessions ----------

@needs_db
def test_accounts_and_sessions(conn):  # noqa: F811
    assert auth.count(conn) == 0
    assert auth.first_user(conn, "Owner@Example.com", PW) == "owner@example.com"
    with pytest.raises(auth.AuthError, match="already made"):
        auth.first_user(conn, "other@example.com", PW)
    auth.add_user(conn, "two@example.com", PW)
    with pytest.raises(auth.AuthError, match="already has"):
        auth.add_user(conn, "two@example.com", PW)
    assert [u["email"] for u in auth.list_users(conn)] == ["owner@example.com", "two@example.com"]

    assert auth.sign_in(conn, "owner@example.com", "wrong password!") is None
    assert auth.sign_in(conn, "nobody@example.com", PW) is None
    tok = auth.sign_in(conn, " OWNER@example.com", PW)
    assert tok and auth.session_email(conn, tok) == "owner@example.com"
    assert conn.execute("select count(*) as n from dashboard_sessions where token_hash = %s", (tok,)).fetchone()["n"] == 0
    assert auth.session_email(conn, "x" * 43) is None

    auth.set_password(conn, "owner@example.com", PW + "2")   # signs out everywhere
    assert auth.session_email(conn, tok) is None
    tok = auth.sign_in(conn, "owner@example.com", PW + "2")
    auth.sign_out(conn, tok)
    assert auth.session_email(conn, tok) is None

    tok = auth.sign_in(conn, "two@example.com", PW)
    assert auth.remove_user(conn, "two@example.com") and auth.session_email(conn, tok) is None
    assert not auth.remove_user(conn, "two@example.com")


# ---------- the server ----------

@pytest.fixture
def server(conn, tmp_path, monkeypatch):  # noqa: F811
    from studio.dashboard import server as S
    monkeypatch.setenv("DASHBOARD_PUBLIC_URL", f"https://{PUBLIC}")
    settings = {"database_url": URL, "channels_dir": str(tmp_path / "channels"),
                "storage": {"provider": "local", "path": str(tmp_path / "data")},
                "publish": {"provider": "none"}, "tts": {"provider": "fake"}, "limits": {}}
    (tmp_path / "channels").mkdir()
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), S.make_handler(S.App(settings)))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def call(port, path, host=PUBLIC, method="GET", body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        h = {"Host": host, **(headers or {})}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            h["Content-Type"] = "application/json"
        c.request(method, path, body=data, headers=h)
        r = c.getresponse()
        return r.status, dict(r.getheaders()), r.read()
    finally:
        c.close()


@needs_db
def test_public_address_asks_for_the_login(server, conn):  # noqa: F811
    port = server
    code, hdrs, _ = call(port, "/")
    assert code == 303 and hdrs["Location"] == "/login"
    code, hdrs, _ = call(port, "/channels?x=1")
    assert code == 303 and hdrs["Location"].startswith("/login?next=%2Fchannels")
    assert call(port, "/api/status")[0] == 401
    assert call(port, "/media/1/final.mp4")[0] == 401
    code, hdrs, page = call(port, "/login")
    assert code == 200 and b'/static/login.js?v=' in page and hdrs["Cache-Control"].startswith("private")
    assert call(port, "/static/login.js?v=abc")[0] == 200
    assert call(port, "/", host="evil.example.com")[0] == 403

    state = json.loads(call(port, "/auth/state")[2])
    assert state["users"] == 0 and state["local"] is False and state["signed_in"] is False
    # the first account only from this computer
    assert call(port, "/auth/setup", method="POST", body={"email": "o@example.com", "password": PW})[0] == 401
    code, _, out = call(port, "/auth/setup", host="localhost:4020", method="POST",
                        body={"email": "o@example.com", "password": PW})
    assert code == 200 and json.loads(out)["email"] == "o@example.com"
    assert call(port, "/auth/setup", host="localhost:4020", method="POST",
                body={"email": "p@example.com", "password": PW})[0] == 401   # made: sign in now

    assert call(port, "/auth/login", method="POST", body={"email": "o@example.com", "password": "nope nope nope"})[0] == 401
    assert call(port, "/auth/login", method="POST", body={"email": "o@example.com", "password": PW},
                headers={"Origin": "https://evil.example.com"})[0] == 403
    code, hdrs, _ = call(port, "/auth/login", method="POST", body={"email": "o@example.com", "password": PW})
    assert code == 200 and "HttpOnly" in hdrs["Set-Cookie"] and "Secure" in hdrs["Set-Cookie"]
    cookie = hdrs["Set-Cookie"].split(";")[0]
    assert call(port, "/", headers={"Cookie": cookie})[0] == 200
    code, _, out = call(port, "/api/hello", headers={"Cookie": cookie})
    assert code == 200 and json.loads(out)["user"] == "o@example.com"
    assert call(port, "/api/hello", host="localhost:4020")[0] == 401         # no session: asked here too
    assert json.loads(call(port, "/auth/state", headers={"Cookie": cookie})[2])["signed_in"] is True

    code, hdrs, _ = call(port, "/auth/logout", method="POST", body={}, headers={"Cookie": cookie})
    assert code == 200 and "Max-Age=0" in hdrs["Set-Cookie"]
    assert call(port, "/", headers={"Cookie": cookie})[0] == 303


@needs_db
def test_this_computer_makes_the_account_first(server, conn):  # noqa: F811
    """A new studio opens on the setup chat; with no helper to start it, on the first-account form, even on
    this computer. After the account, this computer asks for a sign-in like any other."""
    port, local = server, "localhost:4020"
    code, hdrs, _ = call(port, "/", host=local)
    assert code == 303 and hdrs["Location"] == "/setup"               # never set up: the setup chat
    code, hdrs, _ = call(port, "/setup", host=local)
    assert code == 303 and hdrs["Location"] == "/login"               # no channel helper here: the account form
    assert call(port, "/setup")[0] == 303                              # the public address: sign in first
    code, _, out = call(port, "/api/status", host=local)
    assert code == 401 and "account" in json.loads(out)["error"]
    assert call(port, "/login", host=local)[0] == 200
    assert call(port, "/static/login.js", host=local)[0] == 200
    state = json.loads(call(port, "/auth/state", host=local)[2])
    assert state["users"] == 0 and state["local"] is True             # login.js shows the setup form
    code, hdrs, _ = call(port, "/auth/setup", host=local, method="POST", body={"email": "o@example.com", "password": PW})
    assert code == 200 and "Secure" not in hdrs["Set-Cookie"]
    mine = {"Cookie": hdrs["Set-Cookie"].split(";")[0]}                # making the account signed in
    assert call(port, "/", host=local, headers=mine)[0] == 200
    assert json.loads(call(port, "/api/hello", host=local, headers=mine)[2])["user"] == "o@example.com"
    # without the session this computer is asked to sign in too
    code, hdrs, _ = call(port, "/", host=local)
    assert code == 303 and hdrs["Location"] == "/login"
    for path in ("/api/status", "/api/hello", "/media/1/final.mp4", "/api/accounts"):
        assert call(port, path, host=local)[0] == 401, path
    assert call(port, "/api/run", host=local, method="POST", body={"argv": ["post", "list"]})[0] == 401
    code, hdrs, _ = call(port, "/setup", host=local)
    assert code == 303 and hdrs["Location"] == "/login?next=%2Fsetup"
    # signing out ends it at once
    assert call(port, "/auth/logout", host=local, method="POST", body={}, headers=mine)[0] == 200
    assert call(port, "/", host=local, headers=mine)[0] == 303


@needs_db
def test_a_new_studio_goes_to_the_setup_chat(server, conn, monkeypatch):  # noqa: F811
    from studio.dashboard import server as S
    asked = []

    def host(self, method, path, body=None, timeout=620.0):
        asked.append((method, path))
        return {"ok": True, "port": 4019, "started": True}

    monkeypatch.setattr(S.App, "host", host)
    port = server
    code, hdrs, _ = call(port, "/setup", host="localhost:4120")
    assert code == 303 and hdrs["Location"] == "http://localhost:4019/" and asked == [("POST", "/v1/setup")]
    code, hdrs, _ = call(port, "/setup?mode=channel", host="127.0.0.1:4020")
    assert code == 303 and hdrs["Location"] == "http://127.0.0.1:4019/?mode=channel"


@needs_db
def test_a_new_account_with_no_channel_goes_to_the_first_channel_chat(server, conn, monkeypatch):  # noqa: F811
    """Signed in with only the demo (even used): the dashboard opens the setup chat's first-channel step,
    once, so skipping it lands on the dashboard. With a channel of its own, or in public, never."""
    from studio.dashboard import server as S
    conn.execute("delete from ui_state where key = %s", (S.FIRST_CHANNEL_KEY,))
    monkeypatch.setattr(S.App, "channels", lambda self, fresh=False: {"demo": {"slug": "demo", "enabled": True}})
    monkeypatch.setattr(S.App, "host", lambda self, m, p, body=None, timeout=620.0: {"ok": True, "port": 4019})
    local = "localhost:4020"
    code, hdrs, _ = call(server, "/auth/setup", host=local, method="POST", body={"email": "o@example.com", "password": PW})
    mine = {"Cookie": hdrs["Set-Cookie"].split(";")[0]}
    assert call(server, "/", headers=mine)[0] == 200                   # the public address: the dashboard
    code, hdrs, _ = call(server, "/", host=local, headers=mine)
    assert code == 303 and hdrs["Location"] == "http://localhost:4019/?mode=channel"
    assert call(server, "/", host=local, headers=mine)[0] == 200       # offered once
    conn.execute("delete from ui_state where key = %s", (S.FIRST_CHANNEL_KEY,))
    monkeypatch.setattr(S.App, "channels", lambda self, fresh=False: {"mine": {"slug": "mine", "enabled": True}})
    assert call(server, "/", host=local, headers=mine)[0] == 200       # a channel of its own: no chat


@needs_db
def test_a_studio_with_channels_but_no_account_asks_for_one(server, conn, monkeypatch):  # noqa: F811
    from studio.dashboard import server as S
    monkeypatch.setattr(S.App, "channels", lambda self, fresh=False: {"mine": {"slug": "mine", "enabled": False}})
    code, hdrs, _ = call(server, "/", host="localhost:4020")
    assert code == 303 and hdrs["Location"] == "/login"               # set up already: just the account


@needs_db
def test_too_many_wrong_passwords_wait(server, conn):  # noqa: F811
    auth.add_user(conn, "o@example.com", PW)
    for _ in range(auth.MAX_FAILS):
        assert call(server, "/auth/login", method="POST", body={"email": "o@example.com", "password": "x" * 12})[0] == 401
    assert call(server, "/auth/login", method="POST", body={"email": "o@example.com", "password": PW})[0] == 429


# ---------- the account the setup chat holds until `up` ----------

def test_hold_keeps_only_the_email_and_a_hash(tmp_path):
    import os
    assert auth.hold(tmp_path, " Me@Example.com ", PW) == "me@example.com"
    f = tmp_path / auth.HELD
    data = json.loads(f.read_text())
    assert data["email"] == "me@example.com" and PW not in f.read_text()
    assert auth.check_password(PW, data["password_hash"])
    assert oct(os.stat(f).st_mode & 0o777) == "0o600"
    with pytest.raises(auth.AuthError):
        auth.hold(tmp_path, "me@example.com", "short")


def test_setup_chat_actions(tmp_path):
    from studio.onboard import actions
    r = actions.account_hold(tmp_path, "a@example.com", PW)(lambda m: None)
    assert r == {"ok": True, "email": "a@example.com"} and (tmp_path / auth.HELD).is_file()
    assert actions.account_hold(tmp_path, "nope", PW)(lambda m: None)["ok"] is False
    assert actions.build("account_held", {}, tmp_path).func(lambda m: None)["held"] is True
    (tmp_path / ".env").write_text("DASHBOARD_PUBLIC_URL=https://studio.example.com\n")
    assert actions.build("studio_address", {}, tmp_path).func(lambda m: None)["url"] == "https://studio.example.com"


@needs_db
def test_import_held_adds_then_updates(conn, tmp_path):  # noqa: F811
    auth.hold(tmp_path, "me@example.com", PW)
    data = json.loads((tmp_path / auth.HELD).read_text())
    assert auth.import_held(conn, data) == ("me@example.com", True)
    assert auth.sign_in(conn, "me@example.com", PW)
    auth.hold(tmp_path, "me@example.com", PW + "2")
    assert auth.import_held(conn, json.loads((tmp_path / auth.HELD).read_text())) == ("me@example.com", False)
    assert auth.sign_in(conn, "me@example.com", PW) is None and auth.sign_in(conn, "me@example.com", PW + "2")
    with pytest.raises(auth.AuthError):
        auth.import_held(conn, {"email": "x@example.com", "password_hash": "plain text"})


def test_held_account_saved_now_when_the_stack_runs(tmp_path):
    from studio.onboard import actions
    (tmp_path / auth.HELD).write_text('{"email": "a@example.com", "password_hash": "x"}')
    calls = []

    class R:
        def __init__(self, rc=0, out=""):
            self.returncode, self.stdout = rc, out

    def running(argv, **kw):
        calls.append(argv)
        return R(0, "abc123\n") if "ps" in argv else R(0)

    assert actions.import_now(tmp_path, runner=running) is True
    assert calls[1][-4:] == ["studio", "users", "import", "--json"] and not (tmp_path / auth.HELD).exists()

    (tmp_path / auth.HELD).write_text("{}")
    assert actions.import_now(tmp_path, runner=lambda argv, **kw: R(0, "")) is False   # stack not running
    assert (tmp_path / auth.HELD).exists()                                              # `up` imports it later


def test_setup_sees_an_account_made_in_the_dashboard(tmp_path):
    from studio.onboard import actions

    class R:
        def __init__(self, rc=0, out=""):
            self.returncode, self.stdout = rc, out

    def running(argv, **kw):
        if "ps" in argv:
            return R(0, "abc123\n")
        assert argv[-4:] == ["studio", "users", "list", "--json"]
        return R(0, 'log line\n{"ok": true, "users": [{"email": "me@example.com"}]}\n')

    assert actions.studio_accounts(tmp_path, runner=running) == {"ok": True, "emails": ["me@example.com"], "held": None}
    assert actions.studio_accounts(tmp_path, runner=lambda argv, **kw: R(0, ""))["emails"] is None   # not running
    broken = lambda argv, **kw: R(0, "abc\n") if "ps" in argv else R(0, "not json")  # noqa: E731
    assert actions.studio_accounts(tmp_path, runner=broken)["emails"] is None


# ---------- 24 hours ----------

@needs_db
def test_a_session_ends_24_hours_after_sign_in(server, conn):  # noqa: F811
    auth.add_user(conn, "o@example.com", PW)
    tok = auth.sign_in(conn, "o@example.com", PW)
    email, left = auth.session(conn, tok)
    assert email == "o@example.com" and 24 * 3600 - 60 < left <= 24 * 3600
    mine = {"Cookie": f"{auth.COOKIE}={tok}"}
    conn.execute("update dashboard_sessions set created_at = now() - interval '23 hours', "
                 "expires_at = now() + interval '1 hour'")
    assert call(server, "/api/hello", host="localhost:4020", headers=mine)[0] == 200
    # a 30-day session from before this rule ends at 24 hours too
    conn.execute("update dashboard_sessions set created_at = now() - interval '25 hours', "
                 "expires_at = now() + interval '29 days'")
    assert auth.session(conn, tok) is None
    other = auth.sign_in(conn, "o@example.com", PW)
    conn.execute("update dashboard_sessions set expires_at = now() - interval '1 second'")
    assert auth.session(conn, other) is None
    assert call(server, "/api/status", host="localhost:4020",
                headers={"Cookie": f"{auth.COOKIE}={other}"})[0] == 401


@needs_db
def test_the_cache_never_outlives_a_session(server, conn):  # noqa: F811
    auth.add_user(conn, "o@example.com", PW)
    tok = auth.sign_in(conn, "o@example.com", PW)
    conn.execute("update dashboard_sessions set expires_at = now() + interval '1 second'")
    mine = {"Cookie": f"{auth.COOKIE}={tok}"}
    assert call(server, "/api/hello", host="localhost:4020", headers=mine)[0] == 200
    time.sleep(1.2)
    assert call(server, "/api/hello", host="localhost:4020", headers=mine)[0] == 401


@needs_db
def test_wrong_tries_in_public_do_not_lock_this_computer(server, conn):  # noqa: F811
    auth.add_user(conn, "o@example.com", PW)
    for _ in range(auth.MAX_FAILS):
        call(server, "/auth/login", method="POST", body={"email": "o@example.com", "password": "x" * 12})
    assert call(server, "/auth/login", method="POST", body={"email": "o@example.com", "password": PW})[0] == 429
    assert call(server, "/auth/login", host="localhost:4020", method="POST",
                body={"email": "o@example.com", "password": PW})[0] == 200


@needs_db
def test_the_setup_chats_session_works_on_the_dashboard_after_up(server, conn, tmp_path):  # noqa: F811
    """The account and its session are made before the database runs; `up` imports both."""
    from studio.onboard import signin
    gate = signin.Gate(tmp_path, lambda: None)
    auth.hold(tmp_path, "me@example.com", PW)
    tok = gate.sign_in("me@example.com", PW)
    auth.import_held(conn, json.loads((tmp_path / auth.HELD).read_text()))
    assert auth.session_email(conn, tok) == "me@example.com"
    (tmp_path / auth.HELD).unlink()                                   # what `up` does next
    url = f"http://127.0.0.1:{server}"
    gate = signin.Gate(tmp_path, lambda: url)                          # the chat now asks the dashboard
    assert gate.state(tok) == {"account": True, "signed_in": True, "email": "me@example.com"}
    assert gate.state("")["account"] is True and gate.state("")["signed_in"] is False
    assert signin.Gate(tmp_path, lambda: None).state(tok)["signed_in"] is True     # the stack stopped again
    with pytest.raises(signin.SignInError, match="wrong email or password"):
        gate.sign_in("me@example.com", "not the password")
    second = gate.sign_in("me@example.com", PW)
    assert auth.session_email(conn, second) == "me@example.com"
    gate.sign_out(second)
    assert auth.session_email(conn, second) is None and gate.state(second)["signed_in"] is False
    assert signin.Gate(tmp_path, lambda: None).state(second)["signed_in"] is False


@needs_db
def test_a_platforms_callback_needs_no_session(server, conn):  # noqa: F811
    auth.add_user(conn, "o@example.com", PW)
    local = "localhost:4020"
    code, hdrs, _ = call(server, "/oauth/youtube/callback?code=x&state=y", host=local)
    assert code not in (303, 401, 403)                                 # handed to the sign-in code
    assert call(server, "/oauth/youtube/callback", host="evil.example.com")[0] == 403
    assert call(server, "/oauth/youtube/start", host=local)[0] == 303
    assert call(server, "/api/accounts", host=local)[0] == 401
