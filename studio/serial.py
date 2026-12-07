"""The serial-story planner: one story = a folder of files, told as several episodes (units).

A channel opts in with `planner: serial` (see docs/stories.md). Its stages read and write files in
a per-job workspace (studio/workspace.py); each job saves the files it changed as a new artifact
row, so a story's state is the overlay of its artifacts, oldest first (`FileView`). The planner
looks only at that view: which files exist, how new they are (artifact time = mtime) and the
small JSON files' content. The order and the gate rules are the ones the Discovery autopilot
uses (sd.py next_stage), with the numbers read from the channel's `rules:`.

Stages: research, outline, scripts, gate (fan-out parts + merge), fix, rescue, hooks, voice,
trim, direct, preprod, episode (one unit end to end: produce, review rounds, finish). A stage
the channel leaves out of `stages:` is skipped.
"""
from __future__ import annotations

import fnmatch
import json
import logging
import re
from datetime import datetime
from pathlib import Path
from typing import Any

log = logging.getLogger("studio.serial")

ORDER = ("research", "outline", "scripts", "gate", "fix", "rescue", "hooks", "voice", "trim",
         "direct", "preprod", "episode")
JSON_SNAPSHOT_MAX = 256 * 1024     # JSON files up to this size are kept in artifact meta for planning


# ---------- the story as files ----------

class FileView:
    """path -> (mtime as epoch seconds, parsed JSON or None). Built from artifact rows or a folder."""

    def __init__(self) -> None:
        self.files: dict[str, tuple[float, Any]] = {}
        self.kinds: dict[str, float] = {}       # job name -> latest artifact time

    @classmethod
    def from_rows(cls, rows: list[dict[str, Any]]) -> "FileView":
        v = cls()
        for row in sorted(rows, key=lambda r: r["created_at"]):
            ts = row["created_at"].timestamp() if isinstance(row["created_at"], datetime) \
                else float(row["created_at"])
            meta = row.get("meta") or {}
            snap = meta.get("json") or {}
            for rel in row.get("files") or []:
                v.files[rel] = (ts, snap.get(rel))
            for rel in meta.get("deleted") or []:
                v.files.pop(rel, None)
            job = str(row["kind"]).split("#")[0]
            v.kinds[job] = max(v.kinds.get(job, 0.0), ts)
        return v

    @classmethod
    def from_dir(cls, root: Path, areas: list[str]) -> "FileView":
        v = cls()
        for area in areas:
            base = root / area
            if not base.is_dir():
                continue
            for p in base.rglob("*"):
                if p.is_file():
                    rel = p.relative_to(root).as_posix()
                    data = None
                    if p.suffix == ".json" and p.stat().st_size <= JSON_SNAPSHOT_MAX:
                        try:
                            data = json.loads(p.read_text())
                        except (ValueError, OSError):
                            data = None
                    v.files[rel] = (p.stat().st_mtime, data)
        return v

    def exists(self, rel: str) -> bool:
        return rel in self.files

    def mt(self, rel: str) -> float:
        return self.files[rel][0] if rel in self.files else 0.0

    def json(self, rel: str, default: Any = None) -> Any:
        if rel not in self.files or self.files[rel][1] is None:
            return default
        return self.files[rel][1]

    def glob(self, pattern: str) -> list[str]:
        return [p for p in self.files if fnmatch.fnmatch(p, pattern)]


# ---------- channel config helpers ----------

def rules(channel: dict[str, Any]) -> dict[str, Any]:
    r = {"max_seconds": 60.0, "tail": 0.7, "gate_rounds": 3, "gate_rounds_hard": 5,
         "units_default": 4, "finished": ["out/final.mp4"]}
    r.update(channel.get("rules") or {})
    return r


def folder(channel: dict[str, Any], slug: str) -> str:
    return (channel.get("story") or {}).get("folder", "stories/{slug}").replace("{slug}", slug)


def unit_name(channel: dict[str, Any], n: int) -> str:
    return (channel.get("story") or {}).get("unit", "ep{n:02d}").format(n=n)


def units(view: FileView, channel: dict[str, Any], slug: str) -> list[str]:
    d = folder(channel, slug)
    story = view.json(f"{d}/{(channel.get('story') or {}).get('ledger', 'story.json')}", {}) or {}
    n = len(story.get("episodes") or []) or int(rules(channel)["units_default"])
    return [unit_name(channel, i) for i in range(1, n + 1)]


