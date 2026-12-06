"""Publisher for a self-hosted Postiz (https://docs.postiz.com) through its public API.

One video = one upload + one POST /posts that schedules it on every matching channel.
"""
from __future__ import annotations

import logging
from datetime import timedelta, timezone
from typing import Any

import httpx

from studio.contracts import ProviderError, PublishRequest, PublishResult

log = logging.getLogger(__name__)
TIMEOUT = httpx.Timeout(300.0, connect=10.0)

# channel.yaml platform -> Postiz identifiers it may match
ALIASES = {
    "instagram": ("instagram", "instagram-standalone"),
    "tiktok": ("tiktok", "tiktok-business"),
}

_TIKTOK = {"privacy_level": "PUBLIC_TO_EVERYONE", "duet": False, "stitch": False, "comment": True,
           "autoAddMusic": "no", "brand_content_toggle": False, "brand_organic_toggle": False,
           "content_posting_method": "DIRECT_POST"}


def default_settings(identifier: str, req: PublishRequest) -> dict[str, Any]:
    if identifier == "youtube":
        return {"title": req.title[:100], "type": "public"}
    if identifier in ("tiktok", "tiktok-business"):
        return dict(_TIKTOK)
    if identifier in ("instagram", "instagram-standalone"):
        return {"post_type": "post"}
    if identifier == "x":
        return {"who_can_reply_post": "everyone"}
    return {}


