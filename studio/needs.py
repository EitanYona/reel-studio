"""Everything that needs a person now, one case per item, each with the commands that fix it.

One source for `./studio.sh needs list`, the dashboard's "Needs you" tab, its top figure and the
calendar banners. Every action is a CLI command (`command`); `do` tells a page how to offer it:
  run       the page may run it for you (POST /api/run)
  terminal  it asks for a secret or opens a browser: run it in a terminal
  open      opens something in the page (`open`: "video:12", "post:7", "upnext:slug", ...)
  dismiss   hides this case until tomorrow (`ui_state` key needs_dismissed)
An action with `api` (+ `body`) is done by that dashboard endpoint instead (it writes the database,
where the command would write a file the stack can't).
Reads only; works on a read-only connection."""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any

import psycopg

from studio.config import live_limits
from studio import bible, pipeline

log = logging.getLogger("studio.needs")

RECENT = timedelta(days=7)
LIMIT_WORDS = ("usage limit", "rate limit", "limit reached", "hit your limit", "out of messages")


def _has(conn: psycopg.Connection, table: str) -> bool:
    return conn.execute("select to_regclass(%s) as t", (table,)).fetchone()["t"] is not None


def _act(label: str, command: str, do: str = "run", **kw: Any) -> dict[str, Any]:
    return {"label": label, "command": command, "do": do, **kw}


def _name(channels: dict[str, dict[str, Any]], slug: str | None) -> str:
    return (channels.get(slug or "") or {}).get("name") or slug or "All lines"


def review_human(channel: dict[str, Any] | None) -> bool:
    return bool(((channel or {}).get("review") or {}).get("human"))


def held_for_review(story: dict[str, Any], channel: dict[str, Any] | None, has_video: bool) -> bool:
    """A finished video the channel wants a person to see before it is booked (stages.publish)."""
    meta = story.get("meta") or {}
    return (story["status"] == "active" and has_video and review_human(channel)
            and not meta.get("approved") and not meta.get("preview"))


def dismissed(conn: psycopg.Connection) -> dict[str, str]:
    if not _has(conn, "ui_state"):
        return {}
    row = conn.execute("select value from ui_state where key = 'needs_dismissed'").fetchone()
    today = date.today().isoformat()
    return {k: v for k, v in ((row or {}).get("value") or {}).items() if str(v) >= today}


def needs(conn: psycopg.Connection, settings: dict[str, Any], channels: dict[str, dict[str, Any]],
          now: datetime | None = None, with_dismissed: bool = False) -> list[dict[str, Any]]:
    now = now or datetime.now(timezone.utc)
    out: list[dict[str, Any]] = []
    out += _accounts(conn, channels)
    out += _targets(conn, channels)
    out += _stories(conn, channels, now)
    out += _seasons(channels)
    out += _budget(conn, settings, channels)
    out += _claude(conn)
    out += _ideas(conn, settings, channels)
    if not with_dismissed:
        gone = dismissed(conn)
        out = [n for n in out if n["key"] not in gone]
    return out


# ---------- accounts and platforms (Direct Connect tables, when migration 009 is in) ----------

def _accounts(conn, channels) -> list[dict[str, Any]]:
    if not _has(conn, "accounts"):
        return []
    rows = conn.execute("select * from accounts where status = 'expired' order by id").fetchall()
    out = []
    for a in rows:
        waiting = 0
        if _has(conn, "post_targets"):
            waiting = conn.execute("select count(*) as n from post_targets where account_id = %s"
                                   " and status in ('queued', 'waiting_account')", (a["id"],)).fetchone()["n"]
        plat = str(a["platform"]).title()
        slugs = []
        if _has(conn, "channel_accounts"):
            slugs = [r["channel"] for r in conn.execute(
                "select channel from channel_accounts where account_id = %s", (a["id"],))]
        what = (f"{', '.join(_name(channels, s) for s in slugs) or a['handle']} · "
                + (f"{waiting} post{'s' if waiting != 1 else ''} are waiting for it. They go out by themselves"
                   " once you reconnect." if waiting else "Nothing is waiting for it yet."))
        out.append({"kind": "account_signed_out", "key": f"account:{a['id']}", "tag": "Account",
                    "title": f"{plat} signed us out", "what": what,
                    "channel": slugs[0] if slugs else None, "account_id": a["id"],
                    "actions": [_act(f"Reconnect {plat}", f"./studio.sh account reconnect {a['id']}", "terminal",
                                     primary=True, api=f"/api/accounts/{a['id']}/reconnect", body={}),
                                _act(f"Post without {plat}", f"./studio.sh account pause {a['id']}",
                                     api=f"/api/accounts/{a['id']}/pause", body={})]})
    return out


