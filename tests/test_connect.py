"""Direct Connect (studio/connect): token store, PKCE, the sign-in flow per platform and the account
changes. Every platform call goes to httpx.MockTransport; nothing reaches YouTube, Meta or TikTok."""
import base64
import hashlib
import json
import os
import stat
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from studio.connect import ConnectError, pkce_pair
from studio.connect import accounts as A
from studio.connect.store import TokenStore, TokenStoreError, new_key
from tests.test_queue import URL, conn  # noqa: F401 - fixture

needs_db = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
NOW = datetime(2026, 12, 9, 12, 0, tzinfo=timezone.utc)
ENV = {"YOUTUBE_CLIENT_ID": "yt-id", "YOUTUBE_CLIENT_SECRET": "yt-secret", "META_APP_ID": "meta-id",
       "META_APP_SECRET": "meta-secret", "TIKTOK_CLIENT_KEY": "tt-key", "TIKTOK_CLIENT_SECRET": "tt-secret",
       "SIGNIN_PUBLIC_URL": "https://studio.example.test"}


class Mock:
    """Routes 'METHOD host/path' to a handler or a fixed (status, json); records every request."""

    def __init__(self, routes):
        self.routes, self.calls = dict(routes), []
        self.client = httpx.Client(transport=httpx.MockTransport(self._handle))

    def _handle(self, req: httpx.Request) -> httpx.Response:
        key = f"{req.method} {req.url.host}{req.url.path}"
        self.calls.append((key, req))
        for k, v in self.routes.items():
            if k == key or (k.endswith("*") and key.startswith(k[:-1])):
                if callable(v):
                    return v(req)
                status, body = v if isinstance(v, tuple) else (200, v)
                return httpx.Response(status, json=body)
        return httpx.Response(599, json={"error": f"unmocked {key}"})

    def hit(self, prefix):
        return [r for k, r in self.calls if k.startswith(prefix)]


@pytest.fixture
def store(tmp_path):
    return TokenStore(new_key(), tmp_path / "secrets" / "accounts")


@pytest.fixture
def env(monkeypatch):
    for k, v in ENV.items():
        monkeypatch.setenv(k, v)
    monkeypatch.delenv("DASHBOARD_PUBLIC_URL", raising=False)
    monkeypatch.setenv("SIGNIN_PUBLIC_URL", "https://studio.example.test")
    return ENV


# ---------- token store ----------

def test_store_round_trip_is_private_and_tamper_proof(store):
    store.put("youtube-abc", {"access_token": "ya29.secret", "refresh_token": "1//r"})
    path = store.dir / "youtube-abc.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    raw = path.read_text()
    assert "ya29" not in raw and "secret" not in raw
    assert store.get("youtube-abc")["refresh_token"] == "1//r"
    box = json.loads(raw)
    data = bytearray(base64.urlsafe_b64decode(box["data"]))
    data[0] ^= 1
    box["data"] = base64.urlsafe_b64encode(bytes(data)).decode()
    path.write_text(json.dumps(box))
    with pytest.raises(TokenStoreError):
        store.get("youtube-abc")
    other = TokenStore(new_key(), store.dir)
    store.put("youtube-abc", {"a": 1})
    with pytest.raises(TokenStoreError):
        other.get("youtube-abc")
    with pytest.raises(TokenStoreError):
        store.put("../evil", {})
    with pytest.raises(TokenStoreError):
        TokenStore("", store.dir)


def test_pkce_base64url_and_tiktok_hex():
    v, c = pkce_pair()
    assert 43 <= len(v) <= 128
    assert c == base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).decode().rstrip("=")
    v, c = pkce_pair(hex_challenge=True)
    assert c == hashlib.sha256(v.encode()).hexdigest()


# ---------- platform answers ----------

def google_routes(channels=None, scope=None):
    scope = scope or "https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly"
    items = channels if channels is not None else [
        {"id": "UC1", "snippet": {"title": "Space Facts", "customUrl": "@spacefacts",
                                  "thumbnails": {"default": {"url": "https://yt/a.jpg"}}}}]
    return {"POST oauth2.googleapis.com/token": {"access_token": "ya29.a", "refresh_token": "1//r",
                                                 "expires_in": 3599, "scope": scope},
            "GET www.googleapis.com/youtube/v3/channels": {"items": items}}


