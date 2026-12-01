"""The serial-story planner, its workspaces and a full story with a scripted agent.

Planner and workspace tests need nothing; the end-to-end test needs TEST_DATABASE_URL and ffmpeg.
"""
import json
import os
import re
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from studio import serial, workspace

URL = os.environ.get("TEST_DATABASE_URL")
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)

CHANNEL = {
    "slug": "disc", "story": {"folder": "seasons/{slug}", "unit": "ep{n:02d}"},
    "rules": {"units_default": 2, "max_seconds": 60, "tail": 0.7, "gate_rounds": 3, "gate_rounds_hard": 5,
              "finished": ["out/final.mp4", "post.txt"]},
    "stages": {s: {"role": "agent"} for s in ("research", "outline", "scripts", "fix", "rescue", "hooks",
                                              "trim", "direct", "preprod", "episode")}
    | {"voice": {"role": "tts"},
       "gate": {"role": "agent", "parts": [{"part": "fact"}, {"part": "cold", "per": "unit"}]}},
}


def view(*rows):
    """rows: (minutes after T0, {path: json or None}, [deleted])"""
    out = []
    for i, (minute, files, *deleted) in enumerate(rows):
        out.append({"kind": f"k{i}#1", "files": list(files), "created_at": T0 + timedelta(minutes=minute),
                    "meta": {"json": {k: v for k, v in files.items() if v is not None},
                             "deleted": deleted[0] if deleted else []}})
    return serial.FileView.from_rows(out)


D = "seasons/s"
SCRIPTS = {f"{D}/ep01/vo/script.json": {"lines": []}, f"{D}/ep02/vo/script.json": {"lines": []}}
BASE = {f"{D}/research.md": None, f"{D}/story.json": {"episodes": [{}, {}]}}


def test_planner_walks_the_copy_stages():
    assert serial.next_stage(view(), CHANNEL, "s")[0] == "research"
    assert serial.next_stage(view((1, {f"{D}/research.md": None})), CHANNEL, "s")[0] == "outline"
    assert serial.next_stage(view((1, BASE)), CHANNEL, "s")[0] == "scripts"
    assert serial.next_stage(view((1, BASE), (2, SCRIPTS)), CHANNEL, "s")[0] == "gate"


def test_gate_rounds_fix_soft_pass_rescue_and_blocked():
    def gate(rounds, blocks, extra=None):
        return view((1, BASE), (2, SCRIPTS), (3, {f"{D}/gate.json": {"pass": False, "rounds": rounds,
                                                                     "blocks": blocks}} | (extra or {})))
    cold, fact = [{"from": "cold"}], [{"from": "fact"}]
    assert serial.next_stage(gate(1, cold), CHANNEL, "s")[0] == "fix"
    assert serial.next_stage(gate(3, cold), CHANNEL, "s")[0] == "hooks"        # soft pass
    assert serial.next_stage(gate(3, fact), CHANNEL, "s")[0] == "fix"
    assert serial.next_stage(gate(5, fact), CHANNEL, "s")[0] == "rescue"
    stage, detail = serial.next_stage(gate(5, fact, {f"{D}/gate.rescue.json": {}}), CHANNEL, "s")
    assert stage == "blocked" and "rescue" in detail
    # a fix makes the scripts newer than gate.json: the gate runs again
    v = view((1, BASE), (2, SCRIPTS), (3, {f"{D}/gate.json": {"pass": False, "rounds": 1}}), (4, SCRIPTS))
    assert serial.next_stage(v, CHANNEL, "s")[0] == "gate"


def test_fan_out_parts_then_merge():
    v = view((1, BASE), (2, SCRIPTS))
    stage, _, jobs = serial.plan(v, CHANNEL, "s")
    assert stage == "gate" and [j for j, _ in jobs] == ["gate.fact", "gate.cold@ep01", "gate.cold@ep02"]
    rows = [{"kind": k + "#1", "files": [], "meta": {}, "created_at": T0 + timedelta(minutes=5)}
            for k in ("gate.fact", "gate.cold@ep01", "gate.cold@ep02")]
    v2 = serial.FileView.from_rows(rows + [{"kind": "x#1", "files": list(BASE | SCRIPTS), "created_at": T0,
                                            "meta": {"json": {f"{D}/story.json": {"episodes": [{}, {}]}}}}])
    assert serial.plan(v2, CHANNEL, "s")[2] == [("gate", "agent")]
    assert serial.parse_job("gate.cold@ep02") == ("gate", "cold", "ep02")


