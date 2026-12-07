"""Stage handlers. Each takes a StageContext and saves one artifact."""
from __future__ import annotations

import json
import logging
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from psycopg.types.json import Jsonb

from studio import bible as bibles
from studio import ending
from studio import slots
from studio.render import captions
from studio import voices as voicing
from studio.languages import is_english, language_brief, language_name, words_per_second
from studio.contracts import Defer, ProviderError, PublishRequest, StageContext
from studio.pipeline import artifact_kind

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



def script_schema(channel: dict[str, Any]) -> dict[str, Any]:
    """SCRIPT_SCHEMA; for a series told in dialogue (or both) every line also has a `speaker`."""
    if not voicing.has_speakers(channel):
        return SCRIPT_SCHEMA
    item = SCRIPT_SCHEMA["properties"]["lines"]["items"]
    lines = {"type": "array", "items": {**item, "required": ["speaker", "say", "screen"],
                                        "properties": {"speaker": {"type": "string"}, **item["properties"]}}}
    return {**SCRIPT_SCHEMA, "properties": {**SCRIPT_SCHEMA["properties"], "lines": lines}}


TELLING_TEXT = {
    "narrator": (
        "How it is told: one narrator tells the whole story. The characters' own words appear only as"
        " short quotes inside the narration (\"Hold the light,\" she says), never as lines of their own."),
    "dialogue": (
        "How it is told: there is NO narrator. The characters speak to each other, and every line is"
        " said by one speaker from the cast: put the name in `speaker`, exactly as written in the"
        " speaker list. Keep lines short, with quick back-and-forth between the characters. Everything"
        " the viewer needs (what happens, where we are, what is at stake) must come through what they"
        " say. `say` holds only the spoken words: no stage directions, no names in front, no quotes"
        " around it."),
    "both": (
        "How it is told: a narrator and the characters. The narrator (speaker \"Narrator\") opens,"
        " sets the place and moves time on, in short lines. The characters speak the key moments"
        " themselves, to each other: put the speaking character's name in `speaker`, exactly as"
        " written in the speaker list. At least half of the lines are the characters'. `say` holds"
        " only the spoken words: no stage directions, no names in front, no quotes around it."),
}


def telling_text(channel: dict[str, Any]) -> str:
    """The instructions on how the story is told, for the {telling} value of writer and reviewer."""
    return TELLING_TEXT[voicing.telling(channel)]


# Reels and long videos have no season bible: the writer invents the cast of each video.
_CAST_RULE = (" Invent a small cast for this one video: two or three characters at most, each with a short"
              " first name, written exactly the same in every line. They are invented people, never real"
              " living people, and what they say follows the same truth rules as the rest of the script.")
VIDEO_TELLING_TEXT = {
    "dialogue": (
        "How this video is told: there is NO narrator. The characters speak to each other, and every"
        " line is said by one of them: put the name in `speaker`." + _CAST_RULE + " Keep lines short,"
        " with quick back-and-forth. Everything the viewer needs (what happens, where we are, what is"
        " at stake, the facts) must come through what they say. `say` holds only the spoken words: no"
        " stage directions, no names in front, no quotes around it. One speaker per line; when"
        " someone else talks, start a new line."),
    "both": (
        "How this video is told: a narrator and a few characters. The narrator (speaker \"Narrator\")"
        " opens, sets the scene and carries the facts, in short lines. The characters speak the key"
        " moments themselves, to each other: put the speaking character's name in `speaker`."
        + _CAST_RULE + " At least half of the lines are the characters'. `say` holds only the spoken"
        " words: no stage directions, no names in front, no quotes around it. One speaker per line."),
}


def is_series(channel: dict[str, Any]) -> bool:
    """A series channel (its prompts have the series {telling}/{cast_voices} blocks)."""
    return bool(channel.get("series"))


def video_telling_text(channel: dict[str, Any]) -> str:
    """{telling} for a Reel or long video: "" for a narrator channel (its prompts stay exactly as
    before), else the block with a blank line in front (the templates put it at the end of a line)."""
    t = voicing.telling(channel)
    return "\n\n" + VIDEO_TELLING_TEXT[t] if t in VIDEO_TELLING_TEXT else ""


def video_cast_voices_text(channel: dict[str, Any]) -> str:
    """{cast_voices} for a Reel or long video: "" for a narrator channel, else the provider's voices
    the invented characters will be given (and the narrator's, for both)."""
    if not voicing.has_speakers(channel):
        return ""
    choices = voicing._default_choices() or dict(voicing.VOICES)
    narrator = (channel.get("voice") or {}).get("name", "")
    choices = {k: v for k, v in choices.items() if k != narrator} or choices
    return ("\n\nVoices the characters are given (each character gets a different one, picked by name;"
            " write characters these voices can play):\n" + voicing.voice_list(choices=choices))


def _speakers_allowed(channel: dict[str, Any], cast: list[dict[str, Any]]) -> list[str]:
    names = [str(c.get("name") or "").strip() for c in cast]
    names = [n for n in names if n]
    return ([voicing.NARRATOR] if voicing.telling(channel) == "both" else []) + names


def cast_voices_text(channel: dict[str, Any], cast: list[dict[str, Any]] | None) -> str:
    """The {cast_voices} value: who may speak and in which voice. 'none' for one-voice channels."""
    if not voicing.has_speakers(channel):
        return "none"
    allowed = _speakers_allowed(channel, cast or [])
    if not allowed:
        return "none (no cast yet: give each character a short name and use it every time)"
    vmap = voicing.voices_for(allowed, cast, (channel.get("voice") or {}).get("name", ""))
    roles = {str(c.get("name") or "").strip(): c.get("role") or "" for c in cast or []}
    rows = []
    for n in allowed:
        who = "tells the story" if n == voicing.NARRATOR else (roles.get(n) or "cast")
        desc = voicing.VOICES.get(vmap.get(n, ""), "")
        rows.append(f"- {n}: {who}" + (f" (voice: {desc})" if desc else ""))
    return "Speakers (use these names exactly in `speaker`):\n" + "\n".join(rows)


REVIEW_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["passed", "notes"],
    "properties": {"passed": {"type": "boolean"},
                   "notes": {"type": "array", "items": {"type": "string"}}},
}

OUTLINE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["series_title", "logline", "episodes"],
    "properties": {
        "series_title": {"type": "string"},
        "logline": {"type": "string"},
        "episodes": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["title", "summary"],
            "properties": {"title": {"type": "string"}, "summary": {"type": "string"}}}},
    },
}

SYSTEM = ("You work on short narrated videos for the channel \"{name}\" "
          "(language: {language}). Follow the instructions and reply only with JSON "
          "matching the given schema.")


