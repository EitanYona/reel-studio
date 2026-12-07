"""The channel's language for prompts: its name, where its audience lives, how fast it is spoken.

channel.yaml `language` is a code ("en", "he", "he-IL") or a name ("Hebrew"). Prompts use
language_name() and language_brief(); the renderer has its own font/RTL helpers in render/fonts.py.
"""
from __future__ import annotations

from typing import Any

# code: (English name, where the audience is, narration words per second)
LANGUAGES: dict[str, tuple[str, str, float]] = {
    "en": ("English", "", 2.7),
    "he": ("Hebrew", "Israel", 2.3),
    "ar": ("Arabic", "the Arab world", 2.2),
    "es": ("Spanish", "Spain and Latin America", 2.9),
    "pt": ("Portuguese", "Brazil and Portugal", 2.8),
    "fr": ("French", "France", 2.8),
    "de": ("German", "Germany, Austria and Switzerland", 2.4),
    "it": ("Italian", "Italy", 2.8),
    "nl": ("Dutch", "the Netherlands and Belgium", 2.6),
    "ru": ("Russian", "Russian speakers", 2.3),
    "uk": ("Ukrainian", "Ukraine", 2.3),
    "pl": ("Polish", "Poland", 2.4),
    "tr": ("Turkish", "Turkey", 2.3),
    "fa": ("Persian", "Iran", 2.4),
    "hi": ("Hindi", "India", 2.8),
    "yi": ("Yiddish", "Yiddish speakers", 2.5),
}
_ALIASES = {"iw": "he", "hebrew": "he", "עברית": "he", "english": "en", "arabic": "ar",
            "spanish": "es", "portuguese": "pt", "french": "fr", "german": "de", "italian": "it",
            "dutch": "nl", "russian": "ru", "ukrainian": "uk", "polish": "pl", "turkish": "tr",
            "persian": "fa", "farsi": "fa", "hindi": "hi", "yiddish": "yi", "urdu": "ur",
            "العربية": "ar"}
ENGLISH_WPS = 2.7


def code(language: Any) -> str:
    """'he', 'he-IL', 'iw', 'Hebrew' -> 'he'. Empty -> 'en'."""
    s = str(language or "").strip().casefold()
    if not s:
        return "en"
    if s in _ALIASES:
        return _ALIASES[s]
    c = s.replace("_", "-").split("-")[0]
    return _ALIASES.get(c, c)


def language_name(language: Any) -> str:
    """'he' -> 'Hebrew'; an unknown code is returned as given."""
    c = code(language)
    return LANGUAGES[c][0] if c in LANGUAGES else str(language).strip()


def is_english(language: Any) -> bool:
    return code(language) == "en"


def words_per_second(language: Any) -> float:
    c = code(language)
    return LANGUAGES[c][2] if c in LANGUAGES else ENGLISH_WPS


def audience_region(language: Any) -> str:
    c = code(language)
    return LANGUAGES[c][1] if c in LANGUAGES else ""


def language_line(channel: dict[str, Any]) -> str:
    """'Language: Hebrew (he)' for a prompt header."""
    raw = channel.get("language") or "en"
    name = language_name(raw)
    return f"Language: {name} ({raw})" if name.casefold() != str(raw).casefold() else f"Language: {raw}"


def language_brief(channel: dict[str, Any], what: str) -> list[str]:
    """Prompt lines telling the model to write `what` in the channel's language. Empty for English,
    so English prompts stay as they were."""
    raw = channel.get("language") or "en"
    if is_english(raw):
        about = " ".join(str(channel.get(k) or "") for k in ("niche", "audience", "idea"))
        if any(c.isalpha() and ord(c) > 0x24F for c in about):    # described in another script
            return [f"Write {what} in English: the narrator speaks English, even though the channel is "
                    "described in another language."]
        return []
    name = language_name(raw)
    region = audience_region(raw)
    lines = [f"Write {what} in {name}, the way a native {name} speaker would say it (natural, modern, "
             f"spoken {name}; never translated English)."]
    if code(raw) == "he":
        lines.append("Hebrew: modern spoken Israeli Hebrew, without nikud.")
    if region:
        lines.append(f"The audience is {name}-speaking, mostly in {region}.")
    return lines