def test_voice_trim_and_episode_steps():
    passed = {f"{D}/gate.json": {"pass": True, "rounds": 1}, f"{D}/hooks.json": {"done": True}}
    v = view((1, BASE), (2, SCRIPTS), (3, passed))
    assert serial.next_stage(v, CHANNEL, "s") == ("voice", "ep01 ep02")
    timing = {f"{D}/ep01/timing.json": {"duration": 61}, f"{D}/ep02/timing.json": {"duration": 40}}
    assert serial.next_stage(view((1, BASE), (2, SCRIPTS), (3, passed), (4, timing)), CHANNEL, "s") == ("trim", "ep01")
    timing[f"{D}/ep01/timing.json"] = {"duration": 50}
    shots = {f"{D}/look.json": {}, f"{D}/ep01/shots.json": {}, f"{D}/ep02/shots.json": {},
             f"{D}/locked.json": {"props": []}}
    v = view((1, BASE), (2, SCRIPTS), (3, passed), (4, timing), (5, shots))
    assert serial.plan(v, CHANNEL, "s")[2] == [("episode@ep01", "agent")]
    ep1 = {f"{D}/ep01/out/final.mp4": None, f"{D}/ep01/qa.json": {"block": 0},
           f"{D}/ep01/review.json": {"verdict": "BLOCKED", "round": 1}}
    v = view((1, BASE), (2, SCRIPTS), (3, passed), (4, timing), (5, shots), (6, ep1))
    assert serial.next_stage(v, CHANNEL, "s") == ("episode", "ep01 from review round 2")
    ep1 |= {f"{D}/ep01/review.json": {"verdict": "CLEAN", "round": 2}, f"{D}/ep01/post.txt": None}
    v = view((1, BASE), (2, SCRIPTS), (3, passed), (4, timing), (5, shots), (6, ep1))
    assert serial.next_stage(v, CHANNEL, "s") == ("episode", "ep02 from produce")


def test_missing_props_block_the_story():
    passed = {f"{D}/gate.json": {"pass": True}, f"{D}/hooks.json": {"done": True},
              f"{D}/ep01/timing.json": {"duration": 50}, f"{D}/ep02/timing.json": {"duration": 50},
              f"{D}/look.json": {}, f"{D}/ep01/shots.json": {}, f"{D}/ep02/shots.json": {},
              f"{D}/locked.json": {"props": ["map"]}}
    assert serial.next_stage(view((1, BASE), (2, SCRIPTS), (3, passed)), CHANNEL, "s") == ("blocked", "props missing: map")


def test_workspace_links_copies_and_captures(tmp_path):
    src = tmp_path / "src"
    (src / "engine/cast/parts").mkdir(parents=True)
    (src / "engine/cast/parts/cast.js").write_text("old")
    (src / "engine/renderer.js").write_text("r")
    (src / "tools").mkdir()
    (src / "tools/lint.py").write_text("print(1)")
    (src / "seasons/ref").mkdir(parents=True)
    (src / "seasons/ref/a.txt").write_text("ref")
    spec = workspace.Spec(source=src, copy=["tools/lint.py"], writable=["seasons/s", "engine/cast/parts"])
    story = tmp_path / "story.json"
    story.write_text("{}")
    ws = tmp_path / "ws"
    workspace.build(ws, spec, [("seasons/s/story.json", story, 1_700_000_000.0)])
    assert (ws / "engine/renderer.js").is_symlink() and not (ws / "engine").is_symlink()
    assert (ws / "seasons/ref").is_symlink() and (ws / "seasons/s/story.json").stat().st_mtime == 1_700_000_000.0
    assert not (ws / "tools/lint.py").is_symlink() and not (ws / "engine/cast/parts/cast.js").is_symlink()
    before = workspace.snapshot(ws, spec)
    (ws / "engine/cast/parts/cast.js").write_text("new member")
    (ws / "seasons/s/ep01").mkdir()
    (ws / "seasons/s/ep01/x.json").write_text("{}")
    (ws / "seasons/s/story.json").unlink()
    changed, deleted = workspace.capture(ws, spec, before)
    assert set(changed) == {"engine/cast/parts/cast.js", "seasons/s/ep01/x.json"}
    assert deleted == ["seasons/s/story.json"] and (src / "engine/cast/parts/cast.js").read_text() == "old"


