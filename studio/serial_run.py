"""Runs one serial-story job: build the workspace, run the stage's steps, save what changed.

Steps (channel.yaml `stages.<stage>.steps`, or a fan-out part's `steps`):
- {run: agent, prompt: <file in the workspace>, brief: "...", model, effort, tools: [files, web],
   strict: true, session: name | resume: name, reply_json: <path>, reply_text: <path>, timeout_minutes}
- {run: llm, system: <file>, cached: [paths], prompt: <file>, context: [paths], brief: "...", schema: {...},
   model, effort, write: {field: <path>}, reply_json: <path>, edits: <path>}
   one call with no tools: code puts the files in the prompt (`cached` ones in the system prompt, the
   part repeat calls share), the answer's fields are written to files; `edits` makes the answer
   search-and-replace edits on that file instead of a new copy of it
- {run: script, cmd: "...", stdout: <path>, expect: <regex>, allow_fail: true,
   fix: {resume: <session>, brief: "... {output} ..."} | {run: llm, ..., tries: N}}
- {run: voice}                      the units whose voice is missing or older than their script
- any step may have `when: "exists:<path>" | "json:<path>:<key>"` (prefix ! to negate)
A stage may have `on_error: [steps]` (run instead of failing, e.g. skip the hook tournament).
The `episode` stage has `produce`, `qa`, `review` and `finish` instead of steps (run_episode); each of
`produce`, `review`, `fix` and `finish` is one agent step or `{steps: [...]}`.
Templates use {slug} {folder} {root} {unit} {n} {prev_unit} {prev_script} {units} {detail} {round}
and every rule as {rule_<name>}.
"""
from __future__ import annotations

from studio.safe_env import safe_env
import json
import logging
import os
import re
import shutil
import subprocess
import tempfile
import time
import wave
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from studio import serial, workspace
from studio import voices as voicing
from studio.contracts import ProviderError, StageContext
from studio.stages import fill

log = logging.getLogger("studio.serial_run")

TOOLS = {"files": ["Read", "Write", "Edit", "Glob", "Grep", "Bash", "Skill"],
         "read": ["Read", "Glob", "Grep"],
         "web": ["WebSearch", "WebFetch"],
         "none": []}


class StepFailed(Exception):
    pass


class Runtime:
    def __init__(self, ctx: StageContext, ws: Path, root: Path, spec: workspace.Spec,
                 values: dict[str, Any], areas: list[str], kind: str):
        self.ctx, self.ws, self.root, self.spec = ctx, ws, root, spec
        self.values, self.areas, self.kind = values, areas, kind
        self.channel = ctx.channel
        self.agent = ctx.extra.get("agent")
        self.sessions: dict[str, str] = {}
        self.log: list[str] = []
        self.baseline = workspace.snapshot(ws, spec, areas)
        self.saved = 0

    # -- saving --
    def checkpoint(self, note: str = "") -> None:
        changed, deleted = workspace.capture(self.ws, self.spec, self.baseline, self.areas)
        meta: dict[str, Any] = {"job": self.kind, "deleted": deleted, "log": self.log[-40:],
                                "note": note, "json": {}}
        for rel, path in changed.items():
            if path.suffix == ".json" and path.stat().st_size <= serial.JSON_SNAPSHOT_MAX:
                try:
                    meta["json"][rel] = json.loads(path.read_text())
                except ValueError:
                    pass
        self.ctx.save_artifact(f"{self.kind}#{time.time_ns()}", changed, meta)
        self.baseline = workspace.snapshot(self.ws, self.spec, self.areas)
        self.saved += 1

    def say(self, line: str) -> None:
        log.info("%s: %s", self.kind, line)
        self.log.append(line[:2000])


# ---------- building the workspace from the story's artifacts ----------

