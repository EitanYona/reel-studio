"""Queue + end-to-end tests against a real Postgres. Set TEST_DATABASE_URL to run them."""
import json
import os
import shutil
from pathlib import Path

import pytest

from studio.contracts import LLMResult, ProviderError, RenderResult

URL = os.environ.get("TEST_DATABASE_URL")
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")


@pytest.fixture
def conn():
    from studio import db
    c = db.connect(URL)
    c.execute("drop schema public cascade; create schema public")
    db.migrate(c)
    yield c
    c.close()


@pytest.fixture
def story(conn):
    conn.execute("insert into channels (slug, enabled) values ('demo', true)")
    return conn.execute("insert into stories (channel, topic) values ('demo', 't') returning id"
                        ).fetchone()["id"]


def test_migrate_is_idempotent(conn):
    from studio import db
    assert db.migrate(conn) == []


def test_enqueue_twice_is_one_job(conn, story):
    from studio import queue
    assert queue.enqueue(conn, story, "script", "llm") is not None
    assert queue.enqueue(conn, story, "script", "llm") is None
    assert conn.execute("select count(*) as n from jobs").fetchone()["n"] == 1


def test_two_connections_claim_different_jobs(conn, story):
    from studio import db, queue
    queue.enqueue(conn, story, "script", "llm")
    queue.enqueue(conn, story, "review", "llm")
    a, b = db.connect(URL), db.connect(URL)
    try:
        with a.transaction():
            ja = queue.claim(a, "llm", "a")
            jb = queue.claim(b, "llm", "b")   # a's row is still locked: b must skip it
            assert ja and jb and ja["id"] != jb["id"]
        assert queue.claim(b, "llm", "b") is None
    finally:
        a.close()
        b.close()


def test_fail_retries_then_fails(conn, story):
    from studio import queue
    job_id = queue.enqueue(conn, story, "script", "llm")
    for attempt in (1, 2):
        job = queue.claim(conn, "llm", "w")
        assert job["id"] == job_id and job["attempts"] == attempt
        assert queue.fail(conn, job_id, "boom", retryable=True, backoff_seconds=0) == "queued"
    job = queue.claim(conn, "llm", "w")
    assert queue.fail(conn, job["id"], "boom", retryable=True, backoff_seconds=0) == "failed"
    assert queue.claim(conn, "llm", "w") is None


def test_backoff_and_non_retryable(conn, story):
    from studio import queue
    job_id = queue.enqueue(conn, story, "script", "llm")
    queue.claim(conn, "llm", "w")
    queue.fail(conn, job_id, "slow down", retryable=True, backoff_seconds=60)
    assert queue.claim(conn, "llm", "w") is None          # waiting out the backoff
    conn.execute("update jobs set run_after = now() where id = %s", (job_id,))
    queue.claim(conn, "llm", "w")
    assert queue.fail(conn, job_id, "bad input", retryable=False) == "failed"


def test_reclaim_stale(conn, story):
    from studio import queue
    job_id = queue.enqueue(conn, story, "voice", "tts")
    queue.claim(conn, "tts", "w")
    assert queue.reclaim_stale(conn, 30) == []
    conn.execute("update jobs set locked_at = now() - interval '1 hour' where id = %s", (job_id,))
    assert [r["status"] for r in queue.reclaim_stale(conn, 30)] == ["queued"]
    assert queue.claim(conn, "tts", "w")["id"] == job_id


def test_wait_wakes_on_enqueue(conn, story):
    from studio import db, queue
    listener = db.connect(URL)
    try:
        queue.listen(listener, "tts")
        queue.enqueue(conn, story, "voice", "tts")
        assert queue.wait(listener, "tts", 2) is True
        assert queue.wait(listener, "tts", 0.2) is False
    finally:
        listener.close()


# ---------- end to end with stub providers ----------

class StubStorage:
    def __init__(self, root: Path):
        self.root = root

    def put(self, key, local_path):
        (self.root / key).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(local_path, self.root / key)

    def get(self, key, local_path):
        Path(local_path).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(self.root / key, local_path)

    def exists(self, key):
        return (self.root / key).exists()


class StubLLM:
    def __init__(self, reviews):
        self.reviews = list(reviews)   # passed flags, in order
        self.prompts = []

    def complete_json(self, *, system, prompt, schema, model, effort, workdir=None):
        self.prompts.append(prompt)
        if "passed" in schema["properties"]:
            data = {"passed": self.reviews.pop(0), "notes": ["shorter hook"]}
        else:
            data = {"title": "T", "hook": "Hi", "caption": "cap", "hashtags": ["facts", "#fun"],
                    "lines": [{"say": f"line {i}", "screen": f"s{i}"} for i in range(4)]}
        return LLMResult(data=data, model=model, input_tokens=10, output_tokens=20, usd=0.01)


class StubTTS:
    def synthesize(self, *, text, voice, speed, out_path):
        Path(out_path).write_bytes(b"mp3")
        return [{"word": w, "start": i * 0.5, "end": i * 0.5 + 0.4} for i, w in enumerate(text.split())]


