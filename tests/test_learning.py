"""Learning loop: daily config, scheduling, learner, topic refill, and the whole loop end to end:
fake numbers for published posts -> the learner writes a playbook -> the next script's prompt has it."""
from datetime import datetime, timedelta, timezone

import pytest

from studio.providers.llm_fake import FakeLLM
from tests.test_publish_flow import StubPublisher
from tests.test_queue import SETTINGS, URL, conn, make_channel, providers  # noqa: F401 - fixtures

DAILY = {"at": "00:00", "learn": {"min_new": 1}, "trends": {"max_searches": 3, "promote": True},
         "topics_refill": {"below": 5, "to": 8}}


class RecordingLLM(FakeLLM):
    def __init__(self):
        self.calls = []

    def complete_json(self, **kw):
        self.calls.append(kw)
        return super().complete_json(**kw)


# ---------- config (no database) ----------

def test_parse_daily_defaults_and_errors():
    from studio.tasks import parse_daily
    assert parse_daily(None, "d") == {}
    got = parse_daily({"learn": True, "trends": True, "topics_refill": True}, "d")
    assert got == {"at": "06:00", "learn": {"min_new": 1}, "trends": {"max_searches": 5, "promote": True},
                   "topics_refill": {"below": 10, "to": 20}}
    assert "learn" not in parse_daily({"learn": False, "at": "7:5"}, "d")
    for bad, word in (({"learnn": True}, "unknown"), ({"at": "25:00"}, "at"),
                      ({"trends": {"max_searches": 50}}, "max_searches"),
                      ({"topics_refill": {"below": 10, "to": 5}}, "must be more")):
        with pytest.raises(ValueError, match=word):
            parse_daily(bad, "d")


def test_channel_create_has_daily_and_update_keeps_it(tmp_path):
    from studio.channelgen import create_channel
    from studio.cli import main
    from studio.config import load_channel
    from tests.test_cli import write_settings
    settings = {"templates_dir": "templates", "channels_dir": str(tmp_path / "channels")}
    import shutil
    from pathlib import Path
    shutil.copytree(Path(__file__).resolve().parent.parent / "templates", tmp_path / "templates")
    settings["templates_dir"] = str(tmp_path / "templates")
    fmts = {"shorts": {"per_day": 2, "platforms": ["youtube"]}}
    d = create_channel(settings, "space", niche="space", audience="teens", formats=fmts)
    ch = load_channel(d / "channel.yaml")
    assert ch["daily"]["learn"] == {"min_new": 1} and ch["daily"]["topics_refill"] == {"below": 10, "to": 30}
    # switch trends on with the CLI, then re-run create --update: the daily block survives
    cfg = write_settings(tmp_path, "postgresql://unused")
    text = cfg.read_text().replace("channels_dir: channels", f"channels_dir: {tmp_path / 'channels'}")
    cfg.write_text(text if "channels_dir" in text else text + f"\nchannels_dir: {tmp_path / 'channels'}\n")
    assert main(["--config", str(cfg), "channel", "daily", "space", "--trends", "on", "--max-searches", "3",
                 "--learn", "off"]) == 0
    ch = load_channel(d / "channel.yaml")
    assert ch["daily"]["trends"]["max_searches"] == 3 and "learn" not in ch["daily"]
    create_channel(settings, "space", niche="space", audience="teens and adults", formats=fmts, update=True)
    ch = load_channel(d / "channel.yaml")
    assert ch["audience"] == "teens and adults" and ch["daily"]["trends"]["max_searches"] == 3


def test_playbook_goes_into_prompts_without_placeholder():
    from studio.stages import _with_playbook, fill
    values = {"topic": "x", "playbook": "Do {topic} more"}
    t = _with_playbook("Write about {topic}.", values)
    rest = {k: v for k, v in values.items() if k != "playbook"}
    out = fill(fill(t, rest), {"playbook": values["playbook"]})
    assert "Write about x." in out and "Do {topic} more" in out   # playbook text is not expanded
    assert _with_playbook("Write.", {"playbook": ""}) == "Write."
    assert _with_playbook("A {playbook} B", values) == "A {playbook} B"


