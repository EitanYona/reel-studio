import subprocess
from types import SimpleNamespace

import json
from pathlib import Path
import pytest

from studio.contracts import ProviderError
from studio.providers import make_llm, make_storage, make_tts
from studio.providers.llm_anthropic import AnthropicLLM, strict_schema
from studio.providers.llm_fake import FakeLLM
from studio.providers.storage_local import LocalStorage
from studio.providers.tts_fake import FakeTTS
from studio.providers.tts_kokoro import even_timings, normalize_timestamps

SCRIPT_SCHEMA = {"type": "object", "properties": {
    "title": {"type": "string"}, "hook": {"type": "string"},
    "lines": {"type": "array", "items": {"type": "object", "properties": {
        "say": {"type": "string"}, "screen": {"type": "string"}}}},
    "caption": {"type": "string"}, "hashtags": {"type": "array", "items": {"type": "string"}}}}
REVIEW_SCHEMA = {"type": "object", "properties": {
    "passed": {"type": "boolean"}, "notes": {"type": "array", "items": {"type": "string"}}}}


def test_factories_reject_unknown():
    with pytest.raises(ValueError, match="anthropic, claude-code, codex, fake"):
        make_llm({"llm": {"provider": "nope"}})
    assert isinstance(make_llm({"llm": {"provider": "fake"}}), FakeLLM)
    assert isinstance(make_tts({"tts": {"provider": "fake"}}), FakeTTS)


def test_fake_llm_script_and_review():
    llm = FakeLLM()
    r = llm.complete_json(system="", prompt="Topic: why cats purr", schema=SCRIPT_SCHEMA, model="m", effort="high")
    d = r.data
    assert len(d["lines"]) == 5 and "why cats purr" in d["hook"] and d["hook"] == d["lines"][0]["say"]
    assert r.usd == 0 and r.input_tokens == 0
    r = llm.complete_json(system="", prompt="x", schema=REVIEW_SCHEMA, model="m", effort="low")
    assert r.data == {"passed": True, "notes": []}


def test_strict_schema_recursive():
    s = strict_schema(SCRIPT_SCHEMA)
    assert s["additionalProperties"] is False and set(s["required"]) == set(SCRIPT_SCHEMA["properties"])
    line = s["properties"]["lines"]["items"]
    assert line["additionalProperties"] is False and line["required"] == ["say", "screen"]
    assert "required" not in SCRIPT_SCHEMA  # original untouched


def _msg(stop_reason, text='{"passed": true, "notes": []}', **kw):
    return SimpleNamespace(stop_reason=stop_reason, model="claude-sonnet-5-5",
                           content=[SimpleNamespace(type="thinking"), SimpleNamespace(type="text", text=text)],
                           usage=SimpleNamespace(input_tokens=1000, output_tokens=500), **kw)


def _llm(msg):
    calls = []
    def create(**kw):
        calls.append(kw)
        return msg
    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    llm = AnthropicLLM({"prices_usd_per_mtok": {"claude-sonnet-5-5": {"input": 2.0, "output": 10.0}}}, client=client)
    return llm, calls


def test_anthropic_text_response():
    llm, calls = _llm(_msg("end_turn"))
    r = llm.complete_json(system="s", prompt="p", schema=REVIEW_SCHEMA, model="claude-sonnet-5-5", effort="medium")
    assert r.data == {"passed": True, "notes": []}
    assert r.usd == pytest.approx(0.002 + 0.005)
    kw = calls[0]
    assert kw["output_config"]["effort"] == "medium" and "thinking" not in kw and "temperature" not in kw
    assert kw["fallbacks"] == "default"


def test_anthropic_refusal_and_max_tokens():
    llm, _ = _llm(_msg("refusal", stop_details=SimpleNamespace(category="cyber")))
    with pytest.raises(ProviderError) as e:
        llm.complete_json(system="s", prompt="p", schema=REVIEW_SCHEMA, model="m", effort="low")
    assert e.value.retryable is False and "cyber" in str(e.value)
    llm, _ = _llm(_msg("max_tokens", text='{"passed": tr'))
    with pytest.raises(ProviderError, match="max_tokens"):
        llm.complete_json(system="s", prompt="p", schema=REVIEW_SCHEMA, model="m", effort="low")