def _story_files(ctx: StageContext, tmp: Path, keep: list[str] | None) -> list[tuple[str, Path, float]]:
    conn, storage = ctx.conn, ctx.storage
    rows = conn.execute("select kind, key_prefix, files, meta, created_at from artifacts"
                        " where story_id = %s order by created_at", (ctx.story["id"],)).fetchall()
    final: dict[str, tuple[str, float]] = {}
    for row in rows:
        ts = row["created_at"].timestamp()
        for rel in row["files"] or []:
            final[rel] = (row["key_prefix"], ts)
        for rel in (row["meta"] or {}).get("deleted") or []:
            final.pop(rel, None)
    out = []
    for rel, (prefix, ts) in sorted(final.items(), key=lambda kv: kv[1][1]):
        if keep is not None and not any(_match(rel, k) for k in keep):
            continue
        local = tmp / "dl" / rel
        storage.get(prefix + rel, local)
        out.append((rel, local, ts))
    return out


def _match(rel: str, pattern: str) -> bool:
    import fnmatch
    return fnmatch.fnmatch(rel, pattern)


def _values(ctx: StageContext, slug: str, unit: str | None, root: Path, us: list[str]) -> dict[str, Any]:
    ch = ctx.channel
    d = serial.folder(ch, slug)
    v: dict[str, Any] = {"slug": slug, "folder": d, "root": str(root), "units": len(us),
                         "detail": "", "round": 1, "unit": unit or "", "n": "", "prev_unit": "",
                         "prev_script": "none (this is the first episode)"}
    if unit:
        n = us.index(unit) + 1 if unit in us else int(re.sub(r"\D", "", unit) or 1)
        v.update(n=n, unit_dir=f"{d}/{unit}")
        if n > 1:
            prev = serial.unit_name(ch, n - 1)
            v.update(prev_unit=prev, prev_script=f"{d}/{prev}/vo/script.json")
    for k, val in serial.rules(ch).items():
        v[f"rule_{k}"] = val if not isinstance(val, list) else " ".join(map(str, val))
    return v


# ---------- steps ----------

def _model(rt: Runtime, key: str) -> str:
    return (rt.channel.get("models") or {}).get(key, key)


def _tools(names: list[str]) -> list[str]:
    out: list[str] = []
    for n in names:
        out += TOOLS.get(n, [n])
    return list(dict.fromkeys(out))


def _cond(rt: Runtime, when: str | None) -> bool:
    if not when:
        return True
    neg = when.startswith("!")
    kind, _, rest = fill(when.lstrip("!"), rt.values).partition(":")
    if kind == "exists":
        ok = (rt.ws / rest).exists()
    elif kind == "json":
        path, _, key = rest.rpartition(":")
        try:
            data = json.loads((rt.ws / path).read_text())
        except (OSError, ValueError):
            data = {}
        ok = bool((data or {}).get(key))
    else:
        raise ValueError(f"unknown condition {when!r}")
    return ok != neg


def agent_step(rt: Runtime, st: dict[str, Any], extra: dict[str, Any] | None = None):
    if rt.agent is None:
        raise ProviderError("this job needs an agent provider (run it on an agent worker)", retryable=False)
    values = {**rt.values, **(extra or {})}
    brief = fill(st.get("brief", ""), values).strip()
    resume = rt.sessions.get(st["resume"]) if st.get("resume") else None
    if resume:
        prompt = brief
    else:
        prompt = (f"Before doing anything else, read all of `{rt.root}/{fill(st['prompt'], values)}` and "
                  "every file it tells you to read first, then follow it exactly.")
        if st.get("strict"):
            prompt += " Read no other file beyond the ones that brief and this prompt give you."
        prompt += "\n\n" + brief
    system = fill((rt.channel.get("agents") or {}).get("system", ""), values).strip() or None
    tools = _tools(st.get("tools", ["files"]))
    rt.say(f"agent {st.get('prompt') or st.get('resume')} ({st.get('model')}): start")
    res = rt.agent.run(prompt=prompt, cwd=rt.root, model=_model(rt, st.get("model", "sonnet")),
                       effort=st.get("effort", ""), tools=tools,
                       timeout=float(st.get("timeout_minutes", 60)) * 60, resume=resume,
                       system=system, env=rt.ctx.extra.get("agent_env"))
    rt.ctx.add_cost(res)
    name = st.get("session") or st.get("resume") or "last"
    rt.sessions[name] = res.session_id
    rt.sessions["last"] = res.session_id
    rt.say(f"agent {st.get('prompt') or st.get('resume')}: {res.text[-1500:]}")
    if st.get("reply_text"):
        _write(rt, fill(st["reply_text"], values), res.text)
    if st.get("reply_json"):
        try:
            data = serial.extract_json(res.text)
        except ValueError as e:
            raise StepFailed(f"{st.get('prompt')}: {e}") from e
        _write(rt, fill(st["reply_json"], values), json.dumps(data, ensure_ascii=False, indent=1))
    return res


