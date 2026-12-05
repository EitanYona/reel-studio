"""Publisher `direct`: posts through the accounts connected with `./studio.sh account connect`
(docs/providers/direct.md), one `post_targets` row per platform.

The story's publish job hands the post over `handoff_minutes` (default 360) before its slot and calls
publish() again until every target is done:
- YouTube and Facebook upload at the first call and let the platform publish at the slot
  (publishAt / scheduled_publish_time), so a sleeping machine doesn't miss them.
- Instagram builds and uploads its container at the first call (at most 23 h ahead) and publishes at
  the slot; TikTok uploads at the slot. For those publish() raises Defer until the next step is due,
  and the job comes back then. While it waits the post is still `scheduled`, so `post move` works:
  the next call follows the new time (YouTube via videos.update).
A target's error is the platform's words, verbatim. An expired account parks its targets in
`waiting_account`; `account reconnect` puts them back and wakes the job.
"""
from __future__ import annotations

import logging
import os
from datetime import datetime, timedelta, timezone
from typing import Any

from psycopg.types.json import Jsonb

from studio.connect import AccountExpired, ConnectError, TargetError, http_client
from studio.connect import accounts as acc_mod
from studio.connect import meta, tiktok, youtube
from studio.connect.store import TokenStore
from studio.contracts import Defer, ProviderError, PublishRequest, PublishResult

log = logging.getLogger(__name__)
DONE = ("scheduled", "sent", "live", "failed", "skipped")
MAX_ATTEMPTS = 5


