"""Writing a season bible with the LLM (the format and reading it live in studio/bible.py).

One structured call with bible.SCHEMA, from the channel's prompts/series/bible.md (or the
template's, for a channel made before bibles existed). The result is checked: it must hold exactly
the episodes asked for; one retry with a note, then a clear error. Cast voices are checked without a
retry: in a dialogue or both series an unknown, missing or repeated voice (or the narrator's) is
swapped for a free one (voices.voices_for); in a narrated series every voice is ""."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

from studio import bible as bibles
from studio import topics
from studio import voices

PROMPT = Path("prompts") / "series" / "bible.md"
ARC_SIZE = 5
MAX_TOPICS = 30


TELLING_TEXT = {
    "narrator": ("Narrator: one narrator tells every episode; the characters are seen, rarely quoted. "
                 "No cast member speaks with their own voice, so every cast `voice` is \"\" (empty)."),
    "dialogue": ("Dialogue: the characters tell the story by talking to each other, each with their own "
                 "voice; there is no narrator. The cast must carry scenes by talking: give them wants "
                 "that clash, so two of them in a room have something to argue about."),
    "both": ("Both: a narrator sets the scene and moves time on, and the characters speak the key "
             "moments in their own voices. The cast must be able to carry scenes by talking: give "
             "them wants that clash."),
}


def narrator_voice(channel: dict[str, Any]) -> str:
    return str((channel.get("voice") or {}).get("name") or "")


def voices_text(channel: dict[str, Any], settings: dict[str, Any] | None = None) -> str:
    """The {voices} placeholder: the TTS provider's voices to pick from, or a note that none is used."""
    if not voices.has_speakers(channel):
        return 'none: this series is narrated, so write "" for every cast member\'s voice.'
    nv = narrator_voice(channel)
    head = ("Give every cast member a different voice from this list that fits their age, sex and "
            "character" + (f"; never {nv}, the narrator's voice" if nv else "") + ":\n")
    return head + "\n".join(line for line in voices.voice_list(settings).splitlines()
                             if not (nv and line.startswith(f"- {nv}:")))


def fix_voices(data: dict[str, Any], channel: dict[str, Any],
               settings: dict[str, Any] | None = None) -> dict[str, Any]:
    """Every cast member gets a voice the series' TTS provider has (in place; returns data)."""
    cast = [c for c in data.get("cast") or [] if isinstance(c, dict)]
    if not voices.has_speakers(channel):
        for c in cast:
            c["voice"] = ""
        return data
    names = [str(c.get("name") or "").strip() for c in cast]
    choices = voices.available(settings)
    picked = voices.voices_for([n for n in names if n], cast, narrator_voice(channel), choices)
    seen: set[str] = set()
    for c, n in zip(cast, names):
        v = picked.get(n, "")
        if not n or v in seen:                           # a nameless or same-named member
            v = voices._stable_pick(n or str(len(seen)), seen | set(picked.values()) | {narrator_voice(channel)},
                                    choices)
        c["voice"] = v
        seen.add(v)
    return data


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
                   "left off and answer its hook. Keep each returning person's name, look and voice "
                   "exactly.\n\n")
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
            "niche": channel.get("niche") or "", "audience": channel.get("audience") or "",
            "telling": TELLING_TEXT[voices.telling(channel)], "voices": voices_text(channel, settings)}


def draft(settings: dict[str, Any], channel: dict[str, Any], *, season: int, episodes: int,
          premise: str | None = None, reference_text: str | None = None, notes: str | None = None,
          previous: dict[str, Any] | None = None, llm=None, continuing: bool = False,
          progress=None) -> dict[str, Any]:
    """Write (or, with `previous` and `notes`, revise) a season bible. Returns the LLM's bible
    (bible.SCHEMA fields), not saved. Raises BibleError when it is not exactly `episodes` long
    after one retry."""
    from studio import stages
    if int(episodes) < 1:
        raise BibleError("a season needs at least one episode")
    if llm is None:
        from studio import ledger
        from studio.providers import make_claude
        llm = ledger.recorded(make_claude(settings), settings, "bible", channel)
    model, effort = topics._models(settings)
    prompt = stages.fill(template(settings, channel), values(
        settings, channel, season=season, episodes=episodes, premise=premise, reference_text=reference_text,
        continuing=continuing, notes=notes, previous=previous))
    system = stages.SYSTEM.replace("{name}", str(channel.get("name") or channel.get("slug"))).replace(
        "{language}", str(channel.get("language") or "en"))
    data: dict[str, Any] = {}
    for attempt in range(2):
        if progress:
            progress(f"Claude is {'rewriting' if notes else 'writing'} season {season}'s bible: cast, places, "
                     f"rules and {episodes} episodes" if attempt == 0 else
                     f"the bible needs exactly {episodes} episodes: Claude is fixing it")
        data = llm.complete_json(system=system, prompt=prompt, schema=bibles.SCHEMA,
                                 model=model, effort=effort).data
        _check_shape(data)
        got = count(data)
        if got == int(episodes):
            return fix_voices(_strip(data), channel, settings)
        prompt += (f"\n\nYour last answer had {got} episodes; the season needs exactly {episodes} "
                   f"episodes in total across all arcs. Write it again with exactly {episodes} episodes.")
    raise BibleError(f"the bible has {count(data)} episodes, not {episodes}, after a retry; "
                     "run the command again or change --episodes")
