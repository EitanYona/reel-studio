"""Onboarding a new channel: research the niche, propose topics, write a sample script."""
import datetime
import json
import stat
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml

from studio import config, stages, topics
from studio.contracts import LLMResult, ProviderError
from studio.providers.llm_anthropic import WEB_TOOLS, AnthropicLLM
from studio.providers.llm_fake import FakeLLM
from tests.test_cli import repo, run  # noqa: F401 - the CLI fixture and helper

SETTINGS = {"llm": {"models": {"write": "m"}, "effort": {"check": "low"}, "research_timeout_seconds": 7}}


def channel(tmp_path, text="", **kw):
    (tmp_path / "topics.txt").write_text(text)
    return {"slug": "space", "name": "Space", "dir": tmp_path, "topics_file": "topics.txt",
            "niche": "space facts", "audience": "teens", **kw}


def _result(data):
    return LLMResult(data=data, model="x", input_tokens=0, output_tokens=0, usd=0.0)


class WebLLM:
    """An LLM with research_json; `fail` makes the web call raise."""
    def __init__(self, fail=False, trending=()):
        self.fail, self.research_calls, self.calls = fail, [], []
        self.trending = list(trending)

    def research_json(self, **kw):
        self.research_calls.append(kw)
        if self.fail:
            raise ProviderError("research timed out after 7s")
        return _result({"brief": "- Web brief", "sources": ["https://example.org/a", "  "],
                        "trending": self.trending})

    def complete_json(self, **kw):
        self.calls.append(kw)
        if "brief" in kw["schema"]["properties"]:
            return _result({"brief": "- Offline brief", "sources": [], "trending": self.trending})
        return _result({"topics": self.topics})

    topics = []


class PlainLLM:
    """An LLM without research_json."""
    def __init__(self, items=()):
        self.items, self.calls = list(items), []

    def complete_json(self, **kw):
        self.calls.append(kw)
        if "brief" in kw["schema"]["properties"]:
            return _result({"brief": "- Offline brief", "sources": []})
        return _result({"topics": self.items})


# ---------- research ----------

def test_research_on_the_web_writes_research_md(tmp_path):
    ch = channel(tmp_path, idea="calm true stories about the planets")
    llm = WebLLM()
    r = topics.research(SETTINGS, ch, llm=llm)
    assert r == {"brief": "- Web brief", "trending": [], "sources": ["https://example.org/a"], "web": True}
    call = llm.research_calls[0]
    assert call["system"] == topics.RESEARCH_SYSTEM and call["timeout"] == 7.0
    assert call["model"] == "m" and call["effort"] == "low"
    assert "Niche: space facts" in call["prompt"] and "calm true stories about the planets" in call["prompt"]
    assert llm.calls == []
    text = (tmp_path / "research.md").read_text()
    assert "Researched on the web" in text and "- Web brief" in text and "- https://example.org/a" in text
    assert topics.read_research(ch) == text.strip()


def test_research_falls_back_without_web_when_research_json_fails(tmp_path):
    ch = channel(tmp_path)
    llm = WebLLM(fail=True)
    r = topics.research(SETTINGS, ch, llm=llm)
    assert r == {"brief": "- Offline brief", "trending": [], "sources": [], "web": False}
    assert len(llm.research_calls) == 1 and llm.calls[0]["system"] == topics.RESEARCH_SYSTEM_OFFLINE
    text = (tmp_path / "research.md").read_text()
    assert "Written without web access" in text and "## Sources" not in text


TRENDS = [{"what": "  Comet   flyby ", "when": "2026-11-20", "why": "everyone filmed it",
           "url": "https://example.org/comet"},
          {"what": "Moon dust find", "when": "2026-11", "why": "new paper", "url": ""},
          {"what": "  ", "when": "2026-11", "why": "no what: dropped", "url": ""}, "not a dict"]


