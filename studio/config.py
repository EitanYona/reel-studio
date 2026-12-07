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
    data["config_path"] = str(path.resolve())
    # STUDIO_CHANNELS_DIR: ./studio.sh mounts a writable channels/ there for commands that write to
    # it, because the stack's own /app/channels is read-only.
    channels_dir = Path(os.environ.get("STUDIO_CHANNELS_DIR") or data.get("channels_dir") or "channels")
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
    if pub.get("days") is not None:
        pub["days"] = check_days(pub["days"], f"{where}: publish.days")
    if pub.get("auto") is not None and not isinstance(pub["auto"], bool):
        raise ValueError(f"{where}: publish.auto must be true or false")
    pub["days_ahead"] = int(pub.get("days_ahead", 7))
    pub["lead_minutes"] = float(pub.get("lead_minutes", 15))
    platforms = pub.get("platforms") or []
    if not isinstance(platforms, list) or any(not isinstance(p, dict) or not p.get("platform") for p in platforms):
        raise ValueError(f"{where}: publish.platforms must be a list of {{platform: ..., account?, settings?}}")
    pub["platforms"] = platforms
    return pub


DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")    # publish.days (absent = every day)


def check_days(value: Any, where: str = "publish.days") -> list[str]:
    """publish.days: a list of mon..sun (any case, or a comma string), in week order, no repeats."""
    if isinstance(value, str):
        value = [v for v in value.replace(" ", ",").split(",") if v]
    if not isinstance(value, list) or not value:
        raise ValueError(f"{where} must be a list of days: {', '.join(DAYS)}")
    names = [str(v).strip().lower()[:3] for v in value]
    bad = [str(v) for v, n in zip(value, names) if n not in DAYS]
    if bad:
        raise ValueError(f"{where}: unknown day(s) {', '.join(bad)}; use {', '.join(DAYS)}")
    return [d for d in DAYS if d in names]


def _check_website(value: Any, where: str) -> None:
    """website: {url, brief, promote} (written by `channel website`)."""
    if value is None:
        return
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be a mapping (url, brief, promote)")
    unknown = sorted(set(value) - {"url", "brief", "promote"})
    if unknown:
        raise ValueError(f"{where}: unknown key(s) {', '.join(unknown)}; allowed: url, brief, promote")
    url = value.get("url")
    if not isinstance(url, str) or not re.match(r"^https?://\S+$", url):
        raise ValueError(f"{where}.url must be an http(s) address")
    brief = value.get("brief")
    if brief is not None and (not isinstance(brief, str) or Path(brief).is_absolute() or ".." in Path(brief).parts):
        raise ValueError(f"{where}.brief must be a file inside the channel folder, e.g. website.md")
    if value.get("promote") is not None and not isinstance(value["promote"], bool):
        raise ValueError(f"{where}.promote must be true or false")


FORMATS = ("shorts", "long")             # keys of a channel's `formats:` block
# What each format kind looks like unless its block says otherwise.
FORMAT_VIDEO = {"shorts": {"width": 1080, "height": 1920, "fps": 30, "max_seconds": 55},
                "long": {"width": 1920, "height": 1080, "fps": 24, "max_seconds": 600}}
FORMAT_LINES = {"shorts": [4, 7], "long": [35, 60]}      # script lines when a stage sets none
FORMAT_KEYS = ("video", "publish", "pipeline", "voice", "budget", "review", "stories_in_flight",
               "per_day", "per_week", "captions", "telling")    # what a format block may set
_MERGED = ("video", "publish", "voice", "budget", "review")   # dict keys merged over the top level


def _captions(value: Any, where: str) -> bool:
    """captions: true|false (owner 2026-12-02: every video has captions unless switched off)."""
    if value is None:
        return True
    if not isinstance(value, bool):
        raise ValueError(f"{where} must be true or false, not {value!r}")
    return value


