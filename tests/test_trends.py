"""The daily trend scout (studio/trends.py). DB tests need TEST_DATABASE_URL."""
import json
import os
import subprocess
from datetime import datetime, timezone
from pathlib import Path

import pytest

from studio import trends
from studio.contracts import ProviderError

URL = os.environ.get("TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


def _report(**over):
    base = {"hot": [{"trend": "A new comet is visible", "why": "rare", "topic": "The comet you can see this week",
                     "source": "https://example.org/comet", "peaks": "Friday"}],
            "promote": {"topic": "The comet you can see this week", "why": "timely"}, "avoid": ["eclipse myths"]}
    base.update(over)
    return json.dumps(base)


# ---------- parsing the agent's report ----------

def test_parse_finds_json_inside_prose_and_fences():
    text = "Here is what I found:\n```json\n" + _report() + "\n```\nHope it helps {not json}"
    r = trends.parse_report(text)
    assert r["hot"][0]["source"] == "https://example.org/comet"
    assert r["promote"] == {"topic": "The comet you can see this week", "why": "timely"}
    assert r["avoid"] == ["eclipse myths"]


def test_parse_skips_a_broken_brace_before_the_object():
    r = trends.parse_report("note {oops} then " + _report())
    assert len(r["hot"]) == 1


@pytest.mark.parametrize("text", ["", "no json at all", "[1, 2, 3]", "{broken"])
def test_parse_garbage_is_a_retryable_error(text):
    with pytest.raises(ProviderError) as e:
        trends.parse_report(text)
    assert e.value.retryable


def test_parse_wrong_shape_is_an_error():
    with pytest.raises(ProviderError):
        trends.parse_report(_report(hot="lots"))
    with pytest.raises(ProviderError):
        trends.parse_report(_report(promote="this one"))


def test_parse_drops_items_without_a_real_source():
    hot = [{"trend": "no source"},
           {"trend": "ftp", "source": "ftp://example.org/x"},
           {"trend": "script", "source": "javascript:alert(1)"},
           {"trend": "spaces", "source": "https://exa mple.org"},
           {"trend": "", "source": "https://example.org/empty-trend"},
           "just a string",
           {"trend": "kept", "source": "http://example.org/ok"}]
    r = trends.parse_report(_report(hot=hot))
    assert [h["trend"] for h in r["hot"]] == ["kept"]


def test_parse_caps_strings_and_counts():
    item = {"trend": "t" * 1000, "why": "w" * 1000, "topic": "x" * 1000,
            "source": "https://example.org/" + "a" * 50, "peaks": 7}
    r = trends.parse_report(_report(hot=[item] * 10, avoid=["a" * 999] * 30,
                                    promote={"topic": "p" * 999, "why": None}))
    assert len(r["hot"]) == trends.MAX_HOT
    h = r["hot"][0]
    assert len(h["trend"]) == 300 and len(h["why"]) == 300 and len(h["topic"]) == 200
    assert h["peaks"] == ""                      # not a string: dropped
    assert len(r["promote"]["topic"]) == 200 and r["promote"]["why"] == ""
    assert len(r["avoid"]) == trends.MAX_AVOID and all(len(a) == 300 for a in r["avoid"])


def test_parse_promote_null_or_empty():
    assert trends.parse_report(_report(promote=None))["promote"] is None
    assert trends.parse_report(_report(promote={"topic": "  "}))["promote"] is None


# ---------- the agent ----------

def test_claude_code_agent_passes_max_turns(monkeypatch, tmp_path):
    from studio.providers.agent_claude_code import ClaudeCodeAgent
    seen = {}

    def fake_run(args, **kw):
        seen["args"] = args
        out = {"subtype": "success", "result": "{}", "session_id": "s", "usage": {}}
        return subprocess.CompletedProcess(args, 0, json.dumps(out), "")

    monkeypatch.setattr(subprocess, "run", fake_run)
    ClaudeCodeAgent({"max_turns": 7}).run(prompt="p", cwd=tmp_path, model="m", effort="high",
                                         tools=["WebSearch"], timeout=5)
    i = seen["args"].index("--max-turns")
    assert seen["args"][i + 1] == "7"
    assert seen["args"][seen["args"].index("--tools") + 1] == "WebSearch"
    ClaudeCodeAgent({}).run(prompt="p", cwd=tmp_path, model="m", effort="", tools=[], timeout=5)
    assert "--max-turns" not in seen["args"]


def test_make_agent_choices():
    from studio.providers.agent_claude_code import ClaudeCodeAgent
    from studio.providers.agent_fake import FakeAgent
    fake = trends.make_agent({"llm": {"provider": "fake"}}, max_turns=5)
    assert isinstance(fake, FakeAgent) and fake.act is not None
    real = trends.make_agent({"llm": {"provider": "claude-code"}, "agent": {"plugin_dirs": ["x"]}}, max_turns=5)
    assert isinstance(real, ClaudeCodeAgent) and real.max_turns == 5 and real.plugin_dirs == ["x"]
    explicit = trends.make_agent({"llm": {"provider": "fake"}, "agent": {"provider": "fake"}}, max_turns=5)
    assert isinstance(explicit, FakeAgent) and explicit.act is not None


def test_canned_report_promotes_first_unused_topic():
    ch = {"slug": "demo", "name": "Demo", "niche": "space"}
    text = trends.prompt(ch, "2026-12-01", ["Saturn's rings", "Black holes"], "", 3)
    assert "at most 3 web searches" in text and "- Saturn's rings" in text
    r = trends.parse_report(trends._canned(text, None, None))
    assert r["promote"]["topic"] == "Saturn's rings"
    r = trends.parse_report(trends._canned(trends.prompt(ch, "2026-12-01", [], "", 3), None, None))
    assert r["promote"]["topic"] == "What is new in space this week"


# ---------- the task against Postgres ----------

@pytest.fixture
def conn():
    from studio import db
    c = db.connect(URL)
    c.execute("set client_encoding to 'UTF8'")   # a SQL_ASCII test database would return bytes
    c.execute("drop schema public cascade; create schema public")
    db.migrate(c)
    yield c
    c.close()


def _channel(tmp_path: Path, promote=True, topics_txt="Saturn's rings\nBlack holes\n"):
    (tmp_path / "topics.txt").write_text(topics_txt)
    return {"slug": "demo", "name": "Demo", "niche": "space", "audience": "curious adults", "dir": tmp_path,
            "publish": {"timezone": "Asia/Jerusalem"},
            "daily": {"trends": {"max_searches": 3, "promote": promote}}}


def _ctx(conn, channel, key, settings=None):
    from studio.tasks import TaskContext
    tid = conn.execute("insert into channel_tasks (channel, task, key, role, status) values (%s, 'trends', %s, 'llm',"
                       " 'running') returning id", (channel["slug"], key)).fetchone()["id"]
    task = conn.execute("select * from channel_tasks where id = %s", (tid,)).fetchone()
    return TaskContext(task=task, channel=channel, settings=settings or {"llm": {"provider": "fake"}}, conn=conn,
                       workdir=channel["dir"], now=datetime.now(timezone.utc))


def _agent(promote_topic):
    from studio.providers.agent_fake import FakeAgent
    return FakeAgent(lambda p, cwd, r: "Done.\n" + _report(promote={"topic": promote_topic, "why": "timely"}))


@needs_db
def test_run_task_saves_doc_and_promotes(conn, tmp_path):
    from studio import learning, topics
    conn.execute("insert into channels (slug, enabled) values ('demo', true)")
    ch = _channel(tmp_path)
    ctx = _ctx(conn, ch, "2026-12-01")
    agent = _agent("Black holes")
    out = trends.run_task(ctx, agent=agent)
    assert out == {"hot": 1, "promoted": "Black holes"}
    assert topics.bank(conn, ch)[0] == "Black holes"
    doc = learning.latest_doc(conn, "demo", "trends.md")
    assert "## Hot now" in doc and "https://example.org/comet" in doc and "## Avoid" in doc
    call = agent.calls[0]
    assert call["tools"] == ["WebSearch"] and call["model"] == ctx.model("trends")[0]
    assert "- Saturn's rings" in call["prompt"] and "at most 3 web searches" in call["prompt"]
    assert conn.execute("select count(*) as n from costs where task_id = %s", (ctx.task["id"],)).fetchone()["n"] == 1


@needs_db
def test_fake_install_runs_end_to_end(conn, tmp_path):
    from studio import topics
    conn.execute("insert into channels (slug, enabled) values ('demo', true)")
    ch = _channel(tmp_path)
    out = trends.run_task(_ctx(conn, ch, "2026-12-01"))
    assert out == {"hot": 1, "promoted": "Saturn's rings"}
    assert topics.bank(conn, ch)[0] == "Saturn's rings"


@needs_db
def test_used_topic_is_never_promoted(conn, tmp_path):
    from studio import topics
    conn.execute("insert into channels (slug, enabled) values ('demo', true)")
    conn.execute("insert into stories (channel, topic) values ('demo', 'black holes')")
    ch = _channel(tmp_path)
    out = trends.run_task(_ctx(conn, ch, "2026-12-01"), agent=_agent("Black Holes"))
    assert out["promoted"] is None
    assert topics.bank(conn, ch)[0] == "Saturn's rings"


@needs_db
def test_promotes_at_most_once_a_day(conn, tmp_path):
    from studio import topics
    conn.execute("insert into channels (slug, enabled) values ('demo', true)")
    ch = _channel(tmp_path)
    assert trends.run_task(_ctx(conn, ch, "a"), agent=_agent("Black holes"))["promoted"] == "Black holes"
    out = trends.run_task(_ctx(conn, ch, "b"), agent=_agent("A brand new comet topic"))
    assert out["promoted"] is None
    assert topics.bank(conn, ch)[0] == "Black holes"
    assert "A brand new comet topic" not in topics.bank(conn, ch)


@needs_db
def test_done_task_with_a_promotion_blocks_another(conn, tmp_path):
    from studio.tasks import local_day
    conn.execute("insert into channels (slug, enabled) values ('demo', true)")
    ch = _channel(tmp_path)
    day = local_day(ch, datetime.now(timezone.utc))
    conn.execute("insert into channel_tasks (channel, task, key, role, status, result)"
                 " values ('demo', 'trends', %s, 'llm', 'done', '{\"promoted\": \"x\"}')", (day,))
    assert trends.promoted_today(conn, ch, datetime.now(timezone.utc), task_id=None)


@needs_db
def test_promote_off_and_new_topic(conn, tmp_path):
    from studio import topics
    conn.execute("insert into channels (slug, enabled) values ('demo', true)")
    ch = _channel(tmp_path, promote=False)
    assert trends.run_task(_ctx(conn, ch, "a"), agent=_agent("A brand new comet topic"))["promoted"] is None
    ch = _channel(tmp_path, promote=True)
    out = trends.run_task(_ctx(conn, ch, "b"), agent=_agent("A brand new comet topic"))
    assert out["promoted"] == "A brand new comet topic"
    assert topics.bank(conn, ch)[0] == "A brand new comet topic"


@needs_db
def test_invalid_report_fails_retryable(conn, tmp_path):
    from studio.providers.agent_fake import FakeAgent
    conn.execute("insert into channels (slug, enabled) values ('demo', true)")
    with pytest.raises(ProviderError) as e:
        trends.run_task(_ctx(conn, _channel(tmp_path), "a"), agent=FakeAgent(lambda p, c, r: "sorry, no luck"))
    assert e.value.retryable