def stub_render(*, script, audio, words, out_dir, video):
    (out_dir / "final.mp4").write_bytes(b"mp4")
    (out_dir / "cover.jpg").write_bytes(b"jpg")
    return RenderResult(video=out_dir / "final.mp4", cover=out_dir / "cover.jpg")


def make_channel(tmp_path, max_rounds=2):
    d = tmp_path / "demo"
    (d / "prompts").mkdir(parents=True)
    (d / "prompts" / "writer.md").write_text("Write about {topic} in {max_seconds}s. Notes: {notes} {script_json}")
    (d / "prompts" / "reviewer.md").write_text('Check {script_json} about {topic}. {"keep": "braces"}')
    (d / "topics.txt").write_text("one\ntwo\n")
    return {"demo": {
        "slug": "demo", "dir": d, "name": "Demo", "language": "en", "enabled": True,
        "topics_file": "topics.txt", "stories_in_flight": 1,
        "voice": {"name": "v", "speed": 1.0}, "video": {"max_seconds": 45},
        "review": {"max_rounds": max_rounds},
        "pipeline": [
            {"stage": "script", "role": "llm", "prompt": "prompts/writer.md", "model": "write"},
            {"stage": "review", "role": "llm", "prompt": "prompts/reviewer.md", "model": "check",
             "on_fail": "script"},
            {"stage": "voice", "role": "tts"},
            {"stage": "render", "role": "render"}]}}


SETTINGS = {"llm": {"provider": "stub", "models": {"write": "m-w", "check": "m-c"}},
            "limits": {"daily_budget_usd": 5}, "workers": {}, "orchestrator": {}}


def providers(tmp_path, reviews):
    (tmp_path / "store").mkdir()
    return {"storage": StubStorage(tmp_path / "store"), "llm": StubLLM(reviews),
            "tts": StubTTS(), "render": stub_render}


def test_run_once_rewrites_then_finishes(conn, tmp_path):
    from studio.worker import drive_story
    channels = make_channel(tmp_path)
    prov = providers(tmp_path, [False, True])
    story = drive_story(conn, SETTINGS, channels, "demo", "octopus hearts", providers=prov)
    assert story["status"] == "done", story
    arts = {r["kind"]: r for r in conn.execute("select * from artifacts where story_id = %s", (story["id"],))}
    assert arts["script"]["version"] == 2 and arts["review"]["meta"]["passed"] is True
    assert arts["video"]["files"] == ["final.mp4", "cover.jpg", "post.txt"]
    post = (tmp_path / "store" / arts["video"]["key_prefix"] / "post.txt").read_text()
    assert post == "cap\n\n#facts #fun\n"
    words = json.loads((tmp_path / "store" / arts["voice"]["key_prefix"] / "words.json").read_text())
    assert len(words) == 8
    rewrite_prompt = prov["llm"].prompts[2]
    assert "- shorter hook" in rewrite_prompt and '"title": "T"' in rewrite_prompt
    assert '{"keep": "braces"}' in prov["llm"].prompts[1]
    kinds = {r["kind"]: r["n"] for r in conn.execute("select kind, count(*) as n from costs group by kind")}
    assert kinds == {"llm": 4, "tts": 1}       # script, review, script, review; the voice's characters
    stages_ = [r["stage"] for r in conn.execute("select stage from costs where kind = 'llm' order by id")]
    assert stages_ == ["script", "review", "script", "review"]


def test_run_once_parks_when_rounds_exhausted(conn, tmp_path):
    from studio.worker import drive_story
    story = drive_story(conn, SETTINGS, make_channel(tmp_path, max_rounds=1), "demo", "x",
                        providers=providers(tmp_path, [False, False]))
    assert story["status"] == "parked"


def test_non_retryable_error_fails_story(conn, tmp_path):
    from studio.worker import drive_story
    prov = providers(tmp_path, [True])

    class Broken(StubTTS):
        def synthesize(self, **kw):
            raise ProviderError("bad voice", retryable=False)
    prov["tts"] = Broken()
    story = drive_story(conn, SETTINGS, make_channel(tmp_path), "demo", "x", providers=prov)
    assert story["status"] == "failed" and "bad voice" in story["note"]


def test_orchestrator_fills_channel_and_respects_budget(conn, tmp_path):
    from studio import orchestrator
    channels = make_channel(tmp_path)
    orchestrator.tick(conn, SETTINGS, channels)
    rows = conn.execute("select topic from stories").fetchall()
    assert [r["topic"] for r in rows] == ["one"]
    orchestrator.tick(conn, SETTINGS, channels)          # already in flight: nothing new
    assert conn.execute("select count(*) as n from jobs").fetchone()["n"] == 1
    conn.execute("insert into costs (provider, usd) values ('x', 6)")
    orchestrator.tick(conn, SETTINGS, channels)
    job = conn.execute("select run_after > now() + interval '1 minute' as later from jobs").fetchone()
    assert job["later"] is True