def meta_routes(pages=None, perms=None):
    pages = pages if pages is not None else [
        {"id": "P1", "name": "Space Page", "access_token": "PAGE1", "tasks": ["CREATE_CONTENT", "MANAGE"],
         "instagram_business_account": {"id": "IG1", "username": "space.ig"}},
        {"id": "P2", "name": "Other Page", "access_token": "PAGE2", "tasks": ["CREATE_CONTENT"]}]
    perms = perms if perms is not None else [
        {"permission": p, "status": "granted"} for p in
        ("pages_show_list", "pages_read_engagement", "pages_manage_posts", "instagram_basic", "instagram_content_publish")]

    def token(req):
        q = parse_qs(req.url.query.decode())
        if q.get("grant_type") == ["fb_exchange_token"]:
            return httpx.Response(200, json={"access_token": "LONG", "expires_in": 5184000})
        return httpx.Response(200, json={"access_token": "SHORT"})
    return {"GET graph.facebook.com/v27.0/oauth/access_token": token,
            "GET graph.facebook.com/v27.0/me/permissions": {"data": perms},
            "GET graph.facebook.com/v27.0/me/accounts": {"data": pages}}


def tiktok_routes():
    return {"POST open.tiktokapis.com/v2/oauth/token/": {
                "access_token": "act.1", "refresh_token": "rft.1", "open_id": "OPEN1", "expires_in": 7200,
                "refresh_expires_in": 31536000, "scope": "user.info.basic,video.publish"},
            "GET open.tiktokapis.com/v2/user/info/": {
                "data": {"user": {"open_id": "OPEN1", "username": "spacetok", "display_name": "Space"}},
                "error": {"code": "ok", "message": ""}}}


def add_channel(conn, slug="space"):
    conn.execute("insert into channels (slug, enabled) values (%s, true) on conflict do nothing", (slug,))


def connect(conn, store, platform, mock, channel=None, now=NOW):
    res = A.start(conn, platform, channel)
    return res, A.finish(conn, store, mock.client, res["pending"], code="CODE", now=now)


# ---------- the sign-in, with a database ----------

@needs_db
def test_youtube_connect_one_channel_is_connected_and_assigned(conn, store, env):  # noqa: F811
    add_channel(conn)
    m = Mock(google_routes())
    res = A.start(conn, "youtube", "space")
    q = parse_qs(urlparse(res["url"]).query)
    assert res["redirect_uri"] == "https://studio.example.test/oauth/youtube/callback"
    assert q["code_challenge_method"] == ["S256"] and q["access_type"] == ["offline"]
    verifier = conn.execute("select verifier from oauth_pending where state = %s", (res["pending"],)).fetchone()["verifier"]
    assert q["code_challenge"][0] == base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    out = A.finish(conn, store, m.client, res["pending"], code="CODE", now=NOW)
    assert out["status"] == "done" and out["account"]["handle"] == "@spacefacts"
    assert out["account"]["channels"] == ["space"]
    tok = parse_qs(m.hit("POST oauth2")[0].content.decode())
    assert tok["code_verifier"] == [verifier] and tok["client_secret"] == ["yt-secret"]
    row = conn.execute("select * from accounts").fetchone()
    assert row["token_ref"] != "" and "ya29" not in json.dumps(row, default=str)
    assert store.get(row["token_ref"])["refresh_token"] == "1//r"
    assert conn.execute("select verifier from oauth_pending").fetchone()["verifier"] == ""
    # a second finish with the same state is not a new sign-in
    assert A.finish(conn, store, m.client, res["pending"], code="CODE", now=NOW)["status"] == "done"
    # connecting the same channel again
    with pytest.raises(ConnectError) as e:
        connect(conn, store, "youtube", Mock(google_routes()))
    assert e.value.kind == "already_connected"


@needs_db
def test_cancelled_and_missing_permission_and_no_app(conn, store, env, monkeypatch):  # noqa: F811
    res = A.start(conn, "youtube")
    with pytest.raises(ConnectError) as e:
        A.finish(conn, store, Mock({}).client, res["pending"], error="access_denied", now=NOW)
    assert e.value.kind == "cancelled"
    assert A.view(A.pending(conn, res["pending"]))["kind"] == "cancelled"
    with pytest.raises(ConnectError) as e:
        connect(conn, store, "youtube", Mock(google_routes(scope="https://www.googleapis.com/auth/youtube.readonly")))
    assert e.value.kind == "permission_missing"
    with pytest.raises(ConnectError) as e:
        connect(conn, store, "youtube", Mock(google_routes(channels=[])))
    assert e.value.kind == "no_page"
    monkeypatch.delenv("TIKTOK_CLIENT_SECRET")
    with pytest.raises(ConnectError) as e:
        A.start(conn, "tiktok")
    assert e.value.kind == "no_app" and "auth tiktok-app" in e.value.hint
    with pytest.raises(ConnectError) as e:
        A.finish(conn, store, Mock({}).client, "nope", code="x")
    assert e.value.kind == "bad_state"