def test_anthropic_check_does_not_leak(monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("ANTHROPIC_AUTH_TOKEN", raising=False)
    with pytest.raises(ProviderError):
        AnthropicLLM({}).check()
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "placeholder-value")
    assert "placeholder-value" not in AnthropicLLM({}).check()


def test_kokoro_timestamps_shapes():
    a = normalize_timestamps([{"word": "Hello", "start_time": 0.1, "end_time": 0.4},
                              {"word": " ", "start_time": 0.4, "end_time": 0.4},
                              {"word": "world", "start_time": 0.4, "end_time": 0.8}])
    assert a == [{"word": "Hello", "start": 0.1, "end": 0.4}, {"word": "world", "start": 0.4, "end": 0.8}]
    b = normalize_timestamps({"words": [{"text": "Hi", "start": 0, "end": 0.2}]})
    assert b == [{"word": "Hi", "start": 0.0, "end": 0.2}]
    with pytest.raises(ProviderError):
        normalize_timestamps([{"word": "x", "t": 1}])
    ev = even_timings("a bbb", 2.0)
    assert ev[0]["end"] == 0.5 and ev[-1]["end"] == 2.0


def test_fake_tts(tmp_path):
    out = tmp_path / "a" / "voice.mp3"
    words = FakeTTS().synthesize(text="one two three four five", voice="v", speed=1.0, out_path=out)
    assert out.stat().st_size > 0 and len(words) == 5
    dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration",
                                "-of", "default=nw=1:nk=1", str(out)], capture_output=True, text=True).stdout)
    assert words[0]["start"] == 0 and abs(words[-1]["end"] - dur) < 0.15


def test_local_storage(tmp_path):
    st = make_storage({"storage": {"provider": "local", "path": str(tmp_path / "root")}})
    src = tmp_path / "f.txt"
    src.write_text("hi")
    st.put("stories/1/script.json", src)
    assert st.exists("stories/1/script.json") and not st.exists("stories/2/x")
    st.get("stories/1/script.json", tmp_path / "out" / "g.txt")
    assert (tmp_path / "out" / "g.txt").read_text() == "hi"
    assert "local storage" in st.check()
    for bad in ("/etc/passwd", "../x", "a/../../x", ""):
        with pytest.raises(ValueError):
            st.put(bad, src)
    assert isinstance(st, LocalStorage)


def test_kokoro_glues_punctuation_to_previous_word():
    from studio.providers.tts_kokoro import normalize_timestamps
    raw = [{"word": "Hello", "start_time": 0.0, "end_time": 0.4},
           {"word": ",", "start_time": 0.4, "end_time": 0.5},
           {"word": "world", "start_time": 0.5, "end_time": 0.9},
           {"word": ".", "start_time": 0.9, "end_time": 1.0}]
    words = normalize_timestamps(raw)
    assert [w["word"] for w in words] == ["Hello,", "world."]
    assert words[-1]["end"] == 1.0


def test_claude_code_parses_structured_output():
    from studio.providers.llm_claude_code import parse_result
    out = json.dumps({"type": "result", "subtype": "success", "is_error": False,
                      "structured_output": {"passed": True, "notes": []},
                      "usage": {"input_tokens": 10, "output_tokens": 20},
                      "modelUsage": {"claude-sonnet-5-5": {}}, "total_cost_usd": 0.01})
    r = parse_result(out, "", 0, "claude-sonnet-5-5")
    assert r.data == {"passed": True, "notes": []}
    assert (r.model, r.input_tokens, r.output_tokens, r.usd) == ("claude-sonnet-5-5", 10, 20, 0.01)


def test_claude_code_login_error_is_not_retryable():
    import pytest
    from studio.contracts import ProviderError
    from studio.providers.llm_claude_code import parse_result
    out = json.dumps({"type": "result", "subtype": "error", "is_error": True,
                      "result": "Invalid API key · Please run /login"})
    with pytest.raises(ProviderError) as e:
        parse_result(out, "", 1, "m")
    assert e.value.retryable is False


