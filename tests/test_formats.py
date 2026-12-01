"""Formats (shorts / long) in one channel, production limits and hot reload."""
from pathlib import Path

import pytest
import yaml

from studio import config
from tests.test_queue import SETTINGS, URL, StubLLM, conn, make_channel, providers, stub_render  # noqa: F401

ROOT = Path(__file__).resolve().parent.parent


def write_channel(tmp_path, data, slug="multi", prompts=("shorts", "long")):
    d = tmp_path / slug
    for fmt in prompts:
        (d / "prompts" / fmt).mkdir(parents=True, exist_ok=True)
        (d / "prompts" / fmt / "writer.md").write_text(f"{fmt} {{topic}} {{min_lines}}-{{max_lines}} {{niche}}")
        (d / "prompts" / fmt / "reviewer.md").write_text("{script_json}")
    (d / "topics.txt").write_text("one\ntwo\nthree\nfour\nfive\n")
    (d / "channel.yaml").write_text(yaml.safe_dump(data, sort_keys=False))
    return d / "channel.yaml"


def pipe(fmt, lines=None):
    script = {"stage": "script", "role": "llm", "prompt": f"prompts/{fmt}/writer.md"}
    if lines:
        script["lines"] = lines
    return [script,
            {"stage": "review", "role": "llm", "prompt": f"prompts/{fmt}/reviewer.md", "on_fail": "script"},
            {"stage": "voice", "role": "tts"}, {"stage": "render", "role": "render"},
            {"stage": "publish", "role": "publish"}]


def multi(**over):
    data = {"name": "Multi", "topics_file": "topics.txt", "voice": {"name": "v"}, "look": "ocean",
            "niche": "space", "audience": "teens", "publish": {"timezone": "UTC"},
            "video": {"accent": "#FF0000"},
            "formats": {"shorts": {"per_day": 2, "publish": {"slots": ["10:00", "14:00"]}, "pipeline": pipe("shorts")},
                        "long": {"per_week": 1, "publish": {"slots": ["16:30"]}, "pipeline": pipe("long")}}}
    data.update(over)
    return data


# ---------- loading ----------

def test_every_template_and_demo_load_as_before():
    for root in ("templates", "channels"):
        for slug, ch in config.load_channels({"channels_dir": str(ROOT / root)}).items():
            raw = yaml.safe_load((ROOT / root / slug / "channel.yaml").read_text())
            if "formats" in raw:
                continue                       # templates/niche: the formats template
            assert ch["formats"] == {}, slug
            assert config.channel_view(ch, None) is ch
            assert ch["video"] == raw["video"], slug           # no look: colours untouched
            assert ch.get("pipeline") == raw.get("pipeline"), slug
            assert "max_per_day" not in ch and "format" not in ch


def test_niche_template_has_both_formats():
    ch = config.load_channels({"channels_dir": str(ROOT / "templates")})["niche"]
    assert list(ch["formats"]) == ["shorts", "long"]
    long = config.channel_view(ch, "long")
    assert (long["video"]["width"], long["video"]["height"], long["video"]["max_seconds"]) == (1920, 1080, 600)
    assert long["format"] == "long" and long["per_week"] == 2 and long["niche"]


def test_formats_view_merges_and_defaults(tmp_path):
    ch = config.load_channel(write_channel(tmp_path, multi()))
    shorts, long = config.channel_view(ch, "shorts"), config.channel_view(ch, "long")
    assert shorts["video"]["width"] == 1080 and shorts["video"]["fps"] == 30 and shorts["video"]["max_seconds"] == 55
    assert long["video"]["width"] == 1920 and long["video"]["fps"] == 24
    assert shorts["video"]["accent"] == "#FF0000"                  # explicit colour beats the look
    assert shorts["video"]["palette"][0] == "#082F49"              # ocean fills the rest
    assert shorts["pipeline"][0]["lines"] == [4, 7] and long["pipeline"][0]["lines"] == [35, 60]
    assert shorts["publish"]["slots"] == ["10:00", "14:00"] and shorts["publish"]["timezone"] == "UTC"
    assert shorts["per_day"] == 2 and shorts["per_week"] is None
    assert shorts["slug"] == "multi" and shorts["formats"] == {}
    with pytest.raises(ValueError, match="no format"):
        config.channel_view(ch, "reels")


def test_explicit_lines_and_video_win(tmp_path):
    data = multi()
    data["formats"]["long"]["pipeline"] = pipe("long", [20, 30])
    data["formats"]["long"]["video"] = {"max_seconds": 300}
    long = config.channel_view(config.load_channel(write_channel(tmp_path, data)), "long")
    assert long["pipeline"][0]["lines"] == [20, 30] and long["video"]["max_seconds"] == 300