def system_prompt(channel: dict[str, Any], name: str | None = None) -> str:
    """SYSTEM for a channel. A non-English channel also hears it here, so prompt files copied before
    they had a Language section still write in the narrator's language."""
    system = SYSTEM.replace("{name}", str(name or channel.get("name") or channel.get("slug"))).replace(
        "{language}", str(channel.get("language") or "en"))
    return " ".join([system, *language_brief(
        channel, "everything the viewer hears or reads (narration, on-screen text, title, caption, hashtags)")])


def fill(template: str, values: dict[str, Any]) -> str:
    """str.replace, not format(): prompt files may contain literal braces (JSON examples)."""
    for key, value in values.items():
        template = template.replace("{" + key + "}", str(value))
    return template


def length_values(video: dict[str, Any] | None, default_max: int = 60) -> dict[str, Any]:
    """{max_seconds}: the hard cap. {target_seconds}: the length to aim for (video.target_seconds,
    else about 85 percent of the cap). target_set: the channel chose a target itself."""
    video = video or {}
    mx = int(video.get("max_seconds") or default_max)
    set_ = video.get("target_seconds")
    tg = min(int(set_), mx) if set_ else round(mx * 0.85)
    return {"max_seconds": mx, "target_seconds": tg, "target_set": bool(set_)}


def append_length(raw: str, prompt: str, values: dict[str, Any], language: Any = "en") -> str:
    """A prompt without {target_seconds} gets the chosen target appended (only when the channel set one)."""
    if not values.get("target_set") or "{target_seconds}" in raw:
        return prompt
    t, mx = int(values["target_seconds"]), int(values["max_seconds"])
    wps = WORDS_PER_SECOND if is_english(language) else words_per_second(language)
    return (prompt.rstrip("\n") + f"\n\nLength target: aim for about {t} seconds of narration "
            f"(about {round(t * wps)} spoken words at {wps} words per second, "
            f"in {language_name(language or 'en')}); never more than {mx} seconds.\n")


def kind_of(entry: dict[str, Any]) -> str:
    return artifact_kind(entry)


def _llm_call(ctx: StageContext, values: dict[str, Any], schema: dict[str, Any]):
    entry = ctx.stage
    raw = (Path(ctx.channel["dir"]) / entry["prompt"]).read_text()
    prompt = fill(raw, values)
    scripted = "lines" in (schema.get("properties") or {}) or schema is REVIEW_SCHEMA
    if scripted and "{telling}" not in raw and voicing.has_speakers(ctx.channel) and values.get("telling"):
        # a prompt copied before the channel chose dialogue/both: say how it is told at the end
        tail = values["telling"] if values["telling"].startswith("\n") else "\n\n" + values["telling"]
        cv = str(values.get("cast_voices") or "")
        if cv and not cv.startswith("\n"):
            cv = "\n\nSpeakers you may use: " + cv
        prompt = prompt.rstrip("\n") + tail + cv + "\n"
    if scripted:        # how every video ends, the channel's website (WP2): appended when not placed
        prompt = ending.append_blocks(raw, prompt, values)
        prompt = append_length(raw, prompt, values, ctx.channel.get("language"))
    llm_cfg = ctx.settings.get("llm", {})
    model_key = entry.get("model", "write")
    system = system_prompt(ctx.channel)
    result = ctx.llm.complete_json(system=system, prompt=prompt, schema=schema,
                                   model=llm_cfg.get("models", {}).get(model_key, model_key),
                                   effort=entry.get("effort") or llm_cfg.get("effort", {}).get(model_key, "medium"),
                                   workdir=ctx.workdir)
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


def _lines_range(ctx: StageContext) -> tuple[int, int]:
    lo, hi = ctx.stage.get("lines") or [4, 8]
    return int(lo), int(hi)


def _script_kind(ctx: StageContext) -> str:
    return ctx.stage.get("input") or "script"


def _base_values(ctx: StageContext) -> dict[str, Any]:
    lo, hi = _lines_range(ctx)
    values = {"topic": ctx.story["topic"], **length_values(ctx.channel["video"]),
              "notes": "", "script_json": "", "min_lines": lo, "max_lines": hi,
              "niche": ctx.channel.get("niche") or "", "audience": ctx.channel.get("audience") or "",
              "idea": ctx.channel.get("idea") or "not given",
              "format": ctx.channel.get("format") or ""}
    outline = ctx.load_artifact("outline") if any(
        e.get("handler", e["stage"]) == "outline" for e in ctx.channel["pipeline"]) else None
    if outline:
        values.update(series_values(json.loads(outline[1]["outline.json"].read_text()),
                                    int(ctx.story.get("episode") or 1), ctx.story["topic"]))
    season = season_bible(ctx)
    values["bible"] = bibles.prompt_text(season, int(ctx.story.get("episode") or 1))
    if is_series(ctx.channel):
        values["telling"] = telling_text(ctx.channel)
        values["cast_voices"] = cast_voices_text(ctx.channel, (season or {}).get("cast"))
    else:
        values["telling"] = video_telling_text(ctx.channel)
        values["cast_voices"] = video_cast_voices_text(ctx.channel)
    values.update(ending.prompt_values(ctx.channel))      # {ending}, {website}: "" when unset
    return values


def story_season(story: dict[str, Any]) -> int | None:
    """The season a story belongs to (meta.season, or the season in its copied outline)."""
    meta = story.get("meta") or {}
    season = meta.get("season") or (meta.get("outline") or {}).get("season")
    return int(season) if season else None


def season_bible(ctx: StageContext) -> dict[str, Any] | None:
    """The approved bible of the story's season, for a channel made from season bibles; else None.
    A story without a season (a preview or run-once) uses the newest approved season."""
    if not bibles.uses_bible(ctx.channel):
        return None
    season = story_season(ctx.story)
    if season is None:
        return bibles.latest_approved(ctx.channel)
    b = bibles.load(ctx.channel, season)
    if not bibles.approved(b):
        raise ProviderError(f"season {season} of channel {ctx.channel.get('slug')} has no approved bible"
                            f" (./studio.sh season approve {ctx.channel.get('slug')})", retryable=False)
    return b


def series_values(outline: dict[str, Any], episode: int, premise: str) -> dict[str, Any]:
    eps = outline.get("episodes") or []
    cur = eps[episode - 1] if 0 < episode <= len(eps) else {"title": "", "summary": ""}
    before = "\n".join(f"- Episode {i + 1}, {e['title']}: {e['summary']}" for i, e in enumerate(eps[:episode - 1]))
    return {"series_title": outline.get("series_title", ""), "premise": outline.get("premise", premise),
            "episode": episode, "episodes": len(eps), "episode_title": cur["title"],
            "episode_summary": cur["summary"], "previously": before or "(this is the first episode)"}


def _gate_notes(ctx: StageContext, kind: str) -> list[str]:
    """Notes of every gate that sends work back to this stage and currently fails."""
    notes: list[str] = []
    for entry in ctx.channel["pipeline"]:
        if entry.get("on_fail") == ctx.stage["stage"]:
            found = ctx.load_artifact(artifact_kind(entry))
            if found and found[0].get("passed") is False:
                notes += [str(n) for n in found[0].get("notes", [])]
    if ctx.stage.get("handler", ctx.stage["stage"]) == "script":     # `story redo --notes` (cli_floor.redo)
        notes += [str(n) for n in (ctx.story.get("meta") or {}).get("redo_notes") or []]
    return notes


def outline(ctx: StageContext) -> None:
    """Serial channels: plan the series once (episode 1), then queue one story per later episode.
    Later episodes copy the plan from their story's meta: no LLM call."""
    kind = kind_of(ctx.stage)
    meta_outline = (ctx.story.get("meta") or {}).get("outline")
    if meta_outline:
        data = meta_outline
    elif bibles.uses_bible(ctx.channel):
        data = _outline_from_bible(ctx)
    else:
        episodes = int((ctx.channel.get("series") or {}).get("episodes", 3))
        data = _llm_call(ctx, {"topic": ctx.story["topic"], "episodes": episodes, "bible": "none",
                               "max_seconds": ctx.channel["video"].get("max_seconds", 60)}, OUTLINE_SCHEMA)
        if len(data.get("episodes", [])) < 1:
            raise ProviderError("outline has no episodes")
        data["premise"] = ctx.story["topic"]
        if ctx.spawn_episodes:
            ctx.spawn_episodes(data)
    ctx.save_artifact(kind, {"outline.json": _write_json(ctx, "outline.json", data)},
                      {"series_title": data.get("series_title"), "episodes": len(data.get("episodes", []))})


def _outline_from_bible(ctx: StageContext) -> dict[str, Any]:
    """A season story's outline is its approved bible (no LLM call); every episode story spawned
    from it carries the season in its meta."""
    b = season_bible(ctx)
    if b is None:
        raise ProviderError(f"channel {ctx.channel.get('slug')} has no approved season bible: write one with"
                            f" ./studio.sh season draft {ctx.channel.get('slug')} and approve it", retryable=False)
    season = int(b["season"])
    data = {**bibles.outline(b), "season": season, "premise": b.get("premise") or ctx.story["topic"]}
    if not data["episodes"]:
        raise ProviderError(f"the bible of season {season} has no episodes", retryable=False)
    if ctx.conn is not None:
        ctx.conn.execute("update stories set meta = meta || jsonb_build_object('season', %s::int) where id = %s",
                         (season, ctx.story["id"]))
    if ctx.spawn_episodes:
        made = ctx.spawn_episodes(data) or []
        if made and ctx.conn is not None:
            ctx.conn.execute("update stories set meta = meta || jsonb_build_object('season', %s::int)"
                             " where id = any(%s)", (season, list(made)))
    return data


def script(ctx: StageContext) -> None:
    kind = kind_of(ctx.stage)
    values = _base_values(ctx)
    notes = _gate_notes(ctx, kind)
    if notes:
        values["notes"] = "\n".join(f"- {n}" for n in notes)
        previous = _read_json(ctx, kind, "script.json")
        if previous:
            values["script_json"] = json.dumps(previous[1], ensure_ascii=False, indent=2)
    data = _llm_call(ctx, values, script_schema(ctx.channel))
    if voicing.has_speakers(ctx.channel):
        _clean_speakers(ctx.channel, data, (season_bible(ctx) or {}).get("cast") or [])
    lo, hi = _lines_range(ctx)
    n = len(data.get("lines", []))
    if not max(2, lo - 2) <= n <= hi + 2:      # a little slack; the prompt asks for lo-hi
        raise ProviderError(f"script has {n} lines, expected {lo}-{hi}")
    ctx.save_artifact(kind, {"script.json": _write_json(ctx, "script.json", data)},
                      {"title": data.get("title"), "lines": n, "rewrite": bool(notes)})


def _clean_speakers(channel: dict[str, Any], data: dict[str, Any], cast: list[dict[str, Any]]) -> None:
    """Every line gets a speaker: a cast name written as in the bible, or Narrator (a missing one)."""
    canon = {n.casefold(): n for n in _speakers_allowed(channel, cast)}
    canon[voicing.NARRATOR.casefold()] = voicing.NARRATOR
    for line in data.get("lines", []):
        sp = str(line.get("speaker") or "").strip().strip(":").strip()
        line["speaker"] = canon.get(sp.casefold(), sp) or voicing.NARRATOR


def review(ctx: StageContext) -> None:
    values = _base_values(ctx)
    found = _read_json(ctx, _script_kind(ctx), "script.json")
    if found is None:
        raise RuntimeError(f"{ctx.stage['stage']}: no {_script_kind(ctx)} artifact")
    values["script_json"] = json.dumps(found[1], ensure_ascii=False, indent=2)
    data = _llm_call(ctx, values, REVIEW_SCHEMA)
    passed = bool(data.get("passed"))
    notes = [str(n) for n in data.get("notes", [])]
    ctx.save_artifact(kind_of(ctx.stage), {"review.json": _write_json(ctx, "review.json", data)},
                      {"passed": passed, "notes": notes})


WORDS_PER_SECOND = 2.6      # narration speed assumed when a preview is cut to preview_seconds


def preview_cut(data: dict[str, Any], seconds: float | None) -> dict[str, Any]:
    """The script with only the leading lines whose narration fits in `seconds` (at least one).
    seconds None: unchanged. Used by voice and render alike, so scenes match the narration."""
    if not seconds:
        return data
    budget, words, keep = float(seconds) * WORDS_PER_SECOND, 0, []
    for line in data.get("lines", []):
        words += len(line["say"].split())
        if keep and words > budget:
            break
        keep.append(line)
    return dict(data, lines=keep)


def _media_script(ctx: StageContext) -> tuple[dict, Any] | None:
    """The script voice and render work from: cut for a preview with preview_seconds."""
    found = _read_json(ctx, _script_kind(ctx), "script.json")
    if found is None:
        return None
    return found[0], preview_cut(found[1], (ctx.story.get("meta") or {}).get("preview_seconds"))


def is_dialogue(lines: list[dict[str, Any]]) -> bool:
    """Lines spoken by more than the narrator (a dialogue or both series)."""
    return any(str(l.get("speaker") or voicing.NARRATOR).casefold() != voicing.NARRATOR.casefold()
               for l in lines)