def test_research_on_the_web_keeps_trending(tmp_path):
    ch = channel(tmp_path)
    r = topics.research(SETTINGS, ch, llm=WebLLM(trending=TRENDS))
    assert r["web"] is True and r["trending"] == [
        {"what": "Comet flyby", "when": "2026-11-20", "why": "everyone filmed it", "url": "https://example.org/comet"},
        {"what": "Moon dust find", "when": "2026-11", "why": "new paper", "url": ""}]
    text = (tmp_path / "research.md").read_text()
    assert "## Trending now" in text and text.index("## Trending now") < text.index("## Brief")
    assert "- Comet flyby (2026-11-20): everyone filmed it https://example.org/comet\n" in text
    assert "- Moon dust find (2026-11): new paper\n" in text
    assert datetime.date.today().isoformat() in text


def test_research_offline_fallback_drops_trending(tmp_path):
    ch = channel(tmp_path)
    llm = WebLLM(fail=True, trending=TRENDS)          # complete_json returns items too
    r = topics.research(SETTINGS, ch, llm=llm)
    assert r["web"] is False and r["trending"] == []
    assert "## Trending now" not in (tmp_path / "research.md").read_text()


def test_research_prompt_has_todays_date_and_window(tmp_path):
    llm = WebLLM()
    topics.research(SETTINGS, channel(tmp_path), llm=llm)
    today = datetime.date.today()
    prompt = llm.research_calls[0]["prompt"]
    assert f"Today's date: {today.isoformat()}" in prompt
    assert (today - datetime.timedelta(days=topics.TREND_DAYS)).isoformat() in prompt


def test_research_with_an_llm_lacking_research_json(tmp_path):
    ch = channel(tmp_path)
    llm = PlainLLM()
    r = topics.research({}, ch, llm=llm)
    assert r["web"] is False and r["brief"] == "- Offline brief"
    assert llm.calls[0]["system"] == topics.RESEARCH_SYSTEM_OFFLINE
    assert (tmp_path / "research.md").is_file()


def test_fake_llm_research(tmp_path):
    r = topics.research(SETTINGS, channel(tmp_path), llm=FakeLLM())
    assert r["web"] is False and "space facts" in r["brief"]


# ---------- propose ----------

def test_propose_researches_first_when_missing_then_dedupes(tmp_path):
    ch = channel(tmp_path, "Black holes\n")
    llm = PlainLLM([{"topic": "black HOLES", "why": "bank"}, {"topic": "Comets", "why": "avoided"},
                    {"topic": "1. Neutron  stars", "why": "  dense\n  stuff "}, {"topic": "neutron stars", "why": "dup"},
                    "not a dict", {"topic": "", "why": "empty"}, {"topic": "x" * 500, "why": "too long"},
                    {"topic": "Pulsars", "why": "w"}, {"topic": "Quasars", "why": "w"}])
    ideas = topics.propose(SETTINGS, ch, 2, avoid=["comets"], llm=llm)
    assert ideas == [{"topic": "Neutron stars", "why": "dense stuff"}, {"topic": "Pulsars", "why": "w"}]
    assert llm.calls[0]["system"] == topics.RESEARCH_SYSTEM_OFFLINE      # researched first
    call = llm.calls[1]
    assert call["system"] == topics.PROPOSE_SYSTEM and "- Offline brief" in call["prompt"]
    assert "Write exactly 2 topic ideas." in call["prompt"]
    assert "- Black holes" in call["prompt"] and "- comets" in call["prompt"]
    assert topics.read(ch) == ["Black holes"]                               # nothing written


def test_propose_uses_existing_research_and_checks_count(tmp_path):
    ch = channel(tmp_path)
    (tmp_path / "research.md").write_text("Saved brief")
    llm = PlainLLM([{"topic": f"T{i}", "why": "w"} for i in range(5)])
    assert [i["topic"] for i in topics.propose(SETTINGS, ch, 3, llm=llm)] == ["T0", "T1", "T2"]
    assert len(llm.calls) == 1 and "Saved brief" in llm.calls[0]["prompt"]
    assert "already seen" not in llm.calls[0]["prompt"]
    for bad in (0, 21):
        with pytest.raises(ValueError):
            topics.propose(SETTINGS, ch, bad, llm=llm)


