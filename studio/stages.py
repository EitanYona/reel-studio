"""Stage handlers. Each takes a StageContext and saves one artifact."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from studio.contracts import ProviderError, StageContext
from studio.pipeline import stage_entry

SCRIPT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["title", "hook", "lines", "caption", "hashtags"],
    "properties": {
        "title": {"type": "string"},
        "hook": {"type": "string"},
        # line count (4-8) is asked for in the prompt and checked in write_script: structured outputs
        # don't accept arbitrary minItems/maxItems
        "lines": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["say", "screen"],
            "properties": {"say": {"type": "string"}, "screen": {"type": "string"}}}},
        "caption": {"type": "string"},
        "hashtags": {"type": "array", "items": {"type": "string"}},
    },
}

REVIEW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["passed", "notes"],
    "properties": {"passed": {"type": "boolean"},
                   "notes": {"type": "array", "items": {"type": "string"}}},
}

SYSTEM = ("You work on short narrated vertical videos for the channel \"{name}\" "
          "(language: {language}). Follow the instructions and reply only with JSON "
          "matching the given schema.")


def fill(template: str, values: dict[str, Any]) -> str:
    """str.replace, not format(): prompt files may contain literal braces (JSON examples)."""
    for key, value in values.items():
        template = template.replace("{" + key + "}", str(value))
    return template


def _llm_call(ctx: StageContext, stage: str, values: dict[str, Any], schema: dict[str, Any]):
    entry = stage_entry(ctx.channel, stage)
    prompt = fill((Path(ctx.channel["dir"]) / entry["prompt"]).read_text(), values)
    llm_cfg = ctx.settings.get("llm", {})
    model_key = entry.get("model", "write")
    system = SYSTEM.replace("{name}", ctx.channel["name"]).replace(
        "{language}", ctx.channel.get("language", "en"))
    result = ctx.llm.complete_json(system=system, prompt=prompt, schema=schema,
                                   model=llm_cfg.get("models", {}).get(model_key, model_key),
                                   effort=llm_cfg.get("effort", {}).get(model_key, "medium"))
    ctx.add_cost(result)
    return result.data


def _read_json(ctx: StageContext, kind: str, name: str) -> tuple[dict, Any] | None:
    found = ctx.load_artifact(kind)
    if found is None:
        return None
    meta, files = found
    return meta, json.loads(files[name].read_text())


def _write_json(ctx: StageContext, name: str, data: Any) -> Path:
    path = ctx.workdir / name
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2))
    return path


def _base_values(ctx: StageContext) -> dict[str, Any]:
    return {"topic": ctx.story["topic"], "max_seconds": ctx.channel["video"].get("max_seconds", 60),
            "notes": "", "script_json": ""}


def script(ctx: StageContext) -> None:
    values = _base_values(ctx)
    review = _read_json(ctx, "review", "review.json")
    previous = _read_json(ctx, "script", "script.json")
    if review and review[1].get("passed") is False:
        values["notes"] = "\n".join(f"- {n}" for n in review[1].get("notes", []))
        if previous:
            values["script_json"] = json.dumps(previous[1], ensure_ascii=False, indent=2)
    data = _llm_call(ctx, "script", values, SCRIPT_SCHEMA)
    if not 2 <= len(data.get("lines", [])) <= 10:
        raise ProviderError(f"script has {len(data.get('lines', []))} lines, expected 4-8")
    ctx.save_artifact("script", {"script.json": _write_json(ctx, "script.json", data)},
                      {"title": data.get("title"), "lines": len(data.get("lines", [])),
                       "rewrite": bool(values["notes"])})


def review(ctx: StageContext) -> None:
    values = _base_values(ctx)
    found = _read_json(ctx, "script", "script.json")
    if found is None:
        raise RuntimeError("review: no script artifact")
    values["script_json"] = json.dumps(found[1], ensure_ascii=False, indent=2)
    data = _llm_call(ctx, "review", values, REVIEW_SCHEMA)
    passed = bool(data.get("passed"))
    notes = [str(n) for n in data.get("notes", [])]
    ctx.save_artifact("review", {"review.json": _write_json(ctx, "review.json", data)},
                      {"passed": passed, "notes": notes})


def voice(ctx: StageContext) -> None:
    found = _read_json(ctx, "script", "script.json")
    if found is None:
        raise RuntimeError("voice: no script artifact")
    narration = " ".join(line["say"].strip() for line in found[1]["lines"])
    audio = ctx.workdir / "voice.mp3"
    cfg = ctx.channel.get("voice", {})
    words = ctx.tts.synthesize(text=narration, voice=cfg.get("name", ""),
                               speed=float(cfg.get("speed", 1.0)), out_path=audio)
    ctx.save_artifact("voice", {"voice.mp3": audio,
                                "words.json": _write_json(ctx, "words.json", words)},
                      {"words": len(words), "seconds": words[-1]["end"] if words else 0})


def render(ctx: StageContext) -> None:
    found = _read_json(ctx, "script", "script.json")
    voiced = ctx.load_artifact("voice")
    if found is None or voiced is None:
        raise RuntimeError("render: needs script and voice artifacts")
    data = found[1]
    _, vfiles = voiced
    words = json.loads(vfiles["words.json"].read_text())
    out_dir = ctx.workdir / "out"
    out_dir.mkdir(exist_ok=True)
    result = ctx.render(script=data, audio=vfiles["voice.mp3"], words=words,
                        out_dir=out_dir, video=ctx.channel["video"])
    tags = " ".join("#" + h.lstrip("#") for h in data.get("hashtags", []))
    post = ctx.workdir / "post.txt"
    post.write_text(f"{data.get('caption', '').strip()}\n\n{tags}".strip() + "\n")
    ctx.save_artifact("video", {"final.mp4": result.video, "cover.jpg": result.cover,
                                "post.txt": post}, {"title": data.get("title")})


HANDLERS: dict[str, Callable[[StageContext], None]] = {
    "script": script, "review": review, "voice": voice, "render": render,
}
