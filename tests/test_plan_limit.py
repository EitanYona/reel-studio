"""Claude subscription: no dollar limit, a stop at a percent of the plan; API key: dollars."""
import json
import time

import pytest
from tests.test_queue import URL, conn  # noqa: F401 - a fresh database

from studio import claudehost, ledger, orchestrator, pipeline
from studio.contracts import LLMResult
from studio.providers.llm_claude_code import read_output


pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


@pytest.fixture
def db(conn):  # noqa: F811
    conn.execute("insert into channels (slug, enabled) values ('demo', true)")
    return conn


def result(usd=0.0, used=None, resets_in=3600):
    plan = None if used is None else {"seven_day": {"used": used, "resets_at": time.time() + resets_in}}
    return LLMResult(data={}, model="m", input_tokens=1, output_tokens=1, usd=usd, plan=plan)


def test_stream_output_carries_plan_usage():
    event = {"type": "rate_limit_event", "rate_limit_info": {"unifiedWindows": {
        "seven_day": {"utilization": 0.58, "resetsAt": 1797037200}}}}
    out = "\n".join(json.dumps(e) for e in ({"type": "system"}, event, {"type": "result", "subtype": "success"}))
    r, plan = read_output(out)
    assert r["subtype"] == "success" and plan == {"seven_day": {"used": 0.58, "resets_at": 1797037200.0}}
    assert read_output('{"type": "result"}') == ({"type": "result"}, None)


def test_subscription_spend_is_never_limited_by_dollars(db):
    ledger.insert(db, result(usd=500), provider="claude-code", channel="demo")
    settings = {"limits": {"daily_budget_usd": 100}}
    assert pipeline.over_budget(db, settings, {"slug": "demo", "budget": {"daily_usd": 1}}) is None
    ledger.insert(db, result(usd=100), provider="anthropic", channel="demo")
    assert "daily budget $100" in pipeline.over_budget(db, settings)


def test_plan_percent_stops_until_the_window_resets(db):
    ledger.insert(db, result(used=0.41), provider="claude-code")
    assert pipeline.over_budget(db, {"limits": {}}) is None
    assert pipeline.over_budget(db, {"limits": {"plan_usage_percent": 50}}) is None
    why, until = pipeline.over_plan(db, {"limits": {"plan_usage_percent": 40}})
    assert "41%" in why and until.timestamp() > time.time()
    ledger.insert(db, result(used=0.9, resets_in=-1), provider="claude-code")    # that window has reset
    assert pipeline.over_plan(db, {"limits": {"plan_usage_percent": 40}}) is None


def test_raising_the_limit_releases_held_jobs(db):
    ledger.insert(db, result(used=0.41), provider="claude-code")
    channels = {"demo": {"slug": "demo"}}
    story = pipeline.add_story(db, "demo", "a topic")
    db.execute("insert into jobs (story_id, stage, role) values (%s, 'script', 'llm')", (story,))
    low = {"limits": {"plan_usage_percent": 40}}
    why = pipeline.over_budget(db, low)
    orchestrator._hold_llm_jobs(db, why, pipeline.hold_until(db, low))
    ready = "select count(*) as n from jobs where run_after <= now()"
    assert db.execute(ready).fetchone()["n"] == 0
    orchestrator._release_held(db, low, channels)
    assert db.execute(ready).fetchone()["n"] == 0
    orchestrator._release_held(db, {"limits": {"plan_usage_percent": 60}}, channels)
    assert db.execute(ready).fetchone()["n"] == 1


def test_bridge_streams_only_when_asked():
    req = {"system": "s", "schema": "{}", "model": "m", "effort": "low"}
    assert "stream-json" not in claudehost.command(req, "claude")       # an older image
    assert "stream-json" in claudehost.command({**req, "stream": True}, "claude")
