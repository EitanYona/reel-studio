"""How every video of a channel ends (channel.yaml `ending:`), and what the channel's website is.

    ending:
      kind: link            # follow | link | product | none
      line: "The whole story is in my newsletter."   # what the narrator says (or the card shows)
      mode: voice+screen    # voice+screen | screen
      url: https://example.com/newsletter            # link | product: in the caption and on the card

The writer prompts get it as `{ending}` (empty when the channel has none, so old prompts render as
before; a prompt without the placeholder gets the block appended, the same trick as `{telling}`).
The built-in renderer and the caption burn of skill-made videos show it on an end card when the mode
includes the screen; the post caption gets the URL.
"""
from __future__ import annotations

import re
from typing import Any

from studio.languages import code

KINDS = ("follow", "link", "product", "none")
MODES = ("voice+screen", "screen")
WITH_URL = ("link", "product")
DEFAULT_LINES = {
    "follow": "Follow for the next one.",
    "link": "The whole story is at the link.",
    "product": "It's at the link.",
}
# The same lines in other narrator languages (follow, link, product): the card shows them as written.
LOCAL_LINES = {
    "he": ("עקבו לסרטון הבא.", "הסיפור המלא בקישור.", "זה בקישור."),
    "ar": ("تابعونا للقادم.", "القصة كاملة في الرابط.", "تجدونه في الرابط."),
    "es": ("Sígueme para el próximo.", "La historia completa está en el enlace.", "Está en el enlace."),
    "pt": ("Siga para o próximo.", "A história completa está no link.", "Está no link."),
    "fr": ("Abonne-toi pour la suite.", "L'histoire complète est dans le lien.", "C'est dans le lien."),
    "de": ("Folge für das nächste.", "Die ganze Geschichte steht im Link.", "Du findest es im Link."),
    "it": ("Seguimi per il prossimo.", "La storia completa è nel link.", "È nel link."),
    "nl": ("Volg voor de volgende.", "Het hele verhaal staat in de link.", "Je vindt het in de link."),
    "ru": ("Подпишись, чтобы не пропустить следующее.", "Вся история по ссылке.", "Это по ссылке."),
    "uk": ("Підпишись, щоб не пропустити наступне.", "Уся історія за посиланням.", "Це за посиланням."),
    "pl": ("Obserwuj, by zobaczyć następny.", "Cała historia jest pod linkiem.", "Znajdziesz to pod linkiem."),
    "tr": ("Sıradaki için takip et.", "Hikâyenin tamamı linkte.", "Linkte."),
    "fa": ("برای بعدی دنبال کنید.", "کل داستان در لینک است.", "در لینک است."),
    "hi": ("अगले के लिए फ़ॉलो करें।", "पूरी कहानी लिंक में है।", "यह लिंक में है।"),
}
MAX_LINE = 140
URL = re.compile(r"^https?://[^\s/$.?#][^\s]*$", re.IGNORECASE)


def check(value: Any, where: str = "ending") -> dict[str, Any] | None:
    """Validate and normalise an `ending:` mapping (None stays None). Raises ValueError."""
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"{where} must be a mapping (kind, line, mode, url)")
    unknown = sorted(set(value) - {"kind", "line", "mode", "url"})
    if unknown:
        raise ValueError(f"{where}: unknown key(s) {', '.join(unknown)}; allowed: kind, line, mode, url")
    kind = value.get("kind") or "none"
    if kind not in KINDS:
        raise ValueError(f"{where}.kind must be one of {', '.join(KINDS)}")
    mode = value.get("mode") or "voice+screen"
    if mode not in MODES:
        raise ValueError(f"{where}.mode must be one of {', '.join(MODES)}")
    line = value.get("line")
    if line is not None and not isinstance(line, str):
        raise ValueError(f"{where}.line must be text")
    line = " ".join((line or "").split())
    if len(line) > MAX_LINE:
        raise ValueError(f"{where}.line is {len(line)} characters; keep it under {MAX_LINE}")
    url = value.get("url")
    if url is not None and not isinstance(url, str):
        raise ValueError(f"{where}.url must be text")
    url = (url or "").strip()
    if url and not URL.match(url):
        raise ValueError(f"{where}.url must be an http(s) address, got {url!r}")
    if kind in WITH_URL and not url:
        raise ValueError(f"{where}: kind {kind} needs a url (where the viewer goes)")
    return {"kind": kind, "line": line, "mode": mode, "url": url}


def default_lines(language: Any = "en") -> dict[str, str]:
    """kind -> the default last line in the narrator's language (English when there is no translation)."""
    local = LOCAL_LINES.get(code(language))
    return dict(zip(DEFAULT_LINES, local)) if local else dict(DEFAULT_LINES)