def _limit(value: Any, where: str) -> int | None:
    """per_day / per_week / max_per_day / max_per_week: unset, or a whole number >= 1."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{where} must be a whole number of at least 1")
    return value


def _check_skill_entry(entry: dict[str, Any], handler: str, at: str, folder: Path) -> None:
    """`{stage: render, role: agent, skill: skill}`: the folder holds a SKILL.md, the job runs on
    agent workers; optional model (default sonnet) and timeout_minutes (default 60)."""
    skill = entry["skill"]
    if handler != "render":
        raise ValueError(f"{at}: skill: is only for the render stage")
    if entry["role"] != "agent":
        raise ValueError(f"{at}: a render stage with skill: needs role: agent (it runs on agent workers)")
    if not isinstance(skill, str) or not skill or Path(skill).is_absolute() or ".." in Path(skill).parts:
        raise ValueError(f"{at}: skill must be a folder inside the channel folder, e.g. skill")
    if not (folder / skill / "SKILL.md").is_file():
        raise ValueError(f"{at}: no SKILL.md in {folder / skill}; add the skill again with"
                         f" ./studio.sh channel create {folder.name} ... --skill <folder-or-url> --update")
    minutes = entry.get("timeout_minutes", 60)
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)) or minutes <= 0:
        raise ValueError(f"{at}: timeout_minutes must be a positive number")
    if entry.get("model") is not None and not isinstance(entry["model"], str):
        raise ValueError(f"{at}: model must be text, e.g. sonnet or opus")


def _check_pipeline(ch: dict[str, Any], where: str, folder: Path) -> None:
    """Validate and fill defaults of a pipeline channel (or one format view of it)."""
    _require(ch, ["name", "topics_file", "pipeline", "voice", "video"], where)
    if not isinstance(ch["pipeline"], list) or not ch["pipeline"]:
        raise ValueError(f"{where}: pipeline must be a non-empty list")
    seen: list[str] = []
    for i, entry in enumerate(ch["pipeline"]):
        at = f"{where}: pipeline[{i}]"
        _require(entry, ["stage", "role"], at)
        handler = entry.get("handler") or entry["stage"]
        if entry.get("skill") is not None:     # a render made by the channel's own Claude Code skill
            _check_skill_entry(entry, handler, at, folder)
        elif entry["role"] not in ROLES:
            raise ValueError(f"{at} role must be one of {', '.join(ROLES)}"
                             + (" (role agent is for a render stage with skill:)" if entry["role"] == "agent" else ""))
        if handler not in HANDLERS:
            raise ValueError(f"{at}: unknown handler {handler!r} (stage name or `handler:`);"
                             f" valid: {', '.join(HANDLERS)}")
        if handler in LLM_HANDLERS:
            if not entry.get("prompt"):
                raise ValueError(f"{at}: {handler} stages need a prompt file")
            if not (folder / entry["prompt"]).is_file():
                raise ValueError(f"{at}: prompt file {entry['prompt']} not found in {folder}")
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


def _format_block(top: dict[str, Any], fmt: str, block: Any, where: str, folder: Path) -> dict[str, Any]:
    """One `formats.<fmt>` block, normalised: its own keys plus the effective video, publish and
    pipeline. Validated as the view a story of this format runs with."""
    from studio.looks import resolve
    if not isinstance(block, dict):
        raise ValueError(f"{where} must be a mapping")
    unknown = sorted(set(block) - set(FORMAT_KEYS))
    if unknown:
        raise ValueError(f"{where}: unknown key(s) {', '.join(unknown)}; allowed: {', '.join(FORMAT_KEYS)}")
    view = {k: v for k, v in top.items() if k != "formats"}
    for key, value in block.items():
        if key in _MERGED:
            view[key] = {**(top.get(key) or {}), **(value or {})}
        else:
            view[key] = value
    # geometry: top-level video < the kind's defaults < the block's own video
    view["video"] = resolve({**(top.get("video") or {}), **FORMAT_VIDEO[fmt], **(block.get("video") or {})},
                            top.get("look"))
    if isinstance(view.get("pipeline"), list):
        view["pipeline"] = [dict(e, lines=list(FORMAT_LINES[fmt]))
                            if isinstance(e, dict) and (e.get("handler") or e.get("stage")) == "script"
                            and e.get("lines") is None else e for e in view["pipeline"]]
    _check_pipeline(view, where, folder)
    _check_telling(block.get("telling"), f"{where}.telling")
    out = {k: view[k] for k in block if k in view}
    if "captions" in block:
        out["captions"] = _captions(block["captions"], f"{where}.captions")
    out.update(video=view["video"], publish=view["publish"], pipeline=view["pipeline"],
               per_day=_limit(block.get("per_day"), f"{where}.per_day"),
               per_week=_limit(block.get("per_week"), f"{where}.per_week"))
    return out


def _slot_overlap(formats: dict[str, dict[str, Any]], where: str) -> None:
    """posts has unique (channel, slot_at): two formats may not post at the same moment.
    Compared in UTC on a winter and a summer day, so different time zones are covered too."""
    from datetime import date, datetime
    from zoneinfo import ZoneInfo

    from studio.slots import parse_time
    taken: dict[tuple[int, str], str] = {}
    year = date.today().year
    for fmt, block in formats.items():
        pub = block["publish"]
        for day in (date(year, 1, 15), date(year, 7, 15)):
            for t in pub["slots"]:
                utc = datetime.combine(day, parse_time(t), tzinfo=ZoneInfo(pub["timezone"])).astimezone(
                    ZoneInfo("UTC"))
                key = (day.month, utc.strftime("%H:%M"))
                if key in taken and taken[key] != fmt:
                    raise ValueError(f"{where}: formats {taken[key]} and {fmt} both post at {t}"
                                     f" ({pub['timezone']}); give each format its own publish.slots")
                taken[key] = fmt


SERIES_EPISODES = (2, 60)       # series.episodes: episodes per season (per premise without a bible)


def _check_telling(value: Any, where: str) -> None:
    """telling: how the videos are told (studio/voices.py TELLINGS: narrator, dialogue, both)."""
    from studio.voices import TELLINGS
    if value is not None and value not in TELLINGS:
        raise ValueError(f"{where} must be one of {', '.join(TELLINGS)}")


def _check_series(series: Any, where: str) -> None:
    """series: {episodes, bible, telling}. bible: true makes the channel season by season from approved
    season bibles (studio/bible.py); a channel without it plans each premise as before. telling: how
    the series is told (studio/voices.py TELLINGS: narrator, the default; dialogue; both)."""
    if series is None:
        return
    if not isinstance(series, dict):
        raise ValueError(f"{where}: series must be a mapping (episodes, bible, telling)")
    n = series.get("episodes")
    if n is not None and (isinstance(n, bool) or not isinstance(n, int)
                          or not SERIES_EPISODES[0] <= n <= SERIES_EPISODES[1]):
        raise ValueError(f"{where}: series.episodes must be a whole number from "
                         f"{SERIES_EPISODES[0]} to {SERIES_EPISODES[1]}")
    if "bible" in series and not isinstance(series["bible"], bool):
        raise ValueError(f"{where}: series.bible must be true or false")
    if "telling" in series:
        from studio.voices import TELLINGS
        if series["telling"] not in TELLINGS:
            raise ValueError(f"{where}: series.telling must be one of {', '.join(TELLINGS)}")


def load_channel(file: Path) -> dict[str, Any]:
    """Load and validate one channels/<slug>/channel.yaml. Raises ValueError."""
    from studio.looks import resolve
    file = Path(file)
    where = str(file)
    try:
        ch = _expand(yaml.safe_load(file.read_text()) or {})
    except yaml.YAMLError as e:
        raise ValueError(f"{where}: not valid YAML: {e}") from None
    if not isinstance(ch, dict):
        raise ValueError(f"{where}: must be a mapping of keys")
    _check_telling(ch.get("telling"), f"{where}: telling")
    from studio.ending import check as _check_ending
    if ch.get("ending") is not None:
        ch["ending"] = _check_ending(ch["ending"], f"{where}: ending")
    _check_website(ch.get("website"), f"{where}: website")
    if ch.get("planner") == "serial":       # a story of files and episodes (studio/serial.py)
        from studio.serial import validate
        if ch.get("formats"):
            raise ValueError(f"{where}: formats: is not supported with planner: serial")
        _require(ch, ["name", "topics_file", "stages", "voice", "video"], where)
        validate(ch, where)
        ch["captions"] = _captions(ch.get("captions"), f"{where}: captions")
        ch.setdefault("enabled", False)
        ch.setdefault("stories_in_flight", 1)
        ch["formats"] = {}
        ch["slug"] = file.parent.name
        ch["dir"] = file.parent
        return ch
    for key in ("niche", "audience", "idea"):
        if ch.get(key) is not None and not isinstance(ch[key], str):
            raise ValueError(f"{where}: {key} must be text")
    _check_series(ch.get("series"), where)
    ch["captions"] = _captions(ch.get("captions"), f"{where}: captions")
    raw_formats = ch.get("formats") or {}
    if not isinstance(raw_formats, dict):
        raise ValueError(f"{where}: formats must be a mapping of {', '.join(FORMATS)}")
    if not raw_formats:                     # one pipeline for the whole channel, as before
        if ch.get("video") is not None and ch.get("look"):
            ch["video"] = resolve(ch["video"], ch["look"])
        _check_pipeline(ch, where, file.parent)
        ch["max_per_day"] = _limit(ch.get("max_per_day"), f"{where}: max_per_day")
        ch["max_per_week"] = _limit(ch.get("max_per_week"), f"{where}: max_per_week")
        if ch["max_per_day"] is None:
            del ch["max_per_day"]
        if ch["max_per_week"] is None:
            del ch["max_per_week"]
        ch["formats"] = {}
    else:
        unknown = sorted(set(raw_formats) - set(FORMATS))
        if unknown:
            raise ValueError(f"{where}: unknown format(s) {', '.join(unknown)}; use {', '.join(FORMATS)}")
        for key in ("max_per_day", "max_per_week"):
            if ch.get(key) is not None:
                raise ValueError(f"{where}: {key} is for channels without formats;"
                                 f" use formats.<format>.per_day / per_week")
        _require(ch, ["name", "topics_file"], where)
        formats = {fmt: _format_block(ch, fmt, block, f"{where}: formats.{fmt}", file.parent)
                   for fmt, block in raw_formats.items()}
        _slot_overlap(formats, where)
        # the top level keeps what every format shares, normalised the same way
        ch.setdefault("enabled", False)
        ch.setdefault("stories_in_flight", 1)
        ch.setdefault("review", {}).setdefault("max_rounds", 2)
        ch["publish"] = _publish_block(ch.get("publish"), where)
        ch["video"] = resolve(ch.get("video") or {}, ch.get("look"))
        budget = ch.get("budget") or {}
        if budget.get("daily_usd") not in (None, ""):
            budget["daily_usd"] = float(budget["daily_usd"])
        ch["budget"] = budget
        ch["formats"] = formats
    ch["slug"] = file.parent.name
    ch["dir"] = file.parent
    return ch


def load_channels(settings: dict[str, Any]) -> dict[str, dict[str, Any]]:
    root = Path(settings["channels_dir"])
    if not root.is_dir():
        raise ValueError(f"channels_dir not found: {root}")
    channels: dict[str, dict[str, Any]] = {}
    for file in sorted(root.glob("*/channel.yaml")):
        ch = load_channel(file)
        channels[ch["slug"]] = ch
    return channels


def live_limits(settings: dict[str, Any] | None) -> dict[str, Any]:
    """`limits:` as the settings file has it now, so a changed limit needs no restart."""
    path = (settings or {}).get("config_path")
    if path:
        try:
            return _expand(yaml.safe_load(Path(path).read_text()) or {}).get("limits") or {}
        except (OSError, ValueError, yaml.YAMLError):
            pass
    return (settings or {}).get("limits") or {}


def reload_channels(settings: dict[str, Any], last: dict[str, dict[str, Any]],
                    logger: Any = None) -> dict[str, dict[str, Any]]:
    """Channels as they are on disk now, for long-running loops (edits need no restart).
    A channel whose file fails to load keeps its last good config, and the error is logged;
    a channel whose folder is gone is dropped."""
    import logging
    log = logger or logging.getLogger("studio.config")
    root = Path(settings["channels_dir"])
    if not root.is_dir():
        log.error("channels_dir %s not found; keeping the last good channel config", root)
        return last
    channels: dict[str, dict[str, Any]] = {}
    for file in sorted(root.glob("*/channel.yaml")):
        slug = file.parent.name
        try:
            channels[slug] = load_channel(file)
        except Exception as exc:  # noqa: BLE001 - a broken edit must not stop the studio
            if slug in last:
                log.error("%s; keeping the last good config of %s", exc, slug)
                channels[slug] = last[slug]
            else:
                log.error("%s; channel %s skipped until fixed", exc, slug)
    return channels


def channel_view(channel: dict[str, Any], fmt: str | None) -> dict[str, Any]:
    """The config a story of format `fmt` runs with: the channel with the format block over it.
    fmt None -> the channel unchanged. Raises ValueError for a format the channel lacks."""
    if fmt is None:
        return channel
    formats = channel.get("formats") or {}
    if fmt not in formats:
        have = ", ".join(formats) or "none"
        raise ValueError(f"channel {channel.get('slug')}: no format {fmt!r} (has: {have})")
    view = {k: v for k, v in channel.items() if k != "formats"}
    view.update(formats[fmt])
    view["format"] = fmt
    view["formats"] = {}
    return view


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
    load_channel(dest / "channel.yaml")      # validate the copy
    return dest


def list_templates(settings: dict[str, Any]) -> list[str]:
    return sorted(p.parent.name for p in Path(settings["templates_dir"]).glob("*/channel.yaml"))
