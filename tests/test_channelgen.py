"""studio channel create: a channel from niche, audience, formats and look."""
from pathlib import Path

import pytest

from studio import channelgen, config

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = {"templates_dir": str(ROOT / "templates")}
BOTH = {"shorts": {"per_day": 3, "platforms": ["youtube", "tiktok", "instagram", "facebook"]},
        "long": {"per_week": 2, "platforms": ["youtube"]}}


def create(tmp_path, **kw):
    args = dict(niche="surprising space facts", audience="curious teens: and adults", formats=BOTH)
    args.update(kw)
    return channelgen.create_channel(SETTINGS, "space", dest_root=tmp_path, **args)


def test_create_both_formats(tmp_path):
    dest = create(tmp_path, look="paper", timezone="Europe/London", voice="am_adam")
    ch = config.load_channel(dest / "channel.yaml")
    assert ch["enabled"] is False and ch["name"] == "Space" and ch["look"] == "paper"
    assert ch["audience"] == "curious teens: and adults" and ch["voice"]["name"] == "am_adam"
    shorts, long = config.channel_view(ch, "shorts"), config.channel_view(ch, "long")
    assert shorts["publish"]["slots"] == ["10:00", "14:00", "18:00"] and shorts["per_day"] == 3
    assert [p["platform"] for p in shorts["publish"]["platforms"]] == ["youtube", "tiktok", "instagram", "facebook"]
    assert long["publish"]["slots"] == ["16:30"] and long["per_week"] == 2
    assert long["publish"]["timezone"] == "Europe/London" and long["video"]["text"] == "#1F2937"
    assert (dest / "prompts" / "long" / "writer.md").is_file() and (dest / "topics.txt").read_text() == ""


def test_same_answers_are_a_no_op_and_other_answers_need_update(tmp_path):
    dest = create(tmp_path)
    (dest / "topics.txt").write_text("kept\n")
    (dest / "prompts" / "shorts" / "writer.md").write_text("my own {topic}")
    before = (dest / "channel.yaml").stat().st_mtime_ns
    assert create(tmp_path) == dest and (dest / "channel.yaml").stat().st_mtime_ns == before
    with pytest.raises(ValueError, match="--update"):
        create(tmp_path, look="ember")
    create(tmp_path, look="ember", update=True)
    assert config.load_channel(dest / "channel.yaml")["look"] == "ember"
    assert (dest / "topics.txt").read_text() == "kept\n"
    assert (dest / "prompts" / "shorts" / "writer.md").read_text() == "my own {topic}"


def test_update_adds_a_format(tmp_path):
    dest = create(tmp_path, formats={"shorts": {"per_day": 1}})
    assert not (dest / "prompts" / "long").exists()
    assert config.load_channel(dest / "channel.yaml")["formats"]["shorts"]["publish"]["slots"] == ["12:00"]
    create(tmp_path, formats={"shorts": {"per_day": 1}, "long": {"per_week": 1}}, update=True)
    assert list(config.load_channel(dest / "channel.yaml")["formats"]) == ["shorts", "long"]


def test_derived_slots_avoid_each_other(tmp_path):
    assert channelgen.derive_slots(2) == ["10:00", "18:00"]
    assert channelgen.derive_slots(5) == ["09:00", "12:00", "15:00", "18:00", "21:00"]
    dest = create(tmp_path, formats={"shorts": {"per_day": 1, "slots": ["16:30"]}, "long": {"per_week": 1}})
    ch = config.load_channel(dest / "channel.yaml")
    assert ch["formats"]["long"]["publish"]["slots"] == ["16:45"]


@pytest.mark.parametrize("kw, message", [
    ({"formats": {}}, "at least one format"),
    ({"formats": {"reels": {}}}, "unknown format"),
    ({"formats": {"shorts": {"per_day": 0}}}, "per_day"),
    ({"look": "neon"}, "unknown look"),
    ({"niche": " "}, "niche"),
    ({"timezone": "Mars/Base"}, "time zone"),
])
def test_bad_answers(tmp_path, kw, message):
    with pytest.raises(ValueError, match=message):
        create(tmp_path, **kw)
    assert not (tmp_path / "space").exists()          # nothing half-made is left behind


def test_bad_slug(tmp_path):
    with pytest.raises(ValueError, match="slug"):
        channelgen.create_channel(SETTINGS, "Bad Slug", niche="n", audience="a", formats=BOTH, dest_root=tmp_path)


