"""Heartbeat for Docker healthchecks: a background thread checks the database every few
seconds and touches a file; `studio health` passes while the file is fresh.

A long job (a 10-minute render) does not make the worker unhealthy: the thread keeps beating
as long as the process lives and the database answers."""
from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any

log = logging.getLogger("studio.health")

HEARTBEAT = Path(os.environ.get("STUDIO_HEARTBEAT", "/tmp/studio-heartbeat"))
EVERY = 15.0
MAX_AGE = 90.0


def beat_once(settings: dict[str, Any]) -> None:
    from studio import db
    with db.connect(settings) as conn:
        conn.execute("select 1")
    HEARTBEAT.parent.mkdir(parents=True, exist_ok=True)
    HEARTBEAT.write_text(str(time.time()))


def start(settings: dict[str, Any]) -> threading.Thread:
    def loop() -> None:
        while True:
            try:
                beat_once(settings)
            except Exception as exc:  # noqa: BLE001 - a stale file is the signal
                log.warning("heartbeat: database check failed: %s", exc)
            time.sleep(EVERY)
    t = threading.Thread(target=loop, name="heartbeat", daemon=True)
    t.start()
    return t


def check(max_age: float = MAX_AGE) -> tuple[bool, str]:
    try:
        age = time.time() - float(HEARTBEAT.read_text())
    except (OSError, ValueError):
        return False, f"no heartbeat at {HEARTBEAT}"
    if age > max_age:
        return False, f"heartbeat {age:.0f}s old (max {max_age:.0f}s)"
    return True, f"heartbeat {age:.0f}s old"