MAX_PROMPT_CHARS = 1_500_000     # about 400k tokens: a context list that grew by mistake fails, not bills


def _ranges(text: str, spec: str) -> str:
    """Lines of `text` by "1-26,2254-2256" (1-based, inclusive)."""
    lines, out = text.splitlines(), []
    for part in str(spec).split(","):
        a, _, b = part.strip().partition("-")
        out += lines[int(a) - 1:int(b or a)]
    return "\n".join(out)


def _inline(rt: Runtime, items: list[Any], values: dict[str, Any]) -> str:
    """The files of `items`, each under its path in a fenced block. An item is a path (globs allowed)
    or {path, lines: "1-26,40-50", title}."""
    parts = []
    for it in items or []:
        it = it if isinstance(it, dict) else {"path": it}
        rel = fill(str(it["path"]), values)
        paths = sorted(rt.ws.glob(rel)) if any(c in rel for c in "*?[") else [rt.ws / rel]
        if not paths or not all(p.is_file() for p in paths):
            raise StepFailed(f"llm step: {rel} is missing")
        for path in paths:
            text = path.read_text()
            if it.get("lines"):
                text = _ranges(text, it["lines"])
            title = fill(it["title"], values) if it.get("title") else path.relative_to(rt.ws).as_posix()
            parts.append(f"# {title}\n```\n{text}\n```")
    return "\n\n".join(parts)


EDITS = {"type": "array", "items": {"type": "object", "additionalProperties": False, "required": ["old", "new"],
                                    "properties": {"old": {"type": "string"}, "new": {"type": "string"}}}}
EDIT_RULE = ("Answer with `edits`: exact search-and-replace pairs on the current {target} shown above. Copy each"
             " `old` exactly from it, a few whole lines with enough context to occur exactly once; `new` is what"
             " replaces it. Change only what is asked.")


def _apply_edits(text: str, edits: list[dict[str, str]]) -> tuple[str, list[str]]:
    bad = []
    for i, ed in enumerate(edits):
        n = text.count(ed["old"])
        if n != 1:
            bad.append(f"edit {i + 1}: `old` occurs {n} times, not once: {ed['old'][:300]!r}")
        else:
            text = text.replace(ed["old"], ed["new"])
    return text, bad


