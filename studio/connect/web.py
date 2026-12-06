"""Dashboard routes for Direct Connect. The dashboard server sends every request under /oauth/ and
/api/accounts here: handle(method, path, query, body, token_ok) -> (status, headers, body).

- GET  /oauth/<app>/callback          the platform sends the browser back; the code is exchanged here,
                                      the page only ever sees "signed in" (no token, no code)
- GET  /api/accounts                  {accounts: [...]}
- GET  /api/accounts/<id>             {account, booked}
- GET  /api/accounts/pending/<state>  the sign-in's progress: waiting | candidates | done | failed
- POST /api/accounts/connect          {platform, channel?} -> {url, pending}   (open url in a new window)
- POST /api/accounts/pick             {pending, remote_id} -> {account}
- POST /api/accounts/<id>/assign      {channels: [...], include_booked?}
- POST /api/accounts/<id>/unassign    {channel}
- POST /api/accounts/<id>/pause | resume | reconnect
- POST /api/accounts/<id>/disconnect  {confirm: true}
Every POST needs token_ok (the dashboard's per-run X-Studio-Token). Errors: {ok: false, error, hint, kind}.
"""
from __future__ import annotations

import html
import json
import os
import re
from typing import Any, Callable

from studio.connect import ConnectError, http_client
from studio.connect import accounts as A
from studio.connect.store import TokenStore, TokenStoreError

_cfg: dict[str, Any] = {}


def configure(*, connect: Callable[[], Any] | None = None, store: TokenStore | None = None, http=None,
              settings: dict[str, Any] | None = None, env: dict[str, str] | None = None) -> None:
    """Tests (and the server, if it wants) inject the pieces; by default they come from studio.yaml."""
    _cfg.clear()
    _cfg.update({k: v for k, v in dict(connect=connect, store=store, http=http, settings=settings, env=env).items()
                 if v is not None})


def _settings() -> dict[str, Any]:
    if "settings" not in _cfg:
        from studio import config
        _cfg["settings"] = config.load_settings(os.environ.get("STUDIO_CONFIG") or "studio.yaml")
    return _cfg["settings"]


def _conn():
    if "connect" in _cfg:
        return _cfg["connect"](), False
    from studio import db
    return db.connect(_settings()), True


def _store() -> TokenStore:
    if "store" not in _cfg:
        _cfg["store"] = TokenStore()
    return _cfg["store"]


def _http():
    if "http" not in _cfg:
        _cfg["http"] = http_client()
    return _cfg["http"]