def test_propose_prompt_has_the_trending_section(tmp_path):
    ch = channel(tmp_path)
    topics.research(SETTINGS, ch, llm=WebLLM(trending=TRENDS))
    llm = PlainLLM([{"topic": "Comet flyby story", "why": "trend"}])
    topics.propose(SETTINGS, ch, 1, llm=llm)
    assert len(llm.calls) == 1 and llm.calls[0]["system"] == topics.PROPOSE_SYSTEM
    prompt = llm.calls[0]["prompt"]
    assert "## Trending now" in prompt and "- Comet flyby (2026-11-20): everyone filmed it" in prompt
    assert "two" in topics.PROPOSE_SYSTEM and "trending item" in topics.PROPOSE_SYSTEM


def test_generate_prompt_has_idea_and_research(tmp_path):
    ch = channel(tmp_path, idea="planets as characters")
    (tmp_path / "research.md").write_text("Brief: eclipses are timely")
    p = topics.prompt(ch, 3, [])
    assert "planets as characters" in p and "eclipses are timely" in p


# ---------- sample ----------

def _make(capsys, *extra):
    rc, data, _ = run(capsys, "channel", "create", *extra, "--json")
    assert rc == 0, data
    return config.load_channel(Path(data["path"]) / "channel.yaml")


def test_sample_for_a_shorts_channel(repo, capsys):  # noqa: F811
    ch = _make(capsys, "space", "--niche", "space facts", "--audience", "teens", "--idea", "calm  planet stories")
    llm = FakeLLM()
    seen = []
    orig = llm.complete_json
    llm.complete_json = lambda **kw: (seen.append(kw), orig(**kw))[1]
    r = topics.sample({"llm": {"models": {"write": "m"}}}, ch, " Why Venus spins backwards ", llm=llm)
    assert r["outline"] is None and r["script"]["lines"]
    assert len(seen) == 1 and "beat" in seen[0]["schema"]["properties"]["lines"]["items"]["required"]
    assert "`beat`" in seen[0]["prompt"]
    assert "calm planet stories" in seen[0]["prompt"] and "{idea}" not in seen[0]["prompt"]
    assert "{topic}" not in seen[0]["prompt"] and "Space" in seen[0]["system"]
    text = topics.sample_text("Why Venus spins backwards", r)
    assert text.startswith("# Sample script:") and "Topic: Why Venus spins backwards" in text
    assert "| # | Beat | Time | Says | On screen |" in text and "| 1 | Hook | 0-" in text
    assert "| Payoff |" in text and "Caption:" in text and "Series:" not in text


def test_sample_for_a_series_channel(repo, capsys):  # noqa: F811
    ch = _make(capsys, "tales", "--niche", "true sea mysteries", "--audience", "adults",
               "--format", "series", "--episodes", "4")
    llm = FakeLLM()
    seen = []
    orig = llm.complete_json
    llm.complete_json = lambda **kw: (seen.append(kw), orig(**kw))[1]
    r = topics.sample({}, ch, "A ship found sailing with no crew", llm=llm)
    assert seen[0]["schema"] is stages.OUTLINE_SCHEMA and "beat" in str(seen[1]["schema"])
    assert "exactly 4 episodes" in seen[0]["prompt"] and "{idea}" not in seen[0]["prompt"]
    assert "not given" in seen[0]["prompt"]
    assert len(r["outline"]["episodes"]) == 4 and r["script"]["lines"]
    text = topics.sample_text("A ship found sailing with no crew", r)
    assert "(4 episodes)" in text and "This is episode one." in text


