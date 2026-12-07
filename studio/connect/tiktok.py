"""TikTok (Content Posting API, Direct Post) with the user's own app through Login Kit for desktop.

Access tokens last 2 hours, refresh tokens 365 days and rotate on every refresh (the new one is
stored). TikTok has no scheduling in the API: the post is uploaded at its slot (the story's publish
job waits for it). Until the user's app passes TikTok's audit, posts can only be private (SELF_ONLY).
"""
from __future__ import annotations

import math
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode

import httpx

from studio.connect import AccountExpired, ConnectError, TargetError

AUTH = "https://www.tiktok.com/v2/auth/authorize/"
API = "https://open.tiktokapis.com/v2"
SCOPES = ("user.info.basic", "video.publish")
# Analytics (owner 2026-12-07): views, likes, comments, shares per video and followers. Asked only with
# TIKTOK_ANALYTICS on, since TikTok refuses a sign-in for a scope the app doesn't have.
ANALYTICS_SCOPES = ("video.list", "user.info.stats")
HEX_PKCE = True        # the desktop Login Kit doc: hex of SHA-256, not base64url (checked 2026-12-05)
MIN_CHUNK, CHUNK = 5 * 1024 * 1024, 10 * 1024 * 1024
RETRY_CODES = {"rate_limit_exceeded", "internal_error"}


def auth_url(client_id: str, redirect: str, state: str, challenge: str, platform: str,
             analytics: bool = False) -> str:
    scopes = SCOPES + (ANALYTICS_SCOPES if analytics else ())
    return AUTH + "?" + urlencode({"client_key": client_id, "response_type": "code", "scope": ",".join(scopes),
                                   "redirect_uri": redirect, "state": state, "code_challenge": challenge,
                                   "code_challenge_method": "S256"})


def _tokens(d: dict[str, Any], now: datetime, old: dict[str, Any] | None = None) -> dict[str, Any]:
    out = dict(old or {})
    out.update(access_token=d["access_token"], refresh_token=d.get("refresh_token") or out.get("refresh_token"),
               open_id=d.get("open_id") or out.get("open_id"), scope=d.get("scope") or out.get("scope"),
               expires_at=(now + timedelta(seconds=int(d.get("expires_in") or 7200))).isoformat())
    if d.get("refresh_expires_in"):
        out["refresh_expires_at"] = (now + timedelta(seconds=int(d["refresh_expires_in"]))).isoformat()
    return out


def _oauth_err(r: httpx.Response) -> str | None:
    try:
        d = r.json()
    except ValueError:
        return f"{r.status_code}: {r.text[:300]}"
    if r.status_code >= 400 or d.get("error"):
        return f"{d.get('error')}: {d.get('error_description') or ''}".strip()
    return None


def exchange(http: httpx.Client, cid: str, secret: str, code: str, redirect: str, verifier: str,
             now: datetime) -> dict[str, Any]:
    r = http.post(f"{API}/oauth/token/", data={"client_key": cid, "client_secret": secret, "code": code,
                                               "grant_type": "authorization_code", "redirect_uri": redirect,
                                               "code_verifier": verifier},
                  headers={"Content-Type": "application/x-www-form-urlencoded"})
    err = _oauth_err(r)
    if err:
        raise ConnectError("platform", f"TikTok refused the sign-in: {err}",
                           "check the client key and secret: ./studio.sh auth tiktok-app")
    tok = _tokens(r.json(), now)
    if "video.publish" not in str(tok.get("scope") or "video.publish"):
        raise ConnectError("permission_missing", "the posting permission (video.publish) was not granted",
                           "add Content Posting API with Direct Post to your TikTok app, then connect again")
    return tok


def needs_refresh(secret: dict[str, Any], now: datetime) -> bool:
    exp = secret.get("expires_at")
    return not exp or datetime.fromisoformat(exp) - timedelta(minutes=10) <= now


def refresh(http: httpx.Client, cid: str, csecret: str, secret: dict[str, Any], now: datetime) -> dict[str, Any]:
    r = http.post(f"{API}/oauth/token/", data={"client_key": cid, "client_secret": csecret,
                                               "grant_type": "refresh_token",
                                               "refresh_token": secret.get("refresh_token", "")},
                  headers={"Content-Type": "application/x-www-form-urlencoded"})
    err = _oauth_err(r)
    if err:
        if r.status_code >= 500:
            raise TargetError(f"TikTok token refresh: {err}", retryable=True)
        raise AccountExpired(err)
    return _tokens(r.json(), now, secret)