def stage_conf(channel: dict[str, Any], stage: str) -> dict[str, Any] | None:
    return (channel.get("stages") or {}).get(stage)


def validate(channel: dict[str, Any], where: str) -> None:
    stages = channel.get("stages")
    if not isinstance(stages, dict) or not stages:
        raise ValueError(f"{where}: a serial channel needs a `stages:` mapping")
    for name, conf in stages.items():
        if name not in ORDER:
            raise ValueError(f"{where}: unknown stage {name!r}; known: {', '.join(ORDER)}")
        if (conf or {}).get("role") not in ("llm", "tts", "render", "agent"):
            raise ValueError(f"{where}: stages.{name}.role must be agent, llm, tts or render")


# ---------- the planner ----------

def qa_ok(view: FileView, unit_dir: str) -> bool:
    return (view.json(f"{unit_dir}/qa.json") or {}).get("block", 1) == 0


def episode_step(view: FileView, channel: dict[str, Any], unit_dir: str) -> str:
    """'produce', 'review round N', 'finish' or '' (done). sd.py episode_step."""
    if not (view.exists(f"{unit_dir}/out/final.mp4") and qa_ok(view, unit_dir)):
        return "produce"
    review = view.json(f"{unit_dir}/review.json") or {}
    rounds = int((stage_conf(channel, "episode") or {}).get("review", {}).get("rounds", 2))
    if review.get("verdict") != "CLEAN" and int(review.get("round", 0)) < rounds:
        return f"review round {int(review.get('round', 0)) + 1}"
    if not all(view.exists(f"{unit_dir}/{f}") for f in rules(channel)["finished"]):
        return "finish"
    return ""


def next_stage(view: FileView, channel: dict[str, Any], slug: str) -> tuple[str, str]:
    """(stage | 'done' | 'blocked', detail). The order of sd.py next_stage."""
    R, d, has = rules(channel), folder(channel, slug), (lambda s: stage_conf(channel, s) is not None)
    if view.exists(f"{d}/schedule.json"):
        return "done", "scheduled"
    if has("research") and not view.exists(f"{d}/research.md"):
        return "research", ""
    if has("outline") and not view.exists(f"{d}/story.json"):
        return "outline", ""
    us = units(view, channel, slug)
    scripts = [f"{d}/{u}/vo/script.json" for u in us]
    if not all(view.exists(p) for p in scripts):
        return "scripts", ""
    if has("gate"):
        g = f"{d}/gate.json"
        if not view.exists(g) or view.mt(g) < max(view.mt(p) for p in scripts):
            return "gate", ""
        gj = view.json(g, {}) or {}
        if not gj.get("pass"):
            r = int(gj.get("rounds", 1))
            hard = [b for b in gj.get("blocks", []) if b.get("from", "cold") != "cold"]
            if r >= int(R["gate_rounds"]) and not hard:
                pass                                    # soft pass: only clarity blocks are left
            elif r >= int(R["gate_rounds_hard"]):
                if has("rescue") and not view.exists(f"{d}/gate.rescue.json"):
                    return "rescue", f"{len(hard)} fact/continuity blocks left after {r} rounds"
                return "blocked", (f"copy gate: {len(hard)} fact/continuity blocks left after {r}"
                                   " rounds and a rescue round, needs the owner")
            else:
                return "fix", f"round {r}"
    if has("hooks") and not (view.json(f"{d}/hooks.json") or {}).get("done"):
        return "hooks", ""
    need = [u for u in us if not view.exists(f"{d}/{u}/timing.json")
            or view.mt(f"{d}/{u}/timing.json") < view.mt(f"{d}/{u}/vo/script.json")]
    if need:
        return "voice", " ".join(need)
    if has("trim"):
        too_long = [u for u in us if float((view.json(f"{d}/{u}/timing.json") or {}).get("duration", 99))
                    + float(R["tail"]) > float(R["max_seconds"])]
        if too_long:
            return "trim", " ".join(too_long)
    if has("direct") and (not view.exists(f"{d}/look.json") or any(
            not view.exists(f"{d}/{u}/shots.json")
            or view.mt(f"{d}/{u}/shots.json") < view.mt(f"{d}/{u}/timing.json") for u in us)):
        return "direct", ""
    if has("preprod"):
        if not view.exists(f"{d}/locked.json"):
            return "preprod", ""
        missing = [n for n in (view.json(f"{d}/locked.json") or {}).get("props", [])
                   if not view.exists(f"{d}/props/{n}.png")]
        if missing:
            return "blocked", "props missing: " + ", ".join(missing)
    if has("episode"):
        for u in us:
            step = episode_step(view, channel, f"{d}/{u}")
            if step:
                return "episode", f"{u} from {step}"
    return "done", "every episode finished"


