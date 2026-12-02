"""A channel's topic bank (channels/<slug>/<topics_file>, one topic per line, '#' comments)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

MAX_LEN = 200


def path(channel: dict[str, Any]) -> Path:
    return Path(channel["dir"]) / (channel.get("topics_file") or "topics.txt")


def clean(topic: str) -> str:
    t = re.sub(r"\s+", " ", str(topic)).strip()
    t = re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", t)          # list markers an LLM may add
    return t.strip().strip('"').strip()


def _key(topic: str) -> str:
    return clean(topic).casefold()


def read(channel: dict[str, Any]) -> list[str]:
    p = path(channel)
    if not p.is_file():
        return []
    return [t.strip() for t in p.read_text().splitlines() if t.strip() and not t.strip().startswith("#")]


def dedupe(items: list[str], existing: list[str] = ()) -> list[str]:
    """Cleaned items not in `existing` (case-insensitive), first occurrence kept."""
    seen = {_key(t) for t in existing}
    out = []
    for item in items:
        t = clean(item)
        if not t or t.startswith("#"):
            continue
        if len(t) > MAX_LEN:
            raise ValueError(f"topic too long ({len(t)} characters, at most {MAX_LEN}): {t[:40]}...")
        if _key(t) in seen:
            continue
        seen.add(_key(t))
        out.append(t)
    return out


def add(channel: dict[str, Any], items: list[str]) -> list[str]:
    """Append the new topics (deduped against the file and each other). Returns those added."""
    new = dedupe(items, read(channel))
    if not new:
        return []
    p = path(channel)
    text = p.read_text() if p.is_file() else ""
    if text and not text.endswith("\n"):
        text += "\n"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text + "".join(t + "\n" for t in new))
    return new


SCHEMA = {
    "type": "object",
    "properties": {"topics": {"type": "array", "items": {"type": "string"}}},
    "required": ["topics"],
}

SYSTEM = ("You plan topics for a faceless narrated video channel. Each topic is one specific, "
          "concrete idea that a single video can cover, written as a short title (at most 12 words). "
          "No numbering, no hashtags, no duplicates of the existing topics.")
SERIES_SYSTEM = ("You plan premises for a faceless narrated channel of mini-series. Each topic is the premise "
                 "of one whole series that is told over several short episodes: one or two sentences, at most "
                 "25 words, naming who or what the story follows and the open question that carries it to the "
                 "last episode. No numbering, no hashtags, no duplicates of the existing topics.")


def is_series(channel: dict[str, Any]) -> bool:
    """A serial channel: an outline stage plans several episodes from each topic (a premise)."""
    return bool(channel.get("series")) or any(
        (e.get("handler") or e.get("stage")) == "outline" for e in channel.get("pipeline") or [])


def prompt(channel: dict[str, Any], count: int, existing: list[str]) -> str:
    formats = channel.get("formats") or {}
    kinds = []
    if is_series(channel):
        episodes = int((channel.get("series") or {}).get("episodes", 3))
        kinds.append(f"mini-series of {episodes} short vertical episodes posted in order;"
                     " each topic is the premise of a whole series, not of one episode")
    elif "shorts" in formats or not formats:
        kinds.append("short vertical videos under a minute")
    if "long" in formats:
        kinds.append("longer landscape videos of several minutes")
    lines = [
        f"Channel: {channel.get('name') or channel.get('slug')}",
        f"Niche: {channel.get('niche') or channel.get('name') or channel.get('slug')}",
        f"Audience: {channel.get('audience') or 'a general audience'}",
        f"Language: {channel.get('language') or 'en'}",
        f"Videos: {' and '.join(kinds)}",
        f"Write exactly {count} new topics.",
    ]
    if existing:
        recent = existing[-80:]
        lines.append(f"The channel already has {len(existing)} existing topics; do not repeat these:")
        lines += [f"- {t}" for t in recent]
    return "\n".join(lines)


def generate(settings: dict[str, Any], channel: dict[str, Any], count: int, llm=None) -> list[str]:
    """Ask the LLM for `count` new topics. Returns them deduped against the bank (not written)."""
    if not 1 <= int(count) <= 100:
        raise ValueError("count must be between 1 and 100")
    if llm is None:
        from studio.providers import make_llm
        llm = make_llm(settings)
    conf = settings.get("llm") or {}
    model = (conf.get("models") or {}).get("write") or "claude-sonnet-5-5"
    effort = (conf.get("effort") or {}).get("check") or "medium"
    existing = read(channel)
    result = llm.complete_json(system=SERIES_SYSTEM if is_series(channel) else SYSTEM, prompt=prompt(channel, int(count), existing),
                               schema=SCHEMA, model=model, effort=effort)
    raw = result.data.get("topics") or []
    if not isinstance(raw, list):
        raise ValueError("the LLM returned no topic list")
    return dedupe([str(t) for t in raw], existing)[: int(count)]
