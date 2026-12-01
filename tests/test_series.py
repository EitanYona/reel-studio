"""Serial channels and pipeline-as-config (TEST_DATABASE_URL for the DB parts)."""
from pathlib import Path

import pytest

from studio import config
from studio.contracts import LLMResult
from tests.test_publish_flow import PUBLISH, StubPublisher
from tests.test_queue import SETTINGS, URL, StubTTS, conn, make_channel, providers, stub_render  # noqa: F401


class SerialLLM:
    def __init__(self):
        self.prompts = []

    def complete_json(self, *, system, prompt, schema, model, effort, workdir=None):
        self.prompts.append(prompt)
        props = schema["properties"]
        if "episodes" in props:
            data = {"series_title": "Lamp", "logline": "l",
                    "episodes": [{"title": f"E{i}", "summary": f"sum {i}"} for i in range(1, 4)]}
        elif "passed" in props:
            data = {"passed": True, "notes": []}
        else:
            data = {"title": "T", "hook": "h", "caption": "c", "hashtags": [],
                    "lines": [{"say": f"l{i}", "screen": "s"} for i in range(4)]}
        return LLMResult(data=data, model=model, input_tokens=1, output_tokens=1, usd=0.0)


def serial_channel(tmp_path):
    channels = make_channel(tmp_path)
    ch = channels["demo"]
    (ch["dir"] / "prompts" / "outline.md").write_text("Plan {topic}: exactly {episodes} episodes")
    (ch["dir"] / "prompts" / "writer.md").write_text("Ep {episode}/{episodes} {episode_title}: {previously}")
    ch["series"] = {"episodes": 3}
    ch["pipeline"].insert(0, {"stage": "outline", "role": "llm", "prompt": "prompts/outline.md", "model": "write"})
    ch["pipeline"].append({"stage": "publish", "role": "publish"})
    ch["publish"] = PUBLISH
    return channels


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
def test_series_spawns_episodes_and_publishes_in_order(conn, tmp_path):
    from studio.worker import drive_story, run_worker
    channels = serial_channel(tmp_path)
    (tmp_path / "store").mkdir()
    prov = {"storage": providers.__globals__["StubStorage"](tmp_path / "store"), "llm": SerialLLM(),
            "tts": StubTTS(), "render": stub_render, "publisher": StubPublisher()}
    root = drive_story(conn, SETTINGS, channels, "demo", "a lighthouse", providers=prov)
    assert root["status"] == "done"
    eps = conn.execute("select id, episode, series_id, status, topic from stories order by episode").fetchall()
    assert [e["episode"] for e in eps] == [1, 2, 3] and {e["series_id"] for e in eps} == {root["id"]}
    assert "episode 2: E2" in eps[1]["topic"]
    # run every queued job, episode 3 first where possible: it must still go out after episode 2
    for _ in range(40):
        jobs = conn.execute("select role from jobs where status = 'queued' and run_after <= now()"
                            " order by story_id desc").fetchall()
        if not jobs:
            break
        run_worker(jobs[0]["role"], once=True, settings=SETTINGS, channels=channels, conn=conn,
                   providers=prov, worker_id="t")
        conn.execute("update jobs set run_after = now() where status = 'queued' and stage = 'publish'")
    slots = conn.execute("select s.episode from posts p join stories s on s.id = p.story_id order by p.slot_at"
                         ).fetchall()
    assert [r["episode"] for r in slots] == [1, 2, 3]
    assert len([p for p in prov["llm"].prompts if p.startswith("Plan")]) == 1          # one outline call
    ep3 = [p for p in prov["llm"].prompts if p.startswith("Ep 3/3")][0]
    assert "Episode 1, E1: sum 1" in ep3 and "Episode 2, E2: sum 2" in ep3


def test_per_gate_max_rounds():
    from datetime import datetime, timedelta

    from studio.pipeline import next_stage
    t = datetime(2026, 1, 1)
    ch = {"review": {"max_rounds": 5}, "pipeline": [
        {"stage": "script", "role": "llm"},
        {"stage": "hook_check", "handler": "review", "role": "llm", "on_fail": "script", "max_rounds": 1}]}
    arts = {"script": {"created_at": t, "version": 2, "meta": {}},
            "hook_check": {"created_at": t + timedelta(1), "version": 2, "meta": {"passed": False}}}
    assert next_stage({}, arts, ch)[0] == "parked"


def write_channel(root: Path, slug: str, pipeline: str) -> None:
    d = root / slug
    (d / "prompts").mkdir(parents=True)
    (d / "prompts" / "w.md").write_text("x")
    (d / "channel.yaml").write_text(
        "name: X\ntopics_file: t.txt\nvoice: {name: v}\nvideo: {width: 1080}\npipeline:\n" + pipeline)


def test_config_validates_handlers_prompts_and_lines(tmp_path):
    ok = "  - {stage: draft, handler: script, role: llm, prompt: prompts/w.md, lines: [10, 20]}\n"
    write_channel(tmp_path, "a", ok)
    assert config.load_channels({"channels_dir": str(tmp_path)})["a"]["pipeline"][0]["handler"] == "script"
    for i, (bad, msg) in enumerate([
            ("  - {stage: dance, role: llm}\n", "unknown handler"),
            ("  - {stage: script, role: llm, prompt: prompts/nope.md}\n", "not found"),
            ("  - {stage: script, role: llm, prompt: prompts/w.md, lines: [9, 3]}\n", "lines")]):
        root = tmp_path / f"bad{i}"
        write_channel(root, "b", bad)
        with pytest.raises(ValueError, match=msg):
            config.load_channels({"channels_dir": str(root)})


def test_channel_new_from_template(tmp_path):
    repo = Path(__file__).resolve().parent.parent
    settings = {"templates_dir": str(repo / "templates"), "channels_dir": str(tmp_path)}
    names = config.list_templates(settings)
    assert {"facts", "serial", "longform"} <= set(names)
    for name in names:
        dest = config.new_channel(settings, f"my-{name}", name)
        assert (dest / "channel.yaml").is_file() and not (dest / "README.md").exists()
    loaded = config.load_channels(settings)
    assert all(ch["enabled"] is False for ch in loaded.values())
    with pytest.raises(ValueError, match="already exists"):
        config.new_channel(settings, "my-facts", "facts")
    with pytest.raises(ValueError, match="bad channel slug"):
        config.new_channel(settings, "My Channel", "facts")
    with pytest.raises(ValueError, match="no template"):
        config.new_channel(settings, "x", "nope")


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
def test_episode_after_done_unposted_episode_is_not_held(conn, tmp_path):
    """Publisher turned on mid-series: episode 1 is done without a post; episode 2 must not wait."""
    from datetime import datetime, timezone
    from types import SimpleNamespace

    from studio import pipeline
    from studio.orchestrator import sync_channels
    from studio.stages import _wait_for_previous_episode
    sync_channels(conn, {"demo": {"enabled": True}})
    root = pipeline.add_story(conn, "demo", "p")
    conn.execute("update stories set series_id = id, episode = 1, status = 'done' where id = %s", (root,))
    ep2 = pipeline.add_story(conn, "demo", "p2", series_id=root, episode=2)
    story = conn.execute("select * from stories where id = %s", (ep2,)).fetchone()
    _wait_for_previous_episode(SimpleNamespace(story=story, conn=conn))     # no Defer raised
    conn.execute("update stories set status = 'active' where id = %s", (root,))
    from studio.contracts import Defer
    with pytest.raises(Defer):
        _wait_for_previous_episode(SimpleNamespace(story=story, conn=conn))
    assert datetime.now(timezone.utc)
