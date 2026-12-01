"""A channel's topic bank (channels/<slug>/<topics_file>, one topic per line, '#' comments)."""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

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
          "No numbering, no hashtags, no duplicates of the existing topics.")


def prompt(channel: dict[str, Any], count: int, existing: list[str]) -> str:
    formats = channel.get("formats") or {}
    kinds = []
    if "shorts" in formats or not formats:
        kinds.append("short vertical videos under a minute")
    if "long" in formats:
        kinds.append("longer landscape videos of several minutes")
    lines = [
        f"Channel: {channel.get('name') or channel.get('slug')}",
        f"Niche: {channel.get('niche') or channel.get('name') or channel.get('slug')}",
        f"Audience: {channel.get('audience') or 'a general audience'}",
        f"Language: {channel.get('language') or 'en'}",
        f"Videos: {' and '.join(kinds)}",
        f"Write exactly {count} new topics.",
    ]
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
        from studio.providers import make_llm
        llm = make_llm(settings)
    conf = settings.get("llm") or {}
    model = (conf.get("models") or {}).get("write") or "claude-sonnet-5-5"
    effort = (conf.get("effort") or {}).get("check") or "medium"
    existing = read(channel)
    result = llm.complete_json(system=SYSTEM, prompt=prompt(channel, int(count), existing),
                               schema=SCHEMA, model=model, effort=effort)
    raw = result.data.get("topics") or []
    if not isinstance(raw, list):
        raise ValueError("the LLM returned no topic list")
    return dedupe([str(t) for t in raw], existing)[: int(count)]


# ---------- the bank in the database (topics the studio added itself) ----------
# The owner's topics stay in topics.txt (channels/ is read-only for workers). topics_refill and
# trends add theirs to channel_topics. The bank the orchestrator starts from is: promoted topics
# (priority > 0, highest first), then topics.txt in file order, then the studio's own, oldest first.

def bank(conn, channel: dict[str, Any]) -> list[str]:
    """Every topic of the channel in start order, deduped (case-insensitive)."""
    rows = conn.execute("select topic, priority from channel_topics where channel = %s"
                        " order by priority desc, created_at, id", (channel["slug"],)).fetchall() if conn else []
    first = [r["topic"] for r in rows if r["priority"] > 0]
    later = [r["topic"] for r in rows if r["priority"] <= 0]
    out, seen = [], set()
    for t in first + read(channel) + later:
        if _key(t) not in seen:
            seen.add(_key(t))
            out.append(t)
    return out


def used(conn, slug: str) -> set[str]:
    """Keys of topics any story of the channel already took (any format, previews included)."""
    return {_key(r["topic"]) for r in conn.execute("select topic from stories where channel = %s", (slug,))}


def unused(conn, channel: dict[str, Any]) -> list[str]:
    taken = used(conn, channel["slug"])
    return [t for t in bank(conn, channel) if _key(t) not in taken]


def add_auto(conn, slug: str, items: list[str], source: str, why: str | None = None,
             avoid: list[str] = ()) -> list[str]:
    """Add topics to channel_topics, never one the bank or a story already has. Returns those added."""
    have = [r["topic"] for r in conn.execute("select topic from channel_topics where channel = %s", (slug,))]
    have += [r["topic"] for r in conn.execute("select topic from stories where channel = %s", (slug,))]
    new = dedupe(items, list(avoid) + have)
    for t in new:
        conn.execute("insert into channel_topics (channel, topic, source, why) values (%s, %s, %s, %s)"
                     " on conflict do nothing", (slug, t, source, why))
    return new


def promote(conn, channel: dict[str, Any], topic: str, why: str | None = None) -> str | None:
    """Put one topic first in line (trends). A topic a story already took is never promoted.
    Returns the topic as stored, or None."""
    t = clean(topic)
    if not t or len(t) > MAX_LEN or _key(t) in used(conn, channel["slug"]):
        return None
    for existing in bank(conn, channel):           # keep the bank's spelling
        if _key(existing) == _key(t):
            t = existing
            break
    top = conn.execute("select coalesce(max(priority), 0) as p from channel_topics where channel = %s",
                       (channel["slug"],)).fetchone()["p"]
    conn.execute("insert into channel_topics (channel, topic, source, priority, why) values (%s, %s, 'trends', %s, %s)"
                 " on conflict (channel, lower(topic)) do update set priority = excluded.priority, why = excluded.why",
                 (channel["slug"], t, int(top) + 1, why))
    return t


def run_refill_task(ctx) -> dict[str, Any]:
    """Daily: when fewer than `below` unused topics remain, write enough new ones to reach `to`,
    steered by what the learner found works and today's trends. Never repeats a used topic."""
    from studio import learning
    conf = (ctx.channel.get("daily") or {}).get("topics_refill") or {}
    below, to = int(conf.get("below", 10)), int(conf.get("to", 20))
    left = unused(ctx.conn, ctx.channel)
    if len(left) >= below:
        return {"skipped": f"{len(left)} unused topics (refill below {below})", "unused": len(left)}
    count = min(50, to - len(left))
    slug = ctx.channel["slug"]
    every = bank(ctx.conn, ctx.channel) + sorted(
        {r["topic"] for r in ctx.conn.execute("select topic from stories where channel = %s", (slug,))})
    text = prompt(ctx.channel, count, every)
    guide = [("What the channel has learned works (follow it when choosing topics)",
              learning.playbook(ctx.conn, slug)),
             ("This week's trends (prefer topics that one of these makes timely)",
              learning.latest_doc(ctx.conn, slug, "trends.md").strip()[:4000]),
             ("Directions that failed (avoid them)",
              learning.latest_doc(ctx.conn, slug, "failed-directions.md").strip()[-3000:])]
    for title, body in guide:
        if body:
            text += f"\n\n{title}:\n<<<\n{body}\n>>>"
    text += ("\n\nMix it up: no two new topics with the same angle, and vary them from the most recent "
             "topics above. Every topic must be specific enough for one video.")
    model, effort = ctx.model("topics")
    result = ctx.llm.complete_json(system=SYSTEM, prompt=text, schema=SCHEMA, model=model, effort=effort,
                                   workdir=ctx.workdir)
    ctx.add_cost(result)
    raw = result.data.get("topics") or []
    if not isinstance(raw, list):
        from studio.contracts import ProviderError
        raise ProviderError("the LLM returned no topic list")
    good = []
    for t in raw:                               # one bad line never sinks the batch
        t = clean(str(t))
        if t and len(t) <= MAX_LEN:
            good.append(t)
    added = add_auto(ctx.conn, slug, good[:count], "topics_refill", avoid=every)
    return {"unused_before": len(left), "asked": count, "added": len(added)}