def speaker_groups(lines: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """Consecutive lines of the same speaker joined: [(speaker, text)]."""
    groups: list[tuple[str, str]] = []
    for line in lines:
        sp = str(line.get("speaker") or voicing.NARRATOR).strip() or voicing.NARRATOR
        text = line["say"].strip()
        if not text:
            continue
        if groups and groups[-1][0] == sp:
            groups[-1] = (sp, groups[-1][1] + " " + text)
        else:
            groups.append((sp, text))
    return groups


def _audio_seconds(path: Path) -> float:
    try:
        return float(probe(path)["duration"])
    except (ValueError, OSError):
        return 0.0


def join_audio(parts: list[Path], gap: float, out_path: Path) -> None:
    """parts joined into one mp3 (24 kHz mono) with `gap` seconds of silence between them."""
    import subprocess
    cmd = ["ffmpeg", "-y", "-loglevel", "error"]
    for p in parts:
        cmd += ["-i", str(p)]
    chains, labels = [], ""
    for i in range(len(parts)):
        pad = f",apad=pad_dur={gap:.3f}" if i < len(parts) - 1 and gap > 0 else ""
        chains.append(f"[{i}:a]aformat=sample_rates=24000:channel_layouts=mono{pad}[a{i}]")
        labels += f"[a{i}]"
    graph = ";".join(chains) + f";{labels}concat=n={len(parts)}:v=0:a=1[out]"
    r = subprocess.run(cmd + ["-filter_complex", graph, "-map", "[out]", "-c:a", "libmp3lame", "-q:a", "2",
                              str(out_path)], capture_output=True, text=True, timeout=300)
    if r.returncode != 0:
        raise ProviderError(f"ffmpeg could not join the voices: {r.stderr[-300:]}", retryable=False)


def voice_dialogue(tts, lines: list[dict[str, Any]], voices: dict[str, str], speed: float,
                   gap: float, out_path: Path, duration=None) -> list[dict[str, Any]]:
    """Each run of one speaker's lines in that speaker's voice, joined with `gap` s between them.
    Returns the words on one timeline, each with its `speaker`."""
    duration = duration or _audio_seconds
    words: list[dict[str, Any]] = []
    parts: list[Path] = []
    offset = 0.0
    groups = speaker_groups(lines)
    for i, (sp, text) in enumerate(groups):
        part = out_path.with_name(f"{out_path.stem}.part{i:02d}.mp3")
        got = tts.synthesize(text=text, voice=voices.get(sp, ""), speed=speed, out_path=part)
        parts.append(part)
        for w in got:
            words.append({**w, "start": round(float(w["start"]) + offset, 3),
                          "end": round(float(w["end"]) + offset, 3), "speaker": sp})
        seconds = duration(part) or (float(got[-1]["end"]) if got else 0.0)
        offset += seconds + (gap if i < len(groups) - 1 else 0.0)
    try:
        if len(parts) == 1:
            parts[0].replace(out_path)
        else:
            join_audio(parts, gap, out_path)
    finally:
        for p in parts:
            p.unlink(missing_ok=True)
    return words


def episode_voices(ctx: StageContext, lines: list[dict[str, Any]]) -> dict[str, str]:
    """Speaker -> voice for this episode's lines (bible cast voices, the narrator the channel's)."""
    cast = (season_bible(ctx) or {}).get("cast") or []
    speakers = [str(l.get("speaker") or voicing.NARRATOR).strip() or voicing.NARRATOR for l in lines]
    return voicing.voices_for(speakers, cast, (ctx.channel.get("voice") or {}).get("name", ""))


def voice(ctx: StageContext) -> None:
    found = _media_script(ctx)
    if found is None:
        raise RuntimeError("voice: no script artifact")
    lines = found[1]["lines"]
    audio = ctx.workdir / "voice.mp3"
    cfg = ctx.channel.get("voice", {})
    meta: dict[str, Any] = {}
    tts = voicing.tts_for(ctx.tts, ctx.channel)
    if is_dialogue(lines):
        vmap = episode_voices(ctx, lines)
        words = voice_dialogue(tts, lines, vmap, float(cfg.get("speed", 1.0)),
                               float(cfg.get("gap_seconds", 0.25)), audio)
        meta["voices"] = vmap
        characters = sum(len(text) for _, text in speaker_groups(lines))
    else:
        narration = " ".join(line["say"].strip() for line in lines)
        words = tts.synthesize(text=narration, voice=cfg.get("name", ""),
                                   speed=float(cfg.get("speed", 1.0)), out_path=audio)
        characters = len(narration)
    if ctx.add_cost:        # the characters sent to the voice provider, priced (docs/costs.md)
        from studio import ledger
        ctx.add_cost(ledger.tts_usage(ctx.settings, characters))
    ctx.save_artifact(kind_of(ctx.stage), {"voice.mp3": audio,
                                           "words.json": _write_json(ctx, "words.json", words)},
                      {"words": len(words), "seconds": words[-1]["end"] if words else 0, **meta})


def render(ctx: StageContext) -> None:
    found = _media_script(ctx)
    voiced = ctx.load_artifact(ctx.stage.get("voice") or "voice")
    if found is None or voiced is None:
        raise RuntimeError("render: needs script and voice artifacts")
    data = found[1]
    _, vfiles = voiced
    if ctx.stage.get("skill"):
        video, cover, meta = render_with_skill(ctx, data, vfiles, voices=(voiced[0] or {}).get("voices"))
        _finish_render(ctx, data, video, cover, meta)
        return
    words = json.loads(vfiles["words.json"].read_text())
    out_dir = ctx.workdir / "out"
    out_dir.mkdir(exist_ok=True)
    result = ctx.render(script=data, audio=vfiles["voice.mp3"], words=words, out_dir=out_dir,
                        video={**ctx.channel["video"], "captions": captions.enabled(ctx.channel),
                               "end_card": ending.card_text(ending.of(ctx.channel))})
    _finish_render(ctx, data, result.video, result.cover)


def _finish_render(ctx: StageContext, data: dict, video: Path, cover: Path,
                   meta: dict[str, Any] | None = None) -> None:
    tags = " ".join("#" + h.lstrip("#") for h in data.get("hashtags", []))
    post = ctx.workdir / "post.txt"
    caption = ending.caption_with_link(data.get("caption", ""), ending.of(ctx.channel))
    post.write_text(f"{caption}\n\n{tags}".strip() + "\n")
    ctx.save_artifact(kind_of(ctx.stage), {"final.mp4": video, "cover.jpg": cover,
                                           "post.txt": post}, {"title": data.get("title"), **(meta or {})})
    if ctx.notify:
        ctx.notify("produced", f"🎬 {ctx.channel['name']}: \"{data.get('title')}\" is ready"
                               f" (story #{ctx.story['id']})", video=video)


# ---------- render with the channel's own Claude Code skill (render stage with skill:) ----------

SKILL_TOOLS = ["Read", "Write", "Edit", "Glob", "Grep", "Bash", "Skill"]
SKILL_PROMPT = """Make ONE finished video for the channel "{name}" with the Claude Code skill `{skill}`.
The skill is installed in this folder as a project skill: .claude/skills/{skill}/ (use the Skill tool,
or read .claude/skills/{skill}/SKILL.md and follow it). This job runs unattended: nobody will answer
questions, so decide for yourself and finish.

In this folder:
- brief.json: the channel (name, niche, audience, language), the video's title and the target
  width, height, fps and length.
- script.json: the approved script: title, hook, and lines (`say` is narrated, `screen` is what the
  viewer should see while it is said).
- voice.mp3: the finished narration, {seconds:.2f} seconds. It IS the video's audio track: use it
  as it is (no new voice, no cuts, no speed change). Music or sound effects under it are fine.
- words.json: when each word is spoken: [{{"word", "start", "end"}}] in seconds, for timing
  {words_use} to the voice.
- When the characters speak (brief.json has `speakers`): each line of script.json and each word of
  words.json has a `speaker`. brief.json `speakers` gives each one's voice and look: draw every
  character exactly as described, the same in every episode, and make clear who is talking.

The result:
- out/final.mp4: {width}x{height}, {fps} fps, H.264 video with AAC audio, exactly as long as
  voice.mp3 ({seconds:.2f} s, within half a second), with voice.mp3 as its audio.
- out/cover.jpg: a {width}x{height} still for the thumbnail.
{captions_rule}{style_rule}{render_rule}
Work only inside this folder. Skip any step of the skill this job cannot or must not do here
(asking the user, making a voice, uploading or posting, paid services that need keys you don't
have): the voice is done and publishing happens elsewhere. Before you finish, check the file with
ffprobe. Then reply with one short paragraph: what you made and the two file paths."""


CAPTIONS_RULE = """- No captions of your own: reel-studio burns word-by-word captions (and the speaker's name on
  dialogue lines) into out/final.mp4 after you finish. Do NOT draw captions, subtitles or any
  on-screen text of the spoken words, and keep the bottom of the frame from y={top} px down free of
  text and important detail (that is where the captions go). Titles and labels that are not the
  narration are fine above it.
"""


STYLE_RULE = """- Use the skill's style "{style}" for every picture (the channel chose it): pick it as the skill
  describes picking a style, and do not ask or switch to another.
"""


CPU_RENDER_RULE = """- This computer has no graphics card: a browser here draws WebGL/3D in software, on the CPU, and
  that is slow. If the skill renders frames in a browser: run at most {browsers} at a time (the
  renderer's workers / concurrency option) and draw the frames at {rw}x{rh}{scale_up}. Use the
  Chromium in $CHROME (Playwright reads $PLAYWRIGHT_CHROME, Puppeteer $PUPPETEER_EXECUTABLE_PATH);
  don't download another browser.
"""
GPU_RENDER_RULE = """- If the skill renders frames in a browser, run at most {browsers} at a time (the renderer's
  workers / concurrency option).
"""
HELPER_RULE = """- This computer's graphics chip is outside this container, behind the `gpu-render` command. When
  the frames are ready to render with {skill}'s renderer, don't run it here: run
  `gpu-render {skill} <film folder> --fps {fps} --size {w}x{h} --workers 2 --out <video file> --repo <your
  {skill} checkout>` (the same options; it sends the folder to the host, draws the frames on the
  graphics chip in a minute or two and writes the same silent video), then go on with the skill's
  next step (adding the audio). The film folder must hold everything the page loads, apart from the
  {skill} toolkit itself. If gpu-render fails, render here instead, like this:
"""
WAIT_RULE = """- A long command (a render can take {minutes} minutes or more here) goes in the background with a
  log and an exit file, e.g. `(timeout {limit}m <command> > render.log 2>&1; echo $? > render.exit) &`,
  then wait with `until [ -f render.exit ]; do sleep 15; done` in calls shorter than the Bash tool's
  time limit, and read the end of render.log. Never wait by looking for the command's name with
  pgrep or ps: that also finds your own waiting command, so the wait never ends.
"""


def render_settings(settings: dict[str, Any] | None) -> dict[str, Any]:
    """studio.yaml `agent.render`: {gpu, browsers, long_side} with the defaults that work on any
    computer (no GPU in the agent container: software WebGL, one browser, frames at full size; on an
    M-series Mac one browser draws ~1.85 frames/s at 1080x1920, the same as at 720x1280, two add ~15%
    and three or four at 1080x1920 time out on the first frame)."""
    conf = ((settings or {}).get("agent") or {}).get("render") or {}
    gpu = conf.get("gpu") is True or str(conf.get("gpu")).lower() in ("true", "1", "yes")
    try:
        browsers = max(1, int(conf.get("browsers") or (2 if gpu else 1)))
    except (TypeError, ValueError):
        browsers = 1
    try:
        long_side = max(240, int(conf.get("long_side") or 1920))
    except (TypeError, ValueError):
        long_side = 1920
    return {"gpu": gpu, "browsers": browsers, "long_side": long_side}


def render_size(width: int, height: int, long_side: int) -> tuple[int, int]:
    """The channel's size scaled so its long side is at most long_side (even numbers, for H.264)."""
    big = max(width, height)
    if big <= long_side:
        return width, height
    f = long_side / big
    return max(2, round(width * f / 2) * 2), max(2, round(height * f / 2) * 2)


def gpu_helper_for(skill: str) -> bool:
    """Is the host's GPU render helper reachable with a hardware GPU for this skill's renderer?"""
    from studio.gpuhost import client
    try:
        return client.available(skill)
    except Exception:  # noqa: BLE001 - no helper: render on the CPU
        return False


def render_rule(video: dict[str, Any], rs: dict[str, Any], timeout_minutes: float,
                helper: str | None = None) -> str:
    """How to render on this machine (CPU or GPU) and how to wait for a long render. helper: the
    skill's name when the host's GPU render helper can draw its frames (studio/gpuhost)."""
    w, h = int(video.get("width") or 1080), int(video.get("height") or 1920)
    limit = max(5, int(timeout_minutes) - 8)
    wait = WAIT_RULE.format(minutes=5 if rs["gpu"] else 20, limit=limit)
    if rs["gpu"]:
        return GPU_RENDER_RULE.format(browsers=rs["browsers"]) + wait
    first = HELPER_RULE.format(skill=helper, fps=video.get("fps", 30), w=w, h=h) if helper else ""
    rw, rh = render_size(w, h, rs["long_side"])
    up = "" if (rw, rh) == (w, h) else (f", then scale the finished video up to {w}x{h} with ffmpeg"
                                        f" (-vf scale={w}:{h}:flags=lanczos), keeping voice.mp3 as its audio")
    return first + CPU_RENDER_RULE.format(browsers=rs["browsers"], rw=rw, rh=rh, scale_up=up) + wait


def skill_prompt(name: str, skill: str, seconds: float, video: dict[str, Any], with_captions: bool,
                 style: str | None = None, render: dict[str, Any] | None = None,
                 timeout_minutes: float = 60, gpu_helper: bool = False) -> str:
    """The prompt for the skill's agent. With captions on (the default) it tells the skill to leave
    the captions and their part of the frame to reel-studio; with captions off it says nothing about them.
    `render` (render_settings) says how to render on this machine and how to wait for a long render."""
    w, h = video.get("width"), video.get("height")
    if with_captions:
        words_use, rule = "pictures", CAPTIONS_RULE.format(top=captions.keep_clear_from(video))
    else:
        words_use, rule = "pictures and captions", ""
    return SKILL_PROMPT.format(name=name, skill=skill, seconds=seconds, width=w, height=h,
                               fps=video.get("fps", 30), words_use=words_use, captions_rule=rule,
                               style_rule=STYLE_RULE.format(style=style) if style else "",
                               render_rule=render_rule(video, render or render_settings(None), timeout_minutes,
                                                       helper=skill if gpu_helper else None))


def probe(path: Path) -> dict[str, Any]:
    """ffprobe: {"duration", "width", "height", "audio"}."""
    import subprocess
    proc = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                           "format=duration:stream=codec_type,width,height", "-of", "json", str(path)],
                          capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise ValueError(f"ffprobe cannot read {path.name}: {proc.stderr.strip()[-200:]}")
    info = json.loads(proc.stdout or "{}")
    streams = info.get("streams") or []
    vid = next((st for st in streams if st.get("codec_type") == "video"), {})
    return {"duration": float((info.get("format") or {}).get("duration") or 0),
            "width": vid.get("width"), "height": vid.get("height"),
            "audio": any(st.get("codec_type") == "audio" for st in streams)}


def check_skill_video(out_dir: Path, video: dict[str, Any], seconds: float,
                      tolerance: float = 0.5, probe_fn=None) -> list[str]:
    """What is wrong with out/final.mp4 (empty list: it passes)."""
    final = out_dir / "final.mp4"
    if not final.is_file() or final.stat().st_size == 0:
        return [f"{final.relative_to(out_dir.parent)} was not written"]
    try:
        got = (probe_fn or probe)(final)
    except (ValueError, OSError) as e:
        return [str(e)]
    problems = []
    w, h = int(video.get("width") or 0), int(video.get("height") or 0)
    if w and h and (got.get("width"), got.get("height")) != (w, h):
        problems.append(f"out/final.mp4 is {got.get('width')}x{got.get('height')}, it must be {w}x{h}")
    if not got.get("audio"):
        problems.append("out/final.mp4 has no audio track: voice.mp3 must be its audio")
    if abs(float(got.get("duration") or 0) - seconds) > tolerance:
        problems.append(f"out/final.mp4 is {float(got.get('duration') or 0):.2f} s long, it must match"
                        f" voice.mp3: {seconds:.2f} s (within {tolerance} s)")
    return problems


def _cover_from_video(final: Path, cover: Path, seconds: float) -> None:
    import subprocess
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-ss", f"{min(1.0, seconds / 2):.2f}", "-i", str(final),
                    "-frames:v", "1", "-q:v", "3", str(cover)], capture_output=True, timeout=120)


