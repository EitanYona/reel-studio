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
