"""Anonymous usage counts sent to PostHog, so we know how many studios exist and where setup or the
pipeline gets stuck. Details and the full event list: docs/telemetry.md.

- Anonymous: every event carries only a random install id (STUDIO_INSTALL_ID, made once by
  `studio init` or `./studio.sh up`), never a name, email, IP-based person profile, topic, script,
  channel name, file path, key or error message. Properties are checked against ALLOWED_PROPS:
  anything else is dropped before sending.
- Off with STUDIO_TELEMETRY=0 (or off/false/no) or DO_NOT_TRACK=1, read from the environment and
  then from .env. No key (POSTHOG_KEY empty and no DEFAULT_KEY) also means off.
- Never in the way: events go out on a background thread with a short timeout; failures are ignored.
  A process that exits waits at most FLUSH_SECONDS for events still in flight.
"""
from __future__ import annotations

import atexit
import logging
import os
import platform
import re
import threading
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

log = logging.getLogger("studio.telemetry")

# The project's public PostHog key (a "phc_" project key is write-only and safe to ship).
DEFAULT_KEY = "phc_CMsnMoF4MMWJWgQnnuSTnJskFamNF93RaPqVVBAWWPCJ"   # PostHog: Storybox org, US Cloud
DEFAULT_HOST = "https://us.i.posthog.com"
VERSION = "0.1.0"
TIMEOUT = 3.0
FLUSH_SECONDS = 2.0
OFF_VALUES = {"0", "off", "false", "no", "disabled"}
ID = re.compile(r"^[0-9a-f]{32}$")
EVENT = re.compile(r"^(\$pageview|[a-z][a-z0-9_]{1,60})$")

# Every property any event may carry. Values must be short scalars (see _clean).
ALLOWED_PROPS = {
    "page", "path", "step", "step_index", "action", "ok", "seconds", "fake", "llm", "tts", "publish",
    "stage", "role", "format", "planner", "attempt", "final", "error_type", "kind", "tag", "target",
    "area", "label", "channels", "channels_on", "formats", "videos_done", "created", "how",
    "language", "look", "platforms", "episodes", "source",
}

# Events the two web pages may send through their server's POST /api/track (anything else is refused).
PAGE_EVENTS = {
    "setup": {"$pageview", "click", "onboarding_started", "onboarding_step", "onboarding_step_failed",
              "onboarding_completed"},
    "dashboard": {"$pageview", "click"},
}


def page_event(page: str, body: Any, env_file: str | Path | None = None, fake: bool = False) -> bool:
    """One event from a page, checked: a known name for that page and only allowed properties."""
    if not isinstance(body, dict):
        return False
    event = str(body.get("event") or "")
    if event not in PAGE_EVENTS.get(page, ()):
        return False
    props = body.get("props") if isinstance(body.get("props"), dict) else {}
    return capture(event, {**props, "page": page, "fake": fake or None}, env_file=env_file)


_pending: list[threading.Thread] = []
_lock = threading.Lock()
_env_cache: dict[str, dict[str, str]] = {}


def _dotenv(env_file: str | Path | None) -> dict[str, str]:
    p = Path(env_file or ".env")
    key = str(p.resolve()) if p.exists() else str(p)
    if key not in _env_cache:
        try:
            from studio import envfile
            _env_cache[key] = envfile.read(p) if p.is_file() else {}
        except Exception:  # noqa: BLE001 - a broken .env never stops the caller
            _env_cache[key] = {}
    return _env_cache[key]


def _setting(name: str, env_file: str | Path | None = None) -> str:
    v = os.environ.get(name)
    if v is None:
        v = _dotenv(env_file).get(name, "")
    return (v or "").strip()


def enabled(env_file: str | Path | None = None) -> bool:
    if _setting("STUDIO_TELEMETRY", env_file).lower() in OFF_VALUES:
        return False
    if _setting("DO_NOT_TRACK", env_file).lower() in {"1", "true", "yes"}:
        return False
    return bool(api_key(env_file))


def api_key(env_file: str | Path | None = None) -> str:
    return _setting("POSTHOG_KEY", env_file) or DEFAULT_KEY


ID_FILE = ".studio-id"     # next to .env: the id before `init` has written .env (the setup chat)


def _id_file(env_file: str | Path | None) -> Path:
    return Path(env_file or ".env").parent / ID_FILE


def install_id(env_file: str | Path | None = None) -> str:
    v = _setting("STUDIO_INSTALL_ID", env_file).lower()
    if not ID.match(v):
        try:
            v = _id_file(env_file).read_text().strip().lower()
        except OSError:
            v = ""
    return v if ID.match(v) else ""


def ensure_id_file(env_file: str | Path | None = None) -> tuple[str, bool]:
    """An install id without touching .env (the setup chat runs before .env exists)."""
    have = install_id(env_file)
    if have:
        return have, False
    new = uuid.uuid4().hex
    try:
        _id_file(env_file).write_text(new + "\n")
    except OSError:
        return "", False
    return new, True


def ensure_install_id(env_file: str | Path) -> tuple[str, bool]:
    """The install id written into `env_file` (so the stack's containers get it), reusing the one the
    setup chat made if there is one. Returns (id, created): created means no id existed before."""
    from studio import envfile
    v = (_dotenv(env_file).get("STUDIO_INSTALL_ID") or "").strip().lower()
    if ID.match(v):
        return v, False
    have = install_id(env_file)
    new = have or uuid.uuid4().hex
    envfile.set_keys(env_file, {"STUDIO_INSTALL_ID": new}, only_missing=True)
    _env_cache.clear()
    return new, True


def _clean(props: dict[str, Any] | None) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for k, v in (props or {}).items():
        if k not in ALLOWED_PROPS:
            continue
        if isinstance(v, bool) or v is None:
            out[k] = v
        elif isinstance(v, (int, float)):
            out[k] = round(v, 2) if isinstance(v, float) else v
        elif isinstance(v, str):
            out[k] = v[:80]
        elif isinstance(v, (list, tuple)) and all(isinstance(x, str) for x in v):
            out[k] = [x[:40] for x in v][:20]
    return out


def _base() -> dict[str, Any]:
    return {
        "$process_person_profile": False,     # anonymous events: no person profile
        "$geoip_disable": True,               # no location lookup from the sender's IP
        "$lib": "reel-studio",
        "studio_version": VERSION,
        "os": platform.system().lower(),
        "arch": platform.machine().lower(),
        "python": platform.python_version(),
        "in_docker": Path("/.dockerenv").exists(),
        "llm_provider": os.environ.get("LLM_PROVIDER") or None,
        "tts_provider": os.environ.get("TTS_PROVIDER") or None,
        "publish_provider": os.environ.get("PUBLISH_PROVIDER") or None,
    }


def capture(event: str, props: dict[str, Any] | None = None, *, env_file: str | Path | None = None,
            wait: bool = False) -> bool:
    """Send one event in the background. Returns False when telemetry is off or the event is refused."""
    try:
        if not EVENT.match(event or "") or not enabled(env_file):
            return False
        distinct = install_id(env_file)
        if not distinct:
            return False
        body = {
            "api_key": api_key(env_file),
            "event": event,
            "distinct_id": distinct,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "properties": {**_base(), **_clean(props)},
        }
        url = (_setting("POSTHOG_HOST", env_file) or DEFAULT_HOST).rstrip("/") + "/i/v0/e/"
        t = threading.Thread(target=_send, args=(url, body), daemon=True)
        with _lock:
            _pending[:] = [p for p in _pending if p.is_alive()]
            _pending.append(t)
        t.start()
        if wait:
            t.join(TIMEOUT)
        return True
    except Exception:  # noqa: BLE001 - telemetry never breaks the caller
        log.debug("telemetry capture failed", exc_info=True)
        return False


def _send(url: str, body: dict[str, Any]) -> None:
    try:
        import httpx
        httpx.post(url, json=body, timeout=TIMEOUT)
    except Exception:  # noqa: BLE001
        log.debug("telemetry send failed", exc_info=True)


@atexit.register
def flush(seconds: float = FLUSH_SECONDS) -> None:
    end = time.monotonic() + seconds
    with _lock:
        threads = list(_pending)
    for t in threads:
        left = end - time.monotonic()
        if left <= 0:
            break
        t.join(left)