def render_with_skill(ctx: StageContext, data: dict, vfiles: dict[str, Path], probe_fn=None,
                      voices: dict[str, str] | None = None, burn_fn=None):
    """The render stage of a channel whose videos its own Claude Code skill makes (`skill:` on the
    stage, role agent). One agent (`claude -p`) gets a work folder with the script, voice and word
    times and the skill as a project skill; its video is checked with ffprobe, sent back to the
    same agent once with what is wrong, then the job fails. Returns (final.mp4, cover.jpg, meta)."""
    import shutil

    from studio import skills
    agent = (ctx.extra or {}).get("agent")
    if agent is None:
        raise ProviderError("this render uses the channel's skill: it runs on agent workers"
                            " (./studio.sh up starts them; or add compose.agent.yaml)", retryable=False)
    st, ch = ctx.stage, ctx.channel
    src = Path(ch["dir"]) / st["skill"]
    if not (src / "SKILL.md").is_file():
        raise ProviderError(f"no SKILL.md in {src}: add the skill again with ./studio.sh channel create"
                            f" {ch['slug']} ... --skill <folder-or-url> --update", retryable=False)
    name = skills.skill_name(src)
    work = ctx.workdir / "skill-job"
    out_dir = work / "out"
    out_dir.mkdir(parents=True)
    shutil.copytree(src, work / ".claude" / "skills" / name, ignore=shutil.ignore_patterns(".git"))
    shutil.copy(vfiles["voice.mp3"], work / "voice.mp3")
    shutil.copy(vfiles["words.json"], work / "words.json")
    (work / "script.json").write_text(json.dumps(data, ensure_ascii=False, indent=1))
    video = ch["video"]
    try:
        seconds = (probe_fn or probe)(work / "voice.mp3")["duration"]
    except (ValueError, OSError):
        seconds = 0.0
    if not seconds:
        words = json.loads(vfiles["words.json"].read_text() or "[]")
        seconds = float(words[-1]["end"]) if words else 0.0
    brief = {"channel": {"name": ch.get("name"), "niche": ch.get("niche"), "audience": ch.get("audience"),
                         "language": ch.get("language", "en")},
             "title": data.get("title"), "hook": data.get("hook"),
             "video": {"width": video.get("width"), "height": video.get("height"), "fps": video.get("fps", 30),
                       "seconds": round(seconds, 3), "max_seconds": video.get("max_seconds"),
                       "palette": video.get("palette"), "accent": video.get("accent")},
             "files": {"script": "script.json", "voice": "voice.mp3", "words": "words.json",
                       "out": ["out/final.mp4", "out/cover.jpg"]}}
    season = season_bible(ctx)
    if season:          # the same cast and places, looking the same, in every episode of the season
        brief["season"] = {"number": season.get("season"), "title": season.get("title"),
                           "episode": int(ctx.story.get("episode") or 1),
                           "cast": season.get("cast") or [], "places": season.get("places") or []}
    lines = data.get("lines") or []
    if is_dialogue(lines):  # who says each line, in which voice, and how they look: the same every episode
        vmap = voices or episode_voices(ctx, lines)
        looks = {str(c.get("name") or "").strip(): c.get("look") or "" for c in (season or {}).get("cast") or []}
        brief["telling"] = voicing.telling(ch)
        brief["voices"] = vmap
        brief["lines"] = [{"speaker": l.get("speaker") or voicing.NARRATOR, "say": l.get("say", ""),
                           "screen": l.get("screen", "")} for l in lines]
        brief["speakers"] = [{"name": n, "voice": v, "look": looks.get(n, ""),
                              "narrator": n == voicing.NARRATOR} for n, v in vmap.items()]
    if not is_english(ch.get("language")):
        brief["language_rule"] = " ".join(language_brief(ch, "every word shown on screen"))
    with_captions = captions.enabled(ch)
    if with_captions:       # reel-studio burns them in afterwards (owner 2026-12-02)
        brief["captions"] = {"by": "reel-studio", "draw_none_yourself": True,
                             "keep_clear_from_y": captions.keep_clear_from(video)}
    card = ending.card_text(ending.of(ch))
    if card:                # the end card: burned with the captions, else drawn by the skill
        brief["end_card"] = {"text": card, "seconds": captions.END_CARD_SECONDS,
                             "by": "reel-studio" if with_captions else "you"}
    (work / "brief.json").write_text(json.dumps(brief, ensure_ascii=False, indent=1))
    model = (ch.get("models") or {}).get(st.get("model") or "sonnet", st.get("model") or "sonnet")
    timeout = float(st.get("timeout_minutes", 60)) * 60
    tolerance = float(st.get("tolerance_seconds", 0.5))
    look = ch.get("look") if isinstance(ch.get("look"), dict) else {}
    rs = render_settings(ctx.settings)
    prompt = skill_prompt(ch.get("name"), name, seconds, video, with_captions, style=look.get("style"),
                          render=rs, timeout_minutes=timeout / 60,
                          gpu_helper=not rs["gpu"] and gpu_helper_for(name))
    run = dict(cwd=work, model=model, effort=st.get("effort", ""), tools=SKILL_TOOLS, timeout=timeout,
               env=(ctx.extra or {}).get("agent_env"))
    res = agent.run(prompt=prompt, **run)
    ctx.add_cost(res)
    log.info("story %s: skill %s: %s", ctx.story["id"], name, res.text[-500:])
    problems = check_skill_video(out_dir, video, seconds, tolerance, probe_fn)
    tries = 1
    if problems:
        tries = 2
        log.warning("story %s: skill %s video failed the check, sending it back: %s",
                    ctx.story["id"], name, "; ".join(problems))
        res = agent.run(prompt="The check of your video failed:\n- " + "\n- ".join(problems)
                        + "\nFix it (out/final.mp4 and out/cover.jpg, same rules as before), check it with"
                          " ffprobe and reply when it is done.", resume=res.session_id, **run)
        ctx.add_cost(res)
        problems = check_skill_video(out_dir, video, seconds, tolerance, probe_fn)
    if problems:
        raise ProviderError(f"the skill {name!r} did not make a usable video after {tries} tries: "
                            + "; ".join(problems), retryable=False)
    final, cover = out_dir / "final.mp4", out_dir / "cover.jpg"
    if not cover.is_file() or cover.stat().st_size == 0:
        _cover_from_video(final, cover, seconds)
        if not cover.is_file():
            raise ProviderError(f"the skill {name!r} wrote no out/cover.jpg and none could be cut from"
                                " the video", retryable=False)
    meta: dict[str, Any] = {"skill": name, "skill_tries": tries}
    if with_captions:       # after the cover: the thumbnail stays as the skill made it
        try:
            (burn_fn or captions.burn)(final, work / "words.json", {**video, "end_card": card},
                                       language=ch.get("language"))
            meta["captions"] = "burned"
        except (RuntimeError, OSError, ValueError, subprocess.TimeoutExpired) as e:
            # every video has captions: no burn, no video (owner 2026-12-02)
            raise ProviderError(f"captions could not be burned into the skill's video: {e}",
                                retryable=isinstance(e, subprocess.TimeoutExpired)) from e
    return final, cover, meta


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _wait_for_previous_episode(ctx: StageContext) -> None:
    """Episodes go out in order: episode n waits until episode n-1 has a posting time."""
    story = ctx.story
    if not story.get("series_id") or int(story.get("episode") or 1) <= 1:
        return
    prev = ctx.conn.execute(
        "select s.id, s.status, p.slot_at from stories s left join posts p on p.story_id = s.id"
        " where s.series_id = %s and s.episode = %s", (story["series_id"], int(story["episode"]) - 1)).fetchone()
    if prev is None or prev["slot_at"] is not None or prev["status"] == "done":
        return          # booked, or finished without a post (publisher turned on mid-series)
    if prev["status"] in ("failed", "parked"):
        raise ProviderError(f"episode {int(story['episode']) - 1} (story #{prev['id']}) is {prev['status']};"
                            " fix or re-run it first", retryable=False)
    raise Defer(_now() + timedelta(minutes=10), f"waiting for episode {int(story['episode']) - 1} to be scheduled")


