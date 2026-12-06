"""Serial steps with prepared context: `run: llm`, edits instead of new copies, a script fixed by a
call, and episode phases as step lists (docs/stories.md). No database, no network."""
import json
from types import SimpleNamespace

import pytest

from studio import serial_run as sr
from studio.contracts import LLMResult


class Scripted:
    """An LLM that answers from a list (a dict, or a function of the prompt) and keeps every call."""

    def __init__(self, *answers):
        self.answers, self.calls = list(answers), []

    def complete_json(self, *, system, prompt, schema, model, effort, workdir=None):
        self.calls.append({"system": system, "prompt": prompt, "schema": schema, "model": model, "effort": effort})
        a = self.answers.pop(0)
        return LLMResult(data=a(prompt) if callable(a) else a, model=model, input_tokens=10, output_tokens=5, usd=0.01)


def runtime(tmp_path, llm, files, channel=None):
    ws = tmp_path / "ws"
    for rel, text in files.items():
        (ws / rel).parent.mkdir(parents=True, exist_ok=True)
        (ws / rel).write_text(text)
    costs = []
    rt = sr.Runtime.__new__(sr.Runtime)
    rt.ctx = SimpleNamespace(llm=llm, add_cost=costs.append, settings={}, extra={})
    rt.ws = rt.root = ws
    rt.values = {"slug": "s", "folder": "s", "unit": "ep01", "unit_dir": "s/ep01", "round": 1}
    rt.channel = {"models": {"opus": "claude-opus-5-5"}, **(channel or {})}
    rt.agent, rt.sessions, rt.log, rt.saved, rt.kind = None, {}, [], 0, "episode@ep01"
    rt.checkpoint = lambda note="": None
    return rt, costs


SHOTS = {"type": "object", "additionalProperties": False, "required": ["shots_js", "notes"],
         "properties": {"shots_js": {"type": "string"}, "notes": {"type": "string"}}}


def test_cached_files_go_in_the_system_prompt_and_fields_into_files(tmp_path):
    llm = Scripted({"shots_js": "film();", "notes": ""})
    rt, costs = runtime(tmp_path, llm, {"engine.js": "one\ntwo\nthree\nfour", "rules.md": "Write films.",
                                        "s/ep01/shots.json": '{"shots": [1]}'})
    sr.run_steps(rt, [{"run": "llm", "system": "rules.md", "cached": [{"path": "engine.js", "lines": "2-3"}],
                       "context": ["{unit_dir}/shots.json"], "brief": "Write {unit} now.", "schema": SHOTS,
                       "model": "opus", "effort": "low",
                       "write": {"shots_js": "{unit_dir}/shots.js", "notes": "{unit_dir}/notes.txt"}}])
    call = llm.calls[0]
    assert call["system"].startswith("Write films.") and "two\nthree" in call["system"]
    assert "one" not in call["system"] and "four" not in call["system"]
    assert '{"shots": [1]}' in call["prompt"] and call["prompt"].endswith("Write ep01 now.")
    assert "engine.js" not in call["prompt"]                  # the shared part is not sent twice
    assert (call["model"], call["effort"]) == ("claude-opus-5-5", "low")
    assert (rt.ws / "s/ep01/shots.js").read_text() == "film();"
    assert not (rt.ws / "s/ep01/notes.txt").exists()          # an empty field writes nothing
    assert len(costs) == 1


def test_edits_change_the_file_and_a_miss_is_asked_once_more(tmp_path):
    llm = Scripted({"edits": [{"old": "nope", "new": "x"}]}, {"edits": [{"old": "b = 2", "new": "b = 3"}]})
    rt, costs = runtime(tmp_path, llm, {"s/ep01/shots.js": "a = 1\nb = 2\nc = 3\n"})
    sr.llm_step(rt, {"edits": "{unit_dir}/shots.js", "brief": "b must be 3", "model": "opus"})
    assert (rt.ws / "s/ep01/shots.js").read_text() == "a = 1\nb = 3\nc = 3\n"
    assert len(llm.calls) == 2 and len(costs) == 2
    assert "edits" in llm.calls[0]["schema"]["required"] and "b = 2" in llm.calls[0]["prompt"]
    assert "could not be applied" in llm.calls[1]["prompt"]


