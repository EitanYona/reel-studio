"""Series channels made season by season from approved bibles (TEST_DATABASE_URL for the DB parts)."""
import json
from pathlib import Path

import pytest

from studio import bible, orchestrator, stages
from studio.contracts import StageContext
from tests.test_publish_flow import StubPublisher
from tests.test_queue import SETTINGS, URL, StubTTS, conn, providers, stub_render  # noqa: F401
from tests.test_series import SerialLLM, serial_channel
from tests.test_skills import FakeAgent, _ctx, _fake_probe, _writes_video


@pytest.fixture(autouse=True)
def _no_caption_burn(monkeypatch):
    """These skill renders write a stand-in final.mp4: skip the real caption burn
    (tests/test_captions.py covers it; a failed burn fails the video)."""
    from studio.render import captions
    monkeypatch.setattr(captions, "burn", lambda *a, **k: None)

TEMPLATES = Path(__file__).resolve().parent.parent / "templates" / "niche" / "prompts" / "series"


def make_bible(title="The Lamp", eps=3, cast_name="Mara"):
    return {"title": title, "premise": "A keeper guards a failing lighthouse.", "logline": "One light, one storm.",
            "cast": [{"name": cast_name, "role": "keeper", "look": "red coat, grey braid", "wants": "keep it lit"}],
            "places": [{"name": "Gull Rock", "look": "black rock, white tower"}],
            "rules": ["The lamp never goes fully dark."],
            "arcs": [{"title": "Storm", "summary": "The storm comes.",
                      "episodes": [{"title": f"Beat {i}", "beats": f"beats of {i}", "cliffhanger": f"cliff {i}"}
                                   for i in range(1, eps + 1)]}]}


def bible_channel(tmp_path):
    channels = serial_channel(tmp_path)
    ch = channels["demo"]
    ch["series"] = {"episodes": 3, "bible": True}
    (ch["dir"] / "prompts" / "writer.md").write_text("Ep {episode}/{episodes} {episode_title}: BIBLE {bible}")
    (ch["dir"] / "prompts" / "reviewer.md").write_text("Check {script_json}. BIBLE {bible}")
    return channels


def approve(ch, season, **kw):
    bible.save(ch, season, {**make_bible(**kw), "approved_at": "2026-12-02T10:00:00Z"})


# ---------- no DB ----------

def test_templates_use_bible_and_keep_placeholders():
    for name, keep in (("writer.md", ["{episode_summary}", "{previously}", "{notes}", "{script_json}"]),
                       ("reviewer.md", ["{episode_summary}", "{previously}", "{script_json}"]),
                       ("outline.md", ["{topic}", "{episodes}"])):
        text = (TEMPLATES / name).read_text()
        assert "{bible}" in text and all(k in text for k in keep), name


def _stage_ctx(channel, story):
    return StageContext(story=story, channel=channel, settings={}, workdir=Path("."), llm=None, tts=None,
                        storage=None, render=None, stage={"stage": "script"},
                        load_artifact=lambda kind: None, save_artifact=None, add_cost=None)


def test_bible_value_is_none_without_a_bible(tmp_path):
    ch = serial_channel(tmp_path)["demo"]
    assert stages._base_values(_stage_ctx(ch, {"id": 1, "topic": "t", "meta": {}}))["bible"] == "none"


def test_bible_value_holds_cast_and_episode_beats(tmp_path):
    ch = bible_channel(tmp_path)["demo"]
    approve(ch, 1)
    text = stages._base_values(_stage_ctx(ch, {"id": 1, "topic": "t", "episode": 2, "meta": {"season": 1}}))["bible"]
    assert "Mara" in text and "red coat" in text and "Gull Rock" in text and "beats of 2" in text
    assert "cliff 2" in text and "beats of 1" not in text
    bible.save(ch, 2, make_bible())                           # not approved: its stories cannot run
    with pytest.raises(stages.ProviderError, match="no approved bible"):
        stages._base_values(_stage_ctx(ch, {"id": 1, "topic": "t", "meta": {"season": 2}}))


def test_skill_brief_gets_season_cast_and_places(tmp_path):
    seen = {}

    def act(prompt, cwd, resume):
        seen["brief"] = json.loads((cwd / "brief.json").read_text())
        return _writes_video(prompt, cwd, resume)
    ctx, *_ = _ctx(tmp_path, FakeAgent(act))
    ctx.channel["series"] = {"bible": True}
    approve(ctx.channel, 1)
    ctx.story.update(episode=2, meta={"season": 1})
    data = stages._media_script(ctx)[1]
    stages.render_with_skill(ctx, data, ctx.load_artifact("voice")[1], probe_fn=_fake_probe([2.1]))
    season = seen["brief"]["season"]
    assert season["number"] == 1 and season["episode"] == 2
    assert season["cast"][0]["look"] == "red coat, grey braid" and season["places"][0]["name"] == "Gull Rock"
    # a channel without bibles: no season block
    ctx2, *_ = _ctx(tmp_path / "b", FakeAgent(act))
    stages.render_with_skill(ctx2, data, ctx2.load_artifact("voice")[1], probe_fn=_fake_probe([2.1]))
    assert "season" not in seen["brief"]


# ---------- DB ----------

def _prov(tmp_path):
    (tmp_path / "store").mkdir()
    return {"storage": providers.__globals__["StubStorage"](tmp_path / "store"), "llm": SerialLLM(),
            "tts": StubTTS(), "render": stub_render, "publisher": StubPublisher()}


