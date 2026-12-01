"""Make a channel from a few answers (niche, audience, formats, look) instead of editing YAML.

The channel.yaml is generated; the prompts come from templates/niche/prompts/<format>/. Running it
again with the same answers changes nothing, so a setup script can call it every time."""
from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

import yaml

from studio.config import FORMATS, SLUG, load_channel
from studio.looks import LOOKS

TEMPLATE = "niche"
PLATFORMS = {"shorts": ["youtube", "tiktok", "instagram"], "long": ["youtube"]}
LINES = {"shorts": [4, 7], "long": [35, 60]}
LONG_SLOT = "16:30"
VOICE = {"name": "af_heart", "speed": 1.0}


def _hhmm(minutes: int) -> str:
    minutes %= 24 * 60
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def derive_slots(per_day: int, offset_minutes: int = 0) -> list[str]:
    """per_day posting times spread over the day: 1 -> 12:00, 3 -> 10:00 14:00 18:00,
    more than 3 -> evenly from 09:00 to 21:00."""
    if per_day <= 1:
        return [_hhmm(12 * 60 + offset_minutes)]
    first, last = (10 * 60, 18 * 60) if per_day <= 3 else (9 * 60, 21 * 60)
    step = (last - first) / (per_day - 1)
    return [_hhmm(round(first + i * step) + offset_minutes) for i in range(per_day)]


def _count(spec: dict[str, Any], key: str, where: str) -> int | None:
    value = spec.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{where}.{key} must be a whole number of at least 1")
    return value


def _format_block(fmt: str, spec: dict[str, Any], taken: set[str]) -> dict[str, Any]:
    where = f"formats.{fmt}"
    if not isinstance(spec, dict):
        raise ValueError(f"{where} must be a mapping")
    unknown = sorted(set(spec) - {"per_day", "per_week", "platforms", "slots"})
    if unknown:
        raise ValueError(f"{where}: unknown key(s) {', '.join(unknown)}")
    per_day, per_week = _count(spec, "per_day", where), _count(spec, "per_week", where)
    if spec.get("slots"):
        slots = [str(s) for s in spec["slots"]]
    elif fmt == "long" and not per_day:
        slots = [LONG_SLOT]
    else:
        slots = derive_slots(per_day or 1, 30 if fmt == "long" else 0)
    if not spec.get("slots"):          # derived times never land on another format's slot
        moved = []
        for t in slots:
            h, m = (int(p) for p in t.split(":"))
            minutes = h * 60 + m
            while _hhmm(minutes) in taken or _hhmm(minutes) in moved:
                minutes += 15
            moved.append(_hhmm(minutes))
        slots = moved
    taken.update(slots)
    platforms = spec.get("platforms") or PLATFORMS[fmt]
    if not isinstance(platforms, list) or not all(isinstance(p, str) and p for p in platforms):
        raise ValueError(f"{where}.platforms must be a list of platform names")
    block: dict[str, Any] = {}
    if per_day:
        block["per_day"] = per_day
    if per_week:
        block["per_week"] = per_week
    block["publish"] = {"slots": slots, "platforms": [{"platform": p} for p in platforms]}
    block["pipeline"] = [
        {"stage": "script", "role": "llm", "prompt": f"prompts/{fmt}/writer.md", "model": "write",
         "lines": list(LINES[fmt])},
        {"stage": "review", "role": "llm", "prompt": f"prompts/{fmt}/reviewer.md", "model": "check",
         "on_fail": "script"},
        {"stage": "voice", "role": "tts"},
        {"stage": "render", "role": "render"},
        {"stage": "publish", "role": "publish"},
    ]
    return block


def render_yaml(slug: str, *, niche: str, audience: str, formats: dict[str, Any], look: str = "midnight",
                name: str | None = None, language: str = "en", timezone: str = "UTC",
                voice: str | None = None) -> str:
    """The channel.yaml text for these answers (deterministic, so re-runs can be compared)."""
    if not isinstance(niche, str) or not niche.strip():
        raise ValueError("niche is required: what the channel is about")
    if not isinstance(audience, str) or not audience.strip():
        raise ValueError("audience is required: who the channel is for")
    if look not in LOOKS:
        raise ValueError(f"unknown look {look!r}; available: {', '.join(LOOKS)}")
    if not formats or not isinstance(formats, dict):
        raise ValueError(f"pick at least one format: {', '.join(FORMATS)}")
    unknown = sorted(set(formats) - set(FORMATS))
    if unknown:
        raise ValueError(f"unknown format(s) {', '.join(unknown)}; use {', '.join(FORMATS)}")
    taken: set[str] = set()
    for fmt in formats:                    # explicit slots first, so derived ones avoid them
        taken.update(str(s) for s in (formats[fmt] or {}).get("slots") or [])
    blocks = {fmt: _format_block(fmt, formats[fmt] or {}, taken)
              for fmt in FORMATS if fmt in formats}
    data = {
        "name": name or slug.replace("-", " ").title(),
        "language": language,
        "enabled": False,
        "niche": niche.strip(),
        "audience": audience.strip(),
        "look": look,
        "topics_file": "topics.txt",
        "stories_in_flight": 1,
        "voice": {**VOICE, "name": voice} if voice else dict(VOICE),
        "budget": {"daily_usd": 4},
        "publish": {"timezone": timezone, "days_ahead": 7},
        "review": {"max_rounds": 2},
        "formats": blocks,
        "daily": dict(DEFAULT_DAILY),
    }
    head = (f"# Made by `studio channel create {slug}`. Edit freely; running the command again with\n"
            "# other answers needs --update (it rewrites this file). See docs/configuration.md.\n")
    return head + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)


