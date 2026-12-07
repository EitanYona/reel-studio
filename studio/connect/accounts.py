"""Connected accounts: the sign-in flow (start → callback → pick), the account list and its
changes, and fresh tokens for the publisher. Used by `studio account ...` and the dashboard
(studio/connect/web.py), so both do exactly the same thing."""
from __future__ import annotations

import hashlib
from datetime import datetime, timedelta, timezone
from typing import Any

from psycopg.types.json import Jsonb

from studio.connect import (APP_OF, PLATFORMS, AccountExpired, ConnectError, app_creds, meta, new_state,
                            pkce_pair, redirect_uri, tiktok, youtube)
from studio.connect.store import TokenStore

MODULES = {"youtube": youtube, "meta": meta, "tiktok": tiktok}
PENDING_TTL = timedelta(hours=1)
STARTED = ("uploading", "processing", "ready", "scheduled", "sent", "live")   # a platform has the video
OPEN = ("queued", "uploading", "processing", "ready", "waiting_account")      # still ours to finish


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def module(platform: str):
    return MODULES[APP_OF[platform]]


def _check_platform(platform: str) -> str:
    p = (platform or "").strip().lower()
    if p not in PLATFORMS:
        raise ConnectError("platform", f"unknown platform {platform!r}", "one of: " + ", ".join(PLATFORMS))
    return p


def _pending_ref(state: str) -> str:
    return "pending-" + hashlib.sha256(state.encode()).hexdigest()[:32]


def token_ref(platform: str, remote_id: str) -> str:
    return f"{platform}-" + hashlib.sha256(remote_id.encode()).hexdigest()[:24]


def _channel_exists(conn, slug: str) -> None:
    if not conn.execute("select 1 from channels where slug = %s", (slug,)).fetchone():
        raise ConnectError("platform", f"no channel {slug!r}", "./studio.sh channel list")


# ---------- the sign-in ----------

def start(conn, platform: str, channel: str | None = None, reconnect: int | None = None,
          settings: dict[str, Any] | None = None, env: dict[str, str] | None = None) -> dict[str, Any]:
    platform = _check_platform(platform)
    app = APP_OF[platform]
    cid, _ = app_creds(app, env)
    if channel:
        _channel_exists(conn, channel)
    mod = MODULES[app]
    verifier, challenge = pkce_pair(hex_challenge=mod.HEX_PKCE)
    state = new_state()
    redirect = redirect_uri(app, settings, env)
    conn.execute("insert into oauth_pending (state, platform, channel, verifier, redirect_uri, reconnect_account)"
                 " values (%s, %s, %s, %s, %s, %s)", (state, platform, channel, verifier, redirect, reconnect))
    conn.execute("update oauth_pending set status = 'failed', result = %s, verifier = ''"
                 " where status = 'waiting' and created_at < now() - %s",
                 (Jsonb({"kind": "cancelled", "error": "the sign-in took too long", "hint": "start it again"}),
                  PENDING_TTL))
    from studio.connect import ANALYTICS_KEYS, analytics_on
    extra = {"analytics": True} if app in ANALYTICS_KEYS and analytics_on(app, env) else {}
    return {"pending": state, "url": mod.auth_url(cid, redirect, state, challenge, platform, **extra),
            "redirect_uri": redirect, "platform": platform}


def pending(conn, state: str) -> dict[str, Any]:
    row = conn.execute("select * from oauth_pending where state = %s", (state,)).fetchone()
    if row is None:
        raise ConnectError("bad_state", "this sign-in is unknown or finished",
                           "start it again: ./studio.sh account connect <platform>")
    return row


def _fail(conn, state: str, err: ConnectError) -> None:
    conn.execute("update oauth_pending set status = 'failed', verifier = '', result = %s, updated_at = now()"
                 " where state = %s", (Jsonb(err.as_dict()), state))


def view(row: dict[str, Any]) -> dict[str, Any]:
    out = {"pending": row["state"], "platform": row["platform"], "status": row["status"],
           "channel": row.get("channel")}
    out.update(row.get("result") or {})
    return out