def _run_all(conn, channels, prov):
    from studio.worker import run_worker
    for _ in range(80):
        conn.execute("update jobs set run_after = now() where status = 'queued'")
        jobs = conn.execute("select role from jobs where status = 'queued' order by story_id").fetchall()
        if not jobs:
            return
        run_worker(jobs[0]["role"], once=True, settings=SETTINGS, channels=channels, conn=conn,
                   providers=prov, worker_id="t")


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
def test_no_approved_season_starts_nothing(conn, tmp_path, caplog):
    channels = bible_channel(tmp_path)
    ch = channels["demo"]
    orchestrator.sync_channels(conn, channels)
    notes = []
    notify = lambda kind, text, **kw: notes.append((kind, text))  # noqa: E731
    caplog.set_level("INFO")
    assert orchestrator.fill_channel(conn, ch, SETTINGS, channels, notify) == []
    assert notes == [] and "out of topics" not in caplog.text            # no bible at all: silent
    bible.save(ch, 1, make_bible())                                        # drafted, not approved
    for _ in range(2):
        assert orchestrator.fill_channel(conn, ch, SETTINGS, channels, notify) == []
    assert len(notes) == 1 and "season 1" in notes[0][1] and "season approve demo" in notes[0][1]
    assert conn.execute("select count(*) as n from stories").fetchone()["n"] == 0


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
def test_season_runs_from_bible_then_next_season(conn, tmp_path):
    from studio.worker import run_worker  # noqa: F401
    channels = bible_channel(tmp_path)
    ch = channels["demo"]
    approve(ch, 1)
    orchestrator.sync_channels(conn, channels)
    notes = []
    notify = lambda kind, text, **kw: notes.append((kind, text))  # noqa: E731
    prov = _prov(tmp_path)

    started = orchestrator.fill_channel(conn, ch, SETTINGS, channels, notify)
    assert len(started) == 1
    root = conn.execute("select * from stories where id = %s", (started[0],)).fetchone()
    assert root["topic"] == "Season 1: The Lamp" and root["meta"]["season"] == 1
    assert orchestrator.fill_channel(conn, ch, SETTINGS, channels, notify) == []      # in flight

    _run_all(conn, channels, prov)
    eps = conn.execute("select * from stories order by episode").fetchall()
    assert [e["episode"] for e in eps] == [1, 2, 3] and {e["series_id"] for e in eps} == {root["id"]}
    assert all(e["meta"]["season"] == 1 for e in eps) and all(e["status"] == "done" for e in eps)
    assert "Beat 2" in eps[1]["topic"]
    assert not any(p.startswith("Plan") for p in prov["llm"].prompts)               # outline: no LLM call
    ep3 = [p for p in prov["llm"].prompts if p.startswith("Ep 3/3")][0]
    assert "Mara" in ep3 and "beats of 3" in ep3 and "cliff 3" in ep3
    assert any(p.startswith("Check") and "Gull Rock" in p for p in prov["llm"].prompts)
    slots = conn.execute("select s.episode from posts p join stories s on s.id = p.story_id order by p.slot_at")
    assert [r["episode"] for r in slots] == [1, 2, 3]
    # bank topics were never started
    assert not conn.execute("select 1 from stories where topic in ('one', 'two')").fetchone()

    # finished, nothing newer: one notice
    for _ in range(2):
        assert orchestrator.fill_channel(conn, ch, SETTINGS, channels, notify) == []
    assert len(notes) == 1 and "season 1" in notes[0][1] and "season draft demo --continue" in notes[0][1]

    # season 2 drafted: waits for approval (one notice), then starts once approved
    bible.save(ch, 2, make_bible(title="The Wreck", eps=2))
    for _ in range(2):
        assert orchestrator.fill_channel(conn, ch, SETTINGS, channels, notify) == []
    assert len(notes) == 2 and "season 2" in notes[1][1] and "approve" in notes[1][1]
    approve(ch, 2, title="The Wreck", eps=2, cast_name="Ivo")
    started = orchestrator.fill_channel(conn, ch, SETTINGS, channels, notify)
    assert len(started) == 1
    _run_all(conn, channels, prov)
    s2 = conn.execute("select * from stories where (meta->>'season')::int = 2 order by episode").fetchall()
    assert [e["episode"] for e in s2] == [1, 2] and all(e["status"] == "done" for e in s2)
    assert any("Ivo" in p for p in prov["llm"].prompts if p.startswith("Ep 2/2"))


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
def test_next_season_waits_for_previous_episodes(conn, tmp_path):
    channels = bible_channel(tmp_path)
    ch = channels["demo"]
    ch["stories_in_flight"] = 5
    approve(ch, 1)
    orchestrator.sync_channels(conn, channels)
    assert len(orchestrator.fill_channel(conn, ch, SETTINGS, channels)) == 1
    approve(ch, 2, title="Two")                       # approved while season 1 still runs
    assert orchestrator.fill_channel(conn, ch, SETTINGS, channels) == []
    conn.execute("update stories set status = 'failed'")
    started = orchestrator.fill_channel(conn, ch, SETTINGS, channels)
    assert len(started) == 1
    assert conn.execute("select topic from stories where id = %s", (started[0],)).fetchone()["topic"] == "Season 2: Two"


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
def test_old_series_channel_still_uses_topics(conn, tmp_path):
    channels = serial_channel(tmp_path)
    orchestrator.sync_channels(conn, channels)
    started = orchestrator.fill_channel(conn, channels["demo"], SETTINGS, channels)
    assert [conn.execute("select topic from stories where id = %s", (i,)).fetchone()["topic"] for i in started] == ["one"]
