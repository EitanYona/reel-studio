"""Publisher that posts nothing: for tests and dry runs."""
from __future__ import annotations

import logging
from datetime import timezone
from typing import Any

from studio.contracts import ProviderError, PublishRequest, PublishResult

log = logging.getLogger(__name__)


def utc_iso(when) -> str:
    return when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")


class FakePublisher:
    def __init__(self, conf: dict[str, Any] | None = None):
        conf = conf or {}
        self.fail_times = int(conf.get("fail_times") or 0)
        self.published: list[PublishRequest] = []

    def check(self) -> str:
        return "fake publisher (nothing is posted)"

    def publish(self, req: PublishRequest) -> PublishResult:
        if self.fail_times > 0:
            self.fail_times -= 1
            raise ProviderError("fake publisher failure (fail_times)", retryable=True)
        date = utc_iso(req.when)
        platforms = [p.get("platform") for p in req.platforms]
        log.info("fake publish story %s at %s on %s (nothing posted)", req.story_id, date, platforms)
        self.published.append(req)
        return PublishResult(ref=f"fake-{req.story_id}-{int(req.when.timestamp())}",
                             detail={"platforms": platforms, "date": date})

    # studio/release.py: a handed post changed or taken back before its time
    def update(self, post: dict[str, Any], *, title: str, caption: str, platforms: list[dict[str, Any]]) -> dict[str, Any]:
        log.info("fake update post %s: %r (nothing sent)", post.get("id"), title)
        self.updated = getattr(self, "updated", []) + [{"post": post.get("id"), "title": title, "caption": caption}]
        return {"changed": [{"platform": p.get("platform")} for p in platforms], "kept": []}

    def remove(self, post: dict[str, Any], *, platforms: list[str] | None = None) -> dict[str, Any]:
        log.info("fake remove post %s from %s (nothing sent)", post.get("id"), platforms or "every platform")
        return {"removed": [{"platform": p} for p in (platforms or ["fake"])], "kept": []}