DEFAULT_DAILY = {"at": "06:00", "learn": True, "topics_refill": {"below": 10, "to": 30}}
_DAILY_LINE = re.compile(r"^daily:")


def _daily_text(text: str) -> str | None:
    """The top-level `daily:` block of a channel.yaml, as text (None when absent)."""
    lines, out, inside = text.splitlines(), [], False
    for line in lines:
        if _DAILY_LINE.match(line):
            inside = True
        elif inside and line and not line[0].isspace() and not line.startswith("#"):
            break
        if inside:
            out.append(line)
    while out and not out[-1].strip():
        out.pop()
    return "\n".join(out) + "\n" if out else None


def replace_daily(text: str, block: str | None) -> str:
    """channel.yaml text with its top-level `daily:` block replaced by `block` (None removes it).
    Other lines and comments stay as they are."""
    out, inside = [], False
    for line in text.splitlines():
        top = bool(line) and not line[0].isspace()
        if top and _DAILY_LINE.match(line):
            inside = True
            continue
        if inside:
            if top and not line.startswith("#"):
                inside = False
            else:                  # indented, blank or comment lines belong to the block
                continue
        out.append(line)
    body = "\n".join(out).rstrip("\n") + "\n"
    if block:
        body += block if block.endswith("\n") else block + "\n"
    return body


def daily_block(daily: dict[str, Any] | None) -> str | None:
    if not daily:
        return None
    return yaml.safe_dump({"daily": daily}, sort_keys=False, allow_unicode=True, width=100)


def create_channel(settings: dict[str, Any], slug: str, *, niche: str, audience: str,
                   formats: dict[str, Any], look: str = "midnight", name: str | None = None,
                   language: str = "en", timezone: str = "UTC", voice: str | None = None,
                   dest_root: str | Path | None = None, update: bool = False) -> Path:
    """Write channels/<slug>/ (channel.yaml, prompts, empty topics.txt). Returns the folder.

    Same answers as the existing channel.yaml: no-op. Different answers: ValueError unless
    update=True, which rewrites channel.yaml (and adds prompt files a new format needs; existing
    prompts and topics are kept). The result is loaded to validate it. Raises ValueError."""
    if not SLUG.match(slug):
        raise ValueError(f"bad channel slug {slug!r}: lowercase letters, digits and '-', at most 40")
    text = render_yaml(slug, niche=niche, audience=audience, formats=formats, look=look, name=name,
                       language=language, timezone=timezone, voice=voice)
    src = Path(settings["templates_dir"]) / TEMPLATE / "prompts"
    if not src.is_dir():
        raise ValueError(f"template prompts not found: {src}")
    dest = Path(dest_root or settings["channels_dir"]) / slug
    file = dest / "channel.yaml"
    old = file.read_text() if file.exists() else None
    if old is not None:                    # the daily tasks are set with `channel daily`: keep them
        text = replace_daily(text, _daily_text(old))
    if old == text:
        return dest
    if old is not None and not update:
        raise ValueError(f"{file} exists with other settings; use --update to rewrite it")
    if dest.exists() and old is None and any(dest.iterdir()):
        raise ValueError(f"{dest} exists but has no channel.yaml; move it away first")
    created = not dest.exists()
    added: list[Path] = []
    try:
        for fmt in formats:
            for prompt in sorted((src / fmt).glob("*.md")):
                target = dest / "prompts" / fmt / prompt.name
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy(prompt, target)
                    added.append(target)
        topics = dest / "topics.txt"
        if not topics.exists():
            topics.write_text("")             # `studio topics add|generate` fills it
            added.append(topics)
        file.write_text(text)
        load_channel(file)
    except Exception:
        if created:
            shutil.rmtree(dest, ignore_errors=True)
        else:                              # put back what was there
            if old is None:
                file.unlink(missing_ok=True)
            else:
                file.write_text(old)
            for p in added:
                p.unlink(missing_ok=True)
        raise
    return dest