@needs_db
def test_meta_facebook_offers_pages_then_pick(conn, store, env):  # noqa: F811
    add_channel(conn)
    m = Mock(meta_routes())
    res, out = connect(conn, store, "facebook", m, channel="space")
    assert out["status"] == "candidates"
    assert [c["remote_id"] for c in out["candidates"]] == ["P1", "P2"]
    assert "PAGE1" not in json.dumps(out) and "LONG" not in json.dumps(out)
    assert "dialog/oauth" in res["url"] and "pages_manage_posts" in res["url"]
    acc = A.pick(conn, store, res["pending"], "P2")["account"]
    assert acc["platform"] == "facebook" and acc["handle"] == "Other Page" and acc["channels"] == ["space"]
    secret = store.get(conn.execute("select token_ref from accounts").fetchone()["token_ref"])
    assert secret["access_token"] == "PAGE2" and secret["user_token"] == "LONG"
    assert acc["expires_at"].startswith("2027-02-07")         # the long-lived user token's 60 days
    with pytest.raises(ConnectError):
        A.pick(conn, store, res["pending"], "P1")              # done: nothing left to pick


@needs_db
def test_meta_instagram_errors_and_single_account(conn, store, env):  # noqa: F811
    _, out = connect(conn, store, "instagram", Mock(meta_routes()))
    assert out["status"] == "done" and out["account"]["handle"] == "@space.ig"
    with pytest.raises(ConnectError) as e:
        connect(conn, store, "instagram", Mock(meta_routes(pages=[
            {"id": "P9", "name": "No IG", "access_token": "T", "tasks": ["CREATE_CONTENT"]}])))
    assert e.value.kind == "personal_instagram"
    with pytest.raises(ConnectError) as e:
        connect(conn, store, "facebook", Mock(meta_routes(pages=[])))
    assert e.value.kind == "no_page"
    with pytest.raises(ConnectError) as e:
        connect(conn, store, "instagram", Mock(meta_routes(perms=[
            {"permission": "pages_show_list", "status": "granted"},
            {"permission": "instagram_content_publish", "status": "declined"}])))
    assert e.value.kind == "permission_missing" and "instagram_content_publish" in str(e.value)


@needs_db
def test_tiktok_connect_uses_hex_pkce_and_client_secret(conn, store, env):  # noqa: F811
    m = Mock(tiktok_routes())
    res, out = connect(conn, store, "tiktok", m)
    q = parse_qs(urlparse(res["url"]).query)
    assert q["client_key"] == ["tt-key"] and q["scope"] == ["user.info.basic,video.publish"]
    verifier = parse_qs(m.hit("POST open.tiktokapis.com/v2/oauth/token/")[0].content.decode())["code_verifier"][0]
    assert q["code_challenge"][0] == hashlib.sha256(verifier.encode()).hexdigest()
    assert out["account"]["handle"] == "@spacetok"
    assert out["account"]["expires_at"].startswith("2027-12-09")


@needs_db
def test_tiktok_refresh_rotates_and_failure_expires_the_account(conn, store, env):  # noqa: F811
    _, out = connect(conn, store, "tiktok", Mock(tiktok_routes()))
    acc = A.get(conn, out["account"]["id"])
    later = NOW + timedelta(hours=3)
    m = Mock({"POST open.tiktokapis.com/v2/oauth/token/": {"access_token": "act.2", "refresh_token": "rft.2",
                                                           "expires_in": 7200, "refresh_expires_in": 31536000}})
    s = A.fresh_secret(conn, store, m.client, acc, now=later)
    assert s["access_token"] == "act.2" and store.get(acc["token_ref"])["refresh_token"] == "rft.2"
    sent = parse_qs(m.hit("POST")[0].content.decode())
    assert sent["refresh_token"] == ["rft.1"] and sent["client_secret"] == ["tt-secret"]
    from studio.connect import AccountExpired
    bad = Mock({"POST open.tiktokapis.com/v2/oauth/token/": (400, {"error": "invalid_grant",
                                                                    "error_description": "Refresh token is invalid"})})
    with pytest.raises(AccountExpired):
        A.fresh_secret(conn, store, bad.client, acc, now=later + timedelta(hours=3))
    row = A.get(conn, acc["id"])
    assert row["status"] == "expired" and "Refresh token is invalid" in row["last_error"]


