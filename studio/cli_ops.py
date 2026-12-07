"""`studio status` and `doctor`."""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path
from typing import Any

from studio import config
from studio.cli_common import CliError, Out, env_path

# posts.status in words: booked here and still changeable, or given to the publisher (studio/scheduler.py)
STATE_WORDS = {"ready": "ready (no time)", "scheduled": "booked", "handed": "scheduled"}
# Kokoro needs about 0.6 GB on top of what it holds idle while it speaks a line; below this much
# free memory in Docker the kernel kills it mid-line ("Server disconnected without sending a response").
MEMORY_HEADROOM = 1 << 30


def docker_memory(meminfo: Path = Path("/proc/meminfo")) -> tuple[str, bool]:
    """(detail, enough) from MemAvailable. Inside a container /proc/meminfo is the Docker VM's,
    so this sees every stack on the machine, not only ours."""
    vals = {}
    for line in meminfo.read_text().splitlines():
        key, _, rest = line.partition(":")
        if rest.split():
            vals[key] = int(rest.split()[0]) * 1024
    total, avail = vals["MemTotal"], vals.get("MemAvailable", vals.get("MemFree", 0))
    detail = f"{avail / 1073741824:.1f} GB free of {total / 1073741824:.1f} GB in Docker"
    return detail, avail >= MEMORY_HEADROOM


def _settings(args) -> dict[str, Any]:
    return config.load_settings(args.config)


# ---------- status ----------

def cmd_status(args, out: Out) -> int:
    from studio import db, pipeline
    settings = _settings(args)
    conn = db.connect(settings)
    stories = [dict(r) for r in conn.execute(
        "select id, channel, format, coalesce((meta->>'preview')::boolean, false) as preview,"
        " status, stage, topic, note from stories"
        " order by status = 'active' desc, id desc limit 30")]
    jobs = [dict(r) for r in conn.execute(
        "select id, story_id, stage, role, status, attempts, run_after, locked_by from jobs"
        " where status in ('queued', 'running') order by id")]
    failed = [dict(r) for r in conn.execute(
        "select id, story_id, stage, last_error from jobs where status = 'failed' order by id desc limit 10")]
    for f in failed:
        last = (f.pop("last_error") or "").strip().splitlines()
        f["error"] = last[-1] if last else ""
    posts = [dict(r) for r in conn.execute(
        "select p.id as post_id, p.story_id, p.channel, p.slot_at, p.ref, p.status, s.topic from posts p"
        " join stories s on s.id = p.story_id where p.slot_at > now() - interval '1 day' or p.slot_at is null"
        " order by p.slot_at limit 15")]
    total = float(conn.execute("select coalesce(sum(usd), 0) as usd from costs").fetchone()["usd"])
    today = float(pipeline.cost_today(conn))
    produced: list[dict[str, Any]] = []
    try:
        channels = config.load_channels(settings)
    except ValueError as exc:
        out.warn(f"channels: {exc}")
        channels = {}
    counts_fn = getattr(pipeline, "produced_counts", None)
    for slug, ch in channels.items():
        fmts = ch.get("formats") or {}
        for fmt in (list(fmts) or [None]):
            block = (fmts.get(fmt) or {}) if fmt else {}
            limits = {"per_day": block.get("per_day", None if fmt else ch.get("max_per_day")),
                      "per_week": block.get("per_week", None if fmt else ch.get("max_per_week"))}
            counts = counts_fn(conn, ch, fmt) if counts_fn else {}
            produced.append({"channel": slug, "format": fmt, "produced": counts, "limits": limits})
    out.set(stories=stories, jobs=jobs, failed=failed,
            next_posts=[dict(p, state=STATE_WORDS.get(p["status"], p["status"])) for p in posts],
            costs={"today_usd": round(today, 4), "total_usd": round(total, 4)}, channels=produced)

    out.say("stories:")
    for r in stories:
        note = f"  [{r['note']}]" if r["note"] and r["status"] != "active" else ""
        out.say(f"  #{r['id']:<5} {r['channel']:<12} {r['status']:<7} {r['stage'] or '-':<8} {r['topic'][:50]}{note}")
    out.say("open jobs:")
    for r in jobs:
        where = f" on {r['locked_by']}" if r["locked_by"] else f" after {r['run_after']:%Y-%m-%d %H:%M}"
        out.say(f"  job {r['id']} story {r['story_id']} {r['stage']}/{r['role']} {r['status']}"
                f" try {r['attempts']}{where}")
    out.say("failed jobs:")
    for r in failed:
        out.say(f"  job {r['id']} story {r['story_id']} {r['stage']}: {r['error']}")
    out.say("next posts:")
    for r in posts:
        state = STATE_WORDS.get(r["status"], r["status"])
        when = f"{r['slot_at']:%Y-%m-%d %H:%M %Z}" if r["slot_at"] else "no time yet"
        out.say(f"  {when} {r['channel']:<12} post #{r['post_id']} story {r['story_id']} {state}: {r['topic'][:40]}")
    if produced and counts_fn:
        out.say("produced (today / last 7 days, limit):")
        for p in produced:
            c, lim = p["produced"], p["limits"]
            out.say(f"  {p['channel']:<12} {p['format'] or '-':<7} {c.get('today', 0)}/{lim['per_day'] or '-'}"
                    f" today, {c.get('week', 0)}/{lim['per_week'] or '-'} week")
    out.say(f"cost today ${today:.4f}, total ${total:.4f}")
    return 0