def finish(conn, store: TokenStore, http, state: str, code: str | None = None, error: str | None = None,
           error_description: str | None = None, env: dict[str, str] | None = None,
           now: datetime | None = None) -> dict[str, Any]:
    """The platform sent the browser back. Exchanges the code here (the page never sees a token).
    Returns the pending view: status candidates (pick one), done ({account}) or failed ({kind, hint})."""
    now = now or now_utc()
    row = pending(conn, state)
    if row["status"] != "waiting":
        return view(row)
    try:
        if now_utc() - row["created_at"] > PENDING_TTL:     # created_at is the database clock
            raise ConnectError("cancelled", "the sign-in took too long", "start it again")
        if error or not code:
            if error in ("access_denied", "user_denied", "user_cancelled") or not code:
                raise ConnectError("cancelled", "the sign-in was cancelled",
                                   "start it again and press Allow/Continue on the platform's page")
            raise ConnectError("platform", f"{error}: {error_description or ''}".strip(": "))
        platform = row["platform"]
        app = APP_OF[platform]
        cid, csecret = app_creds(app, env)
        mod = MODULES[app]
        tok = mod.exchange(http, cid, csecret, code, row["redirect_uri"], row["verifier"], now)
        cands = mod.candidates(http, tok, platform)
        if row["reconnect_account"]:
            acc = get(conn, row["reconnect_account"])
            match = [c for c in cands if c["remote_id"] == acc["remote_id"]]
            if not match:
                raise ConnectError("wrong_account", f"that sign-in doesn't manage {acc['handle']}",
                                   f"sign in as the {platform} user that manages {acc['handle']}")
            acc = _save(conn, store, match[0], row.get("channel"), allow_existing=True, now=now)
            n = requeue(conn, acc["id"])
            return _done(conn, state, acc, requeued=n)
        if len(cands) == 1:
            acc = _save(conn, store, cands[0], row.get("channel"), now=now)
            return _done(conn, state, acc)
        store.put(_pending_ref(state), {"candidates": {c["remote_id"]: c for c in cands}})
        listed = [_public(c) | {"connected": _existing(conn, c) is not None} for c in cands]
        conn.execute("update oauth_pending set status = 'candidates', verifier = '', result = %s, updated_at = now()"
                     " where state = %s", (Jsonb({"candidates": listed}), state))
        return view(pending(conn, state))
    except ConnectError as e:
        _fail(conn, state, e)
        raise


def _public(c: dict[str, Any]) -> dict[str, Any]:
    return {k: c.get(k) for k in ("platform", "remote_id", "handle", "kind", "avatar_url", "page")}


def _done(conn, state: str, acc: dict[str, Any], **extra: Any) -> dict[str, Any]:
    res = {"account": public(conn, acc), **extra}
    conn.execute("update oauth_pending set status = 'done', verifier = '', result = %s, updated_at = now()"
                 " where state = %s", (Jsonb(res), state))
    return view(pending(conn, state))


def pick(conn, store: TokenStore, state: str, remote_id: str, now: datetime | None = None) -> dict[str, Any]:
    row = pending(conn, state)
    if row["status"] != "candidates":
        raise ConnectError("bad_state", f"this sign-in is {row['status']}, there is nothing to pick",
                           "./studio.sh account connect <platform>")
    blob = store.get(_pending_ref(state))["candidates"]
    cand = blob.get(str(remote_id))
    if cand is None:
        have = ", ".join(f"{c['remote_id']} ({c['handle']})" for c in blob.values())
        raise ConnectError("platform", f"{remote_id} is not one of the choices", f"pick one of: {have}")
    acc = _save(conn, store, cand, row.get("channel"), now=now)
    store.delete(_pending_ref(state))
    return _done(conn, state, acc)


def _existing(conn, c: dict[str, Any]) -> dict[str, Any] | None:
    return conn.execute("select * from accounts where platform = %s and remote_id = %s",
                        (c["platform"], c["remote_id"])).fetchone()


