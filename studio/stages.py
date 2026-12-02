"""Stage handlers. Each takes a StageContext and saves one artifact."""
from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

from psycopg.types.json import Jsonb

from studio import bible as bibles
from studio import slots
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


def fill(template: str, values: dict[str, Any]) -> str:
    """str.replace, not format(): prompt files may contain literal braces (JSON examples)."""
    for key, value in values.items():
        template = template.replace("{" + key + "}", str(value))
    return template


def kind_of(entry: dict[str, Any]) -> str:
    return artifact_kind(entry)


def _llm_call(ctx: StageContext, values: dict[str, Any], schema: dict[str, Any]):
    entry = ctx.stage
    prompt = fill((Path(ctx.channel["dir"]) / entry["prompt"]).read_text(), values)
    llm_cfg = ctx.settings.get("llm", {})
    model_key = entry.get("model", "write")
    system = SYSTEM.replace("{name}", ctx.channel["name"]).replace(
        "{language}", ctx.channel.get("language", "en"))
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
    values = {"topic": ctx.story["topic"], "max_seconds": ctx.channel["video"].get("max_seconds", 60),
              "notes": "", "script_json": "", "min_lines": lo, "max_lines": hi,
              "niche": ctx.channel.get("niche") or "", "audience": ctx.channel.get("audience") or "",
              "idea": ctx.channel.get("idea") or "not given",
              "format": ctx.channel.get("format") or ""}
    outline = ctx.load_artifact("outline") if any(
        e.get("handler", e["stage"]) == "outline" for e in ctx.channel["pipeline"]) else None
    if outline:
        values.update(series_values(json.loads(outline[1]["outline.json"].read_text()),
                                    int(ctx.story.get("episode") or 1), ctx.story["topic"]))
    values["bible"] = bibles.prompt_text(season_bible(ctx), int(ctx.story.get("episode") or 1))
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
    data = _llm_call(ctx, values, SCRIPT_SCHEMA)
    lo, hi = _lines_range(ctx)
    n = len(data.get("lines", []))
    if not max(2, lo - 2) <= n <= hi + 2:      # a little slack; the prompt asks for lo-hi
        raise ProviderError(f"script has {n} lines, expected {lo}-{hi}")
    ctx.save_artifact(kind, {"script.json": _write_json(ctx, "script.json", data)},
                      {"title": data.get("title"), "lines": n, "rewrite": bool(notes)})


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


def voice(ctx: StageContext) -> None:
    found = _media_script(ctx)
    if found is None:
        raise RuntimeError("voice: no script artifact")
    narration = " ".join(line["say"].strip() for line in found[1]["lines"])
    audio = ctx.workdir / "voice.mp3"
    cfg = ctx.channel.get("voice", {})
    words = ctx.tts.synthesize(text=narration, voice=cfg.get("name", ""),
                               speed=float(cfg.get("speed", 1.0)), out_path=audio)
    ctx.save_artifact(kind_of(ctx.stage), {"voice.mp3": audio,
                                           "words.json": _write_json(ctx, "words.json", words)},
                      {"words": len(words), "seconds": words[-1]["end"] if words else 0})


def render(ctx: StageContext) -> None:
    found = _media_script(ctx)
    voiced = ctx.load_artifact(ctx.stage.get("voice") or "voice")
    if found is None or voiced is None:
        raise RuntimeError("render: needs script and voice artifacts")
    data = found[1]
    _, vfiles = voiced
    if ctx.stage.get("skill"):
        video, cover, meta = render_with_skill(ctx, data, vfiles)
        _finish_render(ctx, data, video, cover, meta)
        return
    words = json.loads(vfiles["words.json"].read_text())
    out_dir = ctx.workdir / "out"
    out_dir.mkdir(exist_ok=True)
    result = ctx.render(script=data, audio=vfiles["voice.mp3"], words=words,
                        out_dir=out_dir, video=ctx.channel["video"])
    _finish_render(ctx, data, result.video, result.cover)


def _finish_render(ctx: StageContext, data: dict, video: Path, cover: Path,
                   meta: dict[str, Any] | None = None) -> None:
    tags = " ".join("#" + h.lstrip("#") for h in data.get("hashtags", []))
    post = ctx.workdir / "post.txt"
    post.write_text(f"{data.get('caption', '').strip()}\n\n{tags}".strip() + "\n")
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
  pictures and captions to the voice.

The result:
- out/final.mp4: {width}x{height}, {fps} fps, H.264 video with AAC audio, exactly as long as
  voice.mp3 ({seconds:.2f} s, within half a second), with voice.mp3 as its audio.
- out/cover.jpg: a {width}x{height} still for the thumbnail.

Work only inside this folder. Skip any step of the skill this job cannot or must not do here
(asking the user, making a voice, uploading or posting, paid services that need keys you don't
have): the voice is done and publishing happens elsewhere. Before you finish, check the file with
ffprobe. Then reply with one short paragraph: what you made and the two file paths."""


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


def render_with_skill(ctx: StageContext, data: dict, vfiles: dict[str, Path], probe_fn=None):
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
    (work / "brief.json").write_text(json.dumps(brief, ensure_ascii=False, indent=1))
    model = (ch.get("models") or {}).get(st.get("model") or "sonnet", st.get("model") or "sonnet")
    timeout = float(st.get("timeout_minutes", 60)) * 60
    tolerance = float(st.get("tolerance_seconds", 0.5))
    prompt = SKILL_PROMPT.format(name=ch.get("name"), skill=name, seconds=seconds,
                                 width=video.get("width"), height=video.get("height"), fps=video.get("fps", 30))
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
    return final, cover, {"skill": name, "skill_tries": tries}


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


def _wait_for_previous_episode(ctx: StageContext) -> None:
    """Episodes go out in order: episode n waits until episode n-1 holds its slot."""
    story = ctx.story
    if not story.get("series_id") or int(story.get("episode") or 1) <= 1:
        return
    prev = ctx.conn.execute(
        "select s.id, s.status, p.ref from stories s left join posts p on p.story_id = s.id"
        " where s.series_id = %s and s.episode = %s", (story["series_id"], int(story["episode"]) - 1)).fetchone()
    if prev is None or prev["ref"] is not None or prev["status"] == "done":
        return          # scheduled, or finished without a post (publisher turned on mid-series)
    if prev["status"] in ("failed", "parked"):
        raise ProviderError(f"episode {int(story['episode']) - 1} (story #{prev['id']}) is {prev['status']};"
                            " fix or re-run it first", retryable=False)
    raise Defer(_now() + timedelta(minutes=10), f"waiting for episode {int(story['episode']) - 1} to be scheduled")


def publish(ctx: StageContext) -> None:
    """Schedule the finished video in the channel's next free posting slot."""
    conf = ctx.channel.get("publish") or {}
    found = _read_json(ctx, _script_kind(ctx), "script.json")
    video = ctx.load_artifact(ctx.stage.get("video") or "video")
    if found is None or video is None:
        raise RuntimeError("publish: needs script and video artifacts")
    if ctx.publisher is None or not conf.get("platforms"):
        why = "no publisher configured" if ctx.publisher is None else "no platforms in channel.yaml publish:"
        ctx.save_artifact(kind_of(ctx.stage), {"publish.json": _write_json(ctx, "publish.json", {"posted": False, "reason": why})},
                          {"posted": False, "reason": why})
        return
    _wait_for_previous_episode(ctx)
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
