"""Facebook Pages (Reels) and Instagram (Reels) through Facebook Login with the user's own Meta app.

Sign-in: code -> user token (server side, with the App Secret) -> long-lived user token (~60 days)
-> Page tokens (no expiry while the user token's grant stands). One sign-in serves both platforms.
Facebook: `video_reels` start / rupload / finish with `video_state=SCHEDULED` (Facebook publishes it).
Instagram: no scheduling in the API, so the container is built and uploaded early (up to 23 h before
the slot) and `media_publish` runs at the slot (the story's publish job waits for it).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx

from studio.connect import AccountExpired, ConnectError, TargetError

VERSION = "v27.0"      # the version the Reels docs used on 2026-12-05
GRAPH = f"https://graph.facebook.com/{VERSION}"
RUPLOAD = "https://rupload.facebook.com"
DIALOG = f"https://www.facebook.com/{VERSION}/dialog/oauth"
SCOPES = ("pages_show_list", "pages_read_engagement", "pages_manage_posts", "business_management",
          "instagram_basic", "instagram_content_publish")
# Analytics (owner 2026-12-07): Reel views, reach, saves, shares, watch time, drop-off. Asked only with
# META_ANALYTICS on, since Facebook refuses the sign-in if the app lacks them.
ANALYTICS_SCOPES = ("instagram_manage_insights", "read_insights")
NEEDED = {"facebook": ("pages_show_list", "pages_manage_posts"),
          "instagram": ("pages_show_list", "instagram_basic", "instagram_content_publish")}
HEX_PKCE = False
USES_PKCE = False      # Facebook Login's code exchange uses the App Secret; state still guards it
RATE_CODES = {4, 17, 32, 613, 80001, 80002}


def auth_url(client_id: str, redirect: str, state: str, challenge: str, platform: str,
             analytics: bool = False) -> str:
    return DIALOG + "?" + urlencode({"client_id": client_id, "redirect_uri": redirect, "state": state,
                                     "response_type": "code",
                                     "scope": ",".join(SCOPES + (ANALYTICS_SCOPES if analytics else ()))})


def _err(r: httpx.Response) -> tuple[str, int | None]:
    try:
        e = r.json().get("error") or {}
    except ValueError:
        return f"{r.status_code}: {r.text[:300]}", None
    if isinstance(e, dict):
        code = e.get("code")
        sub = e.get("error_subcode")
        msg = e.get("error_user_msg") or e.get("message") or str(e)
        return f"{msg} (code {code}{', subcode ' + str(sub) if sub else ''})", code
    return f"{r.status_code}: {e}", None


def _json(r: httpx.Response, what: str) -> dict[str, Any]:
    if r.status_code >= 400:
        msg, code = _err(r)
        if code == 190:
            raise AccountExpired(msg)
        raise TargetError(f"{what}: {msg}", retryable=r.status_code >= 500 or code in RATE_CODES)
    try:
        return r.json()
    except ValueError:
        raise TargetError(f"{what}: not JSON: {r.text[:200]}", retryable=True) from None


def exchange(http: httpx.Client, cid: str, secret: str, code: str, redirect: str, verifier: str,
             now: datetime) -> dict[str, Any]:
    r = http.get(f"{GRAPH}/oauth/access_token",
                 params={"client_id": cid, "client_secret": secret, "redirect_uri": redirect, "code": code})
    if r.status_code >= 400:
        raise ConnectError("platform", f"Facebook refused the sign-in: {_err(r)[0]}",
                           "check the app id and secret: ./studio.sh auth meta-app")
    short = r.json()["access_token"]
    r = http.get(f"{GRAPH}/oauth/access_token",
                 params={"grant_type": "fb_exchange_token", "client_id": cid, "client_secret": secret,
                         "fb_exchange_token": short})
    if r.status_code >= 400:
        raise ConnectError("platform", f"Facebook refused the long-lived token: {_err(r)[0]}")
    data = r.json()
    expires = now + timedelta(seconds=int(data.get("expires_in") or 60 * 86400))
    return {"user_token": data["access_token"], "user_expires_at": expires.isoformat()}


def _granted(http: httpx.Client, user_token: str) -> tuple[set[str], set[str]]:
    r = http.get(f"{GRAPH}/me/permissions", params={"access_token": user_token})
    rows = (r.json().get("data") or []) if r.status_code < 400 else []
    ok = {p["permission"] for p in rows if p.get("status") == "granted"}
    no = {p["permission"] for p in rows if p.get("status") in ("declined", "expired")}
    return ok, no


def candidates(http: httpx.Client, tok: dict[str, Any], platform: str) -> list[dict[str, Any]]:
    ut = tok["user_token"]
    ok, declined = _granted(http, ut)
    missing = [p for p in NEEDED[platform] if p in declined or (ok and p not in ok)]
    if missing:
        raise ConnectError("permission_missing", f"Facebook did not grant: {', '.join(missing)}",
                           "connect again and leave every permission ticked (Edit access → all on)")
    r = http.get(f"{GRAPH}/me/accounts", params={
        "access_token": ut, "limit": 100,
        "fields": "id,name,access_token,tasks,picture{url},"
                  "instagram_business_account{id,username,name,profile_picture_url}"})
    pages = _json(r, "Facebook Pages list").get("data") or []
    if not pages:
        raise ConnectError("no_page", "this Facebook account manages no Page (or none was ticked)",
                           "create a Page or tick it when Facebook asks which Pages to share, then connect again")
    exp = tok.get("user_expires_at")
    out: list[dict[str, Any]] = []
    for p in pages:
        if platform == "facebook":
            if p.get("tasks") and "CREATE_CONTENT" not in p["tasks"]:
                continue
            out.append({"platform": "facebook", "remote_id": p["id"], "kind": "page", "handle": p.get("name") or p["id"],
                        "avatar_url": ((p.get("picture") or {}).get("data") or {}).get("url"),
                        "scopes": sorted(ok) or list(SCOPES), "expires_at": exp,
                        "secret": {"access_token": p["access_token"], "page_id": p["id"], **tok}})
        else:
            ig = p.get("instagram_business_account")
            if not ig:
                continue
            out.append({"platform": "instagram", "remote_id": ig["id"], "kind": "business",
                        "handle": "@" + (ig.get("username") or ig["id"]), "avatar_url": ig.get("profile_picture_url"),
                        "scopes": sorted(ok) or list(SCOPES), "expires_at": exp, "page": p.get("name"),
                        "secret": {"access_token": p["access_token"], "page_id": p["id"], **tok}})
    if not out and platform == "instagram":
        raise ConnectError("personal_instagram", "no Instagram professional account is linked to your Pages",
                           "in Instagram: Settings → Account type → switch to Professional (Business or "
                           "Creator), link it to a Facebook Page, then connect again")
    if not out:
        raise ConnectError("permission_missing", "you can't post on any of these Pages",
                           "ask a Page admin for the “Create content” task, then connect again")
    return out


def needs_refresh(secret: dict[str, Any], now: datetime) -> bool:
    return False                 # Page tokens don't expire; a code 190 marks the account expired


def refresh(http, cid, csecret, secret, now):
    return secret


# ---------- publishing ----------

def _due(slot: datetime, now: datetime) -> bool:
    return now >= slot - timedelta(minutes=1)


def _upload(http: httpx.Client, url: str, token: str, video) -> None:
    size = video.stat().st_size
    with open(video, "rb") as f:
        r = http.post(url, content=f.read(), headers={"Authorization": f"OAuth {token}", "offset": "0",
                                                      "file_size": str(size), "Content-Type": "application/octet-stream"})
    if r.status_code >= 400:
        msg, code = _err(r)
        if code == 190:
            raise AccountExpired(msg)
        raise TargetError(f"upload: {msg}", retryable=r.status_code >= 500 or code in RATE_CODES)


def step_facebook(http: httpx.Client, t: dict[str, Any], secret: dict[str, Any], req, slot: datetime,
                  now: datetime) -> dict[str, Any]:
    s = dict(t.get("settings") or {})
    tok, page = secret["access_token"], secret["page_id"]
    if not t.get("remote_id"):
        schedule = False        # owner 2026-12-07: we post at the slot ourselves, never schedule on Facebook
        if not schedule and not _due(slot, now):
            return {"status": "queued", "run_after": slot - timedelta(minutes=1)}
        start = _json(http.post(f"{GRAPH}/{page}/video_reels", data={"upload_phase": "start", "access_token": tok}),
                      "Facebook Reels start")
        vid = start["video_id"]
        _upload(http, start.get("upload_url") or f"{RUPLOAD}/video-upload/{VERSION}/{vid}", tok, req.video)
        fin = {"upload_phase": "finish", "video_id": vid, "access_token": tok,
               "description": (s.get("caption") or req.caption)[:2200],
               "title": (s.get("title") or req.title)[:255],
               "is_ai_generated": "true" if s.get("ai_disclosure", True) else "false"}
        if schedule:
            fin.update(video_state="SCHEDULED", scheduled_publish_time=str(int(slot.timestamp())))
        else:
            fin["video_state"] = "PUBLISHED"
        _json(http.post(f"{GRAPH}/{page}/video_reels", data=fin), "Facebook Reels finish")
        s["publish_at"] = int(slot.timestamp()) if schedule else None
        if req.cover and req.cover.is_file():
            # POST /{video-id}/thumbnails; whether it sets a Reel's cover is not documented: best effort
            with open(req.cover, "rb") as f:
                r = http.post(f"{GRAPH}/{vid}/thumbnails", data={"is_preferred": "true", "access_token": tok},
                              files={"source": ("cover.jpg", f.read(), "image/jpeg")})
            s["cover"] = "set" if r.status_code < 400 else "refused"
            if r.status_code >= 400:
                s["cover_error"] = _err(r)[0]
        out = {"remote_id": vid, "url": f"https://www.facebook.com/reel/{vid}", "settings": s, "run_after": None}
        return {**out, "status": "scheduled"} if schedule else {**out, "status": "live", "posted_at": now}
    if t["status"] == "scheduled" and s.get("publish_at") and s["publish_at"] != int(slot.timestamp()) \
            and slot - now > timedelta(minutes=11):
        follow_facebook(http, t, secret, s, slot, now)
        return {"settings": s}
    return {}


def follow_facebook(http: httpx.Client, t: dict[str, Any], secret: dict[str, Any], s: dict[str, Any],
                    slot: datetime, now: datetime) -> str | None:
    """A Reel Facebook holds for `s["publish_at"]` follows the post's new time. None when it moved
    (or had nothing to move), else why Facebook kept the old time (also in s["move_error"])."""
    if not s.get("publish_at") or s["publish_at"] == int(slot.timestamp()):
        return None
    if slot - now <= timedelta(minutes=11):
        why = ("Facebook kept the old time: it takes a new time only 10 minutes or more ahead, "
               "and can't post a scheduled Reel at once")
        s["move_error"] = why
        return why
    # moved after the upload: ask Facebook for the new time (not documented for Reels; best effort)
    r = http.post(f"{GRAPH}/{t['remote_id']}", data={"scheduled_publish_time": str(int(slot.timestamp())),
                                                     "access_token": secret["access_token"]})
    if r.status_code < 400:
        s["publish_at"] = int(slot.timestamp())
        s.pop("move_error", None)
        return None
    s["move_error"] = f"Facebook kept the old time: {_err(r)[0]}"
    return s["move_error"]


def step_instagram(http: httpx.Client, t: dict[str, Any], secret: dict[str, Any], req, slot: datetime,
                   now: datetime, frame_s: float | None = None) -> dict[str, Any]:
    s = dict(t.get("settings") or {})
    tok, ig = secret["access_token"], t["remote_account"]
    status = t["status"]
    old = s.get("container_at") and now - datetime.fromisoformat(s["container_at"]) > timedelta(hours=23)
    if status in ("queued", "uploading") or (status in ("processing", "ready") and old):
        if slot - now > timedelta(hours=23):                 # containers expire after 24 h
            return {"status": "queued", "run_after": slot - timedelta(hours=23)}
        body = {"media_type": "REELS", "upload_type": "resumable", "access_token": tok,
                "caption": (s.get("caption") or req.caption)[:2200],
                "share_to_feed": "true" if s.get("share_to_feed", True) else "false"}
        if s.get("cover_url"):
            body["cover_url"] = s["cover_url"]
        elif frame_s is not None:
            body["thumb_offset"] = str(int(frame_s * 1000))
        cid = _json(http.post(f"{GRAPH}/{ig}/media", data=body), "Instagram container")["id"]
        _upload(http, f"{RUPLOAD}/ig-api-upload/{VERSION}/{cid}", tok, req.video)
        s["container_at"] = now.isoformat()
        return {"status": "processing", "remote_id": cid, "settings": s, "run_after": now + timedelta(minutes=1)}
    if status == "processing":
        st = _json(http.get(f"{GRAPH}/{t['remote_id']}", params={"fields": "status_code,status",
                                                                  "access_token": tok}), "Instagram container status")
        code = st.get("status_code")
        if code == "FINISHED":
            status = "ready"
        elif code == "EXPIRED":
            s.pop("container_at", None)
            return {"status": "queued", "remote_id": None, "settings": s, "run_after": now}
        elif code == "ERROR":
            raise TargetError(f"Instagram could not process the video: {st.get('status') or 'ERROR'}")
        else:
            return {"status": "processing", "run_after": now + timedelta(minutes=1)}
    if status == "ready":
        if not _due(slot, now):
            return {"status": "ready", "run_after": slot - timedelta(minutes=1)}
        lim = _json(http.get(f"{GRAPH}/{ig}/content_publishing_limit",
                             params={"fields": "quota_usage,config", "access_token": tok}),
                    "Instagram publishing limit")
        row = (lim.get("data") or [lim])[0]
        used, total = int(row.get("quota_usage") or 0), int((row.get("config") or {}).get("quota_total") or 50)
        if used >= total:
            raise TargetError(f"Instagram's limit of {total} API posts in 24 hours is used up",
                              retry_at=now + timedelta(hours=1))
        media = _json(http.post(f"{GRAPH}/{ig}/media_publish", data={"creation_id": t["remote_id"],
                                                                      "access_token": tok}),
                      "Instagram media_publish")["id"]
        link = None
        r = http.get(f"{GRAPH}/{media}", params={"fields": "permalink", "access_token": tok})
        if r.status_code < 400:
            link = r.json().get("permalink")
        s["container_id"] = t["remote_id"]
        return {"status": "live", "remote_id": media, "url": link, "settings": s, "posted_at": now, "run_after": None}
    return {}


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


# ---------- after the upload, before it goes live (studio/release.py; owner 2026-12-06) ----------

def edit_facebook(http: httpx.Client, t: dict[str, Any], secret: dict[str, Any], s: dict[str, Any],
                  title: str, caption: str) -> None:
    """A new description and title on a Reel Facebook holds for its time (POST /{video-id})."""
    _json(http.post(f"{GRAPH}/{t['remote_id']}", data={"description": (s.get("caption") or caption)[:2200],
                                                        "name": (s.get("title") or title)[:255],
                                                        "access_token": secret["access_token"]}),
          "Facebook video update")


def delete_facebook(http: httpx.Client, t: dict[str, Any], secret: dict[str, Any]) -> None:
    r = http.delete(f"{GRAPH}/{t['remote_id']}", params={"access_token": secret["access_token"]})
    if r.status_code == 404:
        return
    _json(r, "Facebook video delete")
