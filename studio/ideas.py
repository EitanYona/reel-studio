"""Claude helps put a channel idea into words: `channel parse`, `idea refine`, `idea chat`.

Each is one call to the configured LLM provider (settings llm.provider, the same one every other
command uses) with a JSON schema; nothing is written. `ask_json` is the shared call.
"""
from __future__ import annotations

import json
from typing import Any

from studio.languages import language_name

MAX_TEXT = 4000
MAX_TURNS = 30
MAX_SUGGESTION = 80
STYLES = {
    "clearer": "Make it clearer: plain words, one idea per sentence, nothing vague.",
    "shorter": "Make it shorter: keep every fact and wish, cut the rest. At most half as long.",
    "punchier": "Make it punchier: concrete, lively, active verbs, no hype words.",
    "detail": "Add useful detail: who it is for, what a video is like, what it never does. Invent "
              "nothing the person would not agree with; ask nothing.",
    "spelling": "Fix spelling, grammar and punctuation only. Change no words otherwise.",
}


def ask_json(settings: dict[str, Any], *, system: str, prompt: str, schema: dict[str, Any],
             key: str = "write", llm: Any = None, effort: str | None = None) -> dict[str, Any]:
    """One structured call to the configured LLM. Returns the parsed JSON object."""
    if llm is None:
        from studio import ledger
        from studio.providers import make_claude
        llm = ledger.recorded(make_claude(settings), settings, "ideas", None)
    conf = settings.get("llm") or {}
    result = llm.complete_json(system=system, prompt=prompt, schema=schema,
                               model=(conf.get("models") or {}).get(key, key),
                               effort=effort or (conf.get("effort") or {}).get(key, "medium"))
    data = result.data
    if not isinstance(data, dict):
        raise ValueError("Claude returned no JSON object")
    return data


def _text(value: Any, what: str = "--text") -> str:
    text = " ".join(str(value or "").split()) if "\n" not in str(value or "") else str(value).strip()
    if not text:
        raise ValueError(f"{what} is empty")
    if len(text) > MAX_TEXT:
        raise ValueError(f"{what} is {len(text)} characters; keep it under {MAX_TEXT}")
    return text


# ---------- channel parse ----------

PARSE_SCHEMA = {
    "type": "object",
    "properties": {
        "niche": {"type": "string"}, "audience": {"type": "string"}, "tone": {"type": "string"},
        "avoid": {"type": "string"}, "language": {"type": "string"}, "idea": {"type": "string"},
        "read_as": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["niche", "audience", "tone", "avoid", "language", "idea", "read_as"],
}
PARSE_SYSTEM = (
    "You set up a faceless short-video channel from what its creator typed in one box. Split it into: "
    "`niche` (what the channel is about, at most 12 words), `audience` (who it is for, at most 12 words), "
    "`tone` (how it sounds, at most 8 words), `avoid` (what it never does or says, at most 15 words; empty "
    "when the text says nothing about it), `language` (the ISO 639-1 code of the language the videos "
    "should be narrated in: what the text asks for, else the language it is written in), and `idea` (the "
    "creator's own description, tidied: their words, at most 60 words). Take only what the text says or "
    "clearly implies; leave a field empty rather than invent. `read_as`: three to five very short chips "
    "(two to five words each) that sum up how you read it, e.g. \"true history stories\", \"for grown-ups\", "
    "\"dry humour\". Write every field except `language` in the language of the text.")


def parse(settings: dict[str, Any], text: str, llm: Any = None) -> dict[str, Any]:
    """{niche, audience, tone, avoid, language, idea, read_as: "a · b · c", chips: [..]}."""
    text = _text(text)
    data = ask_json(settings, system=PARSE_SYSTEM, prompt=f"What the creator typed:\n\n{text}",
                    schema=PARSE_SCHEMA, key="check", llm=llm)
    out = {k: " ".join(str(data.get(k) or "").split()) for k in ("niche", "audience", "tone", "avoid", "idea")}
    lang = str(data.get("language") or "en").strip().lower()
    out["language"] = lang if len(lang) in (2, 3) and lang.isalpha() else "en"
    chips = data.get("read_as") or []
    if isinstance(chips, str):
        chips = [c.strip() for c in chips.split("·")]
    chips = [" ".join(str(c).split()) for c in chips if str(c).strip()][:5]
    out["read_as"] = " · ".join(chips)
    out["chips"] = chips
    out["language_name"] = language_name(out["language"])
    if not out["niche"]:
        raise ValueError("Claude could not tell what the channel is about; say it in a sentence")
    return out


# ---------- idea refine ----------

REFINE_SCHEMA = {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]}
REFINE_SYSTEM = (
    "You rewrite a creator's description of their video channel. Keep their voice, their language "
    "and every fact; never add claims, numbers or names they did not give. Reply with the rewritten "
    "text only, in `text`.")