def test_minimal_workspace_has_only_its_files(tmp_path):
    src = tmp_path / "src"
    (src / "prompts").mkdir(parents=True)
    (src / "prompts/cold.md").write_text("p")
    (src / "secret.md").write_text("no")
    f = tmp_path / "s.json"
    f.write_text("{}")
    ws = tmp_path / "ws"
    workspace.build(ws, workspace.Spec(source=src), [("seasons/s/ep02/vo/script.json", f, 1.0)],
                    minimal=True, source_files=["prompts/cold.md"])
    assert sorted(p.relative_to(ws).as_posix() for p in ws.rglob("*") if p.is_file()) == \
        ["prompts/cold.md", "seasons/s/ep02/vo/script.json"]


def test_extract_json():
    assert serial.extract_json('Here:\n```json\n{"a": 1}\n```') == {"a": 1}
    assert serial.extract_json('done {"blocks": []} ok') == {"blocks": []}


# ---------- a whole story with a scripted agent ----------

MERGE = r'''
import json, sys
from pathlib import Path
d = Path("seasons") / sys.argv[1]
parts = [json.loads(p.read_text()) for p in sorted((d / "gate.parts").glob("*.json"))]
prev = json.loads((d / "gate.json").read_text()) if (d / "gate.json").exists() else {}
blocks = [dict(b, **{"from": "fact"}) for p in parts for b in p.get("blocks", [])]
(d / "gate.json").write_text(json.dumps({"pass": not blocks, "rounds": prev.get("rounds", 0) + 1, "blocks": blocks}))
print("merged", len(blocks))
'''


