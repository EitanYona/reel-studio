"""Writing a season bible with the LLM (the format and reading it live in studio/bible.py).

One structured call with bible.SCHEMA, from the channel's prompts/series/bible.md (or the
template's, for a channel made before bibles existed). The result is checked: it must hold exactly
the episodes asked for; one retry with a note, then a clear error."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from studio import bible as bibles
from studio import topics

PROMPT = Path("prompts") / "series" / "bible.md"
ARC_SIZE = 5
MAX_TOPICS = 30


class BibleError(ValueError):
    """The LLM's bible could not be used (wrong episode count after the retry, bad shape)."""


def template(settings: dict[str, Any], channel: dict[str, Any]) -> str:
    own = Path(channel["dir"]) / PROMPT
    if own.is_file():
        return own.read_text()
    from studio.channelgen import TEMPLATE
    fallback = Path(settings.get("templates_dir") or "templates") / TEMPLATE / PROMPT
    if not fallback.is_file():
        raise BibleError(f"bible prompt not found: {own} (nor {fallback})")
    return fallback.read_text()


def arcs_text(episodes: int) -> str:
    n = max(1, math.ceil(int(episodes) / ARC_SIZE))
    if n == 1:
        return "one arc"
    return f"{n} arcs of about {ARC_SIZE} episodes each (the last arc may be shorter)"


def count(data: dict[str, Any]) -> int:
    return len(bibles.episodes(data)) if isinstance(data, dict) else 0


def _check_shape(data: Any) -> None:
    if not isinstance(data, dict) or not isinstance(data.get("arcs"), list) or not data["arcs"]:
        raise BibleError("the LLM returned no arcs for the bible")
    for arc in data["arcs"]:
        if not isinstance(arc, dict) or not isinstance(arc.get("episodes"), list):
            raise BibleError("an arc of the bible has no episode list")
    if not isinstance(data.get("cast"), list) or not data["cast"]:
        raise BibleError("the LLM returned a bible without a cast")


def _strip(b: dict[str, Any]) -> dict[str, Any]:
    """A bible as the LLM sees it (no season bookkeeping)."""
    return {k: b[k] for k in bibles.SCHEMA["properties"] if k in b}


def values(settings: dict[str, Any], channel: dict[str, Any], *, season: int, episodes: int,
           premise: str | None = None, reference_text: str | None = None, continuing: bool = False,
           notes: str | None = None, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """The placeholders of prompts/series/bible.md."""
    research = topics.read_research(channel) or "none yet: rely on what you know about the niche."
    if premise and premise.strip():
        prem = premise.strip()
    else:
        bank = topics.read(channel)[-MAX_TOPICS:]
        prem = ("Not given. Pick the strongest premise for this channel from the research brief "
                "(prefer one that rides something trending) and the topic ideas below.")
        prem += ("\nTopic ideas:\n" + "\n".join(f"- {t}" for t in bank)) if bank else "\nTopic ideas: none yet."
    if reference_text and reference_text.strip():
        if continuing:
            ref = ("This season continues the story of the season below: the same cast and world go on. "
                   "Its episodes were already told, so do not retell them; start where its last episode "
                   "left off and answer its hook. Keep each returning person's name and look exactly.\n\n")
        else:
            ref = ("Use the bible below as a reference for cast, world, tone and structure. Borrow what "
                   "fits this channel; the episodes themselves are new.\n\n")
        ref += reference_text.strip()
    else:
        ref = "none: this is a fresh story."
    if previous:
        rev = ("Rewrite the draft below with these notes. Keep what the notes do not touch.\n"
               f"Notes: {(notes or '').strip() or 'none'}\n\nDraft:\n"
               + json.dumps(_strip(previous), ensure_ascii=False, indent=1))
    elif notes and notes.strip():
        rev = f"Notes from the person who approves the bible: {notes.strip()}"
    else:
        rev = "none: this is the first draft."
    max_seconds = (channel.get("video") or {}).get("max_seconds", 55)
    return {"channel": "\n".join(topics.describe(channel)), "research": research, "premise": prem,
            "reference": ref, "revision": rev, "season": int(season), "episodes": int(episodes),
            "arcs": arcs_text(episodes), "max_seconds": max_seconds,
            "niche": channel.get("niche") or "", "audience": channel.get("audience") or ""}


def draft(settings: dict[str, Any], channel: dict[str, Any], *, season: int, episodes: int,
          premise: str | None = None, reference_text: str | None = None, notes: str | None = None,
          previous: dict[str, Any] | None = None, llm=None, continuing: bool = False) -> dict[str, Any]:
    """Write (or, with `previous` and `notes`, revise) a season bible. Returns the LLM's bible
    (bible.SCHEMA fields), not saved. Raises BibleError when it is not exactly `episodes` long
    after one retry."""
    from studio import stages
    if int(episodes) < 1:
        raise BibleError("a season needs at least one episode")
    if llm is None:
        from studio.providers import make_llm
        llm = make_llm(settings)
    model, effort = topics._models(settings)
    prompt = stages.fill(template(settings, channel), values(
        settings, channel, season=season, episodes=episodes, premise=premise, reference_text=reference_text,
        continuing=continuing, notes=notes, previous=previous))
    system = stages.SYSTEM.replace("{name}", str(channel.get("name") or channel.get("slug"))).replace(
        "{language}", str(channel.get("language") or "en"))
    data: dict[str, Any] = {}
    for attempt in range(2):
        data = llm.complete_json(system=system, prompt=prompt, schema=bibles.SCHEMA,
                                 model=model, effort=effort).data
        _check_shape(data)
        got = count(data)
        if got == int(episodes):
            return _strip(data)
        prompt += (f"\n\nYour last answer had {got} episodes; the season needs exactly {episodes} "
                   f"episodes in total across all arcs. Write it again with exactly {episodes} episodes.")
    raise BibleError(f"the bible has {count(data)} episodes, not {episodes}, after a retry; "
                     "run the command again or change --episodes")