SERIES = {"series": {"episodes": 6, "per_day": 2, "platforms": ["youtube", "tiktok"]}}


def test_create_series_channel(tmp_path):
    dest = create(tmp_path, formats=SERIES, look="ocean", timezone="Europe/London", language="de")
    ch = config.load_channel(dest / "channel.yaml")           # the config validator accepts it
    assert ch["formats"] == {} and ch["series"] == {"episodes": 6, "bible": True, "telling": "narrator"} and ch["stories_in_flight"] == 1
    assert ch["niche"] == "surprising space facts" and ch["look"] == "ocean" and ch["language"] == "de"
    assert ch["video"]["width"] == 1080 and ch["video"]["height"] == 1920 and ch["video"]["max_seconds"] == 55
    assert ch["video"]["palette"]                             # filled from the look
    assert ch["publish"]["slots"] == ["10:00", "18:00"] and ch["publish"]["timezone"] == "Europe/London"
    assert [p["platform"] for p in ch["publish"]["platforms"]] == ["youtube", "tiktok"]
    assert ch["max_per_day"] == 2
    assert [s["stage"] for s in ch["pipeline"]] == ["outline", "script", "review", "voice", "render", "publish"]
    for name in ("outline", "writer", "reviewer"):
        text = (dest / "prompts" / "series" / f"{name}.md").read_text()
        assert "{niche}" in text and "{episodes}" in text
    assert not (dest / "prompts" / "shorts").exists()


def test_series_defaults_and_idempotence(tmp_path):
    dest = create(tmp_path, formats={"series": {}})
    ch = config.load_channel(dest / "channel.yaml")
    assert ch["series"] == {"episodes": 10, "bible": True, "telling": "narrator"} and ch["max_per_day"] == 1 and ch["publish"]["slots"] == ["12:00"]
    assert [p["platform"] for p in ch["publish"]["platforms"]] == ["youtube", "tiktok", "instagram"]
    before = (dest / "channel.yaml").stat().st_mtime_ns
    assert create(tmp_path, formats={"series": {}}) == dest
    assert (dest / "channel.yaml").stat().st_mtime_ns == before
    with pytest.raises(ValueError, match="--update"):
        create(tmp_path, formats={"series": {"episodes": 5}})
    create(tmp_path, formats={"series": {"episodes": 5}}, update=True)
    assert config.load_channel(dest / "channel.yaml")["series"] == {"episodes": 5, "bible": True, "telling": "narrator"}
    create(tmp_path, formats={"shorts": {"per_day": 1}}, update=True)     # and back to a formats channel
    ch = config.load_channel(dest / "channel.yaml")
    assert list(ch["formats"]) == ["shorts"] and "series" not in ch


def test_update_keeps_an_older_series_without_bibles(tmp_path):
    """An existing series channel.yaml with no series.bible must not gain bible: true on --update
    (its episodes would stop until someone approves a bible); the value it has is kept."""
    dest = create(tmp_path, formats={"series": {"episodes": 6}})
    file = dest / "channel.yaml"
    file.write_text(file.read_text().replace("  bible: true\n", "").replace("  telling: narrator\n", ""))  # as made before
    assert "bible" not in config.load_channel(file)["series"]
    create(tmp_path, formats={"series": {"episodes": 8}}, update=True)
    assert config.load_channel(file)["series"] == {"episodes": 8}
    file.write_text(file.read_text().replace("episodes: 8\n", "episodes: 8\n  bible: false\n"))
    create(tmp_path, formats={"series": {"episodes": 9}}, update=True)
    assert config.load_channel(file)["series"] == {"episodes": 9, "bible": False}
    create(tmp_path, formats={"shorts": {"per_day": 1}}, update=True)    # a formats channel turned
    create(tmp_path, formats={"series": {}}, update=True)                # into a series is new: bibles
    assert config.load_channel(file)["series"] == {"episodes": 10, "bible": True, "telling": "narrator"}


@pytest.mark.parametrize("formats, message", [
    ({"series": {"episodes": 1}}, "2 to 60"),
    ({"series": {"episodes": 61}}, "2 to 60"),
    ({"series": {"per_week": 2}}, "unknown key"),
    ({"series": {}, "shorts": {}}, "cannot be combined"),
])
def test_bad_series_answers(tmp_path, formats, message):
    with pytest.raises(ValueError, match=message):
        create(tmp_path, formats=formats)
    assert not (tmp_path / "space").exists()