def part_jobs(view: FileView, channel: dict[str, Any], slug: str, stage: str) -> list[str]:
    """Fan-out: the part jobs of `stage` that are missing or older than the scripts they read."""
    conf = stage_conf(channel, stage) or {}
    d = folder(channel, slug)
    us = units(view, channel, slug)
    newest_input = max([view.mt(p) for p in view.glob(f"{d}/*/vo/script.json")] or [0.0])
    jobs = []
    for part in conf.get("parts") or []:
        names = [f"{stage}.{part['part']}@{u}" for u in us] if part.get("per") == "unit" \
            else [f"{stage}.{part['part']}"]
        jobs += [n for n in names if view.kinds.get(n, 0.0) <= newest_input]
    return jobs


def plan(view: FileView, channel: dict[str, Any], slug: str) -> tuple[str, str, list[tuple[str, str]]]:
    """(stage, detail, jobs to queue as (job name, role)). jobs is empty for done/blocked."""
    stage, detail = next_stage(view, channel, slug)
    if stage in ("done", "blocked"):
        return stage, detail, []
    role = stage_conf(channel, stage)["role"]
    if stage_conf(channel, stage).get("parts"):
        parts = part_jobs(view, channel, slug, stage)
        if parts:
            return stage, f"{len(parts)} part(s)", [(p, role) for p in parts]
        return stage, "merge", [(stage, role)]
    if stage == "episode":
        unit = detail.split()[0]
        return stage, detail, [(f"episode@{unit}", role)]
    return stage, detail, [(stage, role)]


def parse_job(name: str) -> tuple[str, str | None, str | None]:
    """'gate.cold@ep02' -> ('gate', 'cold', 'ep02'); 'episode@ep01' -> ('episode', None, 'ep01')."""
    base, _, unit = name.partition("@")
    stage, _, part = base.partition(".")
    return stage, (part or None), (unit or None)


# ---------- DB side ----------

def load_view(conn, story_id: int) -> FileView:
    rows = conn.execute("select kind, files, meta, created_at from artifacts where story_id = %s",
                        (story_id,)).fetchall()
    return FileView.from_rows(rows)


def advance(conn, story: dict[str, Any], channel: dict[str, Any], settings: dict[str, Any] | None) -> str:
    from studio import pipeline, queue
    stage, detail, jobs = plan(load_view(conn, story["id"]), channel, story["topic"])
    if not jobs:
        status = "done" if stage == "done" else "parked"
        conn.execute("update stories set status = %s, stage = %s, note = %s, updated_at = now()"
                     " where id = %s", (status, stage, detail, story["id"]))
        log.info("story %s: %s (%s)", story["id"], stage, detail)
        return status
    run_after, why = None, None
    if any(role in ("llm", "agent") for _, role in jobs):
        why = pipeline.over_budget(conn, settings, channel)
        if why:
            run_after = pipeline.hold_until(conn, settings)
    conn.execute("update stories set stage = %s, note = %s, updated_at = now() where id = %s",
                 (stage, detail, story["id"]))
    for name, role in jobs:
        job_id = queue.enqueue(conn, story["id"], name, role, run_after=run_after)
        if why and role in ("llm", "agent"):
            pipeline.hold(conn, job_id, why)
    return stage


# ---------- small helpers shared with the runner ----------

def extract_json(text: str) -> Any:
    """The first JSON object or array in an agent's reply (fenced or bare)."""
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    candidates = [m.group(1)] if m else []
    starts = [i for i in (text.find("{"), text.find("[")) if i >= 0]
    if starts:
        i = min(starts)
        j = max(text.rfind("}"), text.rfind("]"))
        candidates.append(text[i:j + 1])
    for c in candidates:
        try:
            return json.loads(c)
        except ValueError:
            continue
    raise ValueError("no JSON in the agent's reply")
