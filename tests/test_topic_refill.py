"""Automatic topic refill (studio/refill.py): every enabled channel keeps topics.bank_size unused
topics. Needs Postgres (TEST_DATABASE_URL)."""
import os
import threading
import time

import pytest

from studio.contracts import LLMResult
from studio.providers.llm_fake import FakeLLM
from tests.test_queue import URL, conn, make_channel  # noqa: F401 - fixture

pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")

SETTINGS = {"database_url": URL, "llm": {"provider": "fake", "models": {"write": "m-w", "check": "m-c"}},
            "limits": {}, "workers": {}, "orchestrator": {}}


@pytest.fixture(autouse=True)
def _no_leftover_threads():
    yield
    from studio import refill
    refill.wait(10)


class CountingLLM(FakeLLM):
    """FakeLLM that counts research calls (the schema with `brief`)."""

    def __init__(self):
        self.research_calls = 0

    def complete_json(self, **kw):
        if "brief" in kw["schema"].get("properties", {}):
            self.research_calls += 1
        return super().complete_json(**kw)


class FixedLLM(FakeLLM):
    """Proposes a fixed list of ideas."""

    def __init__(self, ideas):
        self.ideas = ideas

    def complete_json(self, **kw):
        if "topics" in kw["schema"].get("properties", {}):
            return LLMResult(data={"topics": [{"topic": t, "why": "w"} for t in self.ideas]},
                             model="fixed", input_tokens=0, output_tokens=0, usd=0.0)
        return super().complete_json(**kw)


class BrokenLLM(FakeLLM):
    def complete_json(self, **kw):
        raise RuntimeError("LLM is down")


def demo(conn, tmp_path, enabled=True, topics="one\ntwo\n"):  # noqa: F811
    channels = make_channel(tmp_path)
    (channels["demo"]["dir"] / "topics.txt").write_text(topics)
    conn.execute("insert into channels (slug, enabled) values ('demo', %s)", (enabled,))
    return channels


def test_refill_tops_up_to_bank_size_exactly(conn, tmp_path):  # noqa: F811
    from studio import refill
    ch = demo(conn, tmp_path)["demo"]
    added = refill.refill(conn, SETTINGS, ch, llm=FakeLLM())
    assert len(added) == 8 and refill.fewest_unused(conn, ch) == 10
    assert refill.bank(conn, ch)[:2] == ["one", "two"]
    assert not (ch["dir"] / "research.md").exists()                   # nothing written to ./channels
    assert conn.execute("select count(*) as n from channel_research").fetchone()["n"] == 1
    assert refill.refill(conn, SETTINGS, ch, llm=FakeLLM()) == []     # at 10: nothing to do
    conn.execute("insert into stories (channel, topic) values ('demo', 'one')")
    assert len(refill.refill(conn, SETTINGS, ch, llm=FakeLLM())) == 1
    assert refill.fewest_unused(conn, ch) == 10
    rows = conn.execute("select source, why from channel_topics").fetchall()
    assert len(rows) == 9 and all(r["source"] == "auto" and r["why"] for r in rows)


def test_bank_size_from_settings_and_channel(conn, tmp_path):  # noqa: F811
    from studio import refill
    ch = demo(conn, tmp_path)["demo"]
    assert refill.bank_size({}, ch) == 10
    assert refill.bank_size({"topics": {"bank_size": 4}}, ch) == 4
    assert refill.bank_size({"topics": {"bank_size": 4}}, dict(ch, topic_bank=6)) == 6
    with pytest.raises(ValueError):
        refill.bank_size({}, dict(ch, topic_bank="lots"))
    assert len(refill.refill(conn, {**SETTINGS, "topics": {"bank_size": 5}}, ch, llm=FakeLLM())) == 3


def test_no_refill_when_full_or_disabled(conn, tmp_path):  # noqa: F811
    from studio import refill
    channels = demo(conn, tmp_path, enabled=False)
    assert refill.check(conn, SETTINGS, channels, set()) == []                       # disabled
    full = "\n".join(f"topic {i}" for i in range(10)) + "\n"
    (channels["demo"]["dir"] / "topics.txt").write_text(full)
    assert refill.check(conn, SETTINGS, channels, {"demo"}) == []                    # 10 unused
    assert refill.check(conn, dict(SETTINGS, topics={"bank_size": 0}), channels, {"demo"}) == []
    assert conn.execute("select count(*) as n from channel_topics").fetchone()["n"] == 0


def test_check_starts_one_background_refill(conn, tmp_path):  # noqa: F811
    from studio import refill
    channels = demo(conn, tmp_path)
    assert refill.check(conn, SETTINGS, channels, {"demo"}) == ["demo"]
    refill.wait(10)
    assert refill.fewest_unused(conn, channels["demo"]) == 10
    assert refill.check(conn, SETTINGS, channels, {"demo"}) == []


def test_research_reused_when_fresh_and_redone_when_old(conn, tmp_path):  # noqa: F811
    from studio import refill
    ch = demo(conn, tmp_path)["demo"]
    conn.execute("insert into channel_research (channel, brief) values ('demo', '- stored brief')")
    llm = CountingLLM()
    refill.refill(conn, SETTINGS, ch, llm=llm)
    assert llm.research_calls == 0                                    # 1 day old: reused
    conn.execute("update channel_research set created_at = now() - interval '4 days'")
    conn.execute("insert into stories (channel, topic) values ('demo', 'one')")
    refill.refill(conn, SETTINGS, ch, llm=llm)
    assert llm.research_calls == 1                                    # older than 3 days: again
    assert conn.execute("select count(*) as n from channel_research").fetchone()["n"] == 2
    assert not (ch["dir"] / "research.md").exists()
    assert "stored brief" not in refill.recent_research(conn, ch)


def test_research_md_used_when_fresh(conn, tmp_path):  # noqa: F811
    from studio import refill
    ch = demo(conn, tmp_path)["demo"]
    md = ch["dir"] / "research.md"
    md.write_text("# Research\n\n- file brief\n")
    llm = CountingLLM()
    refill.refill(conn, SETTINGS, ch, llm=llm)
    assert llm.research_calls == 0 and "file brief" in refill.recent_research(conn, ch)
    old = time.time() - 4 * 86400
    os.utime(md, (old, old))
    assert refill.recent_research(conn, ch) is None


def test_dedupe_against_used_and_bank_topics(conn, tmp_path):  # noqa: F811
    from studio import refill
    ch = demo(conn, tmp_path)["demo"]
    conn.execute("insert into stories (channel, topic, status) values ('demo', 'Old story', 'done')")
    conn.execute("insert into channel_topics (channel, topic) values ('demo', 'Auto earlier')")
    llm = FixedLLM(["ONE", "old story", "auto EARLIER", "Fresh A", "Fresh A", "Fresh B"])
    added = refill.refill(conn, SETTINGS, ch, llm=llm)
    assert [a["topic"] for a in added] == ["Fresh A", "Fresh B"]       # fewer than asked: a warning
    assert refill.bank(conn, ch) == ["one", "two", "Auto earlier", "Fresh A", "Fresh B"]


def test_failed_refill_waits_an_hour(conn, tmp_path, monkeypatch):  # noqa: F811
    from studio import providers, refill
    channels = demo(conn, tmp_path)
    monkeypatch.setattr(providers, "make_llm", lambda settings: BrokenLLM())
    assert refill.check(conn, SETTINGS, channels, {"demo"}) == ["demo"]
    refill.wait(10)
    state = conn.execute("select * from topic_refills where channel = 'demo'").fetchone()
    assert state["failed_at"] is not None and "LLM is down" in state["error"]
    assert refill.check(conn, SETTINGS, channels, {"demo"}) == []      # cooling down
    conn.execute("update topic_refills set failed_at = now() - interval '61 minutes'")
    monkeypatch.setattr(providers, "make_llm", lambda settings: FakeLLM())
    assert refill.check(conn, SETTINGS, channels, {"demo"}) == ["demo"]
    refill.wait(10)
    state = conn.execute("select * from topic_refills where channel = 'demo'").fetchone()
    assert state["failed_at"] is None and state["ok_at"] is not None
    assert refill.fewest_unused(conn, channels["demo"]) == 10


def test_problem_notice_once_a_day(conn, tmp_path):  # noqa: F811
    from studio import refill
    channels = demo(conn, tmp_path, topics="")
    conn.execute("insert into topic_refills (channel, failed_at, error) values ('demo', now(), 'boom')")
    sent = []
    notify = lambda event, text, video=None: sent.append((event, text))  # noqa: E731
    refill.check(conn, SETTINGS, channels, {"demo"}, notify)
    refill.check(conn, SETTINGS, channels, {"demo"}, notify)
    assert len(sent) == 1 and sent[0][0] == "problem" and "demo" in sent[0][1] and "boom" in sent[0][1]
    conn.execute("update topic_refills set notified_on = current_date - 1")
    refill.check(conn, SETTINGS, channels, {"demo"}, notify)
    assert len(sent) == 2
    refill.check(conn, SETTINGS, channels, set(), notify)              # a disabled channel: no notice
    conn.execute("update topic_refills set notified_on = null, failed_at = null")
    refill.check(conn, SETTINGS, dict(channels), {"demo"}, None)
    assert len(sent) == 2                                              # no failure: no notice


def test_orchestrator_picks_db_topics_after_file_topics(conn, tmp_path):  # noqa: F811
    from studio import orchestrator
    channels = demo(conn, tmp_path)
    conn.execute("insert into channel_topics (channel, topic) values ('demo', 'auto one'), ('demo', 'TWO')")
    assert orchestrator.read_topics(channels["demo"], conn) == ["one", "two", "auto one"]
    assert orchestrator.read_topics(channels["demo"]) == ["one", "two"]
    conn.execute("insert into stories (channel, topic, status) values ('demo', 'one', 'done'),"
                 " ('demo', 'two', 'done')")
    orchestrator.fill_channel(conn, channels["demo"], SETTINGS, channels)
    assert conn.execute("select topic from stories where status = 'active'").fetchone()["topic"] == "auto one"
    from studio.cli_channels import unused_topics
    assert unused_topics(conn, channels["demo"], None) == []


def test_tick_does_not_wait_for_a_slow_refill(conn, tmp_path, monkeypatch):  # noqa: F811
    from studio import orchestrator, refill
    channels = demo(conn, tmp_path)
    release, entered = threading.Event(), threading.Event()

    def slow(conn, settings, channel, llm=None):
        entered.set()
        release.wait(20)
        return []
    monkeypatch.setattr(refill, "refill", slow)
    t0 = time.monotonic()
    orchestrator.tick(conn, SETTINGS, channels)
    assert time.monotonic() - t0 < 5 and entered.wait(5) and refill.running("demo")
    orchestrator.tick(conn, SETTINGS, channels)                        # one refill per channel
    assert len([t for t in threading.enumerate() if t.name == "refill-demo"]) == 1
    release.set()
    refill.wait(10)
    assert not refill.running("demo")