# ---------- doctor ----------

def _fix(name: str, settings: dict[str, Any], error: str) -> str:
    llm = (settings.get("llm") or {}).get("provider")
    tts = (settings.get("tts") or {}).get("provider")
    if name == "settings":
        return "run it from the repo folder, or fix STUDIO_CONFIG"
    if name == "database":
        return ("start the stack: ./studio.sh up" if "connect" in error or "resolve" in error
                else "check DATABASE_URL in .env (./studio.sh init writes it)")
    if name == "channels":
        return "fix the channel.yaml named in the error (./studio.sh channel show <slug>)"
    if name == "providers import":
        return "rebuild the image: ./studio.sh up"
    if name == "storage":
        return ("check the S3 settings: ./studio.sh auth s3, docs/providers/s3.md" if
                (settings.get("storage") or {}).get("provider") == "s3" else "check the studio-data volume")
    if name == "llm":
        return {"claude-code": "./studio.sh auth claude --create (one sign-in in the browser)",
                "anthropic": "./studio.sh auth key"}.get(llm, "set LLM_PROVIDER: ./studio.sh init")
    if name == "tts":
        if tts in ("openai", "elevenlabs"):
            return f"./studio.sh auth {tts}"
        return "kokoro is still loading: wait until `docker compose ps kokoro` shows healthy"
    if name == "publish":
        return "connect an account: ./studio.sh account connect <platform> --channel <slug> (docs/providers/direct.md)"
    if name == "notify":
        return "./studio.sh auth telegram --chat-id ID (docs/providers/notifications.md)"
    if name == "agent login":
        from studio.skills import AGENT_LOGIN_FIX
        return AGENT_LOGIN_FIX
    if name == "agent workers":
        return ("./studio.sh up (it adds compose.agent.yaml when a channel uses a skill), or: docker build -f"
                " Dockerfile.agent -t reel-studio-agent:local . && docker compose -f compose.yaml -f"
                " compose.agent.yaml up -d")
    if name == "ffmpeg":
        return "run doctor inside the image: ./studio.sh doctor"
    if name == "font":
        return "remove RENDER_FONT from .env to use the font in the image"
    return ""


