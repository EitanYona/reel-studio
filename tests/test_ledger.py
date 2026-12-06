"""The cost ledger (studio/ledger.py): cache split, voice characters, calls outside the pipeline, budgets."""
import json
import os

import pytest

from studio import ledger
from studio.contracts import AgentResult, LLMResult, TTSUsage
from studio.providers.agent_claude_code import parse_agent_result
from studio.providers.llm_claude_code import parse_result

URL = os.environ.get("TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")

USAGE = {"input_tokens": 3, "cache_read_input_tokens": 1000, "cache_creation_input_tokens": 2000,
         "output_tokens": 50}


def test_subscription_result_counts_cache_tokens_as_input():
    out = json.dumps({"subtype": "success", "structured_output": {"a": 1}, "usage": USAGE,
                      "modelUsage": {"claude-opus-5-5": {}}, "total_cost_usd": 0.05})
    r = parse_result(out, "", 0, "claude-opus-5-5")
    assert (r.input_tokens, r.cache_read_tokens, r.cache_write_tokens, r.output_tokens) == (3003, 1000, 2000, 50)
    assert r.usd == 0.05


def test_agent_result_has_the_same_split():
    out = json.dumps({"subtype": "success", "result": "ok", "session_id": "s", "usage": USAGE,
                      "total_cost_usd": 0.5})
    r = parse_agent_result(out, "", 0, "sonnet")
    assert (r.input_tokens, r.cache_read_tokens, r.cache_write_tokens) == (3003, 1000, 2000)


def test_tts_usage_prices_characters_per_provider():
    settings = {"tts": {"provider": "elevenlabs", "elevenlabs": {"model": "eleven_v3"},
                        "prices_usd_per_1k_chars": {"elevenlabs": 0.08}}}
    u = ledger.tts_usage(settings, 550)
    assert (u.provider, u.model, u.characters, u.usd) == ("elevenlabs", "eleven_v3", 550, 0.044)
    assert ledger.tts_usage({"tts": {"provider": "kokoro"}}, 550).usd == 0


def test_kind_of():
    assert ledger.kind_of(TTSUsage("k", "", 1, 0)) == "tts"
    assert ledger.kind_of(AgentResult("t", "s", "m", 0, 0, 0)) == "agent"
    assert ledger.kind_of(LLMResult({}, "m", 0, 0, 0)) == "llm"


class _Plain:
    def complete_json(self, **kw):
        return LLMResult({"ok": True}, "claude-opus-5-5", 10, 20, 0.01, cache_write_tokens=8)


class _Web(_Plain):
    def research_json(self, *, progress=None, **kw):
        if progress:
            progress("searching")
        return LLMResult({"web": True}, "claude-opus-5-5", 100, 20, 0.2)


def test_recorded_keeps_the_llms_shape_and_skips_without_a_database():
    plain = ledger.recorded(_Plain(), {}, "topics", {"slug": "demo"})
    assert not hasattr(plain, "research_json")          # topics.research then works offline, as before
    assert plain.complete_json(system="", prompt="", schema={}, model="m", effort="low").data == {"ok": True}
    web = ledger.recorded(_Web(), {}, "research", "demo")
    seen = []
    assert web.research_json(system="", prompt="", schema={}, model="m", effort="low",
                             progress=seen.append).data == {"web": True}
    assert seen == ["searching"]
    assert ledger.recorded(web, {}, "other") is web


@pytest.fixture
def conn():
    from studio import db
    c = db.connect(URL)
    c.execute("drop schema public cascade; create schema public")
    db.migrate(c)
    yield c
    c.close()


@needs_db
def test_recorded_writes_a_row_with_no_story(conn):
    llm = ledger.recorded(_Plain(), {"database_url": URL, "llm": {"provider": "claude-code"}}, "research", "demo")
    llm.complete_json(system="", prompt="", schema={}, model="m", effort="low")
    row = conn.execute("select * from costs").fetchone()
    assert (row["story_id"], row["channel"], row["stage"], row["kind"], row["provider"]) == \
        (None, "demo", "research", "llm", "claude-code")
    assert (row["input_tokens"], row["cache_write_tokens"], float(row["usd"])) == (10, 8, 0.01)


@needs_db
def test_budgets_count_claude_spend_of_the_channel_but_not_voice(conn):
    from studio import pipeline
    conn.execute("insert into channels (slug, enabled) values ('demo', true), ('other', true)")
    sid = conn.execute("insert into stories (channel, topic) values ('demo', 't') returning id").fetchone()["id"]
    ledger.insert(conn, LLMResult({}, "m", 0, 0, 1.0), provider="p", stage="script", story_id=sid)
    ledger.insert(conn, TTSUsage("elevenlabs", "v3", 1000, 0.08), provider="p", stage="voice", story_id=sid)
    ledger.insert(conn, LLMResult({}, "m", 0, 0, 0.5), provider="p", stage="research", channel="demo")
    ledger.insert(conn, AgentResult("t", "s", "m", 0, 0, 2.0), provider="p", stage="render", channel="other")
    assert pipeline.cost_today(conn) == pytest.approx(3.5)
    assert pipeline.channel_cost_today(conn, "demo") == pytest.approx(1.5)
    assert pipeline.channel_cost_today(conn, "other") == pytest.approx(2.0)


@needs_db
def test_report_spreads_everything_over_the_finished_videos(conn):
    conn.execute("insert into channels (slug, enabled) values ('demo', true)")
    a, b, prev = [conn.execute("insert into stories (channel, topic, status, meta) values ('demo', %s, %s, %s)"
                               " returning id", (t, st, m)).fetchone()["id"]
                  for t, st, m in (("a", "done", "{}"), ("b", "done", "{}"), ("p", "done", '{"preview": true}'))]
    for sid, usd in ((a, 0.06), (b, 0.10), (prev, 0.08)):
        ledger.insert(conn, LLMResult({}, "m", 100, 10, usd, cache_read_tokens=40), provider="p", stage="script",
                      story_id=sid)
    ledger.insert(conn, TTSUsage("elevenlabs", "v3", 500, 0.04), provider="p", stage="voice", story_id=a)
    ledger.insert(conn, LLMResult({}, "m", 0, 0, 0.2), provider="p", stage="research", channel="demo")
    r = ledger.report(conn, days=1, server_usd_per_day=2.0)
    assert r["videos_finished"] == 2 and r["total_usd"] == pytest.approx(0.48) and r["no_story_usd"] == 0.2
    assert r["per_finished_video"]["mean"] == pytest.approx(0.10)
    assert r["all_in_per_video"] == pytest.approx((0.48 + 2.0) / 2)
    script = next(x for x in r["by_stage"] if x["stage"] == "script")
    assert (script["calls"], script["cache_read_tokens"]) == (3, 120)
    assert next(x for x in r["by_stage"] if x["kind"] == "tts")["characters"] == 500


def test_tokens_of_every_model_the_cli_ran_are_counted():
    """An advisor (or subagent) model shows only in modelUsage, but total_cost_usd charges for it."""
    out = json.dumps({"subtype": "success", "structured_output": {"a": 1}, "usage": USAGE, "total_cost_usd": 0.27,
                      "modelUsage": {
                          "claude-opus-5-5": {"inputTokens": 3, "outputTokens": 50, "cacheReadInputTokens": 1000,
                                              "cacheCreationInputTokens": 2000},
                          "claude-fable-5-2": {"inputTokens": 6409, "outputTokens": 3180}}})
    r = parse_result(out, "", 0, "claude-opus-5-5")
    assert (r.model, r.input_tokens, r.output_tokens, r.cache_read_tokens) == ("claude-opus-5-5", 9412, 3230, 1000)


def test_the_cli_never_loads_the_users_own_settings():
    """The user's ~/.claude settings (an advisor model, hooks, plugins) would run and bill on every call."""
    import inspect
    from studio import claudehost
    from studio.providers import llm_claude_code
    for src in (inspect.getsource(llm_claude_code.ClaudeCodeLLM), inspect.getsource(claudehost)):
        assert src.count('"--setting-sources", ""') >= 2
    assert {"USER", "LOGNAME"} <= set(llm_claude_code.ENV_ALLOW)   # the macOS keychain login needs them
