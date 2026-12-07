"""YouTube (Data API v3) with the user's own Desktop-app OAuth client, PKCE S256.

Upload: at the slot, resumable `videos.insert` as public (owner 2026-12-07: never schedule on YouTube,
upload at the right time, so a move is only our own calendar and needs no edit permission), then
`thumbnails.set` once processing succeeded.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx

from studio.connect import AccountExpired, ConnectError, TargetError

AUTH = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/youtube/v3"
UPLOAD = "https://www.googleapis.com/upload/youtube/v3"
# yt-analytics.readonly (owner 2026-12-07): average % watched, subscribers gained, retention, traffic
# sources and countries per video, read by studio/analytics.py. Optional: an account without it still posts.
SCOPES = ("https://www.googleapis.com/auth/youtube.upload", "https://www.googleapis.com/auth/youtube.readonly",
          "https://www.googleapis.com/auth/yt-analytics.readonly")
HEX_PKCE = False


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def auth_url(client_id: str, redirect: str, state: str, challenge: str, platform: str) -> str:
    return AUTH + "?" + urlencode({
        "client_id": client_id, "redirect_uri": redirect, "response_type": "code", "scope": " ".join(SCOPES),
        "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
        "access_type": "offline", "prompt": "consent", "include_granted_scopes": "true"})


def _err(r: httpx.Response) -> str:
    try:
        e = r.json().get("error")
    except ValueError:
        return f"{r.status_code}: {r.text[:300]}"
    if isinstance(e, dict):
        reasons = ",".join(str(x.get("reason")) for x in e.get("errors") or [] if x.get("reason"))
        return f"{e.get('code', r.status_code)} {reasons + ': ' if reasons else ''}{e.get('message', '')}".strip()
    try:
        desc = r.json().get("error_description")
    except ValueError:
        desc = None
    return f"{r.status_code} {e}{': ' + desc if desc else ''}"


def _tokens(data: dict[str, Any], now: datetime, old: dict[str, Any] | None = None) -> dict[str, Any]:
    out = dict(old or {})
    out["access_token"] = data["access_token"]
    if data.get("refresh_token"):
        out["refresh_token"] = data["refresh_token"]
    out["expires_at"] = (now + timedelta(seconds=int(data.get("expires_in", 3600)))).isoformat()
    if data.get("scope"):
        out["scope"] = data["scope"]
    return out


def exchange(http: httpx.Client, cid: str, secret: str, code: str, redirect: str, verifier: str,
             now: datetime) -> dict[str, Any]:
    r = http.post(TOKEN, data={"client_id": cid, "client_secret": secret, "code": code, "code_verifier": verifier,
                               "grant_type": "authorization_code", "redirect_uri": redirect})
    if r.status_code >= 400:
        raise ConnectError("platform", f"Google refused the sign-in: {_err(r)}",
                           "check the client id and secret: ./studio.sh auth youtube-app")
    tok = _tokens(r.json(), now)
    if not tok.get("refresh_token"):
        raise ConnectError("platform", "Google sent no refresh token",
                           "remove reel-studio at myaccount.google.com/permissions, then connect again")
    granted = set(str(tok.get("scope") or "").split())
    if granted and SCOPES[0] not in granted:
        raise ConnectError("permission_missing", "the upload permission was not ticked",
                           "connect again and tick “Manage your YouTube videos”")
    return tok


def needs_refresh(secret: dict[str, Any], now: datetime) -> bool:
    exp = secret.get("expires_at")
    return not exp or datetime.fromisoformat(exp) - timedelta(minutes=5) <= now


def refresh(http: httpx.Client, cid: str, csecret: str, secret: dict[str, Any], now: datetime) -> dict[str, Any]:
    r = http.post(TOKEN, data={"client_id": cid, "client_secret": csecret, "grant_type": "refresh_token",
                               "refresh_token": secret.get("refresh_token", "")})
    if r.status_code in (400, 401):
        raise AccountExpired(_err(r))
    if r.status_code >= 400:
        raise TargetError(f"Google token refresh: {_err(r)}", retryable=True)
    return _tokens(r.json(), now, secret)


def candidates(http: httpx.Client, tok: dict[str, Any], platform: str) -> list[dict[str, Any]]:
    r = http.get(f"{API}/channels", params={"part": "snippet", "mine": "true"},
                 headers={"Authorization": f"Bearer {tok['access_token']}"})
    if r.status_code >= 400:
        raise ConnectError("platform", f"YouTube: {_err(r)}")
    items = r.json().get("items") or []
    if not items:
        raise ConnectError("no_page", "this Google account has no YouTube channel",
                           "create one at youtube.com (Create a channel), then connect again")
    out = []
    for it in items:
        sn = it.get("snippet") or {}
        out.append({"platform": "youtube", "remote_id": it["id"], "kind": "channel",
                    "handle": sn.get("customUrl") or sn.get("title") or it["id"],
                    "avatar_url": ((sn.get("thumbnails") or {}).get("default") or {}).get("url"),
                    "scopes": sorted(set(str(tok.get("scope") or "").split())) or list(SCOPES),
                    "expires_at": None, "secret": tok})
    return out


# ---------- publishing ----------

def _h(secret: dict[str, Any]) -> dict[str, str]:
    return {"Authorization": f"Bearer {secret['access_token']}"}


def _check(r: httpx.Response, what: str) -> dict[str, Any]:
    if r.status_code == 401:
        raise AccountExpired(_err(r))
    if r.status_code >= 400:
        msg = _err(r)
        if "quotaExceeded" in msg or "uploadLimitExceeded" in msg:
            raise TargetError(f"YouTube {what}: {msg}", retry_at=datetime.now(timezone.utc) + timedelta(hours=6))
        raise TargetError(f"YouTube {what}: {msg}", retryable=r.status_code >= 500 or r.status_code == 429)
    return r.json() if r.content else {}


def _status(slot: datetime, now: datetime, ai: bool, s: dict[str, Any] | None = None) -> dict[str, Any]:
    s = s or {}
    st: dict[str, Any] = {"selfDeclaredMadeForKids": bool(s.get("made_for_kids", False)), "containsSyntheticMedia": ai}
    if s.get("privacy") in ("unlisted", "private"):      # `post settings --privacy`: never goes public by itself
        st["privacyStatus"] = s["privacy"]
    elif s.get("publish_at") and slot - now > timedelta(minutes=2):   # held under the old rule: keep it held
        st.update(privacyStatus="private", publishAt=iso(slot))
    else:
        st["privacyStatus"] = "public"
    return st


def step(http: httpx.Client, t: dict[str, Any], secret: dict[str, Any], req, slot: datetime,
         now: datetime) -> dict[str, Any]:
    s = dict(t.get("settings") or {})
    ai = bool(s.get("ai_disclosure", True))
    if not t.get("remote_id"):
        if now < slot - timedelta(minutes=1):        # uploaded at its time, never scheduled on YouTube
            return {"status": "queued", "run_after": slot - timedelta(minutes=1), "settings": s}
        size = req.video.stat().st_size
        body = {"snippet": {"title": (s.get("title") or req.title)[:100],
                            "description": (s.get("caption") or req.caption)[:5000],
                            **({"tags": s["tags"]} if s.get("tags") else {}),
                            **({"categoryId": str(s["category_id"])} if s.get("category_id") else {})},
                "status": _status(slot, now, ai, s)}
        r = http.post(f"{UPLOAD}/videos", params={"uploadType": "resumable", "part": "snippet,status"},
                      json=body, headers={**_h(secret), "X-Upload-Content-Type": "video/mp4",
                                          "X-Upload-Content-Length": str(size)})
        _check(r, "upload start")
        loc = r.headers.get("location")
        if not loc:
            raise TargetError("YouTube upload start: no upload URL in the answer", retryable=True)
        with open(req.video, "rb") as f:
            r = http.put(loc, content=f.read(), headers={**_h(secret), "Content-Type": "video/mp4"})
        vid = _check(r, "upload")
        s["publish_at"] = body["status"].get("publishAt")
        out = {"remote_id": vid["id"], "url": f"https://www.youtube.com/shorts/{vid['id']}", "settings": s}
        if req.cover and req.cover.is_file():
            s["cover"] = "pending"
            return {**out, "status": "processing", "run_after": now + timedelta(minutes=2)}
        return {**out, **_scheduled_or_live(s, now)}
    if s.get("cover") == "pending":
        r = http.get(f"{API}/videos", params={"part": "processingDetails,status", "id": t["remote_id"]},
                     headers=_h(secret))
        items = _check(r, "videos.list").get("items") or []
        pd = (items[0].get("processingDetails") or {}) if items else {}
        state = pd.get("processingStatus")
        if state == "failed":
            raise TargetError(f"YouTube could not process the video: {pd.get('processingFailureReason', 'failed')}")
        if state in (None, "processing") and items:
            return {"status": "processing", "run_after": now + timedelta(minutes=2), "settings": s}
        with open(req.cover, "rb") as f:
            r = http.post(f"{UPLOAD}/thumbnails/set", params={"videoId": t["remote_id"]}, content=f.read(),
                          headers={**_h(secret), "Content-Type": "image/jpeg"})
        if r.status_code >= 400:
            s["cover"] = "refused"
            s["cover_error"] = _err(r) + (" (verify the channel at youtube.com/verify for custom thumbnails)"
                                          if r.status_code == 403 else "")
        else:
            s["cover"] = "set"
        follow(http, t, secret, s, slot, now)      # the post may have moved while the video processed
        return {**_scheduled_or_live(s, now), "settings": s}
    # uploaded and waiting: follow a moved slot while YouTube still holds it
    if t["status"] == "scheduled" and follow(http, t, secret, s, slot, now):
        return {**_scheduled_or_live(s, now), "settings": s}
    return {}


def follow(http: httpx.Client, t: dict[str, Any], secret: dict[str, Any], s: dict[str, Any], slot: datetime,
           now: datetime) -> bool:
    """A video YouTube holds for its publishAt (`s["publish_at"]`) follows the post's time: a new
    publishAt, or public at once when the time is within two minutes (post now). Updates `s`;
    True when it asked YouTube for a change."""
    if not s.get("publish_at"):
        return False
    want = _status(slot, now, bool(s.get("ai_disclosure", True)), s)
    if want.get("publishAt") == s["publish_at"]:
        return False
    r = http.put(f"{API}/videos", params={"part": "status"}, json={"id": t["remote_id"], "status": want},
                 headers=_h(secret))
    _check(r, "videos.update")
    s["publish_at"] = want.get("publishAt")
    return True


def _scheduled_or_live(s: dict[str, Any], now: datetime) -> dict[str, Any]:
    if s.get("publish_at"):
        return {"status": "scheduled", "run_after": None}
    return {"status": "live", "posted_at": now, "run_after": None}


# ---------- after the upload, before it goes live (studio/release.py; owner 2026-12-06) ----------

READ_ONLY_SNIPPET = ("publishedAt", "channelId", "channelTitle", "thumbnails", "localized", "liveBroadcastContent")


def edit(http: httpx.Client, t: dict[str, Any], secret: dict[str, Any], s: dict[str, Any], title: str, caption: str,
         slot: datetime, now: datetime) -> None:
    """New title, description, tags, privacy and made-for-kids on a video YouTube holds. videos.update
    replaces the whole snippet and needs its categoryId, so the current one is read first. Updates `s`."""
    r = http.get(f"{API}/videos", params={"part": "snippet,status", "id": t["remote_id"]}, headers=_h(secret))
    items = _check(r, "videos.list").get("items") or []
    if not items:
        raise TargetError("YouTube no longer has this video (deleted in Studio?)")
    snippet = {k: v for k, v in (items[0].get("snippet") or {}).items() if k not in READ_ONLY_SNIPPET}
    snippet.update(title=(s.get("title") or title)[:100], description=(s.get("caption") or caption)[:5000],
                   tags=list(s.get("tags") or []))
    status = _status(slot, now, bool(s.get("ai_disclosure", True)), s)
    r = http.put(f"{API}/videos", params={"part": "snippet,status"},
                 json={"id": t["remote_id"], "snippet": snippet, "status": status}, headers=_h(secret))
    _check(r, "videos.update")
    s["publish_at"] = status.get("publishAt")


def delete(http: httpx.Client, t: dict[str, Any], secret: dict[str, Any]) -> None:
    r = http.delete(f"{API}/videos", params={"id": t["remote_id"]}, headers=_h(secret))
    if r.status_code == 404:
        return                     # already gone
    _check(r, "videos.delete")
