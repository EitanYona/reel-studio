"""The sample approved in setup becomes the first video's script (topics.keep_sample, pipeline.adopt_sample).
Pure tests run anywhere; the orchestrator one needs Postgres (TEST_DATABASE_URL)."""
import json

import pytest

from studio import pipeline, topics
from studio.onboard import actions

SCRIPT = {"title": "The city that sank", "lines": [{"say": "One night the sea came in."}, {"say": "By dawn it was gone."}]}
PIPE = [{"stage": "script", "role": "llm"}, {"stage": "review", "role": "llm"}, {"stage": "voice", "role": "tts"}]


def channel(tmp_path):
    (tmp_path / "topics.txt").write_text("The city that sank\n")
    return {"slug": "sea", "dir": tmp_path, "topics_file": "topics.txt"}


class FakeConn:
    def __init__(self):
        self.calls = []

    def execute(self, sql, params=()):
        self.calls.append((sql, params))


class FakeStorage:
    def __init__(self):
        self.put_keys = {}

    def put(self, key, path):
        self.put_keys[key] = json.loads(path.read_text())


def test_a_sample_is_used_only_once_it_is_kept(tmp_path):
    ch = channel(tmp_path)
    with pytest.raises(ValueError):
        topics.keep_sample(ch)                                   # nothing written yet
    topics.save_sample(ch, "The city that sank", {"script": SCRIPT, "outline": None})
    assert topics.kept_sample(ch, "The city that sank") is None  # written, not approved
    topics.keep_sample(ch)
    assert topics.kept_sample(ch, "the CITY that sank")["script"] == SCRIPT
    assert topics.kept_sample(ch, "Another idea") is None
    topics.sample_used(ch, 7)
    assert topics.kept_sample(ch, "The city that sank") is None  # once only
    with pytest.raises(ValueError):
        topics.keep_sample(ch)


def test_a_new_sample_replaces_the_kept_one(tmp_path):
    ch = channel(tmp_path)
    topics.save_sample(ch, "The city that sank", {"script": SCRIPT})
    topics.keep_sample(ch)
    topics.save_sample(ch, "Another idea", {"script": SCRIPT})
    assert topics.kept_sample(ch, "The city that sank") is None
    assert topics.kept_sample(ch, "Another idea") is None


def test_adopt_sample_saves_the_script_as_the_story_artifact(tmp_path):
    ch = channel(tmp_path)
    topics.save_sample(ch, "The city that sank", {"script": SCRIPT})
    topics.keep_sample(ch)
    conn, store = FakeConn(), FakeStorage()
    assert pipeline.adopt_sample(conn, 5, ch, {"pipeline": PIPE}, "The city that sank", store)
    assert store.put_keys == {"stories/5/script/1/script.json": SCRIPT}
    (sql, params), = conn.calls
    assert "insert into artifacts" in sql and params[:3] == (5, "script", "stories/5/script/1/")
    assert topics.kept_sample(ch, "The city that sank") is None                     # used
    assert not pipeline.adopt_sample(FakeConn(), 6, ch, {"pipeline": PIPE}, "The city that sank", store)


def test_adopt_sample_with_an_outline_stage(tmp_path):
    ch = channel(tmp_path)
    pipe = [{"stage": "outline", "role": "llm"}] + PIPE
    topics.save_sample(ch, "The city that sank", {"script": SCRIPT})               # no outline in it
    topics.keep_sample(ch)
    assert not pipeline.adopt_sample(FakeConn(), 5, ch, {"pipeline": pipe}, "The city that sank", FakeStorage())
    outline = {"series_title": "Sunk", "episodes": [{"title": "One"}]}
    topics.save_sample(ch, "The city that sank", {"script": SCRIPT, "outline": outline})
    topics.keep_sample(ch)
    conn, store = FakeConn(), FakeStorage()
    assert pipeline.adopt_sample(conn, 5, ch, {"pipeline": pipe}, "The city that sank", store)
    assert [p[1] for _, p in conn.calls] == ["outline", "script"]                  # in pipeline order
    assert store.put_keys["stories/5/outline/1/outline.json"] == outline


def test_adopt_sample_leaves_a_pipeline_it_does_not_fit(tmp_path):
    ch = channel(tmp_path)
    topics.save_sample(ch, "The city that sank", {"script": SCRIPT})
    topics.keep_sample(ch)
    other_first = [{"stage": "brief", "role": "llm"}] + PIPE
    assert not pipeline.adopt_sample(FakeConn(), 5, ch, {"pipeline": other_first}, "The city that sank", FakeStorage())
    assert topics.kept_sample(ch, "The city that sank") is not None                 # still there


def test_the_setup_action_keeps_the_sample(tmp_path):
    spec = actions.build("sample_keep", {"slug": "sea"}, tmp_path)
    assert spec.argv[-4:] == ["topics", "keep-sample", "sea", "--json"]


# ---------- the first video starts from the kept sample (Postgres) ----------

from tests.test_queue import SETTINGS, URL, conn, make_channel  # noqa: E402,F401 - fixture

needs_db = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


@needs_db
def test_the_first_video_starts_from_the_kept_sample(conn, tmp_path):  # noqa: F811
    from studio import orchestrator
    channels = make_channel(tmp_path)
    ch = channels["demo"]
    (ch["dir"] / "topics.txt").write_text("one\ntwo\n")
    conn.execute("insert into channels (slug, enabled) values ('demo', true)")
    topics.save_sample(ch, "one", {"script": SCRIPT})
    topics.keep_sample(ch)
    settings = {**SETTINGS, "storage": {"provider": "local", "path": str(tmp_path / "data")}}
    started = orchestrator.fill_channel(conn, ch, settings, channels)
    story = conn.execute("select * from stories where id = %s", (started[0],)).fetchone()
    assert story["topic"] == "one" and story["stage"] == "review"
    arts = {r["kind"]: r for r in conn.execute("select * from artifacts where story_id = %s", (story["id"],))}
    assert set(arts) == {"script"} and arts["script"]["meta"]["from_sample"] is True
    assert topics.kept_sample(ch, "one") is None