def test_sample_edited_by_hand_is_kept_without_claude(repo, capsys):  # noqa: F811
    ch = _make(capsys, "space", "--niche", "space facts", "--audience", "teens")
    llm = FakeLLM()
    llm.complete_json = lambda **kw: pytest.fail("no Claude call for a hand edit")
    base = {"title": "Venus", "lines": [{"say": "  My own   hook ", "role": "hook", "beat": "Hook", "screen": "Hook"},
                                        {"say": "", "role": "picture"}, {"say": "The end.", "role": "payoff"}]}
    r = topics.sample({}, ch, "Venus", llm=llm, base=base)
    assert r["outline"] is None and [ln["say"] for ln in r["script"]["lines"]] == ["My own hook", "The end."]
    with pytest.raises(ValueError, match="no lines"):
        topics.edited_script({"lines": [{"say": " "}]})


def test_sample_change_keeps_the_other_lines(repo, capsys):  # noqa: F811
    ch = _make(capsys, "space", "--niche", "space facts", "--audience", "teens")
    llm = FakeLLM()
    seen = []
    orig = llm.complete_json
    llm.complete_json = lambda **kw: (seen.append(kw), orig(**kw))[1]
    base = {"lines": [{"say": "Venus spins the wrong way.", "role": "hook"}, {"say": "Nobody knows why.", "role": "payoff"}]}
    topics.sample({}, ch, "Venus", llm=llm, base=base, change="a scarier hook")
    assert len(seen) == 1
    assert "The creator asked for this change: a scarier hook" in seen[0]["prompt"]
    assert "Keep every other line word for word" in seen[0]["prompt"]
    assert "Venus spins the wrong way." in seen[0]["prompt"]


def test_cli_sample_with_script_and_change(repo, capsys):  # noqa: F811
    _make(capsys, "space", "--niche", "space facts", "--audience", "teens")
    script = '{"lines": [{"say": "Edited hook.", "role": "hook"}, {"say": "Edited end.", "role": "payoff"}]}'
    rc, data, _ = run(capsys, "topics", "sample", "space", "Venus", "--script", script, "--json")
    assert rc == 0, data
    assert [r["say"] for r in data["rows"]] == ["Edited hook.", "Edited end."]
    assert "Edited hook." in (repo / "channels/space/sample-script.md").read_text()
    rc, data, _ = run(capsys, "topics", "sample", "space", "Venus", "--change", "shorter", "--json")
    assert rc == 1 and "--script" in data["error"]
    rc, data, _ = run(capsys, "topics", "sample", "space", "Venus", "--script", "{}", "--json")
    assert rc == 1 and "lines" in data["error"]


def test_sample_needs_a_script_stage(tmp_path):
    ch = channel(tmp_path, pipeline=[{"stage": "voice"}])
    with pytest.raises(ValueError, match="no script stage"):
        topics.sample({}, ch, "x", llm=FakeLLM())


# ---------- providers ----------

def _block(type_, text=None):
    return SimpleNamespace(type=type_, text=text) if text is not None else SimpleNamespace(type=type_)


def _anthropic(responses):
    calls = []

    def create(**kw):
        calls.append({**kw, "messages": list(kw["messages"])})
        return responses.pop(0)
    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))
    llm = AnthropicLLM({"prices_usd_per_mtok": {"m": {"input": 1.0, "output": 1.0}}}, client=client)
    return llm, calls


def _resp(stop, content, inp=100, out=10):
    return SimpleNamespace(stop_reason=stop, model="m", content=content,
                           usage=SimpleNamespace(input_tokens=inp, output_tokens=out))


def test_anthropic_research_continues_pause_turn_and_takes_last_text():
    paused = [_block("server_tool_use"), _block("text", "Let me search.")]
    final = [_block("text", "Searching more."), _block("web_search_tool_result"),
             _block("text", '{"brief": "b", "sources": ["u"]}')]
    llm, calls = _anthropic([_resp("pause_turn", paused), _resp("end_turn", final, 200, 20)])
    r = llm.research_json(system="s", prompt="p", schema=topics.RESEARCH_SCHEMA, model="m",
                          effort="low", timeout=30)
    assert r.data == {"brief": "b", "sources": ["u"]}
    assert (r.input_tokens, r.output_tokens) == (300, 30) and r.usd == pytest.approx(330 / 1e6)
    assert len(calls) == 2
    assert calls[0]["tools"] == WEB_TOOLS and calls[0]["timeout"] == 30
    assert calls[1]["messages"] == [{"role": "user", "content": "p"}, {"role": "assistant", "content": paused}]


