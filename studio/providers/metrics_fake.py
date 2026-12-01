"""Metrics source with made-up, repeatable numbers: for tests and the local demo."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from studio.contracts import Metrics, PublishedPost

# share of the final (7d) numbers a post has at each checkpoint
SCALE = {"1h": 0.1, "24h": 0.6, "72h": 0.9, "7d": 1.0}
COUNTS = ("views", "likes", "comments", "shares", "saves", "follower_delta")


class FakeMetrics:
    def __init__(self, conf: dict[str, Any] | None = None):
        conf = conf or {}
        self.by_story = {int(k): dict(v or {}) for k, v in (conf.get("by_story") or {}).items()}
        self.now: datetime | None = None   # set by the metrics task; else the clock

    def check(self) -> str:
        return "fake metrics (made-up numbers)"

    def _base(self, story_id: int, i: int) -> dict[str, Any]:
        views = 500 + (story_id * 7919 + i * 131) % 5000
        return {"views": views, "likes": views // 20, "comments": views // 200, "shares": views // 100,
                "saves": views // 150, "follower_delta": views // 500,
                "avg_watch_seconds": 8.0 + (story_id % 10), "retention": 0.4 + (story_id % 5) / 20}

    def fetch_metrics(self, post: PublishedPost) -> list[Metrics]:
        from studio.metrics import checkpoint_at
        now = self.now or datetime.now(timezone.utc)
        scale = SCALE.get(checkpoint_at(post.slot_at, now) or "7d", 1.0)
        out = []
        for i, platform in enumerate(post.platforms or ["youtube"]):
            final = {**self._base(post.story_id, i), **self.by_story.get(post.story_id, {})}
            nums = {k: (int(round(final[k] * scale)) if k in COUNTS and final.get(k) is not None else final.get(k))
                    for k in (*COUNTS, "avg_watch_seconds", "retention")}
            out.append(Metrics(platform=platform, fetched_at=now, raw={"fake": True, "scale": scale}, **nums))
        return out