def llm_step(rt: Runtime, st: dict[str, Any], extra: dict[str, Any] | None = None) -> dict[str, Any]:
    """One structured call with no tools, its context read by code (docs/stories.md)."""
    llm = rt.ctx.llm
    if llm is None:
        raise ProviderError("this job needs an LLM provider", retryable=False)
    values = {**rt.values, **(extra or {})}
    system = (rt.ws / fill(st["system"], values)).read_text() if st.get("system") else ""
    cached = _inline(rt, st.get("cached", []), values)
    system = "\n\n".join(x for x in (system.strip(), cached) if x)
    parts = [(rt.ws / fill(st["prompt"], values)).read_text()] if st.get("prompt") else []
    parts.append(_inline(rt, st.get("context", []), values))
    target = fill(st["edits"], values) if st.get("edits") else None
    schema = dict(st.get("schema") or {"type": "object", "properties": {}})
    if target:
        parts.append(f"# The current {target}\n```\n{(rt.ws / target).read_text()}\n```")
        schema = {**schema, "properties": {**(schema.get("properties") or {}), "edits": EDITS},
                  "required": list(dict.fromkeys([*(schema.get("required") or []), "edits"]))}
    parts.append(fill(st.get("brief", ""), values).strip())
    if target:
        parts.append(EDIT_RULE.format(target=target))
    prompt = "\n\n".join(x for x in parts if x)
    if len(system) + len(prompt) > MAX_PROMPT_CHARS:
        raise StepFailed(f"llm step: the prompt is {len(system) + len(prompt)} characters, over {MAX_PROMPT_CHARS}")
    model, effort = _model(rt, st.get("model", "sonnet")), st.get("effort", "medium")
    name = st.get("name") or st.get("prompt") or st.get("reply_json") or "llm"
    rt.say(f"llm {name} ({model}, {effort}): {len(system)} + {len(prompt)} characters")

    def call(p: str) -> dict[str, Any]:
        res = llm.complete_json(system=system or "Reply only with JSON matching the schema.", prompt=p,
                                schema=schema, model=model, effort=effort, workdir=rt.ws.parent)
        if rt.ctx.add_cost:
            rt.ctx.add_cost(res)
        return res.data

    data = call(prompt)
    if target:
        new, bad = _apply_edits((rt.ws / target).read_text(), data.get("edits") or [])
        if bad:                                   # once more; nothing was applied yet
            rt.say(f"llm {name}: {len(bad)} edits did not match; asking once more")
            data = call(prompt + "\n\nYour edits could not be applied (the file is unchanged):\n" + "\n".join(bad)
                        + "\nSend the whole set of edits again, each `old` copied exactly.")
            new, bad = _apply_edits((rt.ws / target).read_text(), data.get("edits") or [])
            if bad:
                raise StepFailed(f"llm {name}: edits still do not match {target}: {bad[0]}")
        _write(rt, target, new)
        rt.say(f"llm {name}: {len(data.get('edits') or [])} edits to {target}")
    for field, rel in (st.get("write") or {}).items():
        val = data.get(field)
        if val in (None, ""):                     # an empty field leaves the file as it is
            continue
        _write(rt, fill(rel, values), val if isinstance(val, str) else json.dumps(val, ensure_ascii=False, indent=1))
    if st.get("reply_json"):
        _write(rt, fill(st["reply_json"], values), json.dumps(data, ensure_ascii=False, indent=1))
    return data


def _write(rt: Runtime, rel: str, text: str) -> None:
    p = rt.ws / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    if p.is_symlink():
        p.unlink()
    p.write_text(text)


def _shell(rt: Runtime, cmd: str, timeout: float) -> tuple[int, str, str]:
    env = safe_env({f"STUDIO_{k.upper()}": str(v) for k, v in rt.values.items()})
    p = subprocess.run(["bash", "-c", cmd], cwd=str(rt.root), capture_output=True, text=True,
                       timeout=timeout, env=env)
    return p.returncode, p.stdout, p.stderr


def script_step(rt: Runtime, st: dict[str, Any]) -> str:
    cmd = fill(st["cmd"], rt.values)
    timeout = float(st.get("timeout_minutes", 30)) * 60

    def attempt() -> tuple[bool, str]:
        code, out, err = _shell(rt, cmd, timeout)
        if st.get("stdout"):
            _write(rt, fill(st["stdout"], rt.values), out)
        text = (out + ("\n" + err if err.strip() else "")).strip()
        ok = code == 0 and (not st.get("expect") or re.search(st["expect"], text) is not None)
        rt.say(f"script `{cmd}` -> {'ok' if ok else 'FAILED'} (exit {code}): {text[-1200:]}")
        return ok, text

    ok, text = attempt()
    fix = st.get("fix")
    if fix and fix.get("run") == "llm":           # a prepared call fixes it, up to `tries` times
        for _ in range(int(fix.get("tries", 1))):
            if ok:
                break
            llm_step(rt, fix, {"output": text[-4000:]})
            ok, text = attempt()
    elif not ok and fix and rt.sessions.get(fix["resume"]):
        agent_step(rt, {"resume": fix["resume"], "brief": fix["brief"], "model": fix.get("model", "opus"),
                        "tools": fix.get("tools", ["files"]), "effort": fix.get("effort", "")},
                   {"output": text[-4000:]})
        ok, text = attempt()
    if not ok and not st.get("allow_fail"):
        raise StepFailed(f"`{cmd}` failed: {text[-500:]}")
    return text