def _act(calls: dict):
    def act(prompt: str, cwd: Path, resume):
        m = re.search(r"prompts/([a-z-]+)\.md", prompt)
        who = m.group(1) if m else "resume"
        calls[who] = calls.get(who, 0) + 1
        d = cwd / "seasons/s"
        unit = re.search(r"(ep\d\d)", prompt)
        if who == "writer" and "Mode: outline" in prompt:
            (d / "story.json").write_text(json.dumps({"episodes": [{}, {}]}))
        elif who == "writer" and "Mode: scripts" in prompt:
            for u in ("ep01", "ep02"):
                (d / u / "vo").mkdir(parents=True, exist_ok=True)
                (d / u / "vo/script.json").write_text(json.dumps(
                    {"lines": [{"id": 1, "vo": "Rock thunders down."}, {"id": 2, "vo": "Follow, to see what happens next."}]}))
        elif who == "writer" and "Mode: fix" in prompt:
            s = d / "ep01/vo/script.json"
            s.write_text(s.read_text().replace("Rock", "Stone"))
        elif who == "researcher":
            d.mkdir(parents=True, exist_ok=True)
            (d / "research.md").write_text("| F1 | rock |")
        elif who == "fact":
            return json.dumps({"blocks": [{"ep": 1, "line": 1, "why": "x"}] if calls[who] == 1 else [], "warns": []})
        elif who == "cold":
            assert sorted(p.name for p in cwd.rglob("*") if p.is_file()) <= ["cold.md", "script.json"]
            return '{"ep": 1, "blocks": [], "warns": []}'
        elif who == "director":
            (d / "look.json").write_text("{}")
            for u in ("ep01", "ep02"):
                (d / u / "shots.json").write_text('{"shots": []}')
        elif who == "animator":
            (d / unit.group(1) / "out").mkdir(parents=True, exist_ok=True)
            (d / unit.group(1) / "out/final.mp4").write_bytes(b"video")
            (d / unit.group(1) / "qa.json").write_text('{"block": 0}')
        elif who == "director-qa":
            r = int(re.search(r"round (\d)", prompt).group(1))
            (d / unit.group(1) / "review.json").write_text(json.dumps(
                {"verdict": "BLOCKED" if r == 1 and unit.group(1) == "ep01" else "CLEAN", "round": r,
                 "left": [{"t": 1, "what": "x", "fix": "y"}] if r == 1 else []}))
        elif who == "finisher":
            (d / unit.group(1) / "post.txt").write_text("caption")
        return "done"
    return act


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")
def test_a_whole_story_with_a_scripted_agent(tmp_path):
    from studio import db
    from studio.providers.agent_fake import FakeAgent
    from studio.providers.storage_local import LocalStorage
    from studio.providers.tts_fake import FakeTTS
    from studio.worker import drive_story

    src = tmp_path / "src"
    (src / "prompts").mkdir(parents=True)
    for p in ("researcher", "writer", "fact", "cold", "director", "animator", "director-qa", "finisher"):
        (src / f"prompts/{p}.md").write_text(p)
    (src / "tools").mkdir()
    (src / "tools/merge.py").write_text(MERGE)
    chdir = tmp_path / "channels/disc"
    chdir.mkdir(parents=True)
    agent = lambda p, **kw: {"run": "agent", "prompt": f"prompts/{p}.md", "model": "sonnet", **kw}  # noqa: E731
    channel = {
        "name": "Disc", "slug": "disc", "dir": chdir, "planner": "serial", "language": "en",
        "voice": {"name": "am_michael", "speed": 1.2, "gap": 0.12}, "video": {"max_seconds": 60},
        "story": {"folder": "seasons/{slug}", "unit": "ep{n:02d}"},
        "rules": {"units_default": 2, "finished": ["out/final.mp4", "post.txt"]},
        "workspace": {"source": str(src), "writable": ["seasons/{slug}"]},
        "stages": {
            "research": {"role": "agent", "steps": [agent("researcher", brief="story {slug}")]},
            "outline": {"role": "agent", "steps": [agent("writer", brief="Mode: outline")]},
            "scripts": {"role": "agent", "steps": [agent("writer", brief="Mode: scripts")]},
            "gate": {"role": "agent",
                     "parts": [{"part": "fact", "steps": [agent("fact", reply_json="{folder}/gate.parts/fact.json")]},
                               {"part": "cold", "per": "unit",
                                "files": ["prompts/cold.md", "{folder}/{unit}/vo/script.json"],
                                "steps": [agent("cold", tools=["read"],
                                                reply_json="{folder}/gate.parts/cold-{unit}.json")]}],
                     "steps": [{"run": "script", "cmd": "python3 tools/merge.py {slug}"}]},
            "fix": {"role": "agent", "steps": [agent("writer", brief="Mode: fix")]},
            "voice": {"role": "tts", "steps": [{"run": "voice"}]},
            "direct": {"role": "agent", "steps": [agent("director")]},
            "episode": {"role": "agent",
                        "produce": agent("animator", brief="Episode folder `{unit_dir}/`."),
                        "review": agent("director-qa", brief="Episode `{unit_dir}`, round {round}.", rounds=2),
                        "fix": {"brief": "fix {left}"},
                        "finish": agent("finisher", brief="Episode folder `{unit_dir}/`.")},
        },
    }
    conn = db.connect(URL)
    conn.execute("drop schema public cascade; create schema public")
    db.migrate(conn)
    calls: dict = {}
    fake = FakeAgent(_act(calls))
    settings = {"limits": {}, "workers": {}, "llm": {"provider": "fake"}}
    providers = {"storage": LocalStorage(tmp_path / "data"), "agent": fake, "tts": FakeTTS(),
                 "llm": None, "render": None}
    story = drive_story(conn, settings, {"disc": channel}, "disc", "s", providers=providers, max_steps=60)
    assert story["status"] == "done", story["note"]
    assert calls["fact"] == 2 and calls["writer"] == 3          # one fix round after the fact block
    assert calls["animator"] == 2 and calls["director-qa"] == 3  # ep01 needed review round 2
    assert calls.get("resume") == 1                             # the fix went back to the same animator
    v = serial.load_view(conn, story["id"])
    assert v.json("seasons/s/gate.json")["rounds"] == 2
    timing = v.json("seasons/s/ep01/timing.json")
    assert timing["lines"][0]["words"][0]["w"] == "Stone" and timing["duration"] > 0
    assert v.exists("seasons/s/ep02/out/final.mp4") and v.exists("seasons/s/ep01/vo/full.mp3")
    conn.close()