def test_owner_sections_survive():
    from studio.learning import owner_sections
    text = "## Working\n- a\n\n## OWNER DECISION: tone\nKeep it calm.\n\n## Try next\n1. x"
    assert owner_sections(text) == ["## OWNER DECISION: tone\nKeep it calm."]


# ---------- database ----------

pytestmark_db = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


def _settings(**extra):
    s = dict(SETTINGS)
    s["llm"] = {"provider": "fake", "models": {"write": "m-w", "check": "m-c", "learn": "m-strong"}}
    s.update(extra)
    return s


def _channels(tmp_path):
    channels = make_channel(tmp_path)
    ch = channels["demo"]
    (ch["dir"] / "prompts" / "writer.md").write_text("Topic: {topic}\nWrite it in {max_seconds}s. {notes}")
    ch["pipeline"].append({"stage": "publish", "role": "publish"})
    ch["publish"] = {"timezone": "UTC", "slots": ["00:00", "06:00", "12:00", "18:00"], "days_ahead": 2,
                     "lead_minutes": 0, "platforms": [{"platform": "youtube"}]}
    ch["niche"], ch["audience"], ch["daily"] = "ocean animals", "curious kids", dict(DAILY)
    return channels


def _drain(conn, settings, channels, prov, roles=("publish", "llm"), rounds=20):
    """Run the workers once per role until nothing runnable is left (jobs first, then tasks)."""
    from studio.worker import run_worker
    for _ in range(rounds):
        if not any(run_worker(r, once=True, settings=settings, channels=channels, conn=conn,
                              providers=prov, worker_id=f"t-{r}") for r in roles):
            return


@pytestmark_db
def test_schedule_once_a_day(conn, tmp_path):
    from studio import tasks
    from studio.orchestrator import sync_channels
    channels = _channels(tmp_path)
    channels["demo"]["daily"] = dict(DAILY, at="06:00")
    sync_channels(conn, channels)
    early = datetime(2026, 12, 1, 5, 59, tzinfo=timezone.utc)
    assert tasks.schedule(conn, channels, _settings(), now=early) == []
    at = early + timedelta(minutes=2)
    assert len(tasks.schedule(conn, channels, _settings(), now=at)) == 3
    assert tasks.schedule(conn, channels, _settings(), now=at + timedelta(hours=5)) == []
    rows = conn.execute("select task, key from channel_tasks order by id").fetchall()
    assert [(r["task"], r["key"]) for r in rows] == [("learn", "2026-12-01"), ("trends", "2026-12-01"),
                                                     ("topics_refill", "2026-12-01")]
    # the next day: today's tasks again, and yesterday's leftovers are skipped, not run late
    assert len(tasks.schedule(conn, channels, _settings(), now=at + timedelta(days=1))) == 3
    left = conn.execute("select count(*) as n from channel_tasks where key = '2026-12-01' and status = 'skipped'"
                        ).fetchone()["n"]
    assert left == 3
    # a channel that is off gets no daily tasks
    conn.execute("update channels set enabled = false")
    assert tasks.schedule(conn, channels, _settings(), now=at + timedelta(days=2)) == []