def relocalize(e: dict[str, Any], old: Any, new: Any) -> dict[str, Any]:
    """The ending after a language change: a default line follows the language, an own line stays."""
    kind = e.get("kind")
    if kind in DEFAULT_LINES and e.get("line") == default_lines(old)[kind]:
        return {**e, "line": default_lines(new)[kind]}
    return e


def build(kind: str | None, line: str | None = None, mode: str | None = None, url: str | None = None,
          old: dict[str, Any] | None = None, language: Any = "en") -> dict[str, Any]:
    """An ending from command flags over the channel's current one (None keeps that value).
    A new kind without a line gets the default line of that kind. Raises ValueError."""
    cur = dict(old or {})
    defaults = default_lines(language)
    new_kind = kind or cur.get("kind") or "none"
    if kind and kind != cur.get("kind") and line is None:
        cur["line"] = defaults.get(kind, "")
    if kind and kind not in WITH_URL and url is None:
        cur["url"] = ""
    merged = {"kind": new_kind,
              "line": cur.get("line", "") if line is None else line,
              "mode": mode or cur.get("mode") or "voice+screen",
              "url": cur.get("url", "") if url is None else url}
    if new_kind == "none":
        merged.update(line="", url="")
    elif not merged["line"]:
        merged["line"] = defaults.get(new_kind, "")
    out = check(merged)
    assert out is not None
    return out


def of(channel: dict[str, Any]) -> dict[str, Any] | None:
    """The channel's ending, or None when it has none (absent or kind none)."""
    e = channel.get("ending")
    if not isinstance(e, dict) or (e.get("kind") or "none") == "none":
        return None
    return e


def shows_on_screen(e: dict[str, Any] | None) -> bool:
    return bool(e) and "screen" in str(e.get("mode") or "voice+screen") and bool(e.get("line") or e.get("url"))


def short_url(url: str) -> str:
    """https://www.example.com/news/ -> example.com/news (for the card)."""
    return re.sub(r"^https?://(www\.)?", "", url or "").rstrip("/")


def card_text(e: dict[str, Any] | None) -> str:
    """What the end card shows: the line, and the address on its own line."""
    if not shows_on_screen(e):
        return ""
    assert e is not None
    parts = [str(e.get("line") or "").strip(), short_url(str(e.get("url") or ""))]
    return "\n".join(p for p in parts if p)


def caption_line(e: dict[str, Any] | None) -> str:
    """The line added to the post caption: the URL of a link or product ending."""
    if not e or e.get("kind") not in WITH_URL or not e.get("url"):
        return ""
    return str(e["url"]).strip()


def prompt_text(channel: dict[str, Any]) -> str:
    """{ending} for the writer and reviewer: how the video ends. "" when the channel has none."""
    e = of(channel)
    if not e:
        return ""
    line = str(e.get("line") or "").strip()
    if e.get("mode") == "screen":
        how = (f"The video ends on a card that shows: \"{line}\""
               + (f" and the address {short_url(e['url'])}" if e.get("url") else "")
               + ". Do NOT say it in the narration; end the story so the card follows naturally.")
    else:
        how = (f"The last line of the narration says, in your own natural words for this story and in "
               f"the channel's language: \"{line}\". It is the very last thing said, after the story's "
               "payoff or cliffhanger, one short sentence. Never read out a web address.")
        if e.get("url"):
            how += f" The address ({short_url(e['url'])}) is shown on screen and in the caption."
    kind = {"follow": "asks the viewer to follow the channel",
            "link": "sends the viewer to a link",
            "product": "points the viewer to a product"}.get(str(e.get("kind")), "")
    return f"\n\nHow every video ends ({kind}): {how}\n"


def caption_with_link(caption: str, e: dict[str, Any] | None) -> str:
    """The caption with the ending's URL on its own line (once)."""
    link = caption_line(e)
    caption = (caption or "").strip()
    if not link or link in caption:
        return caption
    return f"{caption}\n\n{link}".strip()


def prompt_values(channel: dict[str, Any]) -> dict[str, str]:
    """{ending} and {website} for the writer and reviewer prompts ("" when the channel has none)."""
    from studio import website
    return {"ending": prompt_text(channel), "website": website.prompt_text(channel)}


def append_blocks(raw: str, prompt: str, values: dict[str, Any]) -> str:
    """A prompt file without the {ending}/{website} placeholder gets the block appended (the same
    trick as {telling}); with no ending or website the prompt is unchanged."""
    for key in ("ending", "website"):
        block = str(values.get(key) or "")
        if block and "{" + key + "}" not in raw:
            prompt = prompt.rstrip("\n") + ("" if block.startswith("\n") else "\n\n") + block.rstrip("\n") + "\n"
    return prompt
