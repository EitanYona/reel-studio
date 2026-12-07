"""How a channel's videos are told, and which voice speaks each line.

Every channel picks its style with `telling` (top level, or in a `formats.<fmt>` block; a series
channel may still say it as `series.telling`, as older channels do). The first found of: the
format block, the top level, series.telling; else narrator.
  narrator  one narrator tells the story (the default, as before)
  dialogue  the characters talk to each other, each with their own voice; no narrator
  both      a narrator sets the scene and moves time, the characters speak the key moments

In a dialogue or both video every script line has a `speaker`: "Narrator" or a cast member's
name from the season bible (a Reel or long video has no bible: its writer invents two or three
characters for that one video). Each cast member has a `voice` in the bible; the narrator uses the
channel's `voice.name`. A speaker with no voice (or an unknown one) gets one from the TTS
provider's voices that no other speaker in the episode uses, picked the same way every time.

Voice lists depend on the provider (settings tts.provider): Kokoro's static VOICES, OpenAI's
built-in names, or the ElevenLabs account's voices (fetched once per process).
"""
from __future__ import annotations

import hashlib
import logging
import os
from typing import Any

from studio.languages import code, is_english, language_name

log = logging.getLogger(__name__)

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


# OpenAI's built-in speech voices (gpt-4o-mini-tts; tts-1 has the first nine minus ballad and verse)
OPENAI_VOICES: dict[str, str] = {
    "alloy": "neutral, even", "ash": "man, clear and direct", "ballad": "man, soft and expressive",
    "coral": "woman, warm and friendly", "echo": "man, calm", "fable": "British-sounding, storyteller",
    "nova": "woman, bright", "onyx": "man, deep", "sage": "woman, calm and measured",
    "shimmer": "woman, light", "verse": "man, lively", "marin": "woman, natural", "cedar": "man, natural",
}

_cache: dict[tuple[str, str, str], dict[str, str]] = {}
_settings: dict[str, Any] | None = None


def use(settings: dict[str, Any]) -> None:
    """Remember the settings so callers without them (voices_for without choices) use this
    provider's voices. providers.make_tts calls it."""
    global _settings
    _settings = settings


def provider(settings: dict[str, Any] | None = None) -> str:
    s = settings if settings is not None else _settings
    if s is not None:
        return str((s.get("tts") or {}).get("provider") or "kokoro")
    return os.environ.get("TTS_PROVIDER") or "kokoro"


def _elevenlabs_conf(settings: dict[str, Any] | None) -> dict[str, Any]:
    s = settings if settings is not None else _settings
    if s is not None:
        return dict((s.get("tts") or {}).get("elevenlabs") or {})
    return {"api_key": os.environ.get("ELEVENLABS_API_KEY", ""),
            "base_url": os.environ.get("ELEVENLABS_BASE_URL", "")}


def available(settings: dict[str, Any] | None = None, client=None) -> dict[str, str]:
    """Voice id -> description for the configured TTS provider. ElevenLabs voices come from the
    account (GET /v2/voices), once per process; errors propagate (ProviderError)."""
    name = provider(settings)
    if name == "openai":
        return dict(OPENAI_VOICES)
    if name != "elevenlabs":
        return dict(VOICES)
    conf = _elevenlabs_conf(settings)
    key = (conf.get("base_url") or "", hashlib.sha256(str(conf.get("api_key") or "").encode()).hexdigest(),
           "elevenlabs")
    if key not in _cache or client is not None:
        from studio.providers.tts_elevenlabs import ElevenLabsTTS
        tts = ElevenLabsTTS(conf, client=client) if client is not None else ElevenLabsTTS(conf)
        _cache[key] = {v["id"]: f"{v['name']}: {v['description']}" if v["description"] else v["name"]
                       for v in tts.list_voices()}
    return dict(_cache[key])


def clear_cache() -> None:
    _cache.clear()


def _default_choices() -> dict[str, str] | None:
    """The configured provider's voices; None when they cannot be listed (keep bible voices)."""
    try:
        return available()
    except Exception as e:  # noqa: BLE001 - a voice list outage must not stop a script or a voice
        log.warning("could not list the %s voices (%s); keeping the bible's voices", provider(), e)
        return None