def test_claude_code_garbage_output_is_retryable():
    import pytest
    from studio.contracts import ProviderError
    from studio.providers.llm_claude_code import parse_result
    with pytest.raises(ProviderError) as e:
        parse_result("not json", "boom", 1, "m")
    assert e.value.retryable is True


def test_agent_result_parses_claude_json():
    import json as _json
    from studio.providers.agent_claude_code import parse_agent_result
    out = _json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "done",
                       "session_id": "abc", "total_cost_usd": 0.5,
                       "usage": {"input_tokens": 10, "cache_read_input_tokens": 5, "output_tokens": 7},
                       "modelUsage": {"claude-opus-5-5": {}}})
    r = parse_agent_result(out, "", 0, "opus")
    assert (r.text, r.session_id, r.model, r.input_tokens, r.output_tokens, r.usd) == \
        ("done", "abc", "claude-opus-5-5", 15, 7, 0.5)


def test_claude_code_runs_in_private_workspace_with_allowlisted_env(tmp_path, monkeypatch):
    """The CLI gets a folder inside the job workspace, its own HOME and no other secrets."""
    import json as _json
    import stat

    from studio.providers.llm_claude_code import ClaudeCodeLLM
    fake = tmp_path / "claude"
    fake.write_text("#!/bin/sh\ncat >/dev/null\n"
                    "printf '{\"subtype\":\"success\",\"is_error\":false,\"structured_output\":"
                    "{\"cwd\":\"%s\",\"home\":\"%s\",\"db\":\"%s\",\"s3\":\"%s\"}}' "
                    "\"$PWD\" \"$HOME\" \"${DATABASE_URL:-}\" \"${S3_SECRET_ACCESS_KEY:-}\"\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("CLAUDE_CODE_OAUTH_TOKEN", "test-token-not-real")
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db/x")
    monkeypatch.setenv("S3_SECRET_ACCESS_KEY", "test-secret-not-real")
    job = tmp_path / "job"
    job.mkdir()
    out = ClaudeCodeLLM({}, binary=str(fake)).complete_json(
        system="s", prompt="p", schema={"type": "object", "properties": {}}, model="m", effort="low",
        workdir=job).data
    assert out["cwd"].startswith(str(job.resolve())) or out["cwd"].startswith(str(job))
    assert out["home"].startswith(out["cwd"]) and out["db"] == "" and out["s3"] == ""
    assert list(job.iterdir()) == []                      # the agent folder is gone afterwards
    _json.dumps(out)


CODEX_JSONL = "\n".join(json.dumps(e) for e in [
    {"type": "thread.started", "thread_id": "th-1"},
    {"type": "turn.started"},
    {"type": "item.completed", "item": {"id": "i0", "type": "reasoning", "text": "thinking"}},
    {"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": '{"passed": true}'}},
    {"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 40, "output_tokens": 9}},
])


def test_codex_parses_structured_output():
    from studio.providers.llm_codex import parse_result
    r = parse_result(CODEX_JSONL, "", 0, "claude-sonnet-5-5")
    assert r.data == {"passed": True}
    assert (r.model, r.input_tokens, r.cache_read_tokens, r.output_tokens, r.usd) == ("codex", 100, 40, 9, 0.0)


def test_codex_login_error_is_not_retryable_and_failures_are():
    import pytest
    from studio.contracts import ProviderError
    from studio.providers.llm_codex import parse_result
    out = json.dumps({"type": "turn.failed", "error": {"message": "401 Unauthorized"}})
    with pytest.raises(ProviderError) as e:
        parse_result(out, "", 1, "m")
    assert e.value.retryable is False
    with pytest.raises(ProviderError) as e:
        parse_result("", "boom", 1, "m")
    assert e.value.retryable is True


def test_codex_args_drop_claude_models_and_isolate():
    from studio.providers.llm_codex import exec_args
    a = exec_args("codex", model="claude-opus-5-5", effort="high", schema_file="/s.json", web=True)
    assert "-m" not in a and "--ignore-user-config" in a and "read-only" in a
    assert "model_reasoning_effort=high" in a and 'web_search="live"' in a and a[-1] == "-"
    assert exec_args("codex", model="gpt-5.5", effort="", schema_file=None, web=False)[-3:] == ["-m", "gpt-5.5", "-"]


def test_codex_agent_resumes_and_frees_sandbox_only_for_write_tools(tmp_path, monkeypatch):
    import subprocess
    from studio.providers.agent_codex import CodexAgent
    seen = {}

    def fake_run(args, **kw):
        seen["args"], seen["input"] = args, kw["input"]
        return subprocess.CompletedProcess(args, 0, CODEX_JSONL, "")
    monkeypatch.setattr(subprocess, "run", fake_run)
    r = CodexAgent().run(prompt="go", cwd=tmp_path, model="opus", effort="high", tools=["Read", "Bash"],
                         timeout=5, resume="th-0", system="sys")
    assert "--dangerously-bypass-approvals-and-sandbox" in seen["args"]
    assert seen["args"][-3:] == ["resume", "th-0", "-"] and seen["input"] == "go"
    assert (r.session_id, r.text) == ("th-1", '{"passed": true}')
    CodexAgent().run(prompt="go", cwd=tmp_path, model="opus", effort="", tools=["Read"], timeout=5, system="sys")
    assert "read-only" in seen["args"] and seen["input"].startswith("sys")


def test_bridge_runs_codex_for_cli_codex(monkeypatch):
    import subprocess
    from studio import claudehost
    monkeypatch.setattr(claudehost, "codex_binary", lambda: "/bin/codex")
    seen = {}

    def fake_run(args, **kw):
        seen["args"], seen["env"] = args, kw["env"]
        return subprocess.CompletedProcess(args, 0, CODEX_JSONL, "")
    out = claudehost.run_request({"cli": "codex", "system": "s", "prompt": "p", "schema": "{}",
                                  "model": "claude-opus-5-5", "effort": "high"}, run=fake_run)
    assert seen["args"][:2] == ["/bin/codex", "exec"] and out["returncode"] == 0
    assert "DATABASE_URL" not in seen["env"]


def test_codex_llm_picks_codex_agent():
    from studio.providers import agent_provider, make_llm
    from studio.providers.llm_codex import CodexLLM
    s = {"llm": {"provider": "codex"}}
    assert isinstance(make_llm(s), CodexLLM) and agent_provider(s) == "codex"
    assert agent_provider({"llm": {"provider": "claude-code"}}) == "claude-code"


def test_codex_models_map_claude_families():
    from studio.providers.llm_codex import to_codex
    table = {"opus": "gpt-6.2-astra", "sonnet": "gpt-6.2-sol", "haiku": "gpt-6-luna"}
    assert to_codex("claude-opus-5-5", table) == "gpt-6.2-astra"
    assert to_codex("sonnet", table) == "gpt-6.2-sol"
    assert to_codex("gpt-6.1-terra", table) == "gpt-6.1-terra"
    assert to_codex("claude-opus-5-5", {}) == "claude-opus-5-5"     # no table: codex_model then drops it


def test_studio_yaml_maps_writer_and_reviewer_to_codex(tmp_path, monkeypatch):
    import subprocess
    from studio.config import load_settings
    from studio.providers import make_agent, make_llm
    monkeypatch.setenv("LLM_PROVIDER", "codex")
    monkeypatch.delenv("CLAUDE_BRIDGE_URL", raising=False)
    settings = load_settings(Path(__file__).resolve().parents[1] / "studio.yaml")
    seen = []
    monkeypatch.setattr(subprocess, "run", lambda args, **kw: seen.append(args) or
                        subprocess.CompletedProcess(args, 0, CODEX_JSONL, ""))
    llm = make_llm(settings)
    for m in settings["llm"]["models"].values():
        llm.complete_json(system="s", prompt="p", schema={"type": "object"}, model=m, effort="high")
    make_agent(settings).run(prompt="p", cwd=tmp_path, model="sonnet", effort="", tools=["Bash"], timeout=5)
    picked = [a[a.index("-m") + 1] for a in seen]
    assert picked == ["gpt-6.2-astra", "gpt-6.2-sol", "gpt-6.2-sol"]