def _save(conn, store: TokenStore, c: dict[str, Any], channel: str | None, allow_existing: bool = False,
          now: datetime | None = None) -> dict[str, Any]:
    old = _existing(conn, c)
    if old and old["status"] in ("connected", "paused") and not allow_existing:
        raise ConnectError("already_connected", f"{c['handle']} is already connected (account #{old['id']})",
                           f"./studio.sh account assign {old['id']} <channel> to post there from another channel")
    ref = token_ref(c["platform"], c["remote_id"])
    store.put(ref, c["secret"])
    exp = c.get("expires_at")
    acc = conn.execute(
        "insert into accounts (platform, remote_id, handle, avatar_url, kind, scopes, token_ref, expires_at)"
        " values (%s, %s, %s, %s, %s, %s, %s, %s)"
        " on conflict (platform, remote_id) do update set handle = excluded.handle, avatar_url = excluded.avatar_url,"
        " kind = excluded.kind, scopes = excluded.scopes, token_ref = excluded.token_ref,"
        " expires_at = excluded.expires_at, last_error = null, connected_at = now(),"
        " status = case when accounts.status = 'paused' then 'paused' else 'connected' end returning *",
        (c["platform"], c["remote_id"], c["handle"], c.get("avatar_url"), c.get("kind"),
         [s for s in c.get("scopes") or [] if s], ref, exp)).fetchone()
    if channel:
        assign(conn, acc["id"], [channel])
    return acc


# ---------- the list and its changes ----------

def get(conn, account_id: int | str) -> dict[str, Any]:
    try:
        aid = int(str(account_id).lstrip("#"))
    except ValueError:
        raise ConnectError("platform", f"no account {account_id!r}", "./studio.sh account list") from None
    row = conn.execute("select * from accounts where id = %s", (aid,)).fetchone()
    if row is None:
        raise ConnectError("platform", f"no account #{aid}", "./studio.sh account list")
    return row


def public(conn, acc: dict[str, Any]) -> dict[str, Any]:
    chans = [r["channel"] for r in conn.execute(
        "select channel from channel_accounts where account_id = %s and enabled order by channel", (acc["id"],))]
    waiting = conn.execute("select count(*) as n from post_targets where account_id = %s and status = 'waiting_account'",
                           (acc["id"],)).fetchone()["n"]
    return {"id": acc["id"], "platform": acc["platform"], "handle": acc["handle"], "kind": acc.get("kind"),
            "status": acc["status"], "remote_id": acc["remote_id"], "avatar_url": acc.get("avatar_url"),
            "expires_at": acc["expires_at"].isoformat() if acc.get("expires_at") else None,
            "last_error": acc.get("last_error"), "channels": chans, "waiting_posts": waiting}


def list_accounts(conn) -> list[dict[str, Any]]:
    rows = conn.execute("select * from accounts where status <> 'disconnected' order by platform, handle").fetchall()
    return [public(conn, r) for r in rows]


def _booked(conn, channels: list[str]) -> list[dict[str, Any]]:
    return conn.execute("select id, channel from posts where channel = any(%s) and status in ('ready', 'scheduled')"
                        " and (slot_at is null or slot_at > now())", (channels,)).fetchall()


def assign(conn, account_id, channels: list[str], include_booked: bool = False) -> dict[str, Any]:
    acc = get(conn, account_id)
    if acc["status"] == "disconnected":
        raise ConnectError("expired", f"account #{acc['id']} is disconnected", f"./studio.sh account reconnect {acc['id']}")
    for slug in channels:
        _channel_exists(conn, slug)
    added = 0
    with conn.transaction():
        for slug in channels:
            conn.execute("insert into channel_accounts (channel, account_id) values (%s, %s)"
                         " on conflict (channel, account_id) do update set enabled = true", (slug, acc["id"]))
        if include_booked:
            for p in _booked(conn, channels):
                cur = conn.execute("insert into post_targets (post_id, account_id, platform) values (%s, %s, %s)"
                                   " on conflict (post_id, account_id) do nothing", (p["id"], acc["id"], acc["platform"]))
                added += cur.rowcount
        # finished videos held for want of an account (stages.publish) post now
        conn.execute("update jobs set run_after = now() from stories s where jobs.story_id = s.id"
                     " and jobs.stage = 'publish' and jobs.status = 'queued' and s.channel = any(%s)",
                     (channels,))
    return {"account": public(conn, get(conn, acc["id"])), "channels": public(conn, acc)["channels"],
            "booked_added": added}


def unassign(conn, account_id, channel: str) -> dict[str, Any]:
    acc = get(conn, account_id)
    with conn.transaction():
        conn.execute("update channel_accounts set enabled = false where account_id = %s and channel = %s",
                     (acc["id"], channel))
        n = _skip_unstarted(conn, acc["id"], "the account no longer posts for this channel", channel)
    return {"account": public(conn, acc), "channels": public(conn, acc)["channels"], "booked_removed": n}