def _targets(conn, channels) -> list[dict[str, Any]]:
    if not _has(conn, "post_targets"):
        return []
    rows = conn.execute(
        "select t.post_id, t.platform, t.error, t.retryable, p.channel, p.story_id,"
        " coalesce(p.title, s.topic) as title from post_targets t join posts p on p.id = t.post_id"
        " join stories s on s.id = p.story_id where t.status = 'failed' order by t.post_id").fetchall()
    out = []
    for r in rows:
        plat = str(r["platform"]).title()
        acts = []
        if r["retryable"] is not False:
            acts.append(_act(f"Retry {plat}", f"./studio.sh post retry {r['post_id']} --platform {r['platform']}",
                             primary=True))
        acts += [_act(f"Skip {plat}", f"./studio.sh post skip {r['post_id']} --platform {r['platform']}"),
                 _act("Open post", "", "open", open=f"post:{r['post_id']}")]
        out.append({"kind": "post_failed", "key": f"target:{r['post_id']}:{r['platform']}", "tag": "Post failed",
                    "title": f"{r['title']} missed {plat}",
                    "what": f"{_name(channels, r['channel'])} · {plat} said: {r['error'] or 'no reason given'}",
                    "channel": r["channel"], "post_id": r["post_id"], "story_id": r["story_id"], "actions": acts})
    return out


# ---------- videos ----------

def _stories(conn, channels, now) -> list[dict[str, Any]]:
    rows = conn.execute(
        "select s.id, s.channel, s.format, s.topic, s.status, s.stage, s.note, s.meta, s.updated_at,"
        " (select a.meta->>'title' from artifacts a where a.story_id = s.id and a.files ? 'script.json'"
        "  order by a.id desc limit 1) as title,"
        " exists (select 1 from artifacts a where a.story_id = s.id and a.files ? 'final.mp4') as video,"
        " (select j.attempts from jobs j where j.story_id = s.id order by j.id desc limit 1) as attempts"
        " from stories s where not coalesce((s.meta->>'preview')::boolean, false)"
        " and not coalesce((s.meta->>'stopped')::boolean, false)"
        " and (s.status = 'active' or (s.status in ('failed', 'parked') and s.updated_at > %s))"
        " order by s.id", (now - RECENT,)).fetchall()
    out = []
    for r in rows:
        title = r["title"] or r["topic"]
        name = _name(channels, r["channel"])
        if r["status"] == "active":
            ch = pipeline.story_channel(channels, r)
            if held_for_review(r, ch, r["video"]):
                out.append({"kind": "review", "key": f"review:{r['id']}", "tag": "Review",
                            "title": "Held for your review",
                            "what": f"{name} · {title}. The channel asks to see each video before it posts.",
                            "channel": r["channel"], "story_id": r["id"],
                            "actions": [_act("Watch and approve", f"./studio.sh story approve {r['id']}", "open",
                                             primary=True, open=f"video:{r['id']}"),
                                        _act("Redo it", f"./studio.sh story redo {r['id']} --notes \"...\"",
                                             "prompt", prompt="What should change?")]})
            continue
        stage = r["stage"] or "a step"
        twice = (r["attempts"] or 0) >= 2
        head = f"{stage.title()} failed{' twice' if twice else ''}" if r["status"] == "failed" \
            else f"{stage.title()} gave up"
        acts = [_act("Try again", f"./studio.sh story retry {r['id']}", primary=True)] \
            if r["status"] == "failed" else \
            [_act("Redo it", f"./studio.sh story redo {r['id']} --notes \"...\"", "prompt",
                  prompt="What should change?", primary=True)]
        acts += [_act("Skip this video", f"./studio.sh story stop {r['id']}", confirm=True),
                 _act("See the error", "", "open", open=f"video:{r['id']}")]
        out.append({"kind": "story_failed", "key": f"story:{r['id']}", "tag": "Making",
                    "title": head, "what": f"{name} · {title}. {(r['note'] or '').strip()[:200]}".strip(),
                    "channel": r["channel"], "story_id": r["id"], "actions": acts})
    return out


def _seasons(channels) -> list[dict[str, Any]]:
    out = []
    for slug, ch in channels.items():
        if not bible.uses_bible(ch):
            continue
        nums = bible.seasons(ch)
        if not nums:
            continue
        b = bible.load(ch, nums[-1])
        if b is None or bible.approved(b):
            continue
        n = len(bible.episodes(b))
        out.append({"kind": "season_plan", "key": f"season:{slug}:{nums[-1]}", "tag": "Approve",
                    "title": f"Season {nums[-1]} plan is ready",
                    "what": f"{_name(channels, slug)} · {n} episodes{': ' + b['title'] if b.get('title') else ''}."
                            " Nothing is made until you approve it.",
                    "channel": slug,
                    "actions": [_act("Read the plan", f"./studio.sh season show {slug}", "terminal"),
                                _act("Approve", f"./studio.sh season approve {slug} {nums[-1]}", primary=True)]})
    return out


# ---------- money and Claude ----------