def _with_captions(platforms: list[dict[str, Any]], path: Path | None) -> list[dict[str, Any]]:
    """platforms with each one's own caption from captions.json ({platform: text}, set on the post
    panel) in its settings, unless channel.yaml already gives it one."""
    try:
        own = json.loads(path.read_text()) if path else {}
    except (OSError, ValueError):
        own = {}
    if not isinstance(own, dict) or not own:
        return platforms
    out = []
    for p in platforms:
        text = own.get(str(p.get("platform") or "").lower())
        settings = dict(p.get("settings") or {})
        if text and not settings.get("caption"):
            p = {**p, "settings": {**settings, "caption": text}}
        out.append(p)
    return out


def _with_post(platforms: list[dict[str, Any]], path: Path | None, provider: str) -> list[dict[str, Any]]:
    """platforms narrowed to the post's own list and given its own settings (post.json, set by
    `post platforms` / `post settings`; studio/post_edit.py)."""
    from studio import post_edit
    try:
        data = json.loads(path.read_text()) if path else {}
    except (OSError, ValueError):
        data = {}
    return post_edit.apply(platforms, data, provider) if isinstance(data, dict) and data else platforms


def publish(ctx: StageContext) -> None:
    """Book the finished video into the channel's schedule, then hand it to the publisher shortly
    before its time (studio/scheduler.py). Until the handoff the post stays ours: `post move`,
    `post unschedule` and the rest change it, and wake this job, which waits again for the new time."""
    from studio import scheduler
    conf = ctx.channel.get("publish") or {}
    found = _read_json(ctx, _script_kind(ctx), "script.json")
    video = ctx.load_artifact(ctx.stage.get("video") or "video")
    if found is None or video is None:
        raise RuntimeError("publish: needs script and video artifacts")
    if (ctx.channel.get("review") or {}).get("human") and not (ctx.story.get("meta") or {}).get("approved"):
        # the review gate: a person watches it first (`story approve` wakes this job, `story redo` remakes it)
        raise Defer(_now() + timedelta(days=1), f"held for your review: ./studio.sh story approve {ctx.story['id']}")
    if ctx.publisher is None or not conf.get("platforms"):
        why = "no publisher configured" if ctx.publisher is None else "no platforms in channel.yaml publish:"
        ctx.save_artifact(kind_of(ctx.stage), {"publish.json": _write_json(ctx, "publish.json", {"posted": False, "reason": why})},
                          {"posted": False, "reason": why})
        return
    has_target = getattr(ctx.publisher, "has_target", None)
    if has_target and not has_target(ctx.conn, ctx.channel["slug"], conf["platforms"]):
        first = str(conf["platforms"][0].get("platform") or "youtube")
        why = f"no account connected: ./studio.sh account connect {first} --channel {ctx.channel['slug']}"
        # hold the finished video instead of finishing "done" with nothing posted: it goes out once an
        # account is connected (accounts.assign wakes this job). A held story is not in flight
        # (orchestrator.BOOKED), so the channel keeps making videos; the owner is told once per channel.
        if not (ctx.story.get("meta") or {}).get("no_account_held"):
            told = ctx.conn.execute("select 1 from stories where channel = %s and status = 'active' and id <> %s"
                                    " and coalesce((meta->>'no_account_held')::boolean, false)",
                                    (ctx.channel["slug"], ctx.story["id"])).fetchone()
            ctx.conn.execute("update stories set meta = meta || '{\"no_account_held\": true}'::jsonb"
                             " where id = %s", (ctx.story["id"],))
            if ctx.notify and not told:
                ctx.notify("problem", f"{ctx.channel['name']}: \"{req_title(found[1], ctx)}\" is ready but not"
                                      f" posted, {why}")
        raise Defer(_now() + timedelta(hours=6), f"held, {why}")
    _wait_for_previous_episode(ctx)
    provider = str((ctx.settings.get("publish") or {}).get("provider") or type(ctx.publisher).__name__)
    now = _now()
    row = scheduler.book(ctx.conn, ctx.story, conf, provider, title=req_title(found[1], ctx), now=now)
    if row is None:
        until = slots.window_reopens(now, conf)
        raise Defer(until, f"no free slot in the next {conf.get('days_ahead', 7)} days")
    if row["status"] == "ready":
        raise Defer(now + timedelta(days=1), "held for a time: ./studio.sh post book (the channel holds finished videos)")
    if row["status"] == "scheduled":
        due = row["slot_at"] - scheduler.handoff(conf)
        if "handoff_minutes" not in conf and getattr(ctx.publisher, "handoff_minutes", None) is not None:
            due = row["slot_at"] - timedelta(minutes=float(ctx.publisher.handoff_minutes))  # direct: hours early
        if now < due:
            raise Defer(due, f"booked for {row['slot_at'].isoformat()}; handed to the publisher at {due.isoformat()}")
        late = timedelta(minutes=float(conf.get("late_minutes", 120)))
        if row["slot_at"] < now - late:          # the stack was down past its time: take a new one
            free = scheduler.free_slots(ctx.conn, row["channel"], conf, now, limit=1)
            new = free[0] if free else None
            with ctx.conn.transaction():
                ctx.conn.execute("update posts set slot_at = %s, status = %s, updated_at = now() where id = %s",
                                 (new, "scheduled" if new else "ready", row["id"]))
                scheduler.log_change(ctx.conn, row["id"], "auto", "move", scheduler._snap(row),
                                     {"status": "scheduled" if new else "ready",
                                      "slot_at": new.isoformat() if new else None})
            raise Defer(now, f"missed {row['slot_at'].isoformat()} by more than {late}; rebooked")
        _, vfiles = video
        script_data = found[1]
        when = max(row["slot_at"], now + timedelta(minutes=1))
        req = PublishRequest(story_id=ctx.story["id"], channel=ctx.channel["slug"],
                             title=script_data.get("title") or ctx.story["topic"],
                             caption=vfiles["post.txt"].read_text().strip() if "post.txt" in vfiles
                             else script_data.get("caption", ""),
                             video=vfiles["final.mp4"], cover=vfiles.get("cover.jpg"),
                             when=when, platforms=_with_post(_with_captions(conf["platforms"], vfiles.get("captions.json")),
                                                      vfiles.get("post.json"), provider))
        try:
            result = ctx.publisher.publish(req)
        except ProviderError as exc:
            if not exc.retryable:      # give the slot back to the next video
                ctx.conn.execute("delete from posts where id = %s and status = 'scheduled'", (row["id"],))
            raise
        row = ctx.conn.execute("update posts set ref = %s, detail = %s, posted_at = now(), status = 'handed',"
                               " slot_at = %s, updated_at = now() where id = %s returning *",
                               (result.ref, Jsonb(result.detail), when, row["id"])).fetchone()
    when = row["slot_at"].astimezone(slots.ZoneInfo(conf["timezone"]))
    out = {"posted": True, "provider": row["provider"], "ref": row["ref"], "slot": row["slot_at"].isoformat(),
           "platforms": [p["platform"] for p in _with_post(conf["platforms"], video[1].get("post.json"), provider)]}
    ctx.save_artifact(kind_of(ctx.stage), {"publish.json": _write_json(ctx, "publish.json", {**out, "detail": row["detail"]})}, out)
    if ctx.notify:
        ctx.notify("uploaded", f"📅 {ctx.channel['name']}: \"{req_title(found[1], ctx)}\" scheduled for "
                               f"{when:%a %d %b %H:%M} ({conf['timezone']}) on {', '.join(out['platforms'])}")


def req_title(script_data: dict[str, Any], ctx: StageContext) -> str:
    return script_data.get("title") or ctx.story["topic"]


HANDLERS: dict[str, Callable[[StageContext], None]] = {
    "outline": outline, "script": script, "review": review, "voice": voice, "render": render,
    "publish": publish,
}