def run_steps(rt: Runtime, steps: list[dict[str, Any]]) -> None:
    for st in steps:
        if not _cond(rt, st.get("when")):
            continue
        kind = st.get("run")
        if kind == "agent":
            agent_step(rt, st)
        elif kind == "llm":
            llm_step(rt, st)
        elif kind == "script":
            script_step(rt, st)
        elif kind == "voice":
            voice_units(rt, st)
        else:
            raise ValueError(f"unknown step run: {kind!r}")
        if st.get("checkpoint"):
            rt.checkpoint(f"after {st.get('prompt') or st.get('cmd') or kind}")


# ---------- voice: line by line, Discovery's timing.json shape ----------

def _wav_seconds(path: Path) -> float:
    with wave.open(str(path)) as w:
        return w.getnframes() / float(w.getframerate())


def _norm(w: str) -> str:
    return re.sub(r"[^a-z0-9]", "", w.lower())


def _word_times(text: str, words: list[dict[str, Any]], start: float, end: float, offset: float):
    """Times for text.split() tokens: Kokoro's own word times where they align, else by letters."""
    toks = text.split()
    total = sum(len(t) for t in toks) or 1
    acc, spread = 0, []
    for t in toks:
        spread.append(round(start + (end - start) * acc / total, 3))
        acc += len(t)
    sm = SequenceMatcher(a=[_norm(t) for t in toks], b=[_norm(w["word"]) for w in words], autojunk=False)
    times = list(spread)
    for b in sm.get_matching_blocks():
        for q in range(b.size):
            ts = round(float(words[b.b + q]["start"]) + offset, 3)
            if start - 0.3 <= ts <= end + 0.3:
                times[b.a + q] = ts
    return [{"w": t, "t": times[i]} for i, t in enumerate(toks)]


def voice_unit(rt: Runtime, unit_dir: str) -> float:
    """vo/script.json -> vo/full.mp3, vo/lines/lNN.mp3 and timing.json (like Discovery's kokoro_tts.py:
    each line on its own, trimmed to its words, joined with a gap)."""
    cfg = rt.channel.get("voice") or {}
    narrator, speed, gap = cfg.get("name", "am_michael"), float(cfg.get("speed", 1.0)), float(cfg.get("gap", 0.12))
    ud = rt.ws / unit_dir
    script = json.loads((ud / "vo/script.json").read_text())
    lines = [{"id": x.get("id", i + 1), "text": (x.get("vo") or x.get("text") or "").strip(),
              "voice": x.get("voice"), "speed": x.get("speed"), "gap": x.get("gap")}
             for i, x in enumerate(script.get("lines", []))]
    (ud / "vo/lines").mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="voice-", dir=rt.ws.parent))
    parts, t, out_lines = [], 0.0, []
    for i, L in enumerate(lines):
        mp3 = tmp / f"raw{i:02d}.mp3"
        words = voicing.tts_for(rt.ctx.tts, rt.channel).synthesize(text=L["text"], voice=L["voice"] or narrator,
                                      speed=float(L["speed"] or speed), out_path=mp3)
        a = max(0.0, float(words[0]["start"]) - 0.02) if words else 0.0
        b = float(words[-1]["end"]) + 0.06 if words else None
        wav = tmp / f"l{i:02d}.wav"
        cmd = ["ffmpeg", "-y", "-loglevel", "error", "-i", str(mp3), "-ss", f"{a:.3f}"]
        if b:
            cmd += ["-to", f"{b:.3f}"]
        subprocess.run(cmd + ["-ac", "1", "-ar", "24000", "-c:a", "pcm_s16le", str(wav)], check=True)
        dur = _wav_seconds(wav)
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(wav), "-b:a", "192k",
                        str(ud / f"vo/lines/l{i + 1:02d}.mp3")], check=True)
        start, end = round(t, 3), round(t + dur, 3)
        out_lines.append({"id": L["id"], "text": L["text"], "start": start, "end": end,
                          "words": _word_times(L["text"], words, start, end, t - a)})
        parts.append(wav)
        t += dur
        if i < len(lines) - 1:
            g = float(L["gap"]) if L["gap"] is not None else gap
            sil = tmp / f"g{i:02d}.wav"
            subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                            "anullsrc=r=24000:cl=mono", "-t", f"{g:.3f}", "-c:a", "pcm_s16le", str(sil)],
                           check=True)
            parts.append(sil)
            t += _wav_seconds(sil)
    full = tmp / "full.wav"
    with wave.open(str(full), "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(24000)
        for p in parts:
            with wave.open(str(p)) as r:
                w.writeframes(r.readframes(r.getnframes()))
    duration = round(_wav_seconds(full), 3)
    if rt.ctx.add_cost:     # the characters sent to the voice provider (docs/costs.md)
        from studio import ledger
        rt.ctx.add_cost(ledger.tts_usage(rt.ctx.settings, sum(len(L["text"]) for L in lines)))
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(full), "-b:a", "192k",
                    str(ud / "vo/full.mp3")], check=True)
    (ud / "timing.json").write_text(json.dumps(
        {"voice": narrator, "speed": speed, "duration": duration, "lines": out_lines},
        ensure_ascii=False, indent=1))
    shutil.rmtree(tmp, ignore_errors=True)
    return duration


