"""A channel's topic bank (channels/<slug>/<topics_file>, one topic per line, '#' comments)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from studio.languages import language_brief, language_line

MAX_LEN = 200


def path(channel: dict[str, Any]) -> Path:
    return Path(channel["dir"]) / (channel.get("topics_file") or "topics.txt")


def clean(topic: str) -> str:
    t = re.sub(r"\s+", " ", str(topic)).strip()
    t = re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", t)          # list markers an LLM may add
    return t.strip().strip('"').strip()


def _key(topic: str) -> str:
    return clean(topic).casefold()


def read(channel: dict[str, Any]) -> list[str]:
    p = path(channel)
    if not p.is_file():
        return []
    return [t.strip() for t in p.read_text().splitlines() if t.strip() and not t.strip().startswith("#")]


def dedupe(items: list[str], existing: list[str] = ()) -> list[str]:
    """Cleaned items not in `existing` (case-insensitive), first occurrence kept."""
    seen = {_key(t) for t in existing}
    out = []
    for item in items:
        t = clean(item)
        if not t or t.startswith("#"):
            continue
        if len(t) > MAX_LEN:
            raise ValueError(f"topic too long ({len(t)} characters, at most {MAX_LEN}): {t[:40]}...")
        if _key(t) in seen:
            continue
        seen.add(_key(t))
        out.append(t)
    return out


def add(channel: dict[str, Any], items: list[str]) -> list[str]:
    """Append the new topics (deduped against the file and each other). Returns those added."""
    new = dedupe(items, read(channel))
    if not new:
        return []
    p = path(channel)
    text = p.read_text() if p.is_file() else ""
    if text and not text.endswith("\n"):
        text += "\n"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text + "".join(t + "\n" for t in new))
    return new


SCHEMA = {
    "type": "object",
    "properties": {"topics": {"type": "array", "items": {"type": "string"}}},
    "required": ["topics"],
}

SYSTEM = ("You plan topics for a faceless narrated video channel. Each topic is one specific, "
          "concrete idea that a single video can cover, written as a short title (at most 12 words). "
          "Prefer something the viewer has seen, used or heard of with a true story behind it they never heard: "
          "an ordinary thing that caused something huge, someone laughed at who turned out right, someone who beat "
          "the system. Keep an idea only if \"Did you know that ...?\" about it would make a stranger say \"Wait, what? How?\". "
          "No numbering, no hashtags, no duplicates of the existing topics. Write the topics in the "
          "channel's language (given in the prompt), as its native speakers would say them.")
SERIES_SYSTEM = ("You plan premises for a faceless narrated channel of mini-series. Each topic is the premise "
                 "of one whole series that is told over several short episodes: one or two sentences, at most "
                 "25 words, naming who or what the story follows and the open question that carries it to the "
                 "last episode, with a twist the last episode can reveal. No numbering, no hashtags, no duplicates of the existing topics. Write the "
                 "premises in the channel's language (given in the prompt), as its native speakers would say them.")


def is_series(channel: dict[str, Any]) -> bool:
    """A serial channel: an outline stage plans several episodes from each topic (a premise)."""
    return bool(channel.get("series")) or any(
        (e.get("handler") or e.get("stage")) == "outline" for e in channel.get("pipeline") or [])


def prompt(channel: dict[str, Any], count: int, existing: list[str]) -> str:
    formats = channel.get("formats") or {}
    kinds = []
    if is_series(channel):
        episodes = int((channel.get("series") or {}).get("episodes", 3))
        kinds.append(f"mini-series of {episodes} short vertical episodes posted in order;"
                     " each topic is the premise of a whole series, not of one episode")
    elif "shorts" in formats or not formats:
        kinds.append("short vertical videos under a minute")
    if "long" in formats:
        kinds.append("longer landscape videos of several minutes")
    lines = [
        f"Channel: {channel.get('name') or channel.get('slug')}",
        f"Niche: {channel.get('niche') or channel.get('name') or channel.get('slug')}",
        f"Audience: {channel.get('audience') or 'a general audience'}",
        language_line(channel),
        f"Videos: {' and '.join(kinds)}",
    ] + language_brief(channel, "every topic")
    if channel.get("idea"):
        lines.append(f"What the creator wants the channel to be: {channel['idea']}")
    brief = read_research(channel)
    if brief:
        lines += ["Research brief (from when the channel was made):", brief[:4000]]
    lines.append(f"Write exactly {count} new topics.")
    if existing:
        recent = existing[-80:]
        lines.append(f"The channel already has {len(existing)} existing topics; do not repeat these:")
        lines += [f"- {t}" for t in recent]
    return "\n".join(lines)


def generate(settings: dict[str, Any], channel: dict[str, Any], count: int, llm=None) -> list[str]:
    """Ask the LLM for `count` new topics. Returns them deduped against the bank (not written)."""
    if not 1 <= int(count) <= 100:
        raise ValueError("count must be between 1 and 100")
    if llm is None:
        from studio import ledger
        from studio.providers import make_claude
        llm = ledger.recorded(make_claude(settings), settings, "topics", channel)
    conf = settings.get("llm") or {}
    model = (conf.get("models") or {}).get("write") or "claude-sonnet-5-5"
    effort = (conf.get("effort") or {}).get("check") or "medium"
    existing = read(channel)
    result = llm.complete_json(system=SERIES_SYSTEM if is_series(channel) else SYSTEM, prompt=prompt(channel, int(count), existing),
                               schema=SCHEMA, model=model, effort=effort)
    raw = result.data.get("topics") or []
    if not isinstance(raw, list):
        raise ValueError("the LLM returned no topic list")
    return dedupe([str(t) for t in raw], existing)[: int(count)]


# ---------- onboarding: research the niche, propose a few topics, write a sample script ----------
# A new channel starts from what its creator wants (channel.yaml `idea:`). Claude first researches
# the niche on the web (research.md in the channel folder), then proposes a few topics with a reason
# each, and writes one sample script with the channel's own writer prompt.

RESEARCH_FILE = "research.md"
SAMPLE_FILE = "sample-script.md"
# The last sample as data. Setup marks it kept when the creator approves it, and the channel's first
# video of that same topic starts from it instead of writing its script again (pipeline.adopt_sample).
SAMPLE_JSON = "sample-script.json"


def _sample_json(channel: dict[str, Any]) -> Path:
    return path(channel).parent / SAMPLE_JSON


def save_sample(channel: dict[str, Any], topic: str, result: dict[str, Any]) -> Path:
    """Write the sample just made (not kept yet: a new sample replaces an approved one)."""
    import json
    p = _sample_json(channel)
    p.write_text(json.dumps({"topic": clean(topic), "script": result.get("script"),
                             "outline": result.get("outline"), "kept": False}, ensure_ascii=False, indent=1))
    return p


def keep_sample(channel: dict[str, Any]) -> dict[str, Any]:
    """Mark the last sample approved, so the first video of its topic uses it. ValueError: no sample."""
    import json
    import time
    p = _sample_json(channel)
    try:
        data = json.loads(p.read_text())
    except (OSError, ValueError) as exc:
        raise ValueError("this channel has no sample script to keep") from exc
    if not isinstance(data, dict) or not isinstance(data.get("script"), dict) or data.get("used_by"):
        raise ValueError("this channel has no sample script to keep")
    data.update(kept=True, kept_at=int(time.time()))
    p.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    return data


def kept_sample(channel: dict[str, Any], topic: str) -> dict[str, Any] | None:
    """The approved, unused sample of `topic`, else None."""
    import json
    try:
        data = json.loads(_sample_json(channel).read_text())
    except (OSError, ValueError):
        return None
    if (not isinstance(data, dict) or not data.get("kept") or data.get("used_by")
            or not isinstance(data.get("script"), dict) or _key(data.get("topic") or "") != _key(topic)):
        return None
    return data


def sample_used(channel: dict[str, Any], story_id: int) -> None:
    """The sample went into a video: it is used once only."""
    import json
    p = _sample_json(channel)
    try:
        data = json.loads(p.read_text())
        data["used_by"] = story_id
        p.write_text(json.dumps(data, ensure_ascii=False, indent=1))
    except (OSError, ValueError, TypeError):
        pass

# The sample also names each line's beat, so setup can show the script as a breakdown table.
BEAT_NOTE = (
    "\n\nThis script is a sample shown to the channel's owner as a breakdown. In each line's `beat`,"
    " name the job the line does in the structure, in one to three words, using the names of the"
    " shape you followed: for example Hook, The picture, Who and how much, How it worked, The question,"
    " The turn, Payoff; Rehook for a line whose job is to win back attention mid-video with a new open"
    " question or promise; Recap and Cliffhanger in a series episode."
    " In each line's `role`, pick the one job from this list that fits it best: hook (the opening that"
    " stops the scroll), picture (the impossible or vivid image), who (the person and the number),"
    " rehook (wins attention back mid-video with a new open question or promise), how (how it worked),"
    " turn (the twist), cliffhanger (a series episode's open ending), payoff (the answer that pays the"
    " hook off), loop (the last line that leads back to the start).")
ROLES = ("hook", "picture", "who", "rehook", "how", "turn", "cliffhanger", "payoff", "loop")
ATTENTION = ("hook", "rehook", "turn", "cliffhanger", "payoff", "loop")   # lines that win attention
HOOK_MAX_S, GAP_MAX_S = 4.0, 12.0
_BEAT_ROLES = (("cliff", "cliffhanger"), ("rehook", "rehook"), ("hook", "hook"), ("question", "rehook"),
               ("picture", "picture"), ("image", "picture"), ("who", "who"), ("character", "who"),
               ("number", "who"), ("how", "how"), ("mechanism", "how"), ("detail", "how"), ("recap", "how"),
               ("twist", "turn"), ("turn", "turn"), ("payoff", "payoff"), ("answer", "payoff"),
               ("loop", "loop"))


def role_of(line: dict[str, Any], i: int, n: int) -> str:
    """The line's role: what the writer said, else read from its beat, else from where it stands."""
    r = str(line.get("role") or "").strip().lower()
    if r in ROLES:
        return r
    beat = str(line.get("beat") or "").lower()
    for word, role in _BEAT_ROLES:
        if word in beat:
            return role
    return "hook" if i == 0 else ("payoff" if i == n - 1 else "how")


def sample_rows(result: dict[str, Any], language: Any = None) -> list[dict[str, Any]]:
    """The sample's lines with role and timing (from the words, at the language's speaking pace):
    [{n, beat, role, say, screen, speaker, start, end, time}]."""
    from studio.languages import words_per_second
    wps = words_per_second(language)
    lines = [ln for ln in (result.get("script") or {}).get("lines") or [] if isinstance(ln, dict)]
    rows, t = [], 0.0
    for i, ln in enumerate(lines):
        say = str(ln.get("say") or "")
        dur = max(1.0, len(say.split()) / wps)
        rows.append({"n": i + 1, "beat": str(ln.get("beat") or ""), "role": role_of(ln, i, len(lines)),
                     "say": say, "screen": str(ln.get("screen") or ""), "speaker": ln.get("speaker"),
                     "start": round(t, 1), "end": round(t + dur, 1), "time": f"{int(t)}–{int(t + dur)} s"})
        t += dur
    return rows


def sample_checks(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The checks the setup screen shows, from the rows' roles and times:
    hook_s (when the hook is over), rehooks (when each rehook starts), longest_gap_s (the longest
    stretch without a line that wins attention, the end included), ending (cliffhanger, payoff_loop
    or none) and ok (hook within 4 s, no gap over 12 s, a real ending)."""
    if not rows:
        return {"hook_s": None, "rehooks": [], "longest_gap_s": None, "ending": "none", "seconds": 0, "ok": False}
    total = rows[-1]["end"]
    hook = next((r for r in rows if r["role"] == "hook"), None)
    hook_s = round(hook["end"], 1) if hook else None
    rehooks = [r["start"] for r in rows if r["role"] == "rehook"]
    marks = sorted({0.0, *[r["start"] for r in rows if r["role"] in ATTENTION and r["role"] != "hook"], total})
    gap = round(max((b - a for a, b in zip(marks, marks[1:])), default=total), 1)
    last = rows[-1]["role"]
    tail = {r["role"] for r in rows[-2:]}
    ending = ("cliffhanger" if last == "cliffhanger"
              else "payoff_loop" if last in ("payoff", "loop") or tail & {"payoff", "loop"} else "none")
    ok = hook_s is not None and hook_s <= HOOK_MAX_S and gap <= GAP_MAX_S and ending != "none"
    return {"hook_s": hook_s, "rehooks": rehooks, "longest_gap_s": gap, "ending": ending,
            "seconds": round(total, 1), "ok": ok}


def _with_beats(schema: dict[str, Any]) -> dict[str, Any]:
    """`schema` with a required `beat` on every line."""
    item = schema["properties"]["lines"]["items"]
    item = {**item, "required": [*item["required"], "beat", "role"],
            "properties": {**item["properties"], "beat": {"type": "string"},
                           "role": {"type": "string", "enum": list(ROLES)}}}
    lines = {**schema["properties"]["lines"], "items": item}
    return {**schema, "properties": {**schema["properties"], "lines": lines}}
RESEARCH_TIMEOUT = 240.0      # seconds a web research may take before topics come without it

RESEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "trending": {"type": "array", "items": {
            "type": "object",
            "properties": {"what": {"type": "string"}, "when": {"type": "string"},
                           "why": {"type": "string"}, "url": {"type": "string"}},
            "required": ["what", "when", "why", "url"]}},
        "brief": {"type": "string"},
        "sources": {"type": "array", "items": {"type": "string"}}},
    "required": ["trending", "brief", "sources"],
}
TREND_DAYS = 30               # "trending" means found in the last this many days
PROPOSE_SCHEMA = {
    "type": "object",
    "properties": {"topics": {"type": "array", "items": {
        "type": "object", "properties": {"topic": {"type": "string"}, "why": {"type": "string"}},
        "required": ["topic", "why"]}}},
    "required": ["topics"],
}

RESEARCH_SYSTEM = (
    "You research a niche for a new faceless narrated video channel before anyone picks topics. "
    "Use web search and fetch pages; never rely on memory for what is current. "
    "First find what is trending in this niche right now, in the last thirty days before today's date "
    "(given in the prompt): news and stories people are talking about, new findings or releases, "
    "videos and sounds taking off on YouTube Shorts, TikTok and Instagram Reels, rising searches "
    "(Google Trends), busy threads on Reddit and forums, anniversaries and events in the coming weeks. "
    "Search several of these places, with the month and year in your queries. Put five to eight items in "
    "`trending`, newest and strongest first: `what` (one specific thing, at most 15 words), `when` "
    "(its date or the date of the source, YYYY-MM-DD or YYYY-MM), `why` (why this channel's viewers "
    "would care now, one sentence) and `url` (the page you found it on). Only items you actually found "
    "on a page with a date in that window; nothing older, nothing invented; each item a different story "
    "(the same story from two sites is one item). "
    "Then write `brief` for the channel's writers: what videos in this niche get watched and shared, "
    "what people search for and ask about, the kinds of stories that hold viewers (a problem, a "
    "surprising turn, a real person, a number), and what is overdone or risky. Plain bullet points "
    "under short headings, concrete (names, events, findings, dates), at most 400 words. "
    "List every URL you relied on in `sources`. "
    "The channel's language is given in the prompt: search in that language as well as in English, and "
    "look at what is trending for that language's own audience (its country's news sites, local YouTube, "
    "TikTok and Instagram trends, Google Trends for that country; for Hebrew, Israel). Write `what`, "
    "`why` and `brief` in the channel's language.")
RESEARCH_SYSTEM_OFFLINE = (
    "You prepare a niche brief for a new faceless narrated video channel before anyone picks topics. "
    "You have no web access: say so in the first line of the brief and work from what you know. "
    "Cover what videos in this niche get watched and shared, what people ask about, the kinds of "
    "stories that hold viewers, and what is overdone or risky. Plain bullet points under short "
    "headings, concrete, at most 300 words. `trending` and `sources` stay empty: without the web you "
    "cannot know what is trending now. Write the brief in the channel's language (given in the prompt), "
    "about that language's own audience.")
PROPOSE_SYSTEM = (
    "You pick the first topics for a new faceless narrated video channel, using the creator's own "
    "description and a research brief with a list of what is trending in the niche now. At least two "
    "of the topics ride a trending item: the story behind it, or an older true story it makes timely "
    "again; name the item and its date in `why`. The rest may be evergreen. Each topic is one specific, true, concrete story or question a "
    "single video can carry: a problem or a surprise first, a real person, place or number inside, "
    "and a turn the viewer does not see coming. Avoid listicles, generic tips and anything the brief "
    "calls overdone. `topic` is a short title (at most 12 words; for a series, the premise of the "
    "whole series in at most 25 words). `why` is one plain sentence (at most 25 words) on why it "
    "works for this channel's viewers, citing the brief where it can. The topics differ from each "
    "other in kind, and none repeats a topic the user has already seen. Write `topic` and `why` in the "
    "channel's language (given in the prompt), natural for its native speakers, and pick stories that "
    "audience cares about.")


def research_path(channel: dict[str, Any]) -> Path:
    return Path(channel["dir"]) / RESEARCH_FILE


def read_research(channel: dict[str, Any]) -> str:
    p = research_path(channel)
    return p.read_text().strip() if p.is_file() else ""


def describe(channel: dict[str, Any]) -> list[str]:
    """The lines every onboarding prompt starts with: who the channel is for and what it makes."""
    if is_series(channel):
        episodes = int((channel.get("series") or {}).get("episodes", 3))
        kind = f"a series: one story told over {episodes} short vertical episodes, posted in order"
    else:
        formats = channel.get("formats") or {}
        kinds = [k for k, on in (("short vertical videos under a minute (Reels, Shorts, TikTok)",
                                  "shorts" in formats or not formats),
                                 ("longer landscape videos of several minutes", "long" in formats)) if on]
        kind = "standalone videos: " + " and ".join(kinds)
    lines = [f"Channel: {channel.get('name') or channel.get('slug')}",
             f"Niche: {channel.get('niche') or channel.get('name') or channel.get('slug')}",
             f"Audience: {channel.get('audience') or 'a general audience'}",
             language_line(channel),
             f"Videos: {kind}"] + language_brief(channel, "everything you write (topics, reasons, brief)")
    if channel.get("idea"):
        lines.append(f"What the creator wants the channel to be: {channel['idea']}")
    return lines


def _models(settings: dict[str, Any]) -> tuple[str, str]:
    conf = settings.get("llm") or {}
    return ((conf.get("models") or {}).get("write") or "claude-sonnet-5-5",
            (conf.get("effort") or {}).get("check") or "medium")


def _say(progress, text: str) -> None:
    """Tell the person waiting what is happening now (setup shows it under its spinner)."""
    if progress:
        progress(text)


def _takes_progress(fn) -> bool:
    import inspect
    try:
        return "progress" in inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return False


def research(settings: dict[str, Any], channel: dict[str, Any], llm=None, write: bool = True,
             progress=None) -> dict[str, Any]:
    """Research the niche (on the web when the LLM can) and write research.md (not with
    write=False: the stack's channels folder is read-only, so the topic refill keeps it in the
    database). Returns {brief, trending, sources, web}. A web research that fails or times
    out falls back to Claude's own knowledge, so onboarding never stops here."""
    if llm is None:
        from studio import ledger
        from studio.providers import make_claude
        llm = ledger.recorded(make_claude(settings), settings, "research", channel)
    model, effort = _models(settings)
    timeout = float((settings.get("llm") or {}).get("research_timeout_seconds") or RESEARCH_TIMEOUT)
    import datetime
    today = datetime.date.today()
    prompt = "\n".join(describe(channel) + [
        f"Today's date: {today.isoformat()}. Trending means since "
        f"{(today - datetime.timedelta(days=TREND_DAYS)).isoformat()}.",
        "Research this niche for the channel above."])
    data, web = None, False
    if hasattr(llm, "research_json"):
        try:
            kw = {"progress": progress} if progress and _takes_progress(llm.research_json) else {}
            _say(progress, "Claude is searching the web for what is trending")
            data = llm.research_json(system=RESEARCH_SYSTEM, prompt=prompt, schema=RESEARCH_SCHEMA,
                                     model=model, effort=effort, timeout=timeout, **kw).data
            web = True
        except Exception as e:          # noqa: BLE001 - any failure: fall back to no web
            import logging
            logging.getLogger("studio.topics").warning("web research failed, going on without it: %s", e)
    if data is None:
        _say(progress, "Claude is writing the research from what it knows")
        data = llm.complete_json(system=RESEARCH_SYSTEM_OFFLINE, prompt=prompt, schema=RESEARCH_SCHEMA,
                                 model=model, effort=effort).data
    brief = str(data.get("brief") or "").strip()
    sources = [str(s).strip() for s in data.get("sources") or [] if str(s).strip()]
    trending = []
    for t in (data.get("trending") or []) if web else []:   # without the web nothing is "now"
        if isinstance(t, dict) and str(t.get("what") or "").strip():
            trending.append({k: re.sub(r"\s+", " ", str(t.get(k) or "")).strip()
                             for k in ("what", "when", "why", "url")})
    result = {"brief": brief, "trending": trending, "sources": sources, "web": web}
    if write:
        research_path(channel).write_text(research_text(channel, result, today.isoformat()))
    return result


def research_text(channel: dict[str, Any], r: dict[str, Any], day: str) -> str:
    """A research result (made on `day`) as research.md holds it: what propose() reads as the brief."""
    trending, sources, web = r.get("trending") or [], r.get("sources") or [], r.get("web")
    text = (f"# Research for {channel.get('name') or channel.get('slug')}\n\n"
            f"{'Researched on the web' if web else 'Written without web access'} on "
            f"{day}. Topic ideas and the sample script use it; edit it freely, or run "
            f"`./studio.sh topics research {channel.get('slug')}` again for what is trending then.\n\n")
    if trending:
        text += "## Trending now\n\n" + "".join(
            f"- {t['what']} ({t['when']}): {t['why']}{' ' + t['url'] if t.get('url') else ''}\n" for t in trending) + "\n"
    text += "## Brief\n\n" + str(r.get("brief") or "") + "\n"
    if sources:
        text += "\n## Sources\n\n" + "".join(f"- {s}\n" for s in sources)
    return text


def propose(settings: dict[str, Any], channel: dict[str, Any], count: int = 3,
            avoid: list[str] = (), llm=None, brief: str | None = None, progress=None) -> list[dict[str, str]]:
    """`count` topic ideas with a reason each, from the research brief (`brief` when given, else
    research.md, researched first when the channel has none). Deduped against the bank and
    `avoid` (ideas already shown or used). Not written."""
    if not 1 <= int(count) <= 20:
        raise ValueError("count must be between 1 and 20")
    if llm is None:
        from studio import ledger
        from studio.providers import make_claude
        llm = ledger.recorded(make_claude(settings), settings, "topics", channel)
    if not brief:
        brief = read_research(channel)
    if not brief:
        research(settings, channel, llm, progress=progress)
        brief = read_research(channel)
    model, effort = _models(settings)
    existing = read(channel)
    seen = list(existing) + [str(a) for a in avoid]
    lines = describe(channel) + ["", "Research brief:", brief, "", f"Write exactly {count} topic ideas."]
    if seen:
        lines.append("Do not repeat or closely resemble these topics the user has already seen:")
        lines += [f"- {t}" for t in seen[-80:]]
    _say(progress, f"Claude is picking {count} topic{'s' if int(count) != 1 else ''} from the research")
    data = llm.complete_json(system=PROPOSE_SYSTEM, prompt="\n".join(lines), schema=PROPOSE_SCHEMA,
                             model=model, effort=effort).data
    out: list[dict[str, str]] = []
    keys = {_key(t) for t in seen}
    for item in data.get("topics") or []:
        if not isinstance(item, dict):
            continue
        t = clean(item.get("topic") or "")
        if not t or len(t) > MAX_LEN or _key(t) in keys:
            continue
        keys.add(_key(t))
        out.append({"topic": t, "why": re.sub(r"\s+", " ", str(item.get("why") or "")).strip()})
    return out[: int(count)]


MAX_SAMPLE_LINES = 40


def edited_script(data: Any) -> dict[str, Any]:
    """A sample script the creator edited by hand (or wants changed): {title, lines: [{say, screen,
    beat, role, speaker}]}, checked and trimmed to the fields a script has. ValueError when it isn't one."""
    if not isinstance(data, dict) or not isinstance(data.get("lines"), list):
        raise ValueError("the script needs a list of lines")
    lines = []
    for ln in data["lines"][:MAX_SAMPLE_LINES]:
        if not isinstance(ln, dict):
            raise ValueError("each line is an object with `say`")
        say = re.sub(r"\s+", " ", str(ln.get("say") or "")).strip()
        if not say:
            continue                                   # an emptied line is a removed line
        if len(say) > 600:
            raise ValueError("a line is too long (at most 600 characters)")
        line = {"say": say, "screen": str(ln.get("screen") or "")[:200]}
        for k in ("beat", "role", "speaker"):
            if ln.get(k):
                line[k] = str(ln[k])[:80]
        lines.append(line)
    if not lines:
        raise ValueError("the script has no lines left")
    return {**({"title": str(data["title"])[:200]} if data.get("title") else {}), "lines": lines}


def sample(settings: dict[str, Any], channel: dict[str, Any], topic: str, llm=None,
           progress=None, base: dict[str, Any] | None = None, change: str = "") -> dict[str, Any]:
    """A sample script for `topic`, written with the channel's own writer prompt (a series: the
    outline first, then episode one). Returns {script, outline}; nothing is queued or voiced.
    `base` (the sample as it is, maybe edited by hand) with `change`: Claude changes only what the
    creator asked and keeps the rest; `base` alone is kept as it is (no Claude call)."""
    if base is not None and not change.strip():
        return {"script": edited_script(base), "outline": None}
    from studio import stages
    from studio.config import channel_view
    if llm is None:
        from studio import ledger
        from studio.providers import make_claude
        llm = ledger.recorded(make_claude(settings), settings, "sample", channel)
    formats = list(channel.get("formats") or {})
    view = channel_view(channel, ("shorts" if "shorts" in formats else formats[0]) if formats else None)
    pipe = view.get("pipeline") or []
    find = lambda h: next((e for e in pipe if (e.get("handler") or e.get("stage")) == h and e.get("prompt")), None)  # noqa: E731
    entry = find("script")
    if entry is None:
        raise ValueError(f"channel {channel.get('slug')} has no script stage with a prompt")
    conf = settings.get("llm") or {}
    system = stages.system_prompt(channel)

    def call(e: dict[str, Any], values: dict[str, Any], schema: dict[str, Any], extra: str = "") -> dict[str, Any]:
        key = e.get("model", "write")
        _say(progress, {"outline": "Claude is outlining the episodes",
                        "review": "Claude is checking the script"}.get(str(e.get("stage") or e.get("role")),
                                                                       "Claude is writing the script"))
        raw = (Path(channel["dir"]) / e["prompt"]).read_text()
        prompt = stages.fill(raw, values)
        if "lines" in (schema.get("properties") or {}):      # the script: how it ends, the website
            prompt = ending.append_blocks(raw, prompt, values)
            prompt = stages.append_length(raw, prompt, values, channel.get("language"))
        prompt += extra
        return llm.complete_json(system=system, prompt=prompt, schema=schema,
                                 model=(conf.get("models") or {}).get(key, key),
                                 effort=e.get("effort") or (conf.get("effort") or {}).get(key, "medium")).data

    lo, hi = entry.get("lines") or [4, 8]
    values = {"topic": clean(topic), **stages.length_values(view.get("video")), "notes": "", "script_json": "",
              "min_lines": lo, "max_lines": hi, "niche": channel.get("niche") or "",
              "audience": channel.get("audience") or "", "idea": channel.get("idea") or "not given",
              "format": view.get("format") or ""}
    from studio import ending
    values.update(ending.prompt_values(channel))
    outline = None
    values["bible"] = "none"
    o = find("outline")
    from studio import bible as bibles
    season = None
    if bibles.uses_bible(channel):                 # a season bible: episode one of its newest season
        nums = bibles.seasons(channel)
        season = bibles.load(channel, nums[-1]) if nums else None
    if season is not None:
        outline = bibles.outline(season)
        values.update(stages.series_values(outline, 1, season.get("premise") or clean(topic)))
        values["bible"] = bibles.prompt_text(season, 1)
    elif o is not None:
        episodes = int((channel.get("series") or {}).get("episodes", 3))
        outline = call(o, {**values, "episodes": episodes}, stages.OUTLINE_SCHEMA)
        values.update(stages.series_values(outline, 1, clean(topic)))
    if base is not None:                          # change the sample the creator has, not a new one
        import json
        values["notes"] = (f"- The creator asked for this change: {clean(change)[:600]}\n"
                           "- Change only what that asks. Keep every other line word for word, in the same order.")
        values["script_json"] = json.dumps(edited_script(base), ensure_ascii=False, indent=2)
    script = call(entry, values, _with_beats(stages.script_schema(channel)), BEAT_NOTE)
    return {"script": script, "outline": outline}


def _cell(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).replace("|", "/").strip()


def sample_text(topic: str, result: dict[str, Any]) -> str:
    """The sample as Markdown (what sample-script.md holds and setup shows): a breakdown table with
    each line's beat, when it is heard, what is said and the on-screen headline."""
    s, o = result.get("script") or {}, result.get("outline")
    lines = [ln for ln in s.get("lines") or [] if isinstance(ln, dict)]
    words = sum(len(str(ln.get("say") or "").split()) for ln in lines)
    out = [f"# Sample script: {s.get('title') or topic}", "", f"Topic: {topic}"]
    if o:
        out += [f"Series: {o.get('series_title') or ''} ({len(o.get('episodes') or [])} episodes)",
                "This is episode one."]
    out += [f"About {round(words / 2.6)} seconds, {words} words.", "",
            "| # | Beat | Time | Says | On screen |", "|---|---|---|---|---|"]
    t = 0.0
    for i, ln in enumerate(lines, 1):
        say = _cell(ln.get("say"))
        if ln.get("speaker"):
            say = f"{_cell(ln['speaker'])}: {say}"
        end = t + len(str(ln.get("say") or "").split()) / 2.6
        out.append(f"| {i} | {_cell(ln.get('beat')) or '-'} | {round(t)}-{round(end)}s | {say} | "
                   f"{_cell(ln.get('screen'))} |")
        t = end
    if s.get("caption"):
        out += ["", f"Caption: {s['caption']} {' '.join(s.get('hashtags') or [])}".rstrip()]
    return "\n".join(out) + "\n"