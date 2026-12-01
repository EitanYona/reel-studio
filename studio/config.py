"""Settings (studio.yaml) and channel configs (channels/<slug>/channel.yaml)."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml

ROLES = ("llm", "tts", "render", "publish")            # roles a `pipeline:` entry may use
WORKER_ROLES = (*ROLES, "agent")                    # plus agent steps of serial `stages:` (studio/serial.py)
HANDLERS = ("outline", "script", "review", "voice", "render", "publish")
LLM_HANDLERS = ("outline", "script", "review")

_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-([^}]*))?\}")


def _expand(value: Any) -> Any:
    """Expand ${VAR} and ${VAR:-default} in every string leaf."""
    if isinstance(value, str):
        return _VAR.sub(lambda m: os.environ.get(m.group(1)) or (m.group(2) or ""), value)
    if isinstance(value, dict):
        return {k: _expand(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand(v) for v in value]
    return value


def _require(data: dict, keys: list[str], where: str) -> None:
    missing = [k for k in keys if k not in data or data[k] is None]
    if missing:
        raise ValueError(f"{where}: missing required key(s): {', '.join(missing)}")


def load_settings(path: str | Path = "studio.yaml") -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        raise ValueError(f"settings file not found: {path}")
    data = _expand(yaml.safe_load(path.read_text()) or {})
    _require(data, ["database_url", "storage", "llm", "tts"], str(path))
    channels_dir = Path(data.get("channels_dir") or "channels")
    if not channels_dir.is_absolute():
        channels_dir = path.resolve().parent / channels_dir
    data["channels_dir"] = str(channels_dir)
    templates_dir = Path(data.get("templates_dir") or "templates")
    if not templates_dir.is_absolute():
        templates_dir = path.resolve().parent / templates_dir
    data["templates_dir"] = str(templates_dir)
    data.setdefault("workers", {})
    data.setdefault("orchestrator", {})
    data.setdefault("limits", {})
    return data


def _publish_block(pub: Any, where: str) -> dict[str, Any]:
    """Normalise channel.yaml `publish:`. Slot times become 'HH:MM' (YAML reads 10:30 as 630)."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

    from studio.slots import parse_time
    pub = dict(pub or {})
    pub.setdefault("timezone", "UTC")
    try:
        ZoneInfo(str(pub["timezone"]))
    except (ZoneInfoNotFoundError, ValueError):
        raise ValueError(f"{where}: publish.timezone {pub['timezone']!r} is not a known time zone") from None
    try:
        pub["slots"] = [parse_time(t).strftime("%H:%M") for t in (pub.get("slots") or ["10:30", "14:00", "17:00"])]
    except ValueError as e:
        raise ValueError(f"{where}: publish.slots: {e}") from None
    pub["days_ahead"] = int(pub.get("days_ahead", 7))
    pub["lead_minutes"] = float(pub.get("lead_minutes", 15))
    platforms = pub.get("platforms") or []
    if not isinstance(platforms, list) or any(not isinstance(p, dict) or not p.get("platform") for p in platforms):
        raise ValueError(f"{where}: publish.platforms must be a list of {{platform: ..., account?, settings?}}")
    pub["platforms"] = platforms
    return pub


def load_channels(settings: dict[str, Any]) -> dict[str, dict[str, Any]]:
    root = Path(settings["channels_dir"])
    channels: dict[str, dict[str, Any]] = {}
    if not root.is_dir():
        raise ValueError(f"channels_dir not found: {root}")
    for file in sorted(root.glob("*/channel.yaml")):
        where = str(file)
        ch = _expand(yaml.safe_load(file.read_text()) or {})
        if ch.get("planner") == "serial":       # a story of files and episodes (studio/serial.py)
            from studio.serial import validate
            _require(ch, ["name", "topics_file", "stages", "voice", "video"], where)
            validate(ch, where)
            ch.setdefault("enabled", False)
            ch.setdefault("stories_in_flight", 1)
            ch["slug"] = file.parent.name
            ch["dir"] = file.parent
            channels[ch["slug"]] = ch
            continue
        _require(ch, ["name", "topics_file", "pipeline", "voice", "video"], where)
        if not isinstance(ch["pipeline"], list) or not ch["pipeline"]:
            raise ValueError(f"{where}: pipeline must be a non-empty list")
        seen: list[str] = []
        for i, entry in enumerate(ch["pipeline"]):
            at = f"{where}: pipeline[{i}]"
            _require(entry, ["stage", "role"], at)
            if entry["role"] not in ROLES:
                raise ValueError(f"{at} role must be one of {', '.join(ROLES)}")
            handler = entry.get("handler") or entry["stage"]
            if handler not in HANDLERS:
                raise ValueError(f"{at}: unknown handler {handler!r} (stage name or `handler:`);"
                                 f" valid: {', '.join(HANDLERS)}")
            if handler in LLM_HANDLERS:
                if not entry.get("prompt"):
                    raise ValueError(f"{at}: {handler} stages need a prompt file")
                if not (file.parent / entry["prompt"]).is_file():
                    raise ValueError(f"{at}: prompt file {entry['prompt']} not found in {file.parent}")
            if "on_fail" in entry and entry["on_fail"] not in seen:
                raise ValueError(f"{at} on_fail must name an earlier stage")
            if entry.get("lines") is not None:
                lines = entry["lines"]
                if not (isinstance(lines, list) and len(lines) == 2 and all(isinstance(n, int) for n in lines)
                        and 1 <= lines[0] <= lines[1]):
                    raise ValueError(f"{at}: lines must be [min, max]")
            if entry["stage"] in seen:
                raise ValueError(f"{at}: stage {entry['stage']!r} appears twice")
            seen.append(entry["stage"])
        ch.setdefault("enabled", False)
        ch.setdefault("stories_in_flight", 1)
        ch.setdefault("review", {}).setdefault("max_rounds", 2)
        ch["publish"] = _publish_block(ch.get("publish"), where)
        budget = ch.get("budget") or {}
        if budget.get("daily_usd") not in (None, ""):
            budget["daily_usd"] = float(budget["daily_usd"])
        ch["budget"] = budget
        ch["slug"] = file.parent.name
        ch["dir"] = file.parent
        channels[ch["slug"]] = ch
    return channels


SLUG = re.compile(r"^[a-z0-9][a-z0-9-]{0,39}$")


def new_channel(settings: dict[str, Any], slug: str, template: str, dest_root: str | Path | None = None) -> Path:
    """Copy templates/<template> to channels/<slug>. The new channel starts off."""
    import shutil
    if not SLUG.match(slug):
        raise ValueError(f"bad channel slug {slug!r}: lowercase letters, digits and '-', at most 40")
    src = Path(settings["templates_dir"]) / template
    if not (src / "channel.yaml").is_file():
        have = sorted(p.parent.name for p in Path(settings["templates_dir"]).glob("*/channel.yaml"))
        raise ValueError(f"no template {template!r}; available: {', '.join(have) or 'none'}")
    dest = Path(dest_root or settings["channels_dir"]) / slug
    if dest.exists():
        raise ValueError(f"{dest} already exists")
    shutil.copytree(src, dest, ignore=shutil.ignore_patterns("README.md"))
    load_channels({**settings, "channels_dir": str(dest.parent)})     # validate the copy
    return dest


def list_templates(settings: dict[str, Any]) -> list[str]:
    return sorted(p.parent.name for p in Path(settings["templates_dir"]).glob("*/channel.yaml"))
