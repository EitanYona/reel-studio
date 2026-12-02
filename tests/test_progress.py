"""Setup shows what is happening while it waits (owner 2026-12-02): the long Claude steps report
their progress, and a web research reports each search and page read as it happens."""
import json
import stat

from studio.providers import llm_claude_code as cc


def test_tool_step_lines():
    assert cc.tool_step("WebSearch", {"query": "giant squid 2026"}) == "searching: giant squid 2026"
    assert cc.tool_step("web_fetch", {"url": "https://www.example.com/a/b/"}) == "reading: example.com/a/b"
    assert cc.tool_step("StructuredOutput", {"n": 1}) is None


def test_streamed_research_reports_each_web_step(tmp_path):
    events = [{"type": "system", "subtype": "init"},
              {"type": "assistant", "message": {"content": [
                  {"type": "tool_use", "name": "WebSearch", "input": {"query": "deep sea news"}}]}},
              {"type": "assistant", "message": {"content": [
                  {"type": "tool_use", "name": "WebFetch", "input": {"url": "https://news.example.org/x"}}]}},
              {"type": "result", "subtype": "success", "is_error": False, "result": "",
               "structured_output": {"brief": "b"}, "usage": {"input_tokens": 1, "output_tokens": 1}}]
    fake = tmp_path / "claude"
    fake.write_text("#!/bin/sh\ncat >/dev/null\ncat <<'X'\n" + "\n".join(json.dumps(e) for e in events) + "\nX\n")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    said = []
    llm = cc.ClaudeCodeLLM({})
    llm.binary = str(fake)
    r = llm.research_json(system="s", prompt="p", schema={"type": "object", "properties": {}},
                          model="m", effort="low", timeout=30, progress=said.append)
    assert r.data == {"brief": "b"}
    assert said == ["Claude is searching the web", "searching: deep sea news",
                    "reading: news.example.org/x", "Claude is writing up what it found"]


def test_propose_says_what_it_does(tmp_path, monkeypatch):
    from studio import topics
    said = []

    class LLM:
        def complete_json(self, **kw):
            from types import SimpleNamespace
            return SimpleNamespace(data={"ideas": [{"topic": "One", "why": "w"}]})
    ch = {"slug": "c", "dir": str(tmp_path), "niche": "n", "audience": "a"}
    monkeypatch.setattr(topics, "read_research", lambda c: "a brief")
    monkeypatch.setattr(topics, "read", lambda c: [])
    try:
        topics.propose({"llm": {}}, ch, 1, llm=LLM(), progress=said.append)
    except Exception:       # the idea parsing is tested elsewhere; only the message matters here
        pass
    assert said and said[0] == "Claude is picking 1 topic from the research"