class DirectPublisher:
    handoff_minutes = 360           # stages.publish uses it when the channel sets no handoff_minutes

    def __init__(self, conf: dict[str, Any], settings: dict[str, Any] | None = None, *, connect=None,
                 store: TokenStore | None = None, http=None, env: dict[str, str] | None = None, now=None):
        self.conf = conf or {}
        self.settings = settings or {}
        self._connect = connect           # () -> psycopg connection; default: settings database_url
        self._store = store
        self.http = http
        self.env = env
        self._now = now or (lambda: datetime.now(timezone.utc))
        if self.conf.get("handoff_minutes") is not None:
            self.handoff_minutes = float(self.conf["handoff_minutes"])

    # ---------- wiring ----------

    def store(self) -> TokenStore:
        if self._store is None:
            try:
                self._store = TokenStore()
            except Exception as e:  # noqa: BLE001
                raise ProviderError(f"Direct Connect: {e}; run ./studio.sh auth youtube-app (or meta-app, "
                                    "tiktok-app) once to create it, then ./studio.sh up", retryable=False) from None
        return self._store

    def conn(self):
        if self._connect:
            return self._connect()
        from studio import db
        return db.connect(self.settings.get("database_url") or os.environ.get("DATABASE_URL", ""))

    def client(self):
        if self.http is None:
            self.http = http_client()
        return self.http

    def check(self) -> str:
        self.store()
        c = self.conn()
        try:
            rows = acc_mod.list_accounts(c)
        finally:
            if not self._connect:
                c.close()
        bad = [f"{a['platform']} {a['handle']} ({a['status']})" for a in rows if a["status"] != "connected"]
        if bad:
            raise RuntimeError("needs a new sign-in: " + ", ".join(bad) + " (./studio.sh account list)")
        return f"direct: {len(rows)} accounts connected" + (": " + ", ".join(
            f"{a['platform']} {a['handle']}" for a in rows) if rows else " (./studio.sh account connect youtube)")

    # ---------- publishing ----------

    def publish(self, req: PublishRequest) -> PublishResult:
        c = self.conn()
        try:
            return self._publish(c, req)
        finally:
            if not self._connect:
                c.close()

    def _targets(self, c, post: dict[str, Any], req: PublishRequest) -> list[dict[str, Any]]:
        wanted = {str(p.get("platform") or "").lower(): p for p in req.platforms}
        accs = c.execute(
            "select a.*, ca.since from accounts a join channel_accounts ca on ca.account_id = a.id"
            " where ca.channel = %s and ca.enabled and a.status <> 'disconnected'", (req.channel,)).fetchall()
        have = c.execute("select count(*) as n from post_targets where post_id = %s", (post["id"],)).fetchone()["n"]
        fits = [a for a in accs if a["platform"] in wanted]
        # accounts linked after this post was booked join it only through `account assign --include-booked`,
        # unless the post would otherwise go nowhere
        newer = [a for a in fits if a["since"] <= post["created_at"]]
        for a in (newer if newer or have else fits):
            entry = wanted[a["platform"]]
            c.execute("insert into post_targets (post_id, account_id, platform, settings) values (%s, %s, %s, %s)"
                      " on conflict (post_id, account_id) do nothing",
                      (post["id"], a["id"], a["platform"], Jsonb(dict(entry.get("settings") or {}))))
        rows = c.execute("select t.*, a.status as account_status, a.remote_id as remote_account, a.handle,"
                         " a.token_ref, a.platform as account_platform, a.id as aid"
                         " from post_targets t join accounts a on a.id = t.account_id where t.post_id = %s"
                         " order by t.id", (post["id"],)).fetchall()
        if not rows:
            missing = ", ".join(wanted) or "none"
            raise ProviderError(f"no connected account posts for {req.channel} on {missing}", retryable=False)
        return rows

    def _publish(self, c, req: PublishRequest) -> PublishResult:
        post = c.execute("select * from posts where story_id = %s", (req.story_id,)).fetchone()
        if post is None:
            raise ProviderError(f"story {req.story_id} has no booked post", retryable=False)
        slot = post["slot_at"] or req.when
        now = self._now()
        targets = self._targets(c, post, req)
        retry_errors: list[str] = []
        for t in targets:
            if t["status"] in ("failed", "skipped", "live", "sent"):
                continue
            if t["account_status"] == "paused" and t["status"] == "queued" and not t["remote_id"]:
                self._update(c, t, {"status": "skipped", "error": "posting is paused for this account"})
                continue
            if t["status"] == "waiting_account" or t["account_status"] in ("expired", "disconnected"):
                if t["status"] != "waiting_account":
                    self._update(c, t, {"status": "waiting_account", "settings": {**t["settings"],
                                        "resume_status": t["status"]}, "error": "the account needs a new sign-in"})
                continue
            if t["status"] == "scheduled" and not self._may_move(t, slot, now):
                continue
            if t["error"] and t["run_after"] and t["run_after"] > now and t["status"] != "scheduled":
                continue        # a platform limit said "later" (quota, 24-hour cap)
            self._advance(c, t, req, slot, now, retry_errors)
        rows = c.execute("select * from post_targets where post_id = %s order by id", (post["id"],)).fetchall()
        if retry_errors:
            raise ProviderError("; ".join(retry_errors), retryable=True)
        waiting = [r for r in rows if r["status"] == "waiting_account"]
        later = [r["run_after"] for r in rows if r["status"] not in DONE + ("waiting_account",) and r["run_after"]]
        if later or [r for r in rows if r["status"] not in DONE + ("waiting_account",)]:
            until = max(min(later) if later else now, now)
            raise Defer(until, "next Direct Connect step: " + ", ".join(
                f"{r['platform']} {r['status']}" for r in rows if r["status"] not in DONE))
        if waiting:
            names = ", ".join(sorted({r["platform"] for r in waiting}))
            ids = ", ".join(str(r["account_id"]) for r in waiting)
            raise Defer(now + timedelta(hours=1), f"waiting for {names} to be signed in again: "
                                                  f"./studio.sh account reconnect {ids}")
        good = [r for r in rows if r["status"] in ("scheduled", "sent", "live")]
        if not good:
            raise ProviderError("every platform refused the post: " + "; ".join(
                f"{r['platform']}: {r['error']}" for r in rows if r["error"]), retryable=False)
        return PublishResult(ref=",".join(f"{r['platform']}:{r['remote_id']}" for r in good), detail={
            "targets": [{"platform": r["platform"], "account": r["account_id"], "status": r["status"],
                         "remote_id": r["remote_id"], "url": r["url"], "error": r["error"]} for r in rows]})

    @staticmethod
    def _may_move(t: dict[str, Any], slot: datetime, now: datetime) -> bool:
        """A target the platform holds for its time: only touched again when the post moved."""
        at = (t["settings"] or {}).get("publish_at")
        if at is None or slot <= now:
            return False
        if isinstance(at, (int, float)):
            return int(at) != int(slot.timestamp())
        return at != youtube.iso(slot)

    def _advance(self, c, t: dict[str, Any], req: PublishRequest, slot: datetime, now: datetime,
                 retry_errors: list[str]) -> None:
        acc = {"id": t["account_id"], "platform": t["platform"], "token_ref": t["token_ref"]}
        frame = self._frame(c, t, req)
        try:
            secret = acc_mod.fresh_secret(c, self.store(), self.client(), acc, self.env, now)
            http = self.client()
            if t["platform"] == "youtube":
                upd = youtube.step(http, t, secret, req, slot, now)
            elif t["platform"] == "facebook":
                upd = meta.step_facebook(http, t, secret, req, slot, now)
            elif t["platform"] == "instagram":
                upd = meta.step_instagram(http, t, secret, req, slot, now, frame)
            else:
                upd = tiktok.step(http, t, secret, req, slot, now, frame)
            if upd:
                self._update(c, t, {**upd, "error": None})
        except AccountExpired as e:
            acc_mod.mark_expired(c, t["account_id"], str(e))
            self._update(c, t, {"status": "waiting_account", "error": f"sign in again: {e}",
                                "settings": {**t["settings"], "resume_status": t["status"]}})
        except ConnectError as e:            # no app saved any more
            self._update(c, t, {"status": "failed", "error": f"{e} ({e.hint})", "retryable": False})
        except TargetError as e:
            attempts = t["attempts"] + 1
            if e.retry_at:
                self._update(c, t, {"error": str(e), "run_after": e.retry_at, "attempts": attempts, "retryable": True})
            elif e.retryable and attempts < MAX_ATTEMPTS:
                self._update(c, t, {"error": str(e), "attempts": attempts, "retryable": True})
                retry_errors.append(f"{t['platform']}: {e}")
            else:
                self._update(c, t, {"status": "failed", "error": str(e), "attempts": attempts, "retryable": False})
            log.warning("story %s %s: %s", req.story_id, t["platform"], e)

    @staticmethod
    def _frame(c, t: dict[str, Any], req: PublishRequest) -> float | None:
        """The picked cover frame, in seconds: target settings first, then the post's (frame_s)."""
        v = (t["settings"] or {}).get("cover_frame_s")
        if v is None:
            row = c.execute("select to_jsonb(p) as p from posts p where id = %s", (t["post_id"],)).fetchone()
            p = (row or {}).get("p") or {}
            v = p.get("frame_s") if p.get("frame_s") is not None else (p.get("detail") or {}).get("frame_s")
        try:
            return float(v) if v is not None else None
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _update(c, t: dict[str, Any], upd: dict[str, Any]) -> None:
        cols = {k: v for k, v in upd.items() if k in ("status", "remote_id", "url", "settings", "error", "retryable",
                                                      "attempts", "run_after", "posted_at")}
        if "settings" in cols:
            cols["settings"] = Jsonb(cols["settings"])
        sets = ", ".join(f"{k} = %s" for k in cols) + ", updated_at = now()"
        c.execute(f"update post_targets set {sets} where id = %s", (*cols.values(), t["id"]))
        t.update({k: upd[k] for k in cols})