def voice_units(rt: Runtime, st: dict[str, Any]) -> None:
    d = rt.values["folder"]
    view = serial.FileView.from_dir(rt.ws, [d])
    for u in serial.units(view, rt.channel, rt.values["slug"]):
        t, s = f"{d}/{u}/timing.json", f"{d}/{u}/vo/script.json"
        if view.exists(t) and view.mt(t) >= view.mt(s):
            continue
        rt.say(f"voice {u}: {voice_unit(rt, f'{d}/{u}'):.1f} s")


# ---------- the episode: one unit end to end ----------

def _phase(rt: Runtime, c: dict[str, Any], session: str, extra: dict[str, Any] | None = None) -> None:
    """One episode phase: a list of steps (`{steps: [...]}`) or one agent step."""
    if "steps" not in c:
        agent_step(rt, {**c, "session": session}, extra)
        return
    saved = dict(rt.values)
    rt.values.update(extra or {})
    try:
        run_steps(rt, c["steps"])
    finally:
        rt.values.clear()
        rt.values.update(saved)


def run_episode(rt: Runtime, conf: dict[str, Any]) -> None:
    ud = rt.values["unit_dir"]

    def view() -> serial.FileView:
        return serial.FileView.from_dir(rt.ws, [ud])

    def produced() -> bool:
        v = view()
        return v.exists(f"{ud}/out/final.mp4") and serial.qa_ok(v, ud)

    step = serial.episode_step(view(), rt.channel, ud)
    rt.say(f"episode {rt.values['unit']} from {step or 'done'}")
    if step == "produce":
        _phase(rt, conf["produce"], "animator")
        if not produced() and "steps" not in conf["produce"] and conf["produce"].get("resend", 1):
            agent_step(rt, {"resume": "animator", "brief": conf["produce"].get(
                "resend_brief", "`out/final.mp4` with `qa.json` block 0 is still missing. Finish the job.")})
        rt.checkpoint("produce")
        if not produced():
            raise ProviderError(f"{rt.values['unit']}: no final.mp4 with qa block 0 after produce")
        step = serial.episode_step(view(), rt.channel, ud)
    rounds = int(conf.get("review", {}).get("rounds", 2))
    while step.startswith("review"):
        r = int(step.split()[-1])
        rt.values["round"] = r
        if conf.get("qa"):
            script_step(rt, {"cmd": conf["qa"]["cmd"], "allow_fail": True})
        _phase(rt, conf["review"], f"director-qa-{r}")
        rt.checkpoint(f"review round {r}")
        review = json.loads((rt.ws / ud / "review.json").read_text()) if (rt.ws / ud / "review.json").exists() else {}
        if review.get("verdict") != "CLEAN" and r < rounds:
            left = json.dumps(review.get("left", []), ensure_ascii=False)
            fix = conf.get("fix") or {}
            if "steps" in fix:
                _phase(rt, fix, "fix", {"left": left})
            elif rt.sessions.get("animator"):
                agent_step(rt, {"resume": "animator", "brief": fix.get("brief", "Fix these: {left}")}, {"left": left})
            else:
                agent_step(rt, {**conf["produce"], "brief": conf["produce"].get("brief", "") + "\n\n"
                                + fix.get("brief", "Fix these: {left}"), "session": "animator"}, {"left": left})
            rt.checkpoint(f"fix after review round {r}")
        elif review.get("verdict") != "CLEAN":
            rt.say(f"ALARM review-{rt.values['slug']}-{rt.values['unit']}: still BLOCKED after round {r}: "
                   f"{json.dumps(review.get('left', []), ensure_ascii=False)[:600]}")
        if not produced():
            raise ProviderError(f"{rt.values['unit']}: qa block after the fix")
        step = serial.episode_step(view(), rt.channel, ud)
        if step == f"review round {r}":      # the agent did not write review.json
            raise ProviderError(f"{rt.values['unit']}: director QA wrote no review.json for round {r}")
    if step == "finish":
        _phase(rt, conf["finish"], "finisher")
        rt.checkpoint("finish")
        missing = [f for f in serial.rules(rt.channel)["finished"] if not (rt.ws / ud / f).exists()]
        if missing:
            raise ProviderError(f"{rt.values['unit']}: finish left out {', '.join(missing)}")


