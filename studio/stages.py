"""Stage handlers. Each takes a StageContext and saves one artifact."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from psycopg.types.json import Jsonb

from studio import slots
from studio.contracts import Defer, ProviderError, PublishRequest, StageContext
from studio.pipeline import stage_entry

log = logging.getLogger("studio.stages")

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
    if ctx.notify:
        ctx.notify("produced", f"🎬 {ctx.channel['name']}: \"{data.get('title')}\" is ready"
                               f" (story #{ctx.story['id']})", video=result.video)


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _take_slot(ctx: StageContext, conf: dict[str, Any], provider: str) -> dict[str, Any]:
    """This story's slot: the one it already holds, else the next free one. Race-safe through
    unique (channel, slot_at); raises Defer when the next days_ahead days are full."""
    conn, story, slug = ctx.conn, ctx.story, ctx.channel["slug"]
    now = _now()
    row = conn.execute("select * from posts where story_id = %s", (story["id"],)).fetchone()
    lead = float(conf.get("lead_minutes", 15))
    if row and row["ref"] is None and (row["slot_at"] - now).total_seconds() < lead * 60:
        conn.execute("delete from posts where id = %s", (row["id"],))   # missed it: take a later one
        row = None
    if row:
        return row
    for slot in slots.candidate_slots(now, conf):
        row = conn.execute("insert into posts (story_id, channel, slot_at, provider) values (%s, %s, %s, %s)"
                           " on conflict do nothing returning *", (story["id"], slug, slot, provider)).fetchone()
        if row:
            return row
    until = slots.window_reopens(now, conf)
    raise Defer(until, f"no free slot in the next {conf.get('days_ahead', 7)} days")


def publish(ctx: StageContext) -> None:
    """Schedule the finished video in the channel's next free posting slot."""
    conf = ctx.channel.get("publish") or {}
    found = _read_json(ctx, "script", "script.json")
    video = ctx.load_artifact("video")
    if found is None or video is None:
        raise RuntimeError("publish: needs script and video artifacts")
    if ctx.publisher is None or not conf.get("platforms"):
        why = "no publisher configured" if ctx.publisher is None else "no platforms in channel.yaml publish:"
        ctx.save_artifact("publish", {"publish.json": _write_json(ctx, "publish.json", {"posted": False, "reason": why})},
                          {"posted": False, "reason": why})
        return
    provider = str((ctx.settings.get("publish") or {}).get("provider") or type(ctx.publisher).__name__)
    row = _take_slot(ctx, conf, provider)
    if row["ref"] is None:
        _, vfiles = video
        script_data = found[1]
        req = PublishRequest(story_id=ctx.story["id"], channel=ctx.channel["slug"],
                             title=script_data.get("title") or ctx.story["topic"],
                             caption=vfiles["post.txt"].read_text().strip() if "post.txt" in vfiles
                             else script_data.get("caption", ""),
                             video=vfiles["final.mp4"], cover=vfiles.get("cover.jpg"),
                             when=row["slot_at"], platforms=conf["platforms"])
        try:
            result = ctx.publisher.publish(req)
        except ProviderError as exc:
            if not exc.retryable:      # give the slot back to the next video
                ctx.conn.execute("delete from posts where id = %s and ref is null", (row["id"],))
            raise
        row = ctx.conn.execute("update posts set ref = %s, detail = %s, posted_at = now() where id = %s"
                               " returning *", (result.ref, Jsonb(result.detail), row["id"])).fetchone()
    when = row["slot_at"].astimezone(slots.ZoneInfo(conf["timezone"]))
    out = {"posted": True, "provider": row["provider"], "ref": row["ref"], "slot": row["slot_at"].isoformat(),
           "platforms": [p["platform"] for p in conf["platforms"]]}
    ctx.save_artifact("publish", {"publish.json": _write_json(ctx, "publish.json", {**out, "detail": row["detail"]})}, out)
    if ctx.notify:
        ctx.notify("uploaded", f"📅 {ctx.channel['name']}: \"{req_title(found[1], ctx)}\" scheduled for "
                               f"{when:%a %d %b %H:%M} ({conf['timezone']}) on {', '.join(out['platforms'])}")


def req_title(script_data: dict[str, Any], ctx: StageContext) -> str:
    return script_data.get("title") or ctx.story["topic"]


HANDLERS: dict[str, Callable[[StageContext], None]] = {
    "script": script, "review": review, "voice": voice, "render": render, "publish": publish,
}