def utc_iso(when) -> str:
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class PostizPublisher:
    def __init__(self, conf: dict[str, Any], client: httpx.Client | None = None):
        url = str(conf.get("url") or "").strip().rstrip("/")
        if url.endswith("/public/v1"):
            url = url[: -len("/public/v1")]
        self.url = url
        self.api = f"{url}/public/v1"
        self._key = str(conf.get("api_key") or "").strip()
        self.http = client or httpx.Client(timeout=TIMEOUT)

    # ---------- http ----------

    def _require(self) -> None:
        if not self.url:
            raise ProviderError("postiz url is not set (POSTIZ_URL, e.g. http://localhost:4007/api)",
                                retryable=False)
        if not self._key:
            raise ProviderError("postiz api key is not set (POSTIZ_API_KEY, from Postiz "
                                "Settings > Developers > Public API)", retryable=False)

    def _call(self, method: str, path: str, **kw: Any) -> Any:
        self._require()
        try:
            r = self.http.request(method, f"{self.api}{path}",
                                  headers={"Authorization": self._key}, **kw)
        except httpx.HTTPError as e:
            raise ProviderError(f"postiz unreachable at {self.url}: {type(e).__name__}",
                                retryable=True) from None
        if r.status_code >= 400:
            body = self._redact(r.text)[:300]
            hint = " (check POSTIZ_API_KEY)" if r.status_code == 401 else ""
            raise ProviderError(f"postiz {method} {path} -> {r.status_code}{hint}: {body}",
                                retryable=r.status_code >= 500 or r.status_code == 429)
        try:
            return r.json()
        except ValueError:
            raise ProviderError(f"postiz {method} {path} returned non-JSON: {self._redact(r.text)[:200]}",
                                retryable=False) from None

    def _redact(self, text: str) -> str:
        return text.replace(self._key, "***") if self._key else text

    def integrations(self) -> list[dict[str, Any]]:
        data = self._call("GET", "/integrations")
        if not isinstance(data, list):
            raise ProviderError(f"postiz /integrations returned {type(data).__name__}", retryable=False)
        return data

    # ---------- provider ----------

    def check(self) -> str:
        self._call("GET", "/is-connected")
        ints = [i for i in self.integrations() if not i.get("disabled")]
        names = ", ".join(str(i.get("identifier")) for i in ints) or "none connected yet"
        return f"postiz at {self.url}, {len(ints)} channels: {names}"

    @staticmethod
    def match(entries: list[dict[str, Any]], integrations: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """One integration per platforms entry, in order. Raises when an entry has no match."""
        live = [i for i in integrations if not i.get("disabled")]
        picked: list[dict[str, Any]] = []
        for entry in entries:
            platform = str(entry.get("platform") or "").strip().lower()
            account = entry.get("account")
            idents = ALIASES.get(platform, (platform,))
            found = [i for i in live if i.get("identifier") in idents
                     and (account is None or str(account) in (str(i.get("name")), str(i.get("id"))))]
            found.sort(key=lambda i: i.get("identifier") != platform)  # exact identifier before alias
            if not found:
                which = f"{platform} account {account!r}" if account is not None else platform
                have = ", ".join(f"{i.get('identifier')}:{i.get('name')}" for i in live) or "none"
                raise ProviderError(f"postiz has no connected channel for {which} (connected: {have})",
                                    retryable=False)
            picked.append(found[0])
        return picked

    def publish(self, req: PublishRequest) -> PublishResult:
        if not req.platforms:
            raise ProviderError("publish.platforms is empty in channel.yaml", retryable=False)
        picked = self.match(req.platforms, self.integrations())

        with open(req.video, "rb") as f:
            media = self._call("POST", "/upload", files={"file": (req.video.name, f, "video/mp4")})
        if not isinstance(media, dict) or not media.get("id") or not media.get("path"):
            raise ProviderError(f"postiz upload returned no id/path: {str(media)[:200]}", retryable=False)
        image = [{"id": media["id"], "path": media["path"]}]

        date = utc_iso(req.when)
        posts = []
        for entry, integ in zip(req.platforms, picked):
            ident = integ["identifier"]
            settings = {**default_settings(ident, req), **(entry.get("settings") or {}), "__type": ident}
            posts.append({"integration": {"id": integ["id"]},
                          "value": [{"content": req.caption, "image": image}],
                          "settings": settings})
        body = {"type": "schedule", "date": date, "shortLink": False, "tags": [], "posts": posts}
        created = self._call("POST", "/posts", json=body)
        if not isinstance(created, list):
            created = [created]
        ref = ",".join(str(p.get("postId")) for p in created if isinstance(p, dict))
        log.info("postiz scheduled story %s at %s on %s", req.story_id, date,
                 ", ".join(i["identifier"] for i in picked))
        return PublishResult(ref=ref, detail={
            "posts": created,
            "integrations": [{"platform": i.get("identifier"), "id": i.get("id"), "name": i.get("name")}
                             for i in picked],
            "image": image, "date": date})

    # ---------- after the upload, before it goes live (studio/release.py; owner 2026-12-06) ----------
    # Postiz's public API has no PUT: an edit is POST /posts again with the post's `group` and each
    # value's `id`, which updates those rows in place (postiz-app posts.repository createOrUpdatePost).
    # DELETE /posts/{id} removes the post's whole group, every platform at once.

    def _ours(self, post: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        detail = post.get("detail") or {}
        ids = [str(x.get("postId")) for x in detail.get("posts") or [] if isinstance(x, dict) and x.get("postId")]
        if not ids:
            raise ProviderError("this post has no Postiz post id", retryable=False)
        at = post.get("slot_at")
        start, end = utc_iso(at - timedelta(days=1)), utc_iso(at + timedelta(days=1))
        found = self._call("GET", "/posts", params={"startDate": start, "endDate": end})
        rows = found.get("posts") if isinstance(found, dict) else found
        mine = [r for r in rows or [] if isinstance(r, dict) and str(r.get("id")) in ids]
        if not mine:
            raise ProviderError("Postiz no longer has this post (deleted there?)", retryable=False)
        return mine, detail

    def update(self, post: dict[str, Any], *, title: str, caption: str, platforms: list[dict[str, Any]]) -> dict[str, Any]:
        mine, detail = self._ours(post)
        late = [r for r in mine if str(r.get("state") or "QUEUE").upper() != "QUEUE"]
        if late:
            return {"changed": [], "kept": [{"platform": "postiz", "reason": f"Postiz has it as {late[0].get('state')}: change it there"}]}
        image = detail.get("image")
        if not image:
            return {"changed": [], "kept": [{"platform": "postiz", "reason": "posted before edits were kept: change it in Postiz"}]}
        idents = {str(i.get("id")): i.get("platform") for i in detail.get("integrations") or []}
        wanted = {str(p.get("platform") or "").lower(): p for p in platforms}
        req = PublishRequest(story_id=0, channel="", title=title, caption=caption, video=None, cover=None,
                             when=post["slot_at"], platforms=platforms)
        body_posts, changed = [], []
        for r in mine:
            integ = (r.get("integration") or {}).get("id")
            ident = idents.get(str(integ)) or (r.get("integration") or {}).get("providerIdentifier") or ""
            base = next((k for k, v in ALIASES.items() if ident in v), ident)
            entry = wanted.get(base) or wanted.get(ident)
            if entry is None:
                continue                       # unticked: left out, so Postiz drops it from the group
            settings = {**default_settings(ident, req), **(entry.get("settings") or {}), "__type": ident}
            text = (entry.get("settings") or {}).get("caption") or caption
            body_posts.append({"integration": {"id": integ}, "group": r.get("group"),
                               "value": [{"id": r.get("id"), "content": text, "image": image}], "settings": settings})
            changed.append({"platform": base})
        if not body_posts:
            return self.remove(post)
        self._call("POST", "/posts", json={"type": "schedule", "date": utc_iso(post["slot_at"]), "shortLink": False,
                                           "tags": [], "posts": body_posts})
        return {"changed": changed, "kept": []}

    def remove(self, post: dict[str, Any], *, platforms: list[str] | None = None) -> dict[str, Any]:
        mine, detail = self._ours(post)
        if platforms:
            raise ProviderError("Postiz takes a post off every platform at once: delete the whole post, "
                                "or untick the platform (it is left out when the post is sent again)", retryable=False)
        self._call("DELETE", f"/posts/{mine[0].get('id')}")
        return {"removed": [{"platform": (i.get("platform") or "postiz")} for i in detail.get("integrations") or []]
                or [{"platform": "postiz"}], "kept": []}