# ---------- entry point ----------

def run_job(ctx: StageContext) -> None:
    job = ctx.extra["job"]
    name = job["stage"]
    stage, part, unit = serial.parse_job(name)
    ch, slug = ctx.channel, ctx.story["topic"]
    conf = serial.stage_conf(ch, stage) or {}
    part_conf = next((p for p in conf.get("parts", []) if p["part"] == part), None) if part else None
    d = serial.folder(ch, slug)
    tmp = ctx.workdir
    ws = tmp / "ws"

    # the units as the story stands now (cheap: from the DB view)
    view = serial.load_view(ctx.conn, ctx.story["id"])
    us = serial.units(view, ch, slug)
    probe = _values(ctx, slug, unit, ws, us)
    minimal = bool(part_conf and part_conf.get("files"))
    spec = workspace.Spec.from_channel(ch, probe)
    keep = [fill(f, probe) for f in part_conf["files"]] if minimal else None
    if stage == "voice":                      # the voice needs only the story's own files
        minimal, keep = True, [f"{d}/*"]
    workspace.build(ws, spec, _story_files(ctx, tmp, keep), minimal=minimal,
                    source_files=keep if minimal else None)
    root = ws
    if not minimal and spec.alias and (ctx.settings.get("agent") or {}).get("aliases"):
        workspace.link_aliases(ws, spec)
        root = Path(spec.alias)
    values = _values(ctx, slug, unit, root, us)
    areas = [d] if minimal else spec.writable or [d]
    (ws / d).mkdir(parents=True, exist_ok=True)
    rt = Runtime(ctx, ws, root, spec, values, areas, name)

    if not part and stage != "episode":
        s, detail = serial.next_stage(serial.FileView.from_dir(ws, [d] + spec.writable), ch, slug)
        values["detail"] = detail
        if s != stage and not conf.get("parts"):
            rt.say(f"stale job: the story now needs {s}, not {stage}")
            return
    try:
        if part_conf:
            run_steps(rt, part_conf.get("steps", []))
        elif stage == "episode":
            run_episode(rt, conf)
        else:
            run_steps(rt, conf.get("steps", []))
    except (StepFailed, ProviderError, ValueError, subprocess.SubprocessError) as e:
        if not conf.get("on_error") or isinstance(e, ProviderError) and not e.retryable:
            raise
        rt.say(f"{stage} failed ({e}); running on_error")
        run_steps(rt, conf["on_error"])
    rt.checkpoint("done")