def _skip_unstarted(conn, account_id: int, why: str, channel: str | None = None) -> int:
    cur = conn.execute(
        "update post_targets t set status = 'skipped', error = %s, run_after = null, updated_at = now()"
        " from posts p where p.id = t.post_id and t.account_id = %s and t.remote_id is null"
        " and t.status in ('queued', 'waiting_account') and (%s::text is null or p.channel = %s)",
        (why, account_id, channel, channel))
    return cur.rowcount


def set_status(conn, account_id, status: str) -> dict[str, Any]:
    acc = get(conn, account_id)
    if acc["status"] == "disconnected":
        raise ConnectError("expired", f"account #{acc['id']} is disconnected", f"./studio.sh account reconnect {acc['id']}")
    if status == "connected" and acc["status"] == "expired":
        raise ConnectError("expired", f"{acc['handle']} needs a new sign-in", f"./studio.sh account reconnect {acc['id']}")
    conn.execute("update accounts set status = %s where id = %s", (status, acc["id"]))
    return public(conn, get(conn, acc["id"]))


def disconnect(conn, store: TokenStore | None, account_id) -> dict[str, Any]:
    acc = get(conn, account_id)
    with conn.transaction():
        n = _skip_unstarted(conn, acc["id"], "the account was disconnected")
        conn.execute("update channel_accounts set enabled = false where account_id = %s", (acc["id"],))
        conn.execute("update accounts set status = 'disconnected' where id = %s", (acc["id"],))
    if store is not None:
        store.delete(acc["token_ref"])
    return {"account": public(conn, get(conn, acc["id"])), "booked_stopped": n}


def booked_count(conn, account_id: int) -> int:
    return conn.execute("select count(*) as n from post_targets where account_id = %s and remote_id is null"
                        " and status in ('queued', 'waiting_account')", (account_id,)).fetchone()["n"]


def requeue(conn, account_id: int) -> int:
    """Targets that waited for this account go back in the queue; their stories' publish jobs look again."""
    rows = conn.execute(
        "update post_targets set status = coalesce(settings->>'resume_status', 'queued'), error = null,"
        " run_after = now(), settings = settings - 'resume_status', updated_at = now()"
        " where account_id = %s and status = 'waiting_account' returning post_id", (account_id,)).fetchall()
    from studio import scheduler
    for sid in {r["story_id"] for r in conn.execute("select story_id from posts where id = any(%s)",
                                                     ([r["post_id"] for r in rows],))}:
        scheduler.wake(conn, sid)
    return len(rows)


def mark_expired(conn, account_id: int, error: str) -> None:
    conn.execute("update accounts set status = 'expired', last_error = %s where id = %s", (error[:500], account_id))
    conn.execute("update post_targets set settings = settings || jsonb_build_object('resume_status', status),"
                 " status = 'waiting_account', error = %s, updated_at = now()"
                 " where account_id = %s and status in ('queued', 'uploading', 'processing', 'ready')",
                 (error[:500], account_id))


def fresh_secret(conn, store: TokenStore, http, acc: dict[str, Any], env: dict[str, str] | None = None,
                 now: datetime | None = None) -> dict[str, Any]:
    """The account's tokens, refreshed first when they are about to run out. Raises AccountExpired
    (and marks the account) when the platform won't refresh them."""
    now = now or now_utc()
    try:
        secret = store.get(acc["token_ref"])
    except Exception as e:  # noqa: BLE001 - a missing or unreadable token file means: sign in again
        mark_expired(conn, acc["id"], f"token store: {e}")
        raise AccountExpired(str(e)) from None
    mod = module(acc["platform"])
    if not mod.needs_refresh(secret, now):
        return secret
    cid, csecret = app_creds(APP_OF[acc["platform"]], env)
    try:
        secret = mod.refresh(http, cid, csecret, secret, now)
    except AccountExpired as e:
        mark_expired(conn, acc["id"], str(e))
        raise
    store.put(acc["token_ref"], secret)
    if acc["platform"] == "tiktok" and secret.get("refresh_expires_at"):
        conn.execute("update accounts set expires_at = %s where id = %s", (secret["refresh_expires_at"], acc["id"]))
    return secret