def _json(status: int, data: dict[str, Any]) -> tuple[int, dict[str, str], bytes]:
    return status, {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"}, \
        json.dumps(data, default=str).encode()


def _page(title: str, text: str, ok: bool) -> tuple[int, dict[str, str], bytes]:
    body = (f"<!doctype html><meta charset=utf-8><title>{html.escape(title)}</title>"
            "<body style='font:16px system-ui;max-width:32em;margin:4em auto;color:#2b2a28'>"
            f"<h1 style='font-size:20px'>{html.escape(title)}</h1><p>{html.escape(text)}</p>"
            "<script>try{window.opener&&window.opener.postMessage({studio:'oauth-done'},location.origin)}catch(e){}"
            + ("setTimeout(function(){window.close()},1500)" if ok else "") + "</script>")
    return 200 if ok else 400, {"Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store",
                                "Referrer-Policy": "no-referrer"}, body.encode()


def _q(query: Any, key: str) -> str | None:
    if not query:
        return None
    if isinstance(query, (str, bytes)):     # the sign-in port (4021) passes the raw query string
        from urllib.parse import parse_qs
        query = parse_qs(query.decode() if isinstance(query, bytes) else query)
    v = query.get(key)
    if isinstance(v, list):
        v = v[0] if v else None
    return v


def _body(body: Any) -> dict[str, Any]:
    if not body:
        return {}
    if isinstance(body, dict):
        return body
    try:
        data = json.loads(body.decode() if isinstance(body, (bytes, bytearray)) else body)
    except ValueError:
        raise ConnectError("platform", "the request body is not JSON") from None
    return data if isinstance(data, dict) else {}


def callback(query: Any) -> tuple[int, dict[str, str], bytes]:
    state = _q(query, "state") or ""
    conn, own = _conn()
    try:
        res = A.finish(conn, _store(), _http(), state, code=_q(query, "code"), error=_q(query, "error"),
                       error_description=_q(query, "error_description") or _q(query, "error_reason"),
                       env=_cfg.get("env"))
    except ConnectError as e:
        return _page("Not connected", f"{e} {e.hint}".strip(), False)
    except TokenStoreError as e:
        return _page("Not connected", f"{e}. Run ./studio.sh auth youtube-app (or meta-app, tiktok-app) once, "
                                      "then ./studio.sh up.", False)
    finally:
        if own:
            conn.close()
    if res["status"] == "candidates":
        return _page("Signed in", "Go back to reel-studio and choose which account posts.", True)
    acc = (res.get("account") or {})
    return _page("Connected", f"{acc.get('handle', 'The account')} is connected. You can close this window.", True)


def handle(method: str, path: str, query: Any, body: Any, token_ok: bool) -> tuple[int, dict[str, str], bytes]:
    method = method.upper()
    try:
        m = re.fullmatch(r"/oauth/(youtube|meta|tiktok)/callback/?", path)
        if m and method == "GET":
            return callback(query)
        if not path.startswith("/api/accounts"):
            return _json(404, {"ok": False, "error": "not found", "hint": ""})
        if method == "POST" and not token_ok:
            return _json(403, {"ok": False, "error": "missing or wrong token", "hint": "reload the page"})
        conn, own = _conn()
        try:
            return _api(conn, method, path.rstrip("/"), query, _body(body))
        finally:
            if own:
                conn.close()
    except ConnectError as e:
        extra: dict[str, Any] = {}
        if e.kind in ("no_app", "no_tunnel") and getattr(e, "app", None):   # what the setup guide needs
            from studio.connect import TUNNEL_APPS, redirect_uri
            try:
                uri = redirect_uri(e.app, _settings(), _cfg.get("env"))
            except ConnectError:
                uri = ""
            extra = {"app": e.app, "redirect_uri": uri, "needs_tunnel": e.app in TUNNEL_APPS and not uri}
        return _json(400, {"ok": False, **e.as_dict(), **extra})
    except TokenStoreError as e:
        return _json(400, {"ok": False, "kind": "no_app", "error": str(e),
                           "hint": "./studio.sh auth youtube-app (or meta-app, tiktok-app) creates the key; then ./studio.sh up"})


# The page's CSP only allows its own images, so a channel's picture is fetched here and served from
# /api/accounts/<id>/avatar (owner 2026-12-06: show the channel's picture once it is connected).
AVATAR_HOSTS = ("ggpht.com", "googleusercontent.com", "ytimg.com", "fbcdn.net", "cdninstagram.com",
                "facebook.com", "tiktokcdn.com", "tiktokcdn-us.com", "tiktokcdn-eu.com", "ibyteimg.com", "byteimg.com")
AVATAR_MAX = 512 * 1024
_avatars: dict[tuple[int, str], tuple[str, bytes]] = {}


def _avatar(acc: dict[str, Any]) -> tuple[int, dict[str, str], bytes]:
    from urllib.parse import urlsplit
    url = acc.get("avatar_url") or ""
    host = (urlsplit(url).hostname or "").lower()
    if not url.startswith("https://") or not any(host == h or host.endswith("." + h) for h in AVATAR_HOSTS):
        return _json(404, {"ok": False, "error": "no picture for this account", "hint": ""})
    key = (int(acc["id"]), url)
    if key not in _avatars:
        try:
            r = _http().get(url, follow_redirects=True)
        except Exception:  # noqa: BLE001 - the page falls back to the platform letters
            return _json(502, {"ok": False, "error": "could not fetch the picture", "hint": ""})
        ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
        if r.status_code != 200 or not ctype.startswith("image/") or ctype == "image/svg+xml" \
                or len(r.content) > AVATAR_MAX:
            return _json(502, {"ok": False, "error": "the platform did not return a picture", "hint": ""})
        _avatars[key] = (ctype, r.content)
    ctype, body = _avatars[key]
    return 200, {"Content-Type": ctype, "Cache-Control": "private, max-age=86400"}, body


def _api(conn, method: str, path: str, query: Any, data: dict[str, Any]) -> tuple[int, dict[str, str], bytes]:
    if method == "GET" and path == "/api/accounts":
        return _json(200, {"ok": True, "accounts": A.list_accounts(conn)})
    m = re.fullmatch(r"/api/accounts/pending/([A-Za-z0-9_-]+)", path)
    if m and method == "GET":
        return _json(200, {"ok": True, **A.view(A.pending(conn, m.group(1)))})
    if method == "POST" and path == "/api/accounts/connect":
        res = A.start(conn, data.get("platform", ""), data.get("channel") or None, settings=_settings(),
                      env=_cfg.get("env"))
        return _json(200, {"ok": True, **res})
    if method == "POST" and path == "/api/accounts/pick":
        res = A.pick(conn, _store(), str(data.get("pending") or ""), str(data.get("remote_id") or ""))
        return _json(200, {"ok": True, **res})
    m = re.fullmatch(r"/api/accounts/(\d+)(?:/([a-z]+))?", path)
    if not m:
        return _json(404, {"ok": False, "error": "not found", "hint": ""})
    aid, verb = int(m.group(1)), m.group(2)
    if method == "GET" and verb == "avatar":
        return _avatar(A.get(conn, aid))
    if method == "GET" and verb is None:
        acc = A.get(conn, aid)
        return _json(200, {"ok": True, "account": A.public(conn, acc), "booked": A.booked_count(conn, aid)})
    if method != "POST":
        return _json(405, {"ok": False, "error": "use POST", "hint": ""})
    if verb == "assign":
        chans = data.get("channels") or []
        if isinstance(chans, str):
            chans = [chans]
        return _json(200, {"ok": True, **A.assign(conn, aid, list(chans), bool(data.get("include_booked")))})
    if verb == "unassign":
        return _json(200, {"ok": True, **A.unassign(conn, aid, str(data.get("channel") or ""))})
    if verb in ("pause", "resume"):
        return _json(200, {"ok": True, "account": A.set_status(conn, aid, "paused" if verb == "pause" else "connected")})
    if verb == "reconnect":
        acc = A.get(conn, aid)
        return _json(200, {"ok": True, **A.start(conn, acc["platform"], reconnect=aid, settings=_settings(),
                                                 env=_cfg.get("env"))})
    if verb == "disconnect":
        if data.get("confirm") is not True:
            return _json(400, {"ok": False, "kind": "confirm", "error": "disconnect needs confirm: true",
                               "hint": f"{A.booked_count(conn, aid)} booked posts stop going there"})
        try:
            store = _store()
        except TokenStoreError:
            store = None
        return _json(200, {"ok": True, **A.disconnect(conn, store, aid)})
    return _json(404, {"ok": False, "error": "not found", "hint": ""})
