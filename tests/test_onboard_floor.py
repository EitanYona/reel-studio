"""Once setup has ended on the Factory floor, opening the setup chat again sends the creator back to the floor."""
import http.client

from tests.test_onboard import call, live, post  # noqa: F401 - fixture


def test_after_setup_the_chat_sends_the_creator_to_the_floor(live):  # noqa: F811
    app, port = live
    assert call(port, "GET", "/")[0] == 200 and call(port, "GET", "/api/hello")[1]["finished"] is False
    mine = post(port, "/api/signup", {"email": "me@example.com", "password": "correct horse battery"},
                app.token)[2].split(";")[0]
    assert post(port, "/api/finish", {"setup": False}, app.token, mine)[0] == 200       # adding a channel
    assert not app.finished()
    assert post(port, "/api/finish", {"setup": True}, app.token, mine)[0] == 200        # the first setup
    assert app.finished() and call(port, "GET", "/api/hello")[1]["finished"] is True
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", "/")
    r = conn.getresponse()
    assert r.status == 302 and r.getheader("Location").endswith("/#/floor")
    conn.close()
    assert call(port, "GET", "/?mode=channel")[0] == 200                               # another channel still opens


def test_the_page_may_check_the_dashboard_and_nothing_else(live):  # noqa: F811
    _, port = live
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    conn.request("GET", "/")
    csp = conn.getresponse().getheader("Content-Security-Policy")
    conn.close()
    connect = next(d for d in csp.split(";") if d.strip().startswith("connect-src")).split()
    assert connect == ["connect-src", "'self'", "http://127.0.0.1:4020"]                # the floor check's fetch
    assert "{dash}" not in csp


def test_on_a_server_the_page_says_how_to_bring_the_dashboard_over(monkeypatch):
    from studio.onboard import actions
    monkeypatch.delenv("SSH_CONNECTION", raising=False)
    assert actions.ssh_forward("4019", "4020") == ""                                    # the creator's own computer
    monkeypatch.setenv("SSH_CONNECTION", "203.0.113.7 51000 46.62.153.234 22")
    monkeypatch.setattr("getpass.getuser", lambda: "root")
    assert actions.ssh_forward("4019", "4020") == \
        "ssh -L 4019:localhost:4019 -L 4020:localhost:4020 root@46.62.153.234"
    monkeypatch.setenv("SSH_CONNECTION", "2001:db8::1 51000 2001:db8::2 22")
    assert actions.ssh_forward("4020").endswith("root@[2001:db8::2]")


def test_the_dashboard_on_the_creators_domain_is_used_when_there_is_one(live, monkeypatch, tmp_path):  # noqa: F811
    from studio.onboard import actions, server
    app, port = live
    assert call(port, "GET", "/api/hello")[1]["dashboard"].endswith(":4020")
    (tmp_path / ".env").write_text('DASHBOARD_PUBLIC_URL="https://studio.example.com/"\n')
    monkeypatch.setattr(server, "ROOT", tmp_path)
    assert actions.dashboard_public_url(tmp_path) == "https://studio.example.com"
    assert call(port, "GET", "/api/hello")[1]["dashboard"] == "https://studio.example.com"
    (tmp_path / ".env").write_text("DASHBOARD_PUBLIC_URL=\n")
    assert actions.dashboard_public_url(tmp_path) == ""