@needs_db
def test_assign_pause_disconnect_and_reconnect_requeues(conn, store, env):  # noqa: F811
    add_channel(conn, "space")
    add_channel(conn, "ocean")
    _, out = connect(conn, store, "youtube", Mock(google_routes()), channel="space")
    aid = out["account"]["id"]
    sid = conn.execute("insert into stories (channel, topic) values ('ocean', 't') returning id").fetchone()["id"]
    conn.execute("insert into jobs (story_id, stage, role, run_after) values (%s, 'publish', 'publish', now() + interval '1 day')", (sid,))
    pid = conn.execute("insert into posts (story_id, channel, slot_at, provider) values (%s, 'ocean', now() + interval '1 day',"
                       " 'direct') returning id", (sid,)).fetchone()["id"]
    res = A.assign(conn, aid, ["ocean"], include_booked=True)
    assert res["channels"] == ["ocean", "space"] and res["booked_added"] == 1
    # a publish job held for want of an account looks again at once
    assert conn.execute("select run_after <= now() as due from jobs where story_id = %s", (sid,)).fetchone()["due"]
    assert A.booked_count(conn, aid) == 1
    assert A.set_status(conn, aid, "paused")["status"] == "paused"
    assert A.set_status(conn, aid, "connected")["status"] == "connected"
    # expired: targets wait; reconnect puts them back and wakes the publish job
    A.mark_expired(conn, aid, "invalid_grant")
    assert conn.execute("select status from post_targets").fetchone()["status"] == "waiting_account"
    assert A.list_accounts(conn)[0]["waiting_posts"] == 1
    res = A.start(conn, "youtube", reconnect=aid)
    out = A.finish(conn, store, Mock(google_routes()).client, res["pending"], code="C", now=NOW)
    assert out["status"] == "done" and out["requeued"] == 1 and out["account"]["status"] == "connected"
    t = conn.execute("select * from post_targets").fetchone()
    assert t["status"] == "queued" and "resume_status" not in t["settings"]
    job = conn.execute("select run_after from jobs where story_id = %s", (sid,)).fetchone()
    assert job["run_after"] <= datetime.now(timezone.utc)
    # reconnect as someone else
    res = A.start(conn, "youtube", reconnect=aid)
    with pytest.raises(ConnectError) as e:
        A.finish(conn, store, Mock(google_routes(channels=[{"id": "UC9", "snippet": {"title": "x"}}])).client,
                 res["pending"], code="C", now=NOW)
    assert e.value.kind == "wrong_account"
    ref = A.get(conn, aid)["token_ref"]
    res = A.disconnect(conn, store, aid)
    assert res["booked_stopped"] == 1 and res["account"]["status"] == "disconnected"
    assert not store.has(ref) and A.list_accounts(conn) == []
    assert conn.execute("select status from post_targets where post_id = %s", (pid,)).fetchone()["status"] == "skipped"


def test_redirect_uri_needs_a_tunnel(monkeypatch):
    from studio.connect import ConnectError, redirect_uri
    monkeypatch.delenv("SIGNIN_PUBLIC_URL", raising=False)
    monkeypatch.delenv("DASHBOARD_PUBLIC_URL", raising=False)
    for app in ("youtube", "meta", "tiktok"):          # no platform accepts localhost
        with pytest.raises(ConnectError) as e:
            redirect_uri(app)
        assert e.value.kind == "no_tunnel" and "tunnel set" in e.value.hint
    monkeypatch.setenv("SIGNIN_PUBLIC_URL", "https://studio.example.test/")
    assert redirect_uri("meta") == "https://studio.example.test/oauth/meta/callback"
    assert redirect_uri("tiktok", env={"DASHBOARD_PUBLIC_URL": "https://dash.example.test"}) == \
        "https://dash.example.test/oauth/tiktok/callback"
    with pytest.raises(ConnectError):                    # http is not a tunnel address
        redirect_uri("youtube", env={"DASHBOARD_PUBLIC_URL": "http://localhost:9000"})