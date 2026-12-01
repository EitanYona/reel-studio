"""What a channel has learned: documents the daily tasks write, and the learner that writes them.

Workers cannot write channels/ (it is mounted read-only and may live on another machine), so the
documents live in Postgres (`channel_docs`, one row per version, latest wins):

| doc | written by | read by |
|---|---|---|
| playbook.md | learn (rewritten daily) | writer, reviewer, outline/director prompts as {playbook}; topics_refill; trends |
| failed-directions.md | learn (append-only) | learn, topics_refill |
| kit-notes.md | learn (suggestions for the creative kit; never edits the kit) | the owner |
| trends.md | trends | topics_refill |

`./studio.sh learn show <slug>` prints them; `learn export` writes them as files.
"""
from __future__ import annotations

from typing import Any

import psycopg

DOCS = ("playbook.md", "failed-directions.md", "kit-notes.md", "trends.md")
MAX_PLAYBOOK = 8000          # characters that reach a prompt; the learner is asked for far less


def latest_doc(conn: psycopg.Connection | None, channel: str, doc: str) -> str:
    """The latest version of a channel document, "" when none (or no database)."""
    if conn is None:
        return ""
    row = conn.execute("select body from channel_docs where channel = %s and doc = %s"
                       " order by created_at desc, id desc limit 1", (channel, doc)).fetchone()
    return row["body"] if row else ""


def doc_info(conn: psycopg.Connection, channel: str, doc: str) -> dict[str, Any] | None:
    return conn.execute("select id, body, created_at from channel_docs where channel = %s and doc = %s"
                        " order by created_at desc, id desc limit 1", (channel, doc)).fetchone()


def save_doc(conn: psycopg.Connection, channel: str, doc: str, body: str, task_id: int | None = None) -> bool:
    """Store a new version (no-op when the text is unchanged). Returns whether it changed."""
    if doc not in DOCS:
        raise ValueError(f"unknown channel doc {doc!r}")
    body = body.strip() + "\n"
    if latest_doc(conn, channel, doc) == body:
        return False
    conn.execute("insert into channel_docs (channel, doc, body, task_id) values (%s, %s, %s, %s)",
                 (channel, doc, body, task_id))
    return True


def playbook(conn: psycopg.Connection | None, channel: str) -> str:
    """The playbook text for prompts: "" when the channel has none yet."""
    text = latest_doc(conn, channel, "playbook.md").strip()
    if len(text) > MAX_PLAYBOOK:
        text = text[:MAX_PLAYBOOK].rsplit("\n", 1)[0] + "\n(cut)"
    return text


# ---------- the learner ----------

LEARN_SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["playbook", "failed", "kit_notes", "summary"],
    "properties": {
        "playbook": {"type": "string"},
        "failed": {"type": "array", "items": {"type": "string"}},
        "kit_notes": {"type": "array", "items": {"type": "string"}},
        "summary": {"type": "string"},
    },
}

LEARN_SYSTEM = (
    "You are the analyst of a faceless narrated video channel. You read the channel's own numbers "
    "and write the playbook its writer and reviewer follow. You are careful with small samples: "
    "you never call something proven from one video. Reply only with JSON matching the schema.")

LEARN_PROMPT = """Channel: {name}
Niche: {niche}
Audience: {audience}
Language: {language}
Today: {today}

Below is every published video with numbers: its topic, format, posting time, title, hook, length,
how many rewrites the reviewer asked for, and its numbers at fixed ages after posting (1h, 24h,
72h, 7d) per platform. "send rate" = (shares + saves) per 1,000 views. A dash means the platform
does not give that number.

{report}

The current playbook (empty on the first run):
<playbook>
{playbook}
</playbook>

Directions already recorded as failed (never suggest them again unless the numbers changed):
<failed>
{failed}
</failed>

Write the new playbook in Markdown, at most 60 lines, with these sections in this order:
## Main measure: the one number that matters most for this channel now, and why (prefer
   send rate and watch time / retention over raw views).
## Working: what to do more of. Each point names the videos and the numbers behind it.
## Not working: what to do less of, with numbers.
## Try next: exactly three concrete experiments for the next videos (a hook type, a topic angle,
   a length, a structure). Each is written as a rule the writer can follow and says which number
   will tell whether it worked.
## Rules for the writer: short, direct rules.
## Rules for the reviewer: what the reviewer should now fail a script for.
## Suggestions for the owner: settings you would change (posting times, pace, formats). You do not
   change settings yourself; write "none" when there are none.

Rules for your analysis:
- Compare videos only at the same age (24h with 24h). Use the oldest age most videos have reached.
- A finding backed by fewer than two videos is a hint: write "hint:" in front of it.
- With fewer than three videos with numbers, say the data is thin and keep most of the old playbook.
- Keep every section whose title starts with "OWNER" word for word.
- Do not invent numbers. Do not mention videos that are not in the data.

Also give:
- failed: new directions that clearly failed (one line each, with the numbers), [] when none.
- kit_notes: suggestions for the channel's creative kit (look, characters, style, standing rules),
  one line each, [] when none. These are notes for the owner; you do not edit the kit.
- summary: one sentence: what we learned today and what changes tomorrow.
"""

CHECKPOINT_ORDER = ("1h", "24h", "72h", "7d")


def _num(v: Any) -> str:
    if v is None:
        return "-"
    f = float(v)
    return f"{f:.2f}".rstrip("0").rstrip(".") if f != int(f) else str(int(f))


def _script_of(ctx, story_id: int) -> dict[str, Any]:
    """The story's script.json (title, hook, lines), or {} when it cannot be read."""
    import json
    row = ctx.conn.execute("select key_prefix, files, meta, version from artifacts where story_id = %s"
                           " and kind = 'script'", (story_id,)).fetchone()
    if row is None:
        return {}
    data: dict[str, Any] = {"rewrites": max(0, int(row["version"]) - 1)}
    if ctx.storage is not None and "script.json" in (row["files"] or []):
        local = ctx.workdir / f"script-{story_id}.json"
        try:
            ctx.storage.get(row["key_prefix"] + "script.json", local)
            data.update(json.loads(local.read_text()))
        except Exception:  # noqa: BLE001 - a missing file only makes the report thinner
            data.setdefault("title", (row["meta"] or {}).get("title"))
    return data


def report(ctx) -> tuple[str, int]:
    """The numbers table the learner reads, and how many posts have numbers."""
    from zoneinfo import ZoneInfo

    from studio.tasks import channel_tz
    slug = ctx.channel["slug"]
    tz = ZoneInfo(channel_tz(ctx.channel))
    posts = ctx.conn.execute(
        "select p.story_id, p.slot_at, s.topic, s.format from posts p join stories s on s.id = p.story_id"
        " where p.channel = %s and exists (select 1 from post_metrics m where m.story_id = p.story_id)"
        " order by p.slot_at desc limit 60", (slug,)).fetchall()
    blocks = []
    for post in posts:
        sid = post["story_id"]
        script = _script_of(ctx, sid)
        lines = script.get("lines") or []
        words = sum(len(str(line.get("say", "")).split()) for line in lines)
        voice = ctx.conn.execute("select meta from artifacts where story_id = %s and kind = 'voice'",
                                 (sid,)).fetchone()
        seconds = (voice["meta"] or {}).get("seconds") if voice else None
        when = post["slot_at"].astimezone(tz)
        head = [f"### Video {sid}: {script.get('title') or post['topic']}",
                f"- topic: {post['topic']}",
                f"- format: {post['format'] or 'shorts'}; posted {when:%a %H:%M} ({tz.key})",
                f"- hook: {script.get('hook') or (lines[0].get('say') if lines else '-')}",
                f"- length: {_num(seconds)} s, {len(lines)} lines, {words} words;"
                f" reviewer rewrites: {script.get('rewrites', '-')}"]
        rows = ctx.conn.execute("select * from post_metrics where story_id = %s", (sid,)).fetchall()
        rows = sorted(rows, key=lambda r: (CHECKPOINT_ORDER.index(r["checkpoint"])
                                           if r["checkpoint"] in CHECKPOINT_ORDER else 9, r["platform"]))
        for r in rows:
            views = r["views"]
            send = (None if not views or r["shares"] is None and r["saves"] is None
                    else 1000 * ((r["shares"] or 0) + (r["saves"] or 0)) / views)
            head.append(f"- {r['checkpoint']} {r['platform']}: views={_num(views)} likes={_num(r['likes'])}"
                        f" comments={_num(r['comments'])} shares={_num(r['shares'])} saves={_num(r['saves'])}"
                        f" avg_watch_s={_num(r['avg_watch_seconds'])} retention={_num(r['retention'])}"
                        f" followers={_num(r['follower_delta'])} send_rate={_num(send)}")
        blocks.append("\n".join(head))
    return ("\n\n".join(blocks) or "(no video has numbers yet)"), len(posts)


def owner_sections(text: str) -> list[str]:
    """Sections the owner wrote (title starting with OWNER), kept word for word across rewrites."""
    out, cur = [], None
    for line in text.splitlines():
        if line.startswith("## "):
            if cur is not None:
                out.append("\n".join(cur).rstrip())
            cur = [line] if line[3:].strip().upper().startswith("OWNER") else None
        elif cur is not None:
            cur.append(line)
    if cur is not None:
        out.append("\n".join(cur).rstrip())
    return out


def _new_numbers(ctx) -> int:
    """post_metrics rows fetched since the playbook was last written."""
    last = doc_info(ctx.conn, ctx.channel["slug"], "playbook.md")
    return int(ctx.conn.execute(
        "select count(*) as n from post_metrics where channel = %s and (%s::timestamptz is null or fetched_at > %s)",
        (ctx.channel["slug"], last["created_at"] if last else None,
         last["created_at"] if last else None)).fetchone()["n"])


def run_task(ctx) -> dict[str, Any]:
    """Daily: read the channel's numbers and rewrite playbook.md (and append failed-directions.md,
    kit-notes.md). Skips without an LLM call when no new numbers came in since the last playbook."""
    from zoneinfo import ZoneInfo

    from studio.stages import fill
    from studio.tasks import channel_tz
    slug, ch = ctx.channel["slug"], ctx.channel
    conf = (ch.get("daily") or {}).get("learn") or {}
    fresh = _new_numbers(ctx)
    if fresh < int(conf.get("min_new", 1)):
        return {"skipped": "no new numbers since the last playbook", "new_rows": fresh}
    table, videos = report(ctx)
    old = latest_doc(ctx.conn, slug, "playbook.md")
    failed = latest_doc(ctx.conn, slug, "failed-directions.md")
    today = ctx.now.astimezone(ZoneInfo(channel_tz(ch))).date().isoformat()
    values = {"name": ch.get("name") or slug, "niche": ch.get("niche") or "", "audience": ch.get("audience") or "",
              "language": ch.get("language") or "en", "today": today,
              "failed": failed.strip() or "(none yet)", "playbook": old.strip(), "report": table}
    prompt = fill(LEARN_PROMPT, values)     # report last: video text never expands a {placeholder}
    model, effort = ctx.model("learn")
    result = ctx.llm.complete_json(system=LEARN_SYSTEM, prompt=prompt, schema=LEARN_SCHEMA,
                                   model=model, effort=effort, workdir=ctx.workdir)
    ctx.add_cost(result)
    data = result.data
    body = str(data.get("playbook") or "").strip()
    if not body:
        from studio.contracts import ProviderError
        raise ProviderError("the learner returned an empty playbook")
    for section in owner_sections(old):        # the owner's sections survive every rewrite
        if section not in body:
            body = body + "\n\n" + section
    header = f"# Playbook: {values['name']}\n_Rewritten {today} from {videos} video(s) with numbers._\n\n"
    if not body.startswith("# "):
        body = header + body
    task_id = ctx.task["id"]
    changed = save_doc(ctx.conn, slug, "playbook.md", body, task_id)
    new_failed = [f"- {today}: {str(x).strip()}" for x in data.get("failed") or [] if str(x).strip()]
    if new_failed:                             # append-only
        base = failed.strip() or "# Failed directions (append-only)"
        save_doc(ctx.conn, slug, "failed-directions.md", base + "\n" + "\n".join(new_failed), task_id)
    notes = [f"- {str(x).strip()}" for x in data.get("kit_notes") or [] if str(x).strip()]
    if notes:                                  # suggestions only: the kit itself is never edited here
        base = latest_doc(ctx.conn, slug, "kit-notes.md").strip() or \
            "# Notes for the creative kit (suggestions from the learner; the kit is never edited automatically)"
        save_doc(ctx.conn, slug, "kit-notes.md", f"{base}\n\n## {today}\n" + "\n".join(notes), task_id)
    summary = str(data.get("summary") or "").strip()[:300]
    if ctx.notify and summary:
        ctx.notify("learned", f"📈 {values['name']}: {summary}")
    return {"videos": videos, "playbook_changed": changed, "failed_added": len(new_failed),
            "kit_notes": len(notes), "summary": summary}
