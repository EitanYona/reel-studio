"""Owner notifications. Three kinds of message only:

  produced  🎬 a video is made (sent as the video)
  posted    ✅ a video is posted (`uploaded` is the old name and still accepted)
  problem   ⚠️ something needs you

Best effort: a failed message is logged and never fails a job. A notifier whose bot was blocked
(Telegram 403) is dropped for the rest of the process instead of being retried forever.

`notify.events` in studio.yaml says which kinds are sent. `read_events` / `write_events` read and
change only that key (the rest of studio.yaml, comments included, stays as it is); a running
Notify picks up a change to the file without a restart.
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any

import yaml

log = logging.getLogger("studio.notify")

EVENTS = ("produced", "posted", "problem")
ALIASES = {"uploaded": "posted", "made": "produced", "ready": "produced", "needs": "problem"}
ICONS = {"produced": "🎬", "posted": "✅", "problem": "⚠️"}
SWITCHES = {"made": "produced", "posted": "posted", "problem": "problem"}   # CLI switch -> event

# A leading run of symbols/emoji (and the space after it) that the caller put on the text.
_ICON = re.compile(r"^[^\w\s\"'(\[#@]+\s*")


def canonical(event: str) -> str:
    e = str(event).strip().lower()
    return ALIASES.get(e, e)


def parse_events(raw: Any) -> list[str]:
    """notify.events as written (list or comma string; None = all) -> canonical names, in order."""
    if raw is None:
        return list(EVENTS)
    if isinstance(raw, str):
        raw = [e for e in raw.split(",") if e.strip()]
    out: list[str] = []
    for e in raw or []:
        c = canonical(e)
        if c not in EVENTS:
            raise ValueError(f"notify.events: unknown event {e!r}; valid: {', '.join(EVENTS)}")
        if c not in out:
            out.append(c)
    return out


def switches(events: list[str]) -> dict[str, bool]:
    return {k: v in events for k, v in SWITCHES.items()}


def label(event: str, text: str) -> str:
    """The text with the kind's icon in front (replacing any icon the caller used)."""
    icon = ICONS.get(canonical(event))
    if not icon:
        return text
    return f"{icon} {_ICON.sub('', text, count=1)}"


class Notify:
    def __init__(self, notifiers: list[Any], events: list[str] | None = None,
                 config_path: str | Path | None = None):
        self.notifiers = list(notifiers)
        self.events = set(parse_events(events))
        self.config_path = Path(config_path) if config_path else None
        self._mtime = self._stat()

    def _stat(self) -> float | None:
        try:
            return self.config_path.stat().st_mtime if self.config_path else None
        except OSError:
            return None

    def _refresh(self) -> None:
        m = self._stat()
        if m is None or m == self._mtime:
            return
        self._mtime = m
        try:
            self.events = set(read_events(self.config_path))
        except (OSError, ValueError, yaml.YAMLError) as exc:
            log.warning("notify: keeping the old events, %s is unreadable: %s", self.config_path, exc)

    def __call__(self, event: str, text: str, video: Path | None = None) -> None:
        self._refresh()
        event = canonical(event)
        if event not in self.events:
            return
        text = label(event, text)
        for n in list(self.notifiers):
            try:
                n.send(text=text, video=video if event == "produced" else None)
            except Exception as exc:  # noqa: BLE001 - never let a message break the pipeline
                if getattr(exc, "blocked", False):
                    log.warning("notify: %s was blocked by the user; no more messages through it until "
                                "it is linked again (./studio.sh notify telegram link --start)",
                                type(n).__name__)
                    self.notifiers.remove(n)
                    continue
                log.warning("notify %s via %s failed: %s", event, type(n).__name__, exc)


def make_notify(settings: dict[str, Any]) -> Notify:
    from studio.providers import make_notifiers
    conf = settings.get("notify") or {}
    return Notify(make_notifiers(settings), parse_events(conf.get("events")),
                  config_path=os.environ.get("STUDIO_CONFIG") or None)


# ---------- notify.events in studio.yaml ----------
def read_events(path: str | Path) -> list[str]:
    p = Path(path)
    data = yaml.safe_load(p.read_text()) if p.is_file() else None
    conf = (data or {}).get("notify") or {}
    return parse_events(conf.get("events"))


_TOP = re.compile(r"^notify\s*:\s*(#.*)?$")
_EVENTS_LINE = re.compile(r"^(\s+)events\s*:(.*)$")


def render_events(text: str, events: list[str]) -> str:
    """studio.yaml text with notify.events set to `events`; every other line is kept as it is."""
    events = parse_events(events)
    value = "[" + ", ".join(events) + "]"
    lines = text.splitlines()
    top = next((i for i, ln in enumerate(lines) if _TOP.match(ln)), None)
    if top is None:
        sep = [""] if lines and lines[-1].strip() else []
        lines += sep + ["notify:", f"  events: {value}"]
    else:
        end = top + 1                       # the block: indented, blank or comment lines
        while end < len(lines) and (not lines[end].strip() or lines[end][:1] in (" ", "\t")
                                    or lines[end].lstrip().startswith("#")):
            end += 1
        children = [ln for ln in lines[top + 1:end] if ln.strip() and not ln.lstrip().startswith("#")]
        indent = re.match(r"^(\s*)", children[0]).group(1) if children else "  "
        idx = next((i for i in range(top + 1, end)
                    if (m := _EVENTS_LINE.match(lines[i])) and m.group(1) == indent), None)
        if idx is None:
            lines.insert(top + 1, f"{indent}events: {value}")
        else:
            rest = _EVENTS_LINE.match(lines[idx]).group(2)
            comment = ""
            if "#" in rest and not rest.strip().startswith("#"):
                comment = "  " + rest[rest.index("#"):].strip()
            lines[idx] = f"{indent}events: {value}{comment}"
            j = idx + 1                     # drop a block-style list under it ("  - produced")
            while j < len(lines) and re.match(rf"^{re.escape(indent)}\s*-\s", lines[j]):
                j += 1
            del lines[idx + 1:j]
    out = "\n".join(lines) + "\n"
    got = ((yaml.safe_load(out) or {}).get("notify") or {}).get("events")
    if parse_events(got) != events:
        raise ValueError("could not set notify.events in studio.yaml safely; set it by hand: "
                         f"notify: events: {value}")
    return out


def write_events(path: str | Path, events: list[str]) -> bool:
    """Set notify.events in the file. Written in place (same inode), so a stack that mounts the
    file read-only sees the change. Returns True when the file changed."""
    p = Path(path)
    text = p.read_text() if p.is_file() else ""
    new = render_events(text, events)
    if new == text:
        return False
    with open(p, "r+" if p.is_file() else "w") as f:
        f.seek(0)
        f.write(new)
        f.truncate()
    return True
