"""Owner notifications: episode produced (with the video), uploaded, production problem.

Best effort: a failed message is logged and never fails a job.
"""
from __future__ import annotations

import logging
from pathlib import Path
from typing import Any

log = logging.getLogger("studio.notify")

EVENTS = ("produced", "uploaded", "problem", "learned")


class Notify:
    def __init__(self, notifiers: list[Any], events: list[str] | None = None):
        self.notifiers = notifiers
        self.events = set(events or EVENTS)

    def __call__(self, event: str, text: str, video: Path | None = None) -> None:
        if event not in self.events:
            return
        for n in self.notifiers:
            try:
                n.send(text=text, video=video)
            except Exception as exc:  # noqa: BLE001 - never let a message break the pipeline
                log.warning("notify %s via %s failed: %s", event, type(n).__name__, exc)


def make_notify(settings: dict[str, Any]) -> Notify:
    from studio.providers import make_notifiers
    conf = settings.get("notify") or {}
    events = conf.get("events") or list(EVENTS)
    if isinstance(events, str):
        events = [e.strip() for e in events.split(",") if e.strip()]
    return Notify(make_notifiers(settings), events)
