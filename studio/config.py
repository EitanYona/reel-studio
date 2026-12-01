"""Settings (studio.yaml) and channel configs (channels/<slug>/channel.yaml)."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml

ROLES = ("llm", "tts", "render", "publish")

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
        _require(ch, ["name", "topics_file", "pipeline", "voice", "video"], where)
        if not isinstance(ch["pipeline"], list) or not ch["pipeline"]:
            raise ValueError(f"{where}: pipeline must be a non-empty list")
        seen: list[str] = []
        for i, entry in enumerate(ch["pipeline"]):
            _require(entry, ["stage", "role"], f"{where}: pipeline[{i}]")
            if entry["role"] not in ROLES:
                raise ValueError(f"{where}: pipeline[{i}] role must be one of {', '.join(ROLES)}")
            if "on_fail" in entry and entry["on_fail"] not in seen:
                raise ValueError(f"{where}: pipeline[{i}] on_fail must name an earlier stage")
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
