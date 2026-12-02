"""Season bibles for series channels.

A series channel is made season by season. Each season has a bible, written by Claude, read and
approved by a person before any episode of it is made:

    channels/<slug>/seasons/<NN>/bible.json   the bible (the source of truth)
    channels/<slug>/seasons/<NN>/bible.md     the same, for people to read (written from the json)

A bible holds the premise, the cast (each with a voice when the series has dialogue), the
places, the season's rules and the arcs with every episode's beats and cliffhanger. `approved_at`
is null until someone approves it; the stack only makes episodes of an approved season, in order.
A new season may be written from a reference bible: the channel's previous season (the story goes
on, same cast) or any bible file.

This module holds the format and reading it (used by the CLI, the orchestrator and the stages).
Writing a bible with the LLM lives in studio/bible_write.py."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

SEASONS_DIR = "seasons"
JSON_FILE = "bible.json"
MD_FILE = "bible.md"

# JSON schema of a bible as the LLM writes it (approved_at, season and reference are added by code)
SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "premise", "logline", "cast", "places", "rules", "arcs"],
    "properties": {
        "title": {"type": "string"},
        "premise": {"type": "string"},
        "logline": {"type": "string"},
        "cast": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["name", "role", "look", "wants", "voice"],
            "properties": {"name": {"type": "string"}, "role": {"type": "string"},
                           "look": {"type": "string"}, "wants": {"type": "string"},
                           # a Kokoro voice (studio/voices.py VOICES) when the series has dialogue;
                           # "" for a narrated series. Bibles written before voices have none.
                           "voice": {"type": "string"}}}},
        "places": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["name", "look"],
            "properties": {"name": {"type": "string"}, "look": {"type": "string"}}}},
        "rules": {"type": "array", "items": {"type": "string"}},
        "arcs": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["title", "summary", "episodes"],
            "properties": {
                "title": {"type": "string"}, "summary": {"type": "string"},
                "episodes": {"type": "array", "items": {
                    "type": "object", "additionalProperties": False,
                    "required": ["title", "beats", "cliffhanger"],
                    "properties": {"title": {"type": "string"}, "beats": {"type": "string"},
                                   "cliffhanger": {"type": "string"}}}}}}},
    },
}


def seasons_dir(channel: dict[str, Any]) -> Path:
    return Path(channel["dir"]) / SEASONS_DIR


def season_dir(channel: dict[str, Any], season: int) -> Path:
    return seasons_dir(channel) / f"{int(season):02d}"


def uses_bible(channel: dict[str, Any]) -> bool:
    """A series channel made from season bibles (channel.yaml series.bible: true)."""
    return bool((channel.get("series") or {}).get("bible"))


def seasons(channel: dict[str, Any]) -> list[int]:
    """Season numbers that have a bible, in order."""
    d = seasons_dir(channel)
    if not d.is_dir():
        return []
    return sorted(int(p.name) for p in d.iterdir() if p.name.isdigit() and (p / JSON_FILE).is_file())


def load(channel: dict[str, Any], season: int) -> dict[str, Any] | None:
    f = season_dir(channel, season) / JSON_FILE
    if not f.is_file():
        return None
    data = json.loads(f.read_text())
    data["season"] = int(season)
    return data


def episodes(bible: dict[str, Any]) -> list[dict[str, Any]]:
    """Every episode of the season in order, numbered from 1, with its arc's title."""
    out = []
    for arc in bible.get("arcs") or []:
        for ep in arc.get("episodes") or []:
            out.append({**ep, "n": len(out) + 1, "arc": arc.get("title") or ""})
    return out


def save(channel: dict[str, Any], season: int, bible: dict[str, Any]) -> Path:
    """Write bible.json and bible.md for the season. Returns the folder."""
    d = season_dir(channel, season)
    d.mkdir(parents=True, exist_ok=True)
    data = {**bible, "season": int(season)}
    data.setdefault("approved_at", None)
    data.setdefault("reference", None)
    (d / JSON_FILE).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    (d / MD_FILE).write_text(render_md(data))
    return d


def approved(bible: dict[str, Any] | None) -> bool:
    return bool(bible and bible.get("approved_at"))