def _budget(conn, settings, channels) -> list[dict[str, Any]]:
    out = []
    plan = pipeline.over_plan(conn, settings)
    if plan:
        why, until = plan
        stop = float(live_limits(settings)["plan_usage_percent"])
        out.append({"kind": "spend_limit", "key": f"budget:plan:{until:%Y-%m-%d-%H}", "tag": "Budget",
                    "title": "Claude plan limit reached",
                    "what": f"{why}. Videos wait until {until:%a %H:%M}.",
                    "channel": None, "limit_usd": None,
                    "actions": [_act("Raise the limit", f"./studio.sh budget set --plan-percent {min(stop + 10, 100):g}",
                                     "prompt", prompt="Stop at this percent of your plan", primary=True,
                                     template="./studio.sh budget set --plan-percent {value}"),
                                _act("Wait for the reset", "", "dismiss")]})
    why = pipeline.over_dollars(conn, settings)
    limit = live_limits(settings).get("daily_budget_usd")
    if why:
        spent = pipeline.cost_today(conn)
        out.append({"kind": "spend_limit", "key": f"budget:all:{date.today()}", "tag": "Budget",
                    "title": "Spend limit reached",
                    "what": f"All lines · ${spent:.2f} of ${float(limit):g} today. Scripts wait until midnight.",
                    "channel": None, "limit_usd": float(limit),
                    "actions": [_act("Raise the limit", f"./studio.sh budget set --daily {float(limit) * 2:g}",
                                     "prompt", prompt="New daily limit in USD", primary=True,
                                     template="./studio.sh budget set --daily {value}"),
                                _act("Wait for tomorrow", "", "dismiss")]})
    for slug, ch in channels.items():
        why = pipeline.over_dollars(conn, {}, ch)
        if not why:
            continue
        lim = float(((ch.get("budget") or {}).get("daily_usd")))
        out.append({"kind": "spend_limit", "key": f"budget:{slug}:{date.today()}", "tag": "Budget",
                    "title": "Spend limit reached",
                    "what": f"{_name(channels, slug)} · ${pipeline.channel_cost_today(conn, slug):.2f} of"
                            f" ${lim:g} today. Its scripts wait until midnight.",
                    "channel": slug, "limit_usd": lim,
                    "actions": [_act("Raise the limit", f"./studio.sh budget set --daily {lim * 2:g} --channel {slug}",
                                     "prompt", prompt="New daily limit in USD", primary=True,
                                     template=f"./studio.sh budget set --daily {{value}} --channel {slug}"),
                                _act("Wait for tomorrow", "", "dismiss")]})
    return out


def _claude(conn) -> list[dict[str, Any]]:
    rows = conn.execute("select last_error from jobs where status = 'queued' and role in ('llm', 'agent')"
                        " and attempts > 0 and last_error is not null").fetchall()
    hit = [r["last_error"] for r in rows if any(w in r["last_error"].lower() for w in LIMIT_WORDS)]
    if not hit:
        return []
    return [{"kind": "claude_limit", "key": f"claude:{date.today()}", "tag": "Claude",
             "title": "Claude limit reached",
             "what": f"Claude said no more for now. {len(hit)} script step{'s' if len(hit) != 1 else ''} wait"
                     " and try again by themselves.",
             "channel": None,
             "actions": [_act("Use an API key", "./studio.sh auth key", "terminal"),
                         _act("Wait", "", "dismiss")]}]


# ---------- ideas ----------

def _ideas(conn, settings, channels) -> list[dict[str, Any]]:
    from studio import refill
    from studio.config import channel_view
    on = {r["slug"]: r["enabled"] for r in conn.execute("select slug, enabled from channels")}
    out = []
    for slug, ch in channels.items():
        if not on.get(slug) or bible.uses_bible(ch):
            continue
        fmt = next(iter(ch.get("formats") or {}), None)
        try:
            view = channel_view(ch, fmt)
            left = len(refill.unused(conn, ch, fmt))
        except Exception:  # noqa: BLE001 - a broken channel must not hide the other needs
            log.debug("ideas of %s", slug, exc_info=True)
            continue
        per_day = int((view.get("per_day") if fmt else ch.get("max_per_day"))
                      or len((view.get("publish") or {}).get("slots") or []) or 1)
        if left >= 2 * per_day:
            continue
        name = _name(channels, slug)
        out.append({"kind": "ideas_low", "key": f"ideas:{slug}:{date.today()}", "tag": "Ideas",
                    "title": f"{name} is out of ideas" if not left else f"{name} is almost out of ideas",
                    "what": "Nothing new can start." if not left else
                            f"{left} idea{'s' if left != 1 else ''} left, that is "
                            f"{'less than a day' if left < per_day else 'about ' + format(left / per_day, '.0f') + ' days'}.",
                    "channel": slug,
                    "actions": [_act("Find 20 more", f"./studio.sh topics generate {slug} --count 20", primary=True,
                                     api="/api/topics/find", body={"channel": slug}),
                                _act("Add my own", "", "open", open=f"upnext:{slug}")]})
    return out
