"""Quality checks of the cost lab: the rules of the writer prompt that code can check, and a fixed
fact checker (the referee) that scores every setup the same way."""
from __future__ import annotations

import re
from dataclasses import asdict
from typing import Any

PACE = {"en": 2.6, "he": 2.3}           # spoken words per second, as the prompts say
CTA = re.compile(r"\b(follow (for|us|me)|like and|subscribe|comment (below|down)|share (this|it with)|"
                 r"save (this|it for)|link in (the )?bio|part two)\b", re.I)


def mechanical(script: dict[str, Any], channel: dict[str, Any]) -> dict[str, Any]:
    lines = script.get("lines") or []
    say = " ".join(str(l.get("say") or "") for l in lines)
    words = len(say.split())
    pace = PACE.get(str(channel.get("language") or "en"), 2.6)
    video = channel.get("video") or {}
    mx = int(video.get("max_seconds") or 60)
    target = int(video.get("target_seconds") or round(mx * 0.85))
    lo, hi = next((e.get("lines") for e in channel.get("pipeline") or [] if e.get("stage") == "script"), None) or [4, 8]
    seconds = round(words / pace, 1)
    fails = []
    if seconds > mx:
        fails.append(f"too long: {words} words, {seconds} s > {mx} s")
    if seconds < 0.75 * target:
        fails.append(f"too short: {words} words, {seconds} s < 3/4 of {target} s")
    if not lo <= len(lines) <= hi:
        fails.append(f"{len(lines)} lines, not {lo}-{hi}")
    if lines and str(script.get("hook") or "").strip() != str(lines[0].get("say") or "").strip():
        fails.append("hook is not lines[0].say")
    for i, l in enumerate(lines, 1):
        if re.search(r"\d", str(l.get("say") or "")):
            fails.append(f"line {i}: digits in say")
        if len(str(l.get("screen") or "").split()) > 6:
            fails.append(f"line {i}: screen over 6 words")
    if not 3 <= len(str(script.get("title") or "").split()) <= 8:
        fails.append("title not 3-8 words")
    tags = script.get("hashtags") or []
    if not 3 <= len(tags) <= 5 or any(not str(t).startswith("#") for t in tags):
        fails.append("hashtags not 3-5 starting with #")
    if "#" in str(script.get("caption") or ""):
        fails.append("hashtag in caption")
    if CTA.search(say) or CTA.search(str(script.get("caption") or "")):
        fails.append("call to action")
    return {"ok": not fails, "fails": fails, "words": words, "seconds": seconds, "lines": len(lines)}


REFEREE_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["errors"],
    "properties": {"errors": {"type": "array", "items": {
        "type": "object", "additionalProperties": False, "required": ["line", "claim", "problem", "severity"],
        "properties": {"line": {"type": "integer"}, "claim": {"type": "string"}, "problem": {"type": "string"},
                       "severity": {"type": "string", "enum": ["wrong", "doubtful"]}}}}},
}

REFEREE_SYSTEM = "You are a strict fact checker. Reply only with JSON matching the given schema."
REFEREE_PROMPT = """Check every factual claim in this short video script (spoken `say` lines, on-screen
`screen` text, title and caption). The video is for {audience}, about {niche}.

List only real problems:
- "wrong": false, a myth stated as fact, or a number, date, name, study or quote that is incorrect or invented.
- "doubtful": contested, unproven but stated as settled, suspiciously precise, or true only with a
  qualifier the script leaves out.
Do not list style, simplifications that stay true, or opinions. `line` is the 1-based line number
(0 for the title or caption). An empty list means the script is factually sound.

Script (JSON):
{script}
"""


def fact_check(llm, script: dict[str, Any], channel: dict[str, Any], model: str, effort: str) -> dict[str, Any]:
    import json
    prompt = REFEREE_PROMPT.format(audience=channel.get("audience") or "", niche=channel.get("niche") or "",
                                   script=json.dumps(script, ensure_ascii=False, indent=1))
    try:
        r = llm.complete_json(system=REFEREE_SYSTEM, prompt=prompt, schema=REFEREE_SCHEMA, model=model, effort=effort)
    except Exception as exc:  # noqa: BLE001 - a failed check is reported, the run goes on
        return {"error": str(exc)}
    errors = r.data.get("errors") or []
    usage = {k: v for k, v in asdict(r).items() if k != "data"}
    return {"wrong": sum(e["severity"] == "wrong" for e in errors),
            "doubtful": sum(e["severity"] == "doubtful" for e in errors), "errors": errors, "usage": usage}