def latest_approved(channel: dict[str, Any]) -> dict[str, Any] | None:
    """The newest approved season's bible (the one the stack makes episodes of), or None."""
    for n in reversed(seasons(channel)):
        b = load(channel, n)
        if approved(b):
            return b
    return None


def render_md(bible: dict[str, Any]) -> str:
    """The bible as a document people read (same headings a writers' room uses)."""
    eps = episodes(bible)
    lines = [f"# Season {bible.get('season', '?')}: {bible.get('title', '')} ({len(eps)} episodes)", ""]
    status = f"Approved {bible['approved_at']}." if bible.get("approved_at") else \
        "Not approved yet: no episode is made until it is (`./studio.sh season approve <channel>`)."
    lines += [status, ""]
    if bible.get("reference"):
        lines += [f"Written with this reference: {bible['reference']}", ""]
    lines += ["## Premise", "", str(bible.get("premise", "")), "", f"*{bible.get('logline', '')}*", "", "## Cast", ""]
    for c in bible.get("cast") or []:
        voice = f" Voice: {c['voice']}." if c.get("voice") else ""
        lines.append(f"- **{c.get('name')}** ({c.get('role')}). Looks: {c.get('look')}. Wants: {c.get('wants')}.{voice}")
    lines += ["", "## Places", ""]
    for p in bible.get("places") or []:
        lines.append(f"- **{p.get('name')}**: {p.get('look')}")
    lines += ["", "## Season rules", ""]
    lines += [f"- {r}" for r in bible.get("rules") or []]
    n = 0
    for i, arc in enumerate(bible.get("arcs") or [], 1):
        arc_eps = arc.get("episodes") or []
        first, last = n + 1, n + len(arc_eps)
        lines += ["", f"## Arc {i}: \"{arc.get('title')}\" (episodes {first}-{last})", "", str(arc.get("summary", ""))]
        for ep in arc_eps:
            n += 1
            lines += ["", f"### Episode {n}: \"{ep.get('title')}\"", "", str(ep.get("beats", "")),
                      "", f"Ends on: {ep.get('cliffhanger', '')}"]
    return "\n".join(lines).rstrip() + "\n"


def prompt_text(bible: dict[str, Any] | None, episode: int | None = None) -> str:
    """The compact bible a writer or reviewer gets: premise, cast, places, rules, and the arc of
    `episode` with its own beats. 'none' when the channel has no bible."""
    if not bible:
        return "none"
    out = [f"Season {bible.get('season')}: {bible.get('title')}", f"Premise: {bible.get('premise')}", "Cast:"]
    out += [f"- {c.get('name')} ({c.get('role')}): looks {c.get('look')}; wants {c.get('wants')}"
            + (f"; voice {c['voice']}" if c.get("voice") else "")
            for c in bible.get("cast") or []]
    if bible.get("places"):
        out.append("Places:")
        out += [f"- {p.get('name')}: {p.get('look')}" for p in bible["places"]]
    if bible.get("rules"):
        out.append("Season rules:")
        out += [f"- {r}" for r in bible["rules"]]
    if episode:
        eps = episodes(bible)
        if 0 < episode <= len(eps):
            ep = eps[episode - 1]
            arc = next((a for a in bible.get("arcs") or [] if a.get("title") == ep["arc"]), {})
            out += [f"This episode's arc, \"{ep['arc']}\": {arc.get('summary', '')}",
                    f"Episode {episode} of {len(eps)}, \"{ep.get('title')}\": {ep.get('beats')}",
                    f"It ends on: {ep.get('cliffhanger')}"]
    return "\n".join(out)


def outline(bible: dict[str, Any]) -> dict[str, Any]:
    """The bible as the outline the series stages already understand (studio/stages.py
    OUTLINE_SCHEMA): every episode with its beats and cliffhanger as the summary."""
    return {"series_title": bible.get("title") or "", "logline": bible.get("logline") or "",
            "episodes": [{"title": e.get("title") or f"Episode {e['n']}",
                          "summary": f"{e.get('beats', '')} Ends on: {e.get('cliffhanger', '')}".strip()}
                         for e in episodes(bible)]}