# ---------- the narrator's language decides the channel's ----------

def voice_problem(provider_name: str, voice: str, language: Any) -> str | None:
    """Why this voice cannot narrate a channel in this language, or None. Kokoro (the free voice)
    speaks English only; ElevenLabs and OpenAI-compatible voices are taken as multilingual."""
    if is_english(language) or provider_name == "fake":
        return None
    name = language_name(language)
    if provider_name == "kokoro":
        return f"Kokoro, the free voice, speaks English only, so it cannot narrate a {name} channel"
    if voice in VOICES:
        return f"{voice} is an English Kokoro voice, so it cannot narrate a {name} channel"
    return None


def voice_fix(provider_name: str) -> str:
    if provider_name == "kokoro":
        return ("connect a voice that speaks it (./studio.sh auth elevenlabs, or ./studio.sh auth openai), "
                "or make the channel English (--language en)")
    return "pick another voice with --voice (./studio.sh voices list)"


def narrator_voices(channel: dict[str, Any]) -> list[str]:
    """The narrator voice of the channel and of each format that sets its own ("" = none picked)."""
    top = str((channel.get("voice") or {}).get("name") or "")
    names = [str((b.get("voice") or {}).get("name") or top) for b in (channel.get("formats") or {}).values()
             if isinstance(b, dict)]
    return list(dict.fromkeys(names or [top]))


def tts_for(tts: Any, channel: dict[str, Any]) -> Any:
    """The TTS to use for this channel: a provider that sends a language code sends the channel's."""
    make = getattr(tts, "for_language", None)
    return make(code(channel.get("language"))) if make else tts


def telling(channel: dict[str, Any]) -> str:
    """The channel's way of telling: narrator (default), dialogue or both. A format view
    (config.channel_view) carries its block's `telling` at the top level, so the order is:
    format block > top level > series.telling > narrator."""
    t = channel.get("telling") or (channel.get("series") or {}).get("telling") or "narrator"
    t = str(t)
    return t if t in TELLINGS else "narrator"


def has_speakers(channel: dict[str, Any]) -> bool:
    return telling(channel) != "narrator"


def voice_list(settings: dict[str, Any] | None = None, choices: dict[str, str] | None = None) -> str:
    """The voices as lines for a prompt: `- id: description` (the configured provider's)."""
    items = choices if choices is not None else available(settings)
    return "\n".join(f"- {k}: {v}" for k, v in items.items())


def _stable_pick(name: str, taken: set[str], choices: dict[str, str] | None = None) -> str:
    pool = list(choices if choices else VOICES)
    keys = [k for k in pool if k not in taken] or pool
    h = int(hashlib.sha1(name.strip().casefold().encode()).hexdigest(), 16)
    return keys[h % len(keys)]


def voices_for(speakers: list[str], cast: list[dict[str, Any]] | None, narrator_voice: str,
               choices: dict[str, str] | None = None) -> dict[str, str]:
    """Speaker name -> voice for one episode. The narrator gets narrator_voice, a cast member their
    bible voice; anyone else (or a clash) a free voice, the same one every time for that name.
    `choices` (id -> description) is the provider's voice list; by default the configured
    provider's (available()). When that list cannot be had, bible voices are kept as they are."""
    if choices is None:
        choices = _default_choices()
    trust = choices is None                                # no list: keep what the bible says
    by_name = {str(c.get("name") or "").strip().casefold(): str(c.get("voice") or "")
               for c in cast or []}
    out: dict[str, str] = {}
    taken = {narrator_voice} if narrator_voice else set()
    for s in dict.fromkeys(speakers):                       # first appearance order, no repeats
        if s.strip().casefold() == NARRATOR.casefold():
            out[s] = narrator_voice
            continue
        v = by_name.get(s.strip().casefold(), "")
        if trust:
            v = "" if v in taken else v                    # "" = the provider's default voice
        elif v not in choices or v in taken:
            v = _stable_pick(s, taken, choices)
        out[s] = v
        if v:
            taken.add(v)
    return out