@pytest.mark.parametrize("change, message", [
    (lambda d: d["formats"]["long"]["publish"].update(slots=["14:00"]), "both post at"),
    (lambda d: d["formats"]["long"]["publish"].pop("slots") or d["formats"]["shorts"]["publish"].pop("slots"),
     "both post at"),
    (lambda d: d["formats"]["shorts"].update(per_day=0), "per_day"),
    (lambda d: d["formats"]["shorts"].update(per_week="2"), "per_week"),
    (lambda d: d["formats"].update(reels={}), "unknown format"),
    (lambda d: d["formats"]["shorts"].update(colour="red"), "unknown key"),
    (lambda d: d.update(max_per_day=2), "max_per_day"),
    (lambda d: d.update(planner="serial"), "planner: serial"),
    (lambda d: d["formats"]["long"].update(pipeline=[{"stage": "script", "role": "llm", "prompt": "nope.md"}]),
     "not found"),
    (lambda d: d.update(look="neon"), "unknown look"),
])
def test_bad_formats_are_rejected(tmp_path, change, message):
    data = multi()
    change(data)
    with pytest.raises(ValueError, match=message):
        config.load_channel(write_channel(tmp_path, data))


def test_overlap_in_other_time_zone(tmp_path):
    data = multi()
    data["formats"]["long"]["publish"] = {"slots": ["15:00"], "timezone": "Europe/Paris"}   # 14:00 UTC in winter
    with pytest.raises(ValueError, match="both post at"):
        config.load_channel(write_channel(tmp_path, data))


def test_legacy_limits_validated(tmp_path):
    d = tmp_path / "old"
    (d / "prompts").mkdir(parents=True)
    (d / "prompts" / "w.md").write_text("x")
    data = {"name": "Old", "topics_file": "t.txt", "voice": {}, "video": {}, "max_per_day": 3,
            "pipeline": [{"stage": "script", "role": "llm", "prompt": "prompts/w.md"}]}
    (d / "channel.yaml").write_text(yaml.safe_dump(data))
    assert config.load_channel(d / "channel.yaml")["max_per_day"] == 3
    data["max_per_week"] = -1
    (d / "channel.yaml").write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match="max_per_week"):
        config.load_channel(d / "channel.yaml")


def test_reload_keeps_last_good_config(tmp_path, caplog):
    file = write_channel(tmp_path, multi())
    settings = {"channels_dir": str(tmp_path)}
    good = config.reload_channels(settings, {})
    assert list(good) == ["multi"]
    file.write_text(file.read_text().replace("per_day: 2", "per_day: 5"))
    assert config.reload_channels(settings, good)["multi"]["formats"]["shorts"]["per_day"] == 5
    file.write_text("name: [broken")
    kept = config.reload_channels(settings, good)
    assert kept["multi"] is good["multi"] and "keeping the last good config" in caplog.text
    file.unlink()
    assert config.reload_channels(settings, good) == {}


# ---------- against Postgres ----------

class LongLLM(StubLLM):
    """Writes as many lines as the prompt's {min_lines}-{max_lines} asks for."""

    def complete_json(self, **kw):
        result = super().complete_json(**kw)
        if "lines" in result.data:
            n = int(kw["prompt"].split()[2].split("-")[0])
            result.data["lines"] = [{"say": f"line {i}", "screen": "s"} for i in range(n)]
        return result


