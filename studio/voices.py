"""How a series is told, and which voice speaks each line.

A series channel sets `series.telling`:
  narrator  one narrator tells the story (the default, as before)
  dialogue  the characters talk to each other, each with their own voice; no narrator
  both      a narrator sets the scene and moves time, the characters speak the key moments

In a dialogue or both series every script line has a `speaker`: "Narrator" or a cast member's
name from the season bible. Each cast member has a `voice` in the bible; the narrator uses the
channel's `voice.name`. A speaker with no voice (or an unknown one) gets one from VOICES that no
other speaker in the episode uses, picked the same way every time.
"""
from __future__ import annotations

import hashlib
from typing import Any

TELLINGS = ("narrator", "dialogue", "both")
NARRATOR = "Narrator"

# Kokoro English voices: name -> who it sounds like (shown to the bible writer, used as fallbacks)
VOICES: dict[str, str] = {
    "af_heart": "American woman, warm", "af_bella": "American woman, lively",
    "af_nicole": "American woman, soft and close", "af_sarah": "American woman, clear",
    "af_sky": "American young woman, light", "af_nova": "American woman, bright",
    "af_river": "American woman, calm", "af_jessica": "American woman, friendly",
    "am_adam": "American man, deep", "am_michael": "American man, steady",
    "am_eric": "American man, confident", "am_liam": "American young man",
    "am_onyx": "American man, low and serious", "am_puck": "American man, playful",
    "am_echo": "American man, even", "am_fenrir": "American man, rough",
    "bf_emma": "British woman, warm", "bf_isabella": "British woman, crisp",
    "bf_alice": "British woman, plain", "bf_lily": "British young woman",
    "bm_george": "British man, older and grave", "bm_daniel": "British man, calm",
    "bm_lewis": "British man, deep", "bm_fable": "British man, storyteller",
}


def telling(channel: dict[str, Any]) -> str:
    """The channel's way of telling: narrator (default), dialogue or both."""
    t = str((channel.get("series") or {}).get("telling") or "narrator")
    return t if t in TELLINGS else "narrator"


def has_speakers(channel: dict[str, Any]) -> bool:
    return telling(channel) != "narrator"


def voice_list() -> str:
    """The voices as lines for a prompt: `name: description`."""
    return "\n".join(f"- {k}: {v}" for k, v in VOICES.items())


def _stable_pick(name: str, taken: set[str]) -> str:
    keys = [k for k in VOICES if k not in taken] or list(VOICES)
    h = int(hashlib.sha1(name.strip().casefold().encode()).hexdigest(), 16)
    return keys[h % len(keys)]


def voices_for(speakers: list[str], cast: list[dict[str, Any]] | None, narrator_voice: str) -> dict[str, str]:
    """Speaker name -> voice for one episode. The narrator gets narrator_voice, a cast member their
    bible voice; anyone else (or a clash) a free voice, the same one every time for that name."""
    by_name = {str(c.get("name") or "").strip().casefold(): str(c.get("voice") or "")
               for c in cast or []}
    out: dict[str, str] = {}
    taken = {narrator_voice} if narrator_voice else set()
    for s in dict.fromkeys(speakers):                       # first appearance order, no repeats
        if s.strip().casefold() == NARRATOR.casefold():
            out[s] = narrator_voice
            continue
        v = by_name.get(s.strip().casefold(), "")
        if v not in VOICES or v in taken:
            v = _stable_pick(s, taken)
        out[s] = v
        taken.add(v)
    return out