def refine(settings: dict[str, Any], text: str, style: str, llm: Any = None) -> str:
    if style not in STYLES:
        raise ValueError(f"--style must be one of {', '.join(STYLES)}")
    text = _text(text)
    data = ask_json(settings, system=REFINE_SYSTEM, prompt=f"{STYLES[style]}\n\nThe text:\n\n{text}",
                    schema=REFINE_SCHEMA, key="check", llm=llm)
    out = str(data.get("text") or "").strip()
    if not out:
        raise ValueError("Claude returned an empty text")
    return out


# ---------- idea chat ----------

CHAT_SCHEMA = {
    "type": "object",
    "properties": {"reply": {"type": "string"}, "draft": {"type": "string"},
                   "suggestions": {"type": "array", "items": {"type": "string"}}},
    "required": ["reply", "draft", "suggestions"],
}
CHAT_SYSTEM = (
    "You help someone work out what their faceless short-video channel should be: the topic, who it is "
    "for, how it sounds and what it never does. Talk like a friendly producer: short, plain, warm. Ask ONE "
    "question at a time, and only what you still need. As soon as you know enough (usually after two to "
    "four answers), propose the channel description in `draft`: two to four sentences in their words, "
    "ready to paste (topic, audience, tone, what to avoid), and in `reply` say in one line that this is "
    "your proposal and they can use it or change it. Until then `draft` is an empty string. With every "
    "question, put in `suggestions` two to four short answers to that question, different from each other, "
    "a few words each, as they would say them; they are shown as one-click buttons. With a `draft`, "
    "`suggestions` is an empty list. Reply, and write the suggestions, in the language they write in.")


def _turns(raw: Any) -> list[dict[str, str]]:
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError as e:
            raise ValueError(f"--turns is not valid JSON: {e.msg}") from None
    if not isinstance(raw, list) or not raw:
        raise ValueError('--turns must be a JSON list of {"role": "user"|"claude", "text": "..."}')
    if len(raw) > MAX_TURNS:
        raise ValueError(f"--turns has {len(raw)} turns; at most {MAX_TURNS}")
    turns = []
    for i, t in enumerate(raw):
        if not isinstance(t, dict) or t.get("role") not in ("user", "claude"):
            raise ValueError(f"--turns[{i}] needs role user or claude")
        turns.append({"role": t["role"], "text": _text(t.get("text"), f"--turns[{i}].text")})
    if turns[-1]["role"] != "user":
        raise ValueError("the last turn must be the user's")
    return turns


def _suggestions(value: Any) -> list[str]:
    """The one-click answers: 2 to 4 short distinct strings, else none. Never raises."""
    if not isinstance(value, list):
        return []
    out: dict[str, str] = {}
    for item in value:
        text = " ".join(item.split()) if isinstance(item, str) else ""
        if text and len(text) <= MAX_SUGGESTION:
            out.setdefault(text.casefold(), text)
    return list(out.values())[:4] if len(out) >= 2 else []


def chat(settings: dict[str, Any], turns: Any, llm: Any = None, language: str | None = None) -> dict[str, Any]:
    """Stateless: the page sends every turn so far. Returns {reply, draft, suggestions}: draft is None
    until proposed; suggestions are short answers to the question (empty with a draft)."""
    turns = _turns(turns)
    convo = "\n\n".join(f"{'Them' if t['role'] == 'user' else 'You'}: {t['text']}" for t in turns)
    system = CHAT_SYSTEM
    if language:       # chosen in setup: the proposal is for a channel in that language
        name = language_name(language)
        system += (f" The channel's narrator speaks {name}: write `draft` in {name} and propose a channel "
                   f"for a {name}-speaking audience.")
    data = ask_json(settings, system=system, prompt=f"The conversation so far:\n\n{convo}\n\nYour turn.",
                    schema=CHAT_SCHEMA, key="check", llm=llm)
    reply = str(data.get("reply") or "").strip()
    draft = str(data.get("draft") or "").strip() or None
    if not reply and not draft:
        raise ValueError("Claude returned an empty reply")
    return {"reply": reply or "Here is my proposal.", "draft": draft,
            "suggestions": [] if draft else _suggestions(data.get("suggestions"))}