def cmd_doctor(args, out: Out) -> int:
    checks: list[dict[str, Any]] = []
    settings: dict[str, Any] = {}

    def check(name, fn):
        try:
            detail = fn()
            checks.append({"name": name, "ok": True, "detail": str(detail or ""), "fix": ""})
            out.say(f"OK    {name}" + (f": {detail}" if detail else ""))
            return True
        except Exception as exc:  # noqa: BLE001
            fix = _fix(name, settings, str(exc))
            checks.append({"name": name, "ok": False, "detail": str(exc), "fix": fix})
            out.say(f"FAIL  {name}: {exc}")
            if fix:
                out.say(f"      fix: {fix}")
            return False

    def warn_check(name, fn, fix):
        """Like check, but a problem is a warning: it never fails doctor (so `up` does not wait on it)."""
        try:
            detail, good = fn()
        except Exception as exc:  # noqa: BLE001
            detail, good = f"could not read: {exc}", True
        checks.append({"name": name, "ok": True, "warning": not good, "detail": detail,
                       "fix": "" if good else fix})
        out.say(f"{'OK  ' if good else 'WARN'}  {name}: {detail}")
        if not good:
            out.say(f"      fix: {fix}")

    def finish() -> int:
        bad = [c["name"] for c in checks if not c["ok"]]
        out.set(checks=checks)
        if bad:
            raise CliError(f"{len(bad)} check(s) failed: {', '.join(bad)}",
                           next(c["fix"] for c in checks if not c["ok"]) or "see checks")
        return 0

    if not check("settings", lambda: settings.update(_settings(args))):
        return finish()
    from studio import db
    os.environ.setdefault("PGCONNECT_TIMEOUT", "5")
    db_ok = check("database", lambda: db.connect(settings).execute("select version() as v").fetchone()["v"][:40])
    loaded: dict[str, Any] = {}
    check("channels", lambda: ", ".join(loaded.update(config.load_channels(settings)) or loaded) or "none found")
    from studio import voices
    tts_name = voices.provider(settings)
    switched_on: set[str] = set()      # only a channel that is making videos fails: `up` waits on doctor
    if db_ok:
        try:
            switched_on = {r["slug"] for r in db.connect(settings).execute("select slug from channels where enabled")}
        except Exception:  # noqa: BLE001 - tables not there yet
            pass
    for slug, ch in loaded.items():
        language = ch.get("language") or "en"
        for name in voices.narrator_voices(ch):
            problem = voices.voice_problem(tts_name, name, language)
            if not problem:
                continue
            fix = voices.voice_fix(tts_name) + f" with ./studio.sh channel edit {slug}"
            if slug in switched_on:
                checks.append({"name": f"voice language: {slug}", "ok": False, "detail": problem, "fix": fix})
                out.say(f"FAIL  voice language: {slug}: {problem}\n      fix: {fix}")
            else:
                warn_check(f"voice language: {slug}", lambda p=problem: (p, False), fix)
            break
    from studio.skills import channel_skills
    skilled = [slug for slug, ch in loaded.items() if channel_skills(ch)]
    if skilled and db_ok:
        def agent_workers():
            from studio.worker import WORKER_APP
            n = db.connect(settings).execute(
                "select count(*) as n from pg_stat_activity where application_name = %s",
                (WORKER_APP + "agent",)).fetchone()["n"]
            if not n:
                raise RuntimeError(f"channel {', '.join(skilled)} uses a skill but no agent worker is running")
            return f"{n} running, for {', '.join(skilled)}"
        check("agent workers", agent_workers)

    def agent_login():
        """A skill render runs `claude -p` with tools inside the agent worker: the Claude bridge
        (your own login on this computer, no tools) can't do that, so it needs a token or a key."""
        from studio.skills import agent_login as has_login
        if has_login(os.environ):
            return "the agent workers have a Claude login"
        raise RuntimeError(f"channel {', '.join(skilled)} uses a skill, but the agent workers have no Claude login")
    if skilled:
        check("agent login", agent_login)

    mods: dict[str, Any] = {}
    if not check("providers import",
                 lambda: mods.setdefault("p", __import__("studio.providers", fromlist=["x"])) and None):
        return finish()
    providers = mods["p"]
    makers = {"storage": providers.make_storage, "llm": providers.make_llm, "tts": providers.make_tts,
              "publish": providers.make_publisher}
    if (settings.get("llm") or {}).get("provider") == "fake" and not providers.fake_llm_allowed():
        warn_check("llm", lambda: ("fake: canned test text, not Claude. Idea chat, topics and scripts "
                                   "won't be real", False), providers.CONNECT_CLAUDE)
        makers.pop("llm")
    for name, make in makers.items():
        def probe(make=make, name=name):
            obj = make(settings)
            if obj is None:
                return "not configured (videos stay in storage; set PUBLISH_PROVIDER to post them)"
            if name == "storage":
                with tempfile.TemporaryDirectory() as tmp:
                    src, back = Path(tmp) / "probe.txt", Path(tmp) / "back.txt"
                    src.write_text("ok")
                    obj.put("doctor/probe.txt", src)
                    obj.get("doctor/probe.txt", back)
                    if back.read_text() != "ok":
                        raise RuntimeError("read back differs")
            if hasattr(obj, "check"):
                return obj.check() or None
            return type(obj).__name__
        check(name, probe)

    def notifiers():
        made = providers.make_notifiers(settings)
        if not made:
            return "not configured (set NOTIFY_PROVIDERS for Telegram or email messages)"
        return "; ".join(n.check() if hasattr(n, "check") else type(n).__name__ for n in made)
    check("notify", notifiers)

    def ffmpeg():
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            raise RuntimeError("ffmpeg/ffprobe not on PATH")
        return shutil.which("ffmpeg")
    check("ffmpeg", ffmpeg)

    if ((settings.get("tts") or {}).get("provider") or "kokoro") == "kokoro":
        warn_check("memory", docker_memory,
                   "Kokoro gets killed mid-line when Docker runs out of memory. Stop stacks you do not "
                   "need (`docker compose ls`, then `docker compose -p NAME stop`) or give Docker more "
                   "memory (Docker Desktop > Settings > Resources)")

    def font():
        from studio.render.fonts import find_font
        return str(find_font())
    check("font", font)
    return finish()


def add_parsers(sub, leaf) -> None:
    leaf(sub, "status", cmd_status, "Stories, jobs, failures, next posts, costs, produced counts vs limits",
         "Needs the database.")
    leaf(sub, "doctor", cmd_doctor, "Check settings, database, channels and every provider",
         "Each check has name, ok, detail and fix.")