@pytestmark_db
def test_learner_skips_without_new_numbers_and_budget_only_alerts(conn, tmp_path):
    from studio import tasks
    from studio.orchestrator import sync_channels
    channels = _channels(tmp_path)
    sync_channels(conn, channels)
    llm = RecordingLLM()
    prov = {"llm": llm, "storage": None, "notify": None}
    tid = tasks.add_task(conn, "demo", "learn", "manual-1")
    task = conn.execute("update channel_tasks set status = 'running' where id = %s returning *", (tid,)).fetchone()
    assert tasks.process_task(conn, task, _settings(), channels, prov)
    row = conn.execute("select status, result from channel_tasks where id = %s", (tid,)).fetchone()
    assert row["status"] == "done" and "skipped" in row["result"] and llm.calls == []
    # over the channel budget: an alert, and the learner still runs on the same model
    sent = []
    conn.execute("insert into costs (channel, provider, usd) values ('demo', 'x', 9)")
    channels["demo"]["budget"] = {"daily_usd": 1}
    tid = tasks.add_task(conn, "demo", "learn", "manual-2")
    task = conn.execute("update channel_tasks set status = 'running' where id = %s returning *", (tid,)).fetchone()
    prov["notify"] = lambda e, t, video=None: sent.append((e, t))
    assert tasks.process_task(conn, task, _settings(), channels, prov)
    assert conn.execute("select status from channel_tasks where id = %s", (tid,)).fetchone()["status"] == "done"
    assert sent[0][0] == "problem" and "same model" in sent[0][1]


@pytestmark_db
def test_the_loop_numbers_to_playbook_to_next_script(conn, tmp_path):
    """Done-test: fake numbers for three published posts -> learn writes a playbook naming the best
    one -> the next story's writer and reviewer prompts include it; refill and trends run once."""
    from studio import learning, tasks, topics
    from studio.worker import drive_story
    channels = _channels(tmp_path)
    llm = RecordingLLM()
    prov = providers(tmp_path, [])
    prov.update(llm=llm, publisher=StubPublisher(), notify=None)
    settings = _settings()
    ids = []
    for t in ("Octopus hearts", "Shark teeth", "Jellyfish age"):
        story = drive_story(conn, settings, channels, "demo", t, providers=prov)
        assert story["status"] == "done", story
        ids.append(story["id"])
    # they went out 25 hours ago (distinct slots), and the fake source gives clearly different numbers
    for i, sid in enumerate(ids):
        conn.execute("update posts set slot_at = now() - interval '25 hours' - %s * interval '1 minute'"
                     " where story_id = %s", (i, sid))
    settings["metrics"] = {"provider": "fake", "fake": {"by_story": {
        ids[0]: {"views": 9000, "shares": 300, "saves": 200}, ids[1]: {"views": 120}, ids[2]: {"views": 800}}}}
    settings["publish"] = {"provider": "fake"}
    made = tasks.schedule(conn, channels, settings)
    kinds = {r["task"] for r in conn.execute("select task from channel_tasks")}
    assert len(made) == 4 and kinds == {"metrics", "learn", "trends", "topics_refill"}
    _drain(conn, settings, channels, prov)
    status = {r["task"]: (r["status"], r["result"], r["last_error"])
              for r in conn.execute("select * from channel_tasks")}
    assert all(s[0] == "done" for s in status.values()), status
    # numbers stored at the 24h checkpoint, one row per post
    rows = conn.execute("select story_id, checkpoint, views from post_metrics order by story_id").fetchall()
    assert [(r["checkpoint"], r["views"]) for r in rows] == [("24h", 5400), ("24h", 72), ("24h", 480)]
    # the learner ran on the strongest model and named the best and the worst video
    learn_call = next(c for c in llm.calls if "playbook" in c["schema"]["properties"])
    assert learn_call["model"] == "m-strong" and "views=5400" in learn_call["prompt"]
    book = learning.playbook(conn, "demo")
    assert 'More like "Octopus hearts"' in book and 'Less like "Shark teeth"' in book
    assert "Shark teeth" in learning.latest_doc(conn, "demo", "failed-directions.md")
    assert "Hot now" in learning.latest_doc(conn, "demo", "trends.md")
    # trends promoted one topic to the front, refill topped the bank up to 8 unused, none repeated
    promoted = status["trends"][1]["promoted"]
    bank = topics.bank(conn, channels["demo"])
    assert promoted and bank[0] == promoted
    left = topics.unused(conn, channels["demo"])
    assert len(left) == 8 and not {t.lower() for t in left} & {"octopus hearts", "shark teeth", "jellyfish age"}
    refill_call = next(c for c in llm.calls if "topics" in c["schema"]["properties"])
    assert "More like" in refill_call["prompt"] and refill_call["model"] == "m-strong"
    # the next story: writer and reviewer prompts carry the playbook
    llm.calls.clear()
    story = drive_story(conn, settings, channels, "demo", "Whale songs", providers=prov)
    assert story["status"] == "done"
    writer, reviewer = llm.calls[0]["prompt"], llm.calls[1]["prompt"]
    assert 'More like "Octopus hearts"' in writer and 'More like "Octopus hearts"' in reviewer
    # once a day: scheduling again queues no daily task, and the learner has nothing new to read
    again = tasks.schedule(conn, channels, settings)
    assert not conn.execute("select 1 from channel_tasks where id = any(%s) and task <> 'metrics'",
                            (again or [0],)).fetchone()