def test_anthropic_pause_turn_stops_after_max_continues():
    from studio.providers import llm_anthropic
    n = llm_anthropic.MAX_CONTINUES + 1
    llm, calls = _anthropic([_resp("pause_turn", [_block("server_tool_use")]) for _ in range(n + 2)])
    with pytest.raises(ProviderError, match="no text block"):
        llm.research_json(system="s", prompt="p", schema=topics.RESEARCH_SCHEMA, model="m", effort="low")
    assert len(calls) == n


def test_anthropic_complete_json_has_no_tools():
    llm, calls = _anthropic([_resp("end_turn", [_block("text", '{"brief": "b", "sources": []}')])])
    llm.complete_json(system="s", prompt="p", schema=topics.RESEARCH_SCHEMA, model="m", effort="low")
    assert "tools" not in calls[0] and "timeout" not in calls[0]


def _fake_claude(tmp_path, body):
    fake = tmp_path / "claude"
    fake.write_text("#!/bin/sh\n" + body)
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    return str(fake)


def test_claude_code_research_allows_only_web_tools(tmp_path):
    from studio.providers.llm_claude_code import ClaudeCodeLLM
    args_file = tmp_path / "args.txt"
    binary = _fake_claude(tmp_path, f"cat >/dev/null\nfor a in \"$@\"; do printf '%s\\n' \"$a\"; done > '{args_file}'\n"
                                    "printf '{\"subtype\":\"success\",\"is_error\":false,"
                                    "\"structured_output\":{\"brief\":\"b\",\"sources\":[]}}'\n")
    r = ClaudeCodeLLM({}, binary=binary).research_json(
        system="sys", prompt="p", schema=topics.RESEARCH_SCHEMA, model="m", effort="low", timeout=20)
    assert r.data == {"brief": "b", "sources": []}
    args = args_file.read_text().splitlines()
    assert args[args.index("--tools") + 1] == "WebSearch,WebFetch"
    assert args[args.index("--allowedTools") + 1] == "WebSearch,WebFetch"
    assert "--strict-mcp-config" in args and args[args.index("--system-prompt") + 1] == "sys"


def test_claude_code_research_timeout(tmp_path):
    from studio.providers.llm_claude_code import ClaudeCodeLLM
    binary = _fake_claude(tmp_path, "sleep 5\n")
    with pytest.raises(ProviderError, match="timed out after 0s") as e:
        ClaudeCodeLLM({}, binary=binary).research_json(
            system="s", prompt="p", schema=topics.RESEARCH_SCHEMA, model="m", effort="low", timeout=0.3)
    assert e.value.retryable is True
    # research() survives it and writes the brief without web
    ch = channel(tmp_path)
    llm = ClaudeCodeLLM({}, binary=binary)
    llm.complete_json = lambda **kw: _result({"brief": "- Offline", "sources": []})
    assert topics.research({"llm": {"research_timeout_seconds": 0.3}}, ch, llm=llm)["web"] is False


# ---------- channel create --idea, CLI ----------

def test_channel_create_idea_goes_into_yaml_and_prompts(repo, capsys):  # noqa: F811
    ch = _make(capsys, "space", "--niche", "space facts", "--audience", "teens",
               "--idea", "  Calm stories\n about  planets ")
    raw = yaml.safe_load((repo / "channels" / "space" / "channel.yaml").read_text())
    assert raw["idea"] == "Calm stories about planets" and ch["idea"] == "Calm stories about planets"
    writer = (repo / "channels" / "space" / "prompts" / "shorts" / "writer.md").read_text()
    assert "{idea}" in writer
    assert "Calm stories about planets" in stages.fill(writer, {"idea": ch["idea"]})
    _make(capsys, "plain", "--niche", "n", "--audience", "a")
    assert "idea" not in yaml.safe_load((repo / "channels" / "plain" / "channel.yaml").read_text())


