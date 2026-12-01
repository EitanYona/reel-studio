"""Preview runs: no publishing, no limits, optional cut to a few seconds (TEST_DATABASE_URL for the DB parts)."""
import json

import pytest

from studio.stages import preview_cut
from tests.test_publish_flow import StubPublisher, channel_with_publish
from tests.test_queue import SETTINGS, URL, conn, providers, stub_render  # noqa: F401

SCRIPT = {"title": "T", "lines": [{"say": "one two three four five", "screen": "a"},
                                  {"say": "six seven eight nine ten", "screen": "b"},
                                  {"say": "eleven twelve", "screen": "c"}]}


def test_preview_cut_keeps_leading_lines_that_fit():
    assert preview_cut(SCRIPT, None) is SCRIPT
    assert [l["screen"] for l in preview_cut(SCRIPT, 4)["lines"]] == ["a", "b"]     # 10.4 words
    assert [l["screen"] for l in preview_cut(SCRIPT, 1)["lines"]] == ["a"]          # at least one line
    assert len(preview_cut(SCRIPT, 60)["lines"]) == 3
    assert len(SCRIPT["lines"]) == 3                                                # not changed in place


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
def test_preview_never_publishes(conn, tmp_path):
    from studio import orchestrator, pipeline
    from studio.worker import drive_story
    channels = channel_with_publish(tmp_path)
    prov = providers(tmp_path, [True])
    prov["publisher"] = StubPublisher()
    story = drive_story(conn, SETTINGS, channels, "demo", "x", providers=prov, publish=False,
                        preview_seconds=1)
    assert story["status"] == "done", story
    assert story["meta"] == {"preview": True, "preview_seconds": 1.0}
    kinds = {r["kind"] for r in conn.execute("select kind from artifacts where story_id = %s", (story["id"],))}
    assert "publish" not in kinds and "video" in kinds
    assert prov["publisher"].calls == [] and conn.execute("select count(*) as n from posts").fetchone()["n"] == 0
    voice = conn.execute("select * from artifacts where kind = 'voice'").fetchone()
    words = json.loads((tmp_path / "store" / voice["key_prefix"] / "words.json").read_text())
    assert len(words) == 2                       # only the first script line ("line 0") was voiced
    # the orchestrator (any process) also sees the preview without publish stages
    assert pipeline.advance(conn, story["id"], channels, SETTINGS) == "done"
    conn.execute("update stories set status = 'active' where id = %s", (story["id"],))
    assert pipeline.advance(conn, story["id"], channels, SETTINGS) == "done"
    # and the preview's topic is still unused for the real channel
    channels["demo"]["stories_in_flight"] = 1
    (channels["demo"]["dir"] / "topics.txt").write_text("x\n")
    assert len(orchestrator.fill_channel(conn, channels["demo"], SETTINGS, channels)) == 1


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
@pytest.mark.parametrize("fmt", ["shorts", "long"])
def test_created_channel_previews_with_the_shipped_prompts(conn, tmp_path, fmt):
    """channel create -> preview, with templates/niche prompts and the fake LLM (the onboarding path)."""
    from pathlib import Path

    from studio import channelgen, config
    from studio.providers.llm_fake import FakeLLM
    from studio.worker import drive_story
    root = Path(__file__).resolve().parent.parent
    dest = channelgen.create_channel({"templates_dir": str(root / "templates")}, "space", niche="space",
                                     audience="teens", dest_root=tmp_path,
                                     formats={"shorts": {"per_day": 2}, "long": {"per_week": 1}})
    channels = config.load_channels({"channels_dir": str(dest.parent)})
    prov = providers(tmp_path, [])
    prov["llm"] = FakeLLM()
    seen = []
    prov["render"] = lambda **kw: seen.append(kw) or stub_render(**kw)
    story = drive_story(conn, SETTINGS, channels, "space", "black holes", providers=prov, format=fmt,
                        publish=False, preview_seconds=20)
    assert story["status"] == "done", story
    script = conn.execute("select meta from artifacts where kind = 'script'").fetchone()["meta"]
    assert script["lines"] >= (35 if fmt == "long" else 4)
    voiced = len(seen[0]["script"]["lines"])
    assert (1 <= voiced < script["lines"]) if fmt == "long" else voiced == script["lines"]   # about 20 s
    assert seen[0]["video"]["width"] == (1920 if fmt == "long" else 1080)


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
def test_job_of_removed_channel_waits(conn, tmp_path):
    from studio import pipeline, queue
    from studio.worker import process_job
    channels = channel_with_publish(tmp_path)
    conn.execute("insert into channels (slug, enabled) values ('demo', true)")
    sid = pipeline.add_story(conn, "demo", "x")
    pipeline.advance(conn, sid, channels, SETTINGS)
    job = queue.claim(conn, "llm", "w")
    assert process_job(conn, job, SETTINGS, {}, providers(tmp_path, [])) is False
    row = conn.execute("select status, attempts, run_after > now() as later from jobs").fetchone()
    assert row["status"] == "queued" and row["later"] is True
    assert conn.execute("select status from stories").fetchone()["status"] == "active"