def test_turn_cap_is_not_retried():
    import json

    from studio.contracts import ProviderError
    from studio.providers.agent_claude_code import parse_agent_result
    out = json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True})
    with pytest.raises(ProviderError) as e:
        parse_agent_result(out, "", 1, "m")
    assert e.value.retryable is False


@pytestmark_db
def test_learn_commands(tmp_path, monkeypatch, capsys, conn):
    import json

    from studio import learning
    from tests.test_cli import run, write_settings
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STUDIO_CONFIG", str(write_settings(tmp_path, URL)))
    rc, data, _ = run(capsys, "channel", "create", "space", "--niche", "space", "--audience", "teens", "--json")
    assert rc == 0, data
    rc, data, _ = run(capsys, "learn", "run", "space", "--task", "learn", "--json")
    assert rc == 0 and data["queued"]["learn"]
    learning.save_doc(conn, "space", "playbook.md", "## Working\n- short hooks")
    rc, data, _ = run(capsys, "learn", "show", "space", "--json")
    assert rc == 0 and "short hooks" in data["docs"]["playbook.md"]["text"]
    assert data["tasks"][0]["task"] == "learn" and data["daily"]["learn"] == {"min_new": 1}
    rc, data, _ = run(capsys, "learn", "export", "space", "--json")
    assert rc == 0 and data["written"] == ["channels/space/learning/playbook.md"]
    assert "short hooks" in (tmp_path / "channels/space/learning/playbook.md").read_text()
    rc, data, _ = run(capsys, "channel", "daily", "space", "--refill-below", "50", "--refill-to", "10", "--json")
    assert rc == 1 and "must be more" in data["error"]
    json.dumps(data)


@pytestmark_db
def test_task_heartbeat_and_wakeup(conn):
    """The long-running worker path: add_task wakes a listening worker of its role, and a running
    task's locked_at is kept fresh by the heartbeat on channel_tasks."""
    import time

    from studio import db, queue, tasks
    from studio.worker import _Heartbeat
    conn.execute("insert into channels (slug, enabled) values ('demo', true)")
    listener = db.connect(URL)
    queue.listen(listener, "llm")
    tid = tasks.add_task(conn, "demo", "learn", "k1")
    assert queue.wait(listener, "llm", 2) is True
    task = queue.claim(conn, "llm", "w", table="channel_tasks")
    assert task["id"] == tid
    conn.execute("update channel_tasks set locked_at = now() - interval '1 hour' where id = %s", (tid,))
    with _Heartbeat({"database_url": URL}, tid, every=0.1, table="channel_tasks"):
        time.sleep(0.5)
    fresh = conn.execute("select locked_at > now() - interval '1 minute' as ok from channel_tasks where id = %s",
                         (tid,)).fetchone()["ok"]
    assert fresh
    listener.close()