def _api(http: httpx.Client, method: str, path: str, token: str, what: str, **kw: Any) -> dict[str, Any]:
    r = http.request(method, f"{API}{path}", headers={"Authorization": f"Bearer {token}",
                                                      "Content-Type": "application/json; charset=UTF-8"}, **kw)
    try:
        body = r.json()
    except ValueError:
        raise TargetError(f"TikTok {what}: {r.status_code} {r.text[:200]}", retryable=r.status_code >= 500) from None
    e = body.get("error") or {}
    code = e.get("code", "ok") if isinstance(e, dict) else "ok"
    if r.status_code >= 400 or code != "ok":
        msg = f"TikTok {what}: {code}: {e.get('message', '') if isinstance(e, dict) else ''}".rstrip(": ")
        if code in ("access_token_invalid", "scope_not_authorized") or r.status_code == 401:
            raise AccountExpired(msg)
        raise TargetError(msg, retryable=code in RETRY_CODES or r.status_code >= 500)
    return body.get("data") or {}


def candidates(http: httpx.Client, tok: dict[str, Any], platform: str) -> list[dict[str, Any]]:
    u = _api(http, "GET", "/user/info/", tok["access_token"], "user info",
             params={"fields": "open_id,display_name,avatar_url,username"}).get("user") or {}
    return [{"platform": "tiktok", "remote_id": u.get("open_id") or tok.get("open_id"), "kind": "creator",
             "handle": "@" + (u.get("username") or u.get("display_name") or "tiktok"),
             "avatar_url": u.get("avatar_url"), "scopes": str(tok.get("scope") or "").split(","),
             "expires_at": tok.get("refresh_expires_at"), "secret": tok}]


def chunks(size: int) -> tuple[int, int]:
    """(chunk_size, total_chunk_count) per the media transfer guide: under 5 MB one chunk; else
    10 MB chunks, the remainder joins the last one."""
    if size < MIN_CHUNK:
        return size, 1
    return CHUNK, max(1, math.floor(size / CHUNK))


def step(http: httpx.Client, t: dict[str, Any], secret: dict[str, Any], req, slot: datetime,
         now: datetime, frame_s: float | None = None) -> dict[str, Any]:
    s = dict(t.get("settings") or {})
    tok = secret["access_token"]
    if t["status"] in ("queued", "uploading") and not t.get("remote_id"):
        if now < slot - timedelta(minutes=1):
            return {"status": "queued", "run_after": slot - timedelta(minutes=1)}
        info = _api(http, "POST", "/post/publish/creator_info/query/", tok, "creator info", json={})
        options = info.get("privacy_level_options") or []
        privacy = s.get("privacy_level") or "SELF_ONLY"
        if privacy not in options:
            raise TargetError(f"TikTok does not offer privacy {privacy} for this account (offers: "
                              f"{', '.join(options) or 'none'}); unaudited apps post SELF_ONLY to a private account")
        size = req.video.stat().st_size
        csize, count = chunks(size)
        post = {"title": (s.get("caption") or req.caption)[:2200], "privacy_level": privacy,
                "disable_comment": bool(s.get("disable_comment", info.get("comment_disabled", False))),
                "disable_duet": bool(s.get("disable_duet", True)), "disable_stitch": bool(s.get("disable_stitch", True)),
                "is_aigc": bool(s.get("ai_disclosure", True))}
        if frame_s is not None:
            post["video_cover_timestamp_ms"] = int(frame_s * 1000)
        init = _api(http, "POST", "/post/publish/video/init/", tok, "post init", json={
            "post_info": post, "source_info": {"source": "FILE_UPLOAD", "video_size": size,
                                               "chunk_size": csize, "total_chunk_count": count}})
        data = req.video.read_bytes()
        for i in range(count):
            a = i * csize
            b = size if i == count - 1 else a + csize
            r = http.put(init["upload_url"], content=data[a:b], headers={
                "Content-Type": "video/mp4", "Content-Length": str(b - a), "Content-Range": f"bytes {a}-{b - 1}/{size}"})
            if r.status_code >= 400:
                raise TargetError(f"TikTok upload chunk {i + 1}/{count}: {r.status_code} {r.text[:200]}",
                                  retryable=r.status_code >= 500)
        s.update(nickname=info.get("creator_nickname"), privacy_level=privacy)
        return {"status": "processing", "remote_id": init["publish_id"], "settings": s,
                "run_after": now + timedelta(seconds=30)}
    if t["status"] == "processing":
        st = _api(http, "POST", "/post/publish/status/fetch/", tok, "post status", json={"publish_id": t["remote_id"]})
        state = st.get("status")
        if state == "PUBLISH_COMPLETE":
            ids = st.get("publicaly_available_post_id") or []
            handle = str(t.get("handle") or "").lstrip("@")
            url = f"https://www.tiktok.com/@{handle}/video/{ids[0]}" if ids and handle else None
            return {"status": "live", "url": url, "posted_at": now, "run_after": None}
        if state == "FAILED":
            raise TargetError(f"TikTok: {st.get('fail_reason') or 'FAILED'}")
        if now - slot > timedelta(minutes=30):       # processing takes minutes; don't hold the job forever
            s["note"] = f"TikTok still {state} after 30 minutes; it posts when TikTok finishes"
            return {"status": "sent", "settings": s, "posted_at": now, "run_after": None}
        return {"status": "processing", "run_after": now + timedelta(minutes=1)}
    return {}