def test_edits_that_never_match_fail_and_leave_the_file(tmp_path):
    bad = {"edits": [{"old": "nope", "new": "x"}]}
    rt, _ = runtime(tmp_path, Scripted(bad, bad), {"f.js": "a\n"})
    with pytest.raises(sr.StepFailed):
        sr.llm_step(rt, {"edits": "f.js", "brief": "fix"})
    assert (rt.ws / "f.js").read_text() == "a\n"


def test_a_failing_script_is_fixed_by_a_call(tmp_path):
    llm = Scripted(lambda p: {"edits": [{"old": "broken", "new": "fixed"}]} if "exit" in p else {})
    rt, _ = runtime(tmp_path, llm, {"f.txt": "broken\n"})
    sr.run_steps(rt, [{"run": "script", "cmd": "grep -q fixed f.txt || { echo not fixed; exit 1; }",
                       "fix": {"run": "llm", "edits": "f.txt", "brief": "The check said: {output} (exit 1)",
                               "tries": 2}}])
    assert (rt.ws / "f.txt").read_text() == "fixed\n" and len(llm.calls) == 1
    assert "not fixed" in llm.calls[0]["prompt"]


PRODUCE = """import json, pathlib, sys
u = pathlib.Path(sys.argv[1]); (u / 'out').mkdir(parents=True, exist_ok=True)
(u / 'out/final.mp4').write_bytes(b'v'); (u / 'qa.json').write_text(json.dumps({'block': 0}))
"""


def test_episode_phases_as_step_lists(tmp_path):
    review = {"type": "object", "properties": {"verdict": {"type": "string"}, "round": {"type": "integer"},
                                               "left": {"type": "array", "items": {"type": "string"}}}}
    llm = Scripted({"verdict": "BLOCKED", "round": 1, "left": ["caption on a face"]},
                   lambda p: {"edits": [{"old": "label(0.2)", "new": "label(0.3)"}]},
                   {"verdict": "CLEAN", "round": 2, "left": []})
    conf = {"role": "agent",
            "produce": {"steps": [{"run": "script", "cmd": "python3 tools/produce.py {unit_dir}"}]},
            "review": {"rounds": 2, "steps": [{"run": "llm", "brief": "Round {round}.", "schema": review,
                                               "reply_json": "{unit_dir}/review.json"}]},
            "fix": {"steps": [{"run": "llm", "edits": "{unit_dir}/shots.js", "brief": "Fix: {left}"}]},
            "finish": {"steps": [{"run": "script", "cmd": "echo caption > {unit_dir}/post.txt"}]}}
    rt, _ = runtime(tmp_path, llm, {"tools/produce.py": PRODUCE, "s/ep01/shots.js": "label(0.2)\n"},
                    {"rules": {"finished": ["out/final.mp4", "post.txt"]}, "stages": {"episode": conf}})
    sr.run_episode(rt, conf)
    assert "caption on a face" in llm.calls[1]["prompt"] and "{left}" not in llm.calls[1]["prompt"]
    assert (rt.ws / "s/ep01/shots.js").read_text() == "label(0.3)\n"
    assert json.loads((rt.ws / "s/ep01/review.json").read_text())["verdict"] == "CLEAN"
    assert (rt.ws / "s/ep01/post.txt").exists() and "left" not in rt.values   # the phase's values are put back


def test_the_api_caches_a_long_system_prompt_only():
    from studio.providers import llm_anthropic as la

    sent = []

    class Msgs:
        def create(self, **kw):
            sent.append(kw["system"])
            usage = SimpleNamespace(input_tokens=1, output_tokens=1, cache_read_input_tokens=0,
                                    cache_creation_input_tokens=0)
            return SimpleNamespace(usage=usage, stop_reason="end_turn", model="m",
                                   content=[SimpleNamespace(type="text", text='{"a": 1}')])

    llm = la.AnthropicLLM({}, client=SimpleNamespace(beta=SimpleNamespace(messages=Msgs())))
    for system in ("short", "x" * la.CACHE_SYSTEM_CHARS):
        llm.complete_json(system=system, prompt="p", schema={"type": "object", "properties": {}}, model="m", effort="low")
    assert sent[0] == "short"
    assert sent[1][0]["cache_control"] == {"type": "ephemeral"} and sent[1][0]["text"] == "x" * la.CACHE_SYSTEM_CHARS