def db_channels(tmp_path, data):
    ch = config.load_channel(write_channel(tmp_path, data))
    return {ch["slug"]: ch}


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
def test_fill_starts_one_story_per_format_and_topics_per_format(conn, tmp_path):
    from studio import orchestrator
    channels = db_channels(tmp_path, multi())
    conn.execute("insert into channels (slug, enabled) values ('multi', true)")
    started = orchestrator.fill_channel(conn, channels["multi"], SETTINGS, channels)
    rows = conn.execute("select topic, format, stage from stories order by id").fetchall()
    assert len(started) == 2
    assert [(r["topic"], r["format"], r["stage"]) for r in rows] == [("one", "shorts", "script"),
                                                                      ("one", "long", "script")]
    assert orchestrator.fill_channel(conn, channels["multi"], SETTINGS, channels) == []   # in flight


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
def test_per_day_and_per_week_limits(conn, tmp_path):
    from studio import orchestrator, pipeline
    data = multi()
    data["formats"]["shorts"]["stories_in_flight"] = 5
    data["formats"]["long"]["stories_in_flight"] = 5
    channels = db_channels(tmp_path, data)
    ch = channels["multi"]
    conn.execute("insert into channels (slug, enabled) values ('multi', true)")
    orchestrator.fill_channel(conn, ch, SETTINGS, channels)
    assert pipeline.produced_counts(conn, ch, "shorts") == {"today": 2, "week": 2}
    assert pipeline.produced_counts(conn, ch, "long") == {"today": 1, "week": 1}
    conn.execute("update stories set status = 'done'")
    assert orchestrator.fill_channel(conn, ch, SETTINGS, channels) == []      # limits, not in-flight
    # yesterday's shorts no longer count for today, but long's week still holds
    conn.execute("update stories set created_at = now() - interval '2 days'")
    assert len(orchestrator.fill_channel(conn, ch, SETTINGS, channels)) == 2
    assert pipeline.produced_counts(conn, ch, "shorts") == {"today": 2, "week": 4}
    assert pipeline.produced_counts(conn, ch, "long")["week"] == 1


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
def test_legacy_limits_previews_and_install_limit(conn, tmp_path):
    from studio import orchestrator, pipeline
    channels = make_channel(tmp_path)
    ch = channels["demo"]
    (ch["dir"] / "topics.txt").write_text("a\nb\nc\nd\n")
    ch["stories_in_flight"] = 5
    ch["max_per_day"] = 2
    conn.execute("insert into channels (slug, enabled) values ('demo', true)")
    pipeline.add_story(conn, "demo", "a", meta={"preview": True})            # a preview counts for nothing
    started = orchestrator.fill_channel(conn, ch, SETTINGS, channels)
    topics = [r["topic"] for r in conn.execute("select topic from stories where id = any(%s) order by id",
                                               (started,))]
    assert topics == ["a", "b"]
    assert pipeline.produced_counts(conn, ch, None)["today"] == 2
    ch.pop("max_per_day")
    limited = dict(SETTINGS, limits={**SETTINGS["limits"], "max_videos_per_day": 3})
    assert len(orchestrator.fill_channel(conn, ch, limited, channels)) == 1


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
def test_story_runs_with_its_format_view(conn, tmp_path):
    from studio.worker import drive_story
    channels = db_channels(tmp_path, multi())
    prov = providers(tmp_path, [True])
    prov["llm"] = LongLLM([True])
    seen = []

    def render(**kw):
        seen.append(kw["video"])
        return stub_render(**kw)
    prov["render"] = render
    story = drive_story(conn, SETTINGS, channels, "multi", "mars", providers=prov, format="long")
    assert story["status"] == "done" and story["format"] == "long", story
    assert seen[0]["width"] == 1920 and seen[0]["max_seconds"] == 600
    assert prov["llm"].prompts[0].startswith("long mars 35-60 space")
    with pytest.raises(ValueError, match="no format"):
        drive_story(conn, SETTINGS, channels, "multi", "x", providers=prov, format="reels")
    (tmp_path / "b").mkdir()
    default = drive_story(conn, SETTINGS, channels, "multi", "venus", providers=providers(tmp_path / "b", [True]))
    assert default["format"] == "shorts"


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
def test_story_of_removed_format_waits(conn, tmp_path):
    from studio import pipeline
    channels = db_channels(tmp_path, multi())
    conn.execute("insert into channels (slug, enabled) values ('multi', true)")
    sid = pipeline.add_story(conn, "multi", "x", format="long")
    del channels["multi"]["formats"]["long"]
    assert pipeline.advance(conn, sid, channels, SETTINGS) == "active"
    assert conn.execute("select count(*) as n from jobs").fetchone()["n"] == 0


def test_orchestrator_loop_reloads_channels_every_tick(tmp_path, monkeypatch):
    from studio import health, orchestrator
    file = write_channel(tmp_path, multi())
    settings = {"channels_dir": str(tmp_path), "orchestrator": {"tick_seconds": 0}}
    seen = []

    def tick(conn, settings, channels, notify=None):
        seen.append(channels["multi"]["formats"]["shorts"]["per_day"])
        if len(seen) == 1:
            file.write_text(file.read_text().replace("per_day: 2", "per_day: 4"))
        elif len(seen) == 2:
            file.write_text("name: [broken")
        else:
            raise KeyboardInterrupt
    monkeypatch.setattr(orchestrator, "tick", tick)
    monkeypatch.setattr(health, "start", lambda settings: None)
    monkeypatch.setattr(orchestrator.time, "sleep", lambda s: None)
    with pytest.raises(KeyboardInterrupt):
        orchestrator.run_orchestrator(None, settings, {})
    assert seen == [2, 4, 4]                     # edit picked up; broken file keeps the last good config
