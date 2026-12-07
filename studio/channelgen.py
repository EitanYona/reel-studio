"""Make a channel from a few answers (niche, audience, formats, look) instead of editing YAML.

The channel.yaml is generated; the prompts come from templates/niche/prompts/<format>/. Running it
again with the same answers changes nothing, so a setup script can call it every time.
The pseudo-format `series` makes a 9:16 serial channel instead (no formats: block). It is made season
by season from season bibles (series.bible: true, studio/bible.py); series.episodes is the episodes
per season, posted in order."""
from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import yaml

from studio.config import FORMATS, SLUG, load_channel
from studio.ending import relocalize
from studio.languages import is_english
from studio.looks import LOOKS
from studio.skills import SKILL_DIR
from studio.voices import TELLINGS, VOICES

TEMPLATE = "niche"
PLATFORMS = {"shorts": ["youtube", "tiktok", "instagram"], "long": ["youtube"]}
LINES = {"shorts": [4, 7], "long": [35, 60]}
LONG_SLOT = "16:30"
VOICE = {"name": "af_heart", "speed": 1.0}
SERIES = "series"                      # a serial channel, not a key of formats:
EPISODES = (2, 60)                     # allowed series.episodes (episodes per season)
SERIES_EPISODES = 10
SERIES_PLATFORMS = PLATFORMS["shorts"]
SERIES_LINES = [5, 8]
SERIES_VIDEO = {"width": 1080, "height": 1920, "fps": 30, "max_seconds": 55}


def _hhmm(minutes: int) -> str:
    minutes %= 24 * 60
    return f"{minutes // 60:02d}:{minutes % 60:02d}"


def derive_slots(per_day: int, offset_minutes: int = 0) -> list[str]:
    """per_day posting times spread over the day: 1 -> 12:00, 3 -> 10:00 14:00 18:00,
    more than 3 -> evenly from 09:00 to 21:00."""
    if per_day <= 1:
        return [_hhmm(12 * 60 + offset_minutes)]
    first, last = (10 * 60, 18 * 60) if per_day <= 3 else (9 * 60, 21 * 60)
    step = (last - first) / (per_day - 1)
    return [_hhmm(round(first + i * step) + offset_minutes) for i in range(per_day)]


def _count(spec: dict[str, Any], key: str, where: str) -> int | None:
    value = spec.get(key)
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{where}.{key} must be a whole number of at least 1")
    return value


def _format_block(fmt: str, spec: dict[str, Any], taken: set[str]) -> dict[str, Any]:
    where = f"formats.{fmt}"
    if not isinstance(spec, dict):
        raise ValueError(f"{where} must be a mapping")
    unknown = sorted(set(spec) - {"per_day", "per_week", "platforms", "slots"})
    if unknown:
        raise ValueError(f"{where}: unknown key(s) {', '.join(unknown)}")
    per_day, per_week = _count(spec, "per_day", where), _count(spec, "per_week", where)
    if spec.get("slots"):
        slots = [str(s) for s in spec["slots"]]
    elif fmt == "long" and not per_day:
        slots = [LONG_SLOT]
    else:
        slots = derive_slots(per_day or 1, 30 if fmt == "long" else 0)
    if not spec.get("slots"):          # derived times never land on another format's slot
        moved = []
        for t in slots:
            h, m = (int(p) for p in t.split(":"))
            minutes = h * 60 + m
            while _hhmm(minutes) in taken or _hhmm(minutes) in moved:
                minutes += 15
            moved.append(_hhmm(minutes))
        slots = moved
    taken.update(slots)
    platforms = spec.get("platforms") or PLATFORMS[fmt]
    if not isinstance(platforms, list) or not all(isinstance(p, str) and p for p in platforms):
        raise ValueError(f"{where}.platforms must be a list of platform names")
    block: dict[str, Any] = {}
    if per_day:
        block["per_day"] = per_day
    if per_week:
        block["per_week"] = per_week
    block["publish"] = {"slots": slots, "platforms": [{"platform": p} for p in platforms]}
    block["pipeline"] = [
        {"stage": "script", "role": "llm", "prompt": f"prompts/{fmt}/writer.md", "model": "write",
         "lines": list(LINES[fmt])},
        {"stage": "review", "role": "llm", "prompt": f"prompts/{fmt}/reviewer.md", "model": "check",
         "on_fail": "script"},
        {"stage": "voice", "role": "tts"},
        {"stage": "render", "role": "render"},
        {"stage": "publish", "role": "publish"},
    ]
    return block


def _series_data(spec: dict[str, Any], bible: bool | None = True) -> dict[str, Any]:
    """The keys a serial channel has instead of formats: (series, video, slots, platforms, pipeline).
    bible: series.bible (None leaves the key out, as an older channel.yaml has it). spec telling:
    series.telling (studio/voices.py; missing or None leaves the key out)."""
    where = SERIES
    if not isinstance(spec, dict):
        raise ValueError(f"{where} must be a mapping")
    unknown = sorted(set(spec) - {"episodes", "per_day", "platforms", "slots", "telling"})
    if unknown:
        raise ValueError(f"{where}: unknown key(s) {', '.join(unknown)}")
    episodes = spec.get("episodes", SERIES_EPISODES)
    if isinstance(episodes, bool) or not isinstance(episodes, int) or not EPISODES[0] <= episodes <= EPISODES[1]:
        raise ValueError(f"{where}.episodes must be a whole number from {EPISODES[0]} to {EPISODES[1]}")
    telling = spec.get("telling")
    if telling is not None and telling not in TELLINGS:
        raise ValueError(f"{where}.telling must be one of {', '.join(TELLINGS)}")
    per_day = _count(spec, "per_day", where) or 1
    slots = [str(s) for s in spec["slots"]] if spec.get("slots") else derive_slots(per_day)
    platforms = spec.get("platforms") or SERIES_PLATFORMS
    if not isinstance(platforms, list) or not all(isinstance(p, str) and p for p in platforms):
        raise ValueError(f"{where}.platforms must be a list of platform names")
    return {
        "series": {"episodes": episodes, **({} if bible is None else {"bible": bible}),
                   **({} if telling is None else {"telling": telling})},
        "max_per_day": per_day,        # stories started per day, episodes included
        "video": dict(SERIES_VIDEO),
        "slots": slots,
        "platforms": [{"platform": p} for p in platforms],
        "pipeline": [
            {"stage": "outline", "handler": "outline", "role": "llm", "prompt": f"prompts/{SERIES}/outline.md",
             "model": "write"},
            {"stage": "script", "role": "llm", "prompt": f"prompts/{SERIES}/writer.md", "model": "write",
             "lines": list(SERIES_LINES)},
            {"stage": "review", "role": "llm", "prompt": f"prompts/{SERIES}/reviewer.md", "model": "check",
             "on_fail": "script"},
            {"stage": "voice", "role": "tts"},
            {"stage": "render", "role": "render"},
            {"stage": "publish", "role": "publish"},
        ],
    }


def _keep_slots(formats: dict[str, Any], prev: dict[str, Any]) -> dict[str, Any]:
    """--update keeps posting times set with `channel slots` while the pace stays the same."""
    if not isinstance(formats, dict) or not prev:
        return formats
    out = dict(formats)
    for fmt, spec in formats.items():
        spec = dict(spec or {})
        if spec.get("slots"):
            continue
        if fmt == SERIES:
            pub = prev.get("publish") or {}
            same = prev.get("series") and (spec.get("per_day") or 1) == prev.get("max_per_day", 1)
        else:
            block = (prev.get("formats") or {}).get(fmt) or {}
            pub = block.get("publish") or {}
            same = block and spec.get("per_day") == block.get("per_day") and spec.get("per_week") == block.get("per_week")
        if same and pub.get("slots"):
            from studio.slots import parse_time
            spec["slots"] = [parse_time(t).strftime("%H:%M") for t in pub["slots"]]
            out[fmt] = spec
    return out


def skill_render(skill_source: str | None) -> dict[str, Any]:
    """The render stage: the built-in renderer, or the channel's own skill on agent workers."""
    if not skill_source:
        return {"stage": "render", "role": "render"}
    return {"stage": "render", "role": "agent", "skill": SKILL_DIR}


def render_yaml(slug: str, *, niche: str, audience: str, formats: dict[str, Any], look: str = "midnight",
                name: str | None = None, language: str = "en", timezone: str = "UTC",
                voice: str | None = None, skill_source: str | None = None, idea: str | None = None,
                bible: bool | None = True, skill_style: str | None = None, telling: str | None = None,
                ending: dict[str, Any] | None = None, website: dict[str, Any] | None = None,
                publish_auto: bool | None = None, publish_days: list[str] | None = None) -> str:
    """The channel.yaml text for these answers (deterministic, so re-runs can be compared).
    bible: series.bible for a series channel (None leaves it out: an older channel without bibles).
    telling: the top-level `telling` of a Reels/long channel (None leaves it out: narrator); a
    series says it in formats["series"]["telling"] (series.telling).
    skill_source: the channel's videos are made by the Claude Code skill in channels/<slug>/skill/
    (look: {colors, skill, source}; the colours stay for captions and covers)."""
    if not isinstance(niche, str) or not niche.strip():
        raise ValueError("niche is required: what the channel is about")
    if not isinstance(audience, str) or not audience.strip():
        raise ValueError("audience is required: who the channel is for")
    if look not in LOOKS:
        raise ValueError(f"unknown look {look!r}; available: {', '.join(LOOKS)}")
    if not formats or not isinstance(formats, dict):
        raise ValueError(f"pick at least one format: {', '.join((*FORMATS, SERIES))}")
    unknown = sorted(set(formats) - {*FORMATS, SERIES})
    if unknown:
        raise ValueError(f"unknown format(s) {', '.join(unknown)}; use {', '.join((*FORMATS, SERIES))}")
    if SERIES in formats and len(formats) > 1:
        raise ValueError(f"{SERIES} is a channel of its own; it cannot be combined with {', '.join(FORMATS)}")
    series = _series_data(formats[SERIES] or {}, bible) if SERIES in formats else None
    if telling is not None and telling not in TELLINGS:
        raise ValueError(f"telling must be one of {', '.join(TELLINGS)}")
    if telling is not None and series:
        raise ValueError("a series says its telling in its series answers (series.telling)")
    data: dict[str, Any] = {
        "name": name or slug.replace("-", " ").title(),
        "language": language,
        "enabled": False,
        "niche": niche.strip(),
        "audience": audience.strip(),
        **({"idea": " ".join(idea.split())} if idea and idea.strip() else {}),
        "look": ({"colors": look, "skill": SKILL_DIR, "source": skill_source,
                  **({"style": skill_style} if skill_style else {})} if skill_source else look),
        **({"telling": telling} if telling is not None else {}),
        "topics_file": "topics.txt",
        "stories_in_flight": 1,            # a series keeps 1, so episodes are written in order
    }
    if ending is not None:
        from studio.ending import check as check_ending
        data["ending"] = check_ending(ending)
    if website is not None:
        data["website"] = dict(website)
    publish: dict[str, Any] = {"timezone": timezone, "days_ahead": 7}
    if publish_auto is not None:
        publish["auto"] = bool(publish_auto)
    if publish_days:
        from studio.config import check_days
        publish["days"] = check_days(publish_days)
    if series:
        data.update(series=series["series"], max_per_day=series["max_per_day"], video=series["video"])
        publish.update(slots=series["slots"], platforms=series["platforms"])
    # no voice picked: English gets the free narrator; another language has none yet (Kokoro is English only)
    narrator = voice or (VOICE["name"] if is_english(language) else "")
    data.update(voice={**VOICE, "name": narrator}, budget={"daily_usd": 4},
                publish=publish, review={"max_rounds": 2})
    if series:
        data["pipeline"] = series["pipeline"]
    else:
        taken: set[str] = set()
        for fmt in formats:                # explicit slots first, so derived ones avoid them
            taken.update(str(s) for s in (formats[fmt] or {}).get("slots") or [])
        data["formats"] = {fmt: _format_block(fmt, formats[fmt] or {}, taken)
                           for fmt in FORMATS if fmt in formats}
    for pipe in ([data["pipeline"]] if series else [b["pipeline"] for b in data["formats"].values()]):
        pipe[:] = [skill_render(skill_source) if e["stage"] == "render" else e for e in pipe]
    head = (f"# Made by `studio channel create {slug}`. Edit freely; running the command again with\n"
            "# other answers needs --update (it rewrites this file). See docs/configuration.md.\n")
    return head + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)


def create_channel(settings: dict[str, Any], slug: str, *, niche: str, audience: str,
                   formats: dict[str, Any], look: str = "midnight", name: str | None = None,
                   language: str = "en", timezone: str = "UTC", voice: str | None = None,
                   dest_root: str | Path | None = None, update: bool = False,
                   skill_source: str | None = None, skill_from: str | Path | None = None,
                   skill_style: str | None = None,
                   no_skill: bool = False, idea: str | None = None, telling: str | None = None,
                   ending: dict[str, Any] | None = None, website: dict[str, Any] | None = None) -> Path:
    """Write channels/<slug>/ (channel.yaml, prompts, empty topics.txt). Returns the folder.

    Same answers as the existing channel.yaml: no-op. Different answers: ValueError unless
    update=True, which rewrites channel.yaml (and adds prompt files a new format needs; existing
    prompts and topics are kept). The result is loaded to validate it. Raises ValueError.

    skill_source (a folder or git URL, see studio/skills.py) puts that skill in channels/<slug>/skill/
    (replaced on update; skill_from: where ./studio.sh already fetched it) and renders with it. On
    update without skill_source the channel keeps its skill unless no_skill.

    telling (Reels/long channels; a series passes it in formats["series"]): narrator, dialogue or
    both, written as the top-level `telling`. None on update keeps the channel's value (or none)."""
    if not SLUG.match(slug):
        raise ValueError(f"bad channel slug {slug!r}: lowercase letters, digits and '-', at most 40")
    dest = Path(dest_root or settings["channels_dir"]) / slug
    file = dest / "channel.yaml"
    old = file.read_text() if file.exists() else None
    fresh_skill = bool(skill_source)
    if not skill_source and not no_skill and old is not None:
        prev = (yaml.safe_load(old) or {}).get("look")
        if isinstance(prev, dict) and prev.get("skill") and prev.get("source"):
            skill_source = str(prev["source"])           # keep the skill the channel has
            skill_style = skill_style or prev.get("style")
    bible: bool | None = True                            # a new series channel is made from bibles
    prev_series = (yaml.safe_load(old) or {}).get("series") if old is not None else None
    if isinstance(prev_series, dict):                    # an existing series keeps its value (or none):
        bible = prev_series.get("bible")                 # adding bible: true would stop its episodes
    spec = formats.get(SERIES) if isinstance(formats, dict) else None
    if isinstance(spec, dict) and spec.get("telling") is None:
        spec = {k: v for k, v in spec.items() if k != "telling"}
        if isinstance(prev_series, dict):                # --update keeps the channel's telling (or none)
            if prev_series.get("telling") is not None:
                spec["telling"] = prev_series["telling"]
        else:                                            # a new series channel says it outright
            spec["telling"] = "narrator"
        formats = {**formats, SERIES: spec}
    if telling is None and old is not None and SERIES not in (formats or {}):   # --update keeps it
        prev_telling = (yaml.safe_load(old) or {}).get("telling")
        if prev_telling is not None:
            telling = str(prev_telling)
    if voice is None and old is not None:                # --update keeps the channel's voice
        prev_voice = (yaml.safe_load(old) or {}).get("voice")
        if isinstance(prev_voice, dict) and prev_voice.get("name"):
            voice = str(prev_voice["name"])
            if voice in VOICES and not is_english(language):     # an English voice does not follow the language
                voice = None
    prev_data = (yaml.safe_load(old) or {}) if old is not None else {}
    if ending is None and isinstance(prev_data.get("ending"), dict):     # --update keeps these
        ending = relocalize(prev_data["ending"], prev_data.get("language"), language)
    if website is None and isinstance(prev_data.get("website"), dict):
        website = prev_data["website"]
    prev_pub = prev_data.get("publish") if isinstance(prev_data.get("publish"), dict) else {}
    formats = _keep_slots(formats, prev_data)
    text = render_yaml(slug, niche=niche, audience=audience, formats=formats, look=look, name=name,
                       language=language, timezone=timezone, voice=voice, skill_source=skill_source,
                       idea=idea, bible=bible, telling=telling, skill_style=skill_style,
                       ending=ending, website=website, publish_auto=prev_pub.get("auto"),
                       publish_days=prev_pub.get("days"))
    src = Path(settings["templates_dir"]) / TEMPLATE / "prompts"
    if not src.is_dir():
        raise ValueError(f"template prompts not found: {src}")
    skill_dir = dest / SKILL_DIR
    if old == text and not (fresh_skill and update) and (not skill_source or (skill_dir / "SKILL.md").is_file()):
        return dest
    if old is not None and old != text and not update:
        raise ValueError(f"{file} exists with other settings; use --update to rewrite it")
    if dest.exists() and old is None and any(dest.iterdir()):
        raise ValueError(f"{dest} exists but has no channel.yaml; move it away first")
    created = not dest.exists()
    added: list[Path] = []
    backup, installed = None, False
    try:
        if fresh_skill or (skill_source and not (skill_dir / "SKILL.md").is_file()):
            from studio import skills
            backup = skills.install(skill_source, skill_dir,
                                    Path(skill_from) if skill_from and fresh_skill else None)["backup"]
            installed = True
        for fmt in formats:
            for prompt in sorted((src / fmt).glob("*.md")):
                target = dest / "prompts" / fmt / prompt.name
                if not target.exists():
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy(prompt, target)
                    added.append(target)
        topics = dest / "topics.txt"
        if not topics.exists():
            topics.write_text("")             # `studio topics add|generate` fills it
            added.append(topics)
        file.write_text(text)
        load_channel(file)
    except Exception:
        if created:
            shutil.rmtree(dest, ignore_errors=True)
        else:                              # put back what was there
            if old is None:
                file.unlink(missing_ok=True)
            else:
                file.write_text(old)
            for p in added:
                p.unlink(missing_ok=True)
            if installed:
                from studio import skills
                skills.restore(skill_dir, backup)
        raise
    if backup is not None:
        shutil.rmtree(backup, ignore_errors=True)
    if no_skill and skill_dir.exists():
        shutil.rmtree(skill_dir, ignore_errors=True)
    return dest


# ---------- small edits of an existing channel.yaml (channel ending, website, slots, posting) ----------

def edit_channel(file: str | Path, change) -> tuple[dict[str, Any], bool]:
    """Apply change(data) to channel.yaml's mapping, write it back (the comment lines at its top and
    every other key kept), validate it with load_channel and put the old text back when that fails.
    Returns (the loaded channel, whether the file changed). Raises ValueError."""
    file = Path(file)
    old = file.read_text()
    data = yaml.safe_load(old) or {}
    if not isinstance(data, dict):
        raise ValueError(f"{file}: must be a mapping of keys")
    change(data)
    head = "".join(l for l in old.splitlines(keepends=True)[:20] if l.startswith("#"))
    if head and not old.startswith("#"):
        head = ""
    text = head + yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=100)
    if yaml.safe_load(text) == yaml.safe_load(old):
        return load_channel(file), False
    try:
        file.write_text(text)
    except OSError as e:
        raise ValueError(f"cannot write {file}: {e.strerror or e}") from None
    try:
        return load_channel(file), True
    except Exception:
        file.write_text(old)
        raise


def slot_blocks(data: dict[str, Any], fmt: str | None = None) -> tuple[str, dict[str, Any]]:
    """(label, the publish mapping that holds the posting times) of a channel.yaml mapping:
    formats.<fmt>.publish (fmt default: shorts, else the first format), or the top-level publish."""
    formats = data.get("formats") or {}
    if formats:
        name = fmt or ("shorts" if "shorts" in formats else next(iter(formats)))
        if name not in formats:
            raise ValueError(f"no format {name!r} (has: {', '.join(formats)})")
        block = formats[name] if isinstance(formats[name], dict) else {}
        formats[name] = block
        return name, block.setdefault("publish", {})
    if fmt:
        raise ValueError(f"this channel has no formats: block; drop --format")
    return "default", data.setdefault("publish", {})