def test_channel_yaml_idea_must_be_text(repo, capsys):  # noqa: F811
    _make(capsys, "space", "--niche", "n", "--audience", "a")
    f = repo / "channels" / "space" / "channel.yaml"
    data = yaml.safe_load(f.read_text())
    data["idea"] = ["not", "text"]
    f.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match="idea must be text"):
        config.load_channel(f)


def test_cli_topics_research_propose_sample(repo, capsys):  # noqa: F811
    _make(capsys, "space", "--niche", "space facts", "--audience", "teens")
    rc, data, _ = run(capsys, "topics", "research", "space", "--json")
    assert rc == 0, data
    assert data["file"] == "channels/space/research.md" and data["web"] is False and data["sources"] == []
    assert "space facts" in data["brief"] and (repo / "channels/space/research.md").is_file()

    rc, data, _ = run(capsys, "topics", "propose", "space", "--count", "2", "--avoid", "Old idea", "--json")
    assert rc == 0, data
    assert len(data["ideas"]) == 2 and all(i["topic"].startswith("space facts: idea") and i["why"]
                                           for i in data["ideas"])
    assert data["added"] == [] and data["research"] == "channels/space/research.md"
    assert (repo / "channels/space/topics.txt").read_text().strip() == ""
    rc, data, _ = run(capsys, "topics", "propose", "space", "--count", "1", "--add", "--fresh", "--json")
    assert rc == 0 and data["added"] == [data["ideas"][0]["topic"]]
    assert (repo / "channels/space/topics.txt").read_text().strip().endswith(data["added"][0])
    rc, _, cap = run(capsys, "topics", "propose", "space", "--count", "1")
    lines = cap.out.splitlines()
    assert rc == 0 and lines[0].startswith("1. space facts: idea") and lines[1].startswith("   why: ")
    rc, data, _ = run(capsys, "topics", "propose", "space", "--count", "0", "--json")
    assert rc == 1 and "count" in data["error"]

    rc, data, _ = run(capsys, "topics", "sample", "space", "Why", "Venus", "spins", "--json")
    assert rc == 0, data
    assert data["file"] == "channels/space/sample-script.md" and data["outline"] is None
    assert data["script"]["lines"]
    assert "Topic: Why Venus spins" in (repo / "channels/space/sample-script.md").read_text()
    rc, _, cap = run(capsys, "topics", "sample", "space", "Comets")
    assert rc == 0 and cap.out.startswith("# Sample script:")


def test_cli_topics_research_prints_trends(repo, capsys, monkeypatch):  # noqa: F811
    _make(capsys, "space", "--niche", "space facts", "--audience", "teens")
    import studio.providers
    monkeypatch.setattr(studio.providers, "make_llm", lambda settings: WebLLM(trending=TRENDS))
    rc, _, cap = run(capsys, "topics", "research", "space")
    assert rc == 0, cap.err
    lines = cap.out.splitlines()
    assert "web research" in lines[0]
    assert [ln for ln in lines if ln.startswith("trend: ")] == [
        "trend: Comet flyby (2026-11-20)", "trend: Moon dust find (2026-11)"]
    rc, data, _ = run(capsys, "topics", "research", "space", "--json")
    assert rc == 0 and data["web"] is True
    assert [t["what"] for t in data["trending"]] == ["Comet flyby", "Moon dust find"]


def test_new_topic_commands_are_stack_write(repo, capsys):  # noqa: F811
    rc, data, _ = run(capsys, "help", "--json")
    cmds = {c["command"]: c for c in data["commands"]}
    for name in ("topics research", "topics propose", "topics sample"):
        assert cmds[name]["transport"] == "stack-write"
    json.dumps(data)
