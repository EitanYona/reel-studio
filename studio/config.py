"""Settings (studio.yaml) and channel configs (channels/<slug>/channel.yaml)."""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml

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
            _require(entry, ["stage", "role"], f"{where}: pipeline[{i}]")
            if entry["role"] not in ("llm", "tts", "render"):
                raise ValueError(f"{where}: pipeline[{i}] role must be llm, tts or render")
            if "on_fail" in entry and entry["on_fail"] not in seen:
                raise ValueError(f"{where}: pipeline[{i}] on_fail must name an earlier stage")
            seen.append(entry["stage"])
        ch.setdefault("enabled", False)
        ch.setdefault("stories_in_flight", 1)
        ch.setdefault("review", {}).setdefault("max_rounds", 2)
        ch["slug"] = file.parent.name
        ch["dir"] = file.parent
        channels[ch["slug"]] = ch
    return channels
