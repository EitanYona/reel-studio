"""Script preview of a waiting idea (dashboard Up next, "Write the script"): pipeline.writing_steps /
is_script_only / adopt_script, refill.write_script / script_previews, status.video and _upnext, and
POST /api/topics/script. Pure tests run anywhere; the rest need Postgres (TEST_DATABASE_URL)."""
import json
from datetime import datetime, timedelta

import pytest

from studio import pipeline
from tests.test_queue import SETTINGS, URL, conn, make_channel, providers  # noqa: F401 - fixture

needs_db = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")

T0 = datetime(2026, 1, 1, 12, 0, 0)
FULL = [
    {"stage": "outline", "role": "llm"},
    {"stage": "script", "role": "llm"},
    {"stage": "review", "role": "llm", "on_fail": "script"},
    {"stage": "voice", "role": "tts"},
    {"stage": "render", "role": "render"},
    {"stage": "publish", "role": "publish"},
]
SCRIPT_ONLY = {"id": 1, "channel": "demo", "topic": "x", "format": None,
               "meta": {"preview": True, "script_only": True}}


def art(minute, version=1, **meta):
    return {"created_at": T0 + timedelta(minutes=minute), "version": version, "meta": meta}


# ---------- pure ----------

def test_writing_steps_are_the_leading_llm_steps():
    assert [e["stage"] for e in pipeline.writing_steps(FULL)] == ["outline", "script", "review"]
    # an llm step after a non-llm one is not a writing step
    late = [{"stage": "script", "role": "llm"}, {"stage": "voice", "role": "tts"},
            {"stage": "polish", "role": "llm"}]
    assert [e["stage"] for e in pipeline.writing_steps(late)] == ["script"]
    assert pipeline.writing_steps([{"stage": "voice", "role": "tts"}]) == []
    assert pipeline.writing_steps([]) == []


def test_is_script_only():
    assert pipeline.is_script_only(SCRIPT_ONLY)
    assert not pipeline.is_script_only({"meta": {"preview": True}})
    assert not pipeline.is_script_only({"meta": None})
    assert not pipeline.is_script_only({})


def test_story_channel_cuts_a_script_only_story_to_the_writing_steps():
    channels = {"demo": {"slug": "demo", "name": "Demo", "pipeline": FULL}}
    view = pipeline.story_channel(channels, SCRIPT_ONLY)
    assert [e["stage"] for e in view["pipeline"]] == ["outline", "script", "review"]
    preview = pipeline.story_channel(channels, dict(SCRIPT_ONLY, meta={"preview": True}))
    assert [e["stage"] for e in preview["pipeline"]] == ["outline", "script", "review", "voice", "render"]
    real = pipeline.story_channel(channels, dict(SCRIPT_ONLY, meta={}))
    assert len(real["pipeline"]) == 6
    assert channels["demo"]["pipeline"] is FULL and len(FULL) == 6        # config not changed in place


def test_story_channel_cuts_the_format_view():
    channels = {"demo": {"slug": "demo", "name": "Demo", "pipeline": FULL,
                         "formats": {"shorts": {}, "long": {"pipeline": FULL[1:]}}}}
    view = pipeline.story_channel(channels, dict(SCRIPT_ONLY, format="long"))
    assert [e["stage"] for e in view["pipeline"]] == ["script", "review"]
    view = pipeline.story_channel(channels, dict(SCRIPT_ONLY, format=None))      # the first format
    assert [e["stage"] for e in view["pipeline"]] == ["outline", "script", "review"]


def test_next_stage_of_a_script_only_story_is_done_after_the_review():
    channels = {"demo": {"slug": "demo", "name": "Demo", "review": {"max_rounds": 2}, "pipeline": FULL[1:]}}
    view = pipeline.story_channel(channels, SCRIPT_ONLY)
    assert pipeline.next_stage(SCRIPT_ONLY, {}, view)[0] == "script"
    assert pipeline.next_stage(SCRIPT_ONLY, {"script": art(1)}, view)[0] == "review"
    stage, _ = pipeline.next_stage(SCRIPT_ONLY, {"script": art(1), "review": art(2, passed=False)}, view)
    assert stage == "script"                                                    # a failed review still rewrites
    assert pipeline.next_stage(SCRIPT_ONLY, {"script": art(1), "review": art(2, passed=True)}, view) == \
        ("done", "all stages done")
    # the same artifacts on a real story go on to the voice
    assert pipeline.next_stage({}, {"script": art(1), "review": art(2, passed=True)},
                               channels["demo"])[0] == "voice"


# ---------- database ----------

def demo(conn, tmp_path, topics="one\ntwo\n", **extra):  # noqa: F811
    channels = make_channel(tmp_path)
    channels["demo"].update(extra)
    (channels["demo"]["dir"] / "topics.txt").write_text(topics)
    conn.execute("insert into channels (slug, enabled) values ('demo', true)")
    return channels


def run_llm_jobs(conn, channels, prov, story_id, limit=10):  # noqa: F811
    from studio.worker import run_worker
    for _ in range(limit):
        if conn.execute("select status from stories where id = %s", (story_id,)).fetchone()["status"] != "active":
            break
        assert run_worker("llm", once=True, settings=SETTINGS, channels=channels, conn=conn,
                          providers=prov, worker_id="t"), "no llm job to run"
    return conn.execute("select * from stories where id = %s", (story_id,)).fetchone()


@needs_db
def test_write_script_runs_only_the_writing_steps(conn, tmp_path):  # noqa: F811
    from studio import refill
    channels = demo(conn, tmp_path)
    ch = channels["demo"]
    assert refill.script_previews(conn, "demo", None) == {}
    res = refill.write_script(conn, channels, SETTINGS, ch, "ONE", None)       # matched case-insensitively
    sid = res["story_id"]
    assert res == {"story_id": sid, "state": "writing"}
    story = conn.execute("select * from stories where id = %s", (sid,)).fetchone()
    assert story["topic"] == "one" and story["meta"] == {"preview": True, "script_only": True}
    assert [(j["stage"], j["role"]) for j in conn.execute("select stage, role from jobs")] == [("script", "llm")]
    assert refill.script_previews(conn, "demo", None) == {"one": {"id": sid, "state": "writing"}}
    # asked again while it is being written: the same story, nothing new
    assert refill.write_script(conn, channels, SETTINGS, ch, "one", None) == res
    assert conn.execute("select count(*) as n from stories").fetchone()["n"] == 1

    prov = providers(tmp_path, [False, True])
    story = run_llm_jobs(conn, channels, prov, sid)
    assert story["status"] == "done", story
    kinds = sorted(r["kind"] for r in conn.execute("select kind from artifacts where story_id = %s", (sid,)))
    assert kinds == ["review", "script"]
    assert conn.execute("select count(*) as n from jobs where role <> 'llm'").fetchone()["n"] == 0
    assert refill.script_previews(conn, "demo", None) == {"one": {"id": sid, "state": "ready"}}
    assert refill.write_script(conn, channels, SETTINGS, ch, "one", None) == {"story_id": sid, "state": "ready"}
    # a script preview does not use the idea up, and it can still be cancelled
    assert refill.unused(conn, ch, None) == ["one", "two"]
    assert refill.cancel(conn, ch, "one") == "one"


@needs_db
def test_failed_preview_can_be_written_again(conn, tmp_path):  # noqa: F811
    from studio import refill
    channels = demo(conn, tmp_path)
    first = refill.write_script(conn, channels, SETTINGS, channels["demo"], "two", None)["story_id"]
    conn.execute("update stories set status = 'parked' where id = %s", (first,))
    assert refill.script_previews(conn, "demo", None)["two"] == {"id": first, "state": "failed"}
    again = refill.write_script(conn, channels, SETTINGS, channels["demo"], "two", None)
    assert again["story_id"] != first and again["state"] == "writing"
    assert refill.script_previews(conn, "demo", None)["two"]["id"] == again["story_id"]


@needs_db
def test_write_script_refuses(conn, tmp_path):  # noqa: F811
    from studio import refill
    channels = demo(conn, tmp_path)
    ch = channels["demo"]
    with pytest.raises(ValueError, match="not a waiting idea"):
        refill.write_script(conn, channels, SETTINGS, ch, "three", None)
    refill.cancel(conn, ch, "two")
    with pytest.raises(ValueError, match="not a waiting idea"):                 # cancelled ideas are not waiting
        refill.write_script(conn, channels, SETTINGS, ch, "two", None)
    with pytest.raises(ValueError, match="series"):
        refill.write_script(conn, channels, SETTINGS, dict(ch, planner="serial"), "one", None)
    with pytest.raises(ValueError, match="series"):
        refill.write_script(conn, channels, SETTINGS, dict(ch, series={"bible": True}), "one", None)
    fmts = dict(ch, formats={"shorts": {}})
    with pytest.raises(ValueError, match="no format"):
        refill.write_script(conn, {"demo": fmts}, SETTINGS, fmts, "one", "long")
    with pytest.raises(ValueError, match="no format"):
        refill.write_script(conn, {"demo": fmts}, SETTINGS, fmts, "one", None)
    with pytest.raises(ValueError, match="no format"):                          # a channel without formats
        refill.write_script(conn, channels, SETTINGS, ch, "one", "long")
    assert conn.execute("select count(*) as n from stories").fetchone()["n"] == 0


@needs_db
def test_script_previews_are_per_format(conn, tmp_path):  # noqa: F811
    from studio import refill
    channels = demo(conn, tmp_path, formats={"shorts": {}, "long": {}})
    ch = channels["demo"]
    sid = refill.write_script(conn, channels, SETTINGS, ch, "one", "long")["story_id"]
    assert refill.script_previews(conn, "demo", "long") == {"one": {"id": sid, "state": "writing"}}
    assert refill.script_previews(conn, "demo", "shorts") == {}
    assert refill.script_previews(conn, "other", "long") == {}
    pipeline.add_story(conn, "demo", "two", format="long", meta={"preview": True})   # a plain preview
    pipeline.add_story(conn, "demo", "two", format="long")                          # a real story
    assert set(refill.script_previews(conn, "demo", "long")) == {"one"}


@needs_db
def test_the_video_of_the_idea_starts_from_the_previewed_script(conn, tmp_path):  # noqa: F811
    from studio import orchestrator, refill
    channels = demo(conn, tmp_path)
    ch = channels["demo"]
    prov = providers(tmp_path, [True])
    sid = refill.write_script(conn, channels, SETTINGS, ch, "one", None)["story_id"]
    assert run_llm_jobs(conn, channels, prov, sid)["status"] == "done"
    llm_calls = len(prov["llm"].prompts)
    preview_arts = {r["kind"]: r for r in conn.execute("select * from artifacts where story_id = %s", (sid,))}

    started = orchestrator.fill_channel(conn, ch, SETTINGS, channels)
    assert len(started) == 1 and started[0] != sid
    new = conn.execute("select * from stories where id = %s", (started[0],)).fetchone()
    assert new["topic"] == "one" and new["meta"] == {} and new["stage"] == "voice"
    arts = {r["kind"]: r for r in conn.execute("select * from artifacts where story_id = %s", (new["id"],))}
    assert set(arts) == {"script", "review"}
    for kind in arts:
        assert arts[kind]["key_prefix"] == preview_arts[kind]["key_prefix"]
        assert arts[kind]["version"] == preview_arts[kind]["version"]
    assert [j["stage"] for j in conn.execute("select stage from jobs where story_id = %s", (new["id"],))] == ["voice"]
    assert len(prov["llm"].prompts) == llm_calls                              # nothing written again


@needs_db
def test_adopt_script(conn, tmp_path):  # noqa: F811
    channels = demo(conn, tmp_path, formats={"shorts": {}, "long": {}})
    meta = {"preview": True, "script_only": True}

    def preview(topic, fmt, status, kinds=("script", "review")):
        sid = pipeline.add_story(conn, "demo", topic, format=fmt, meta=meta)
        conn.execute("update stories set status = %s where id = %s", (status, sid))
        for k in kinds:
            conn.execute("insert into artifacts (story_id, kind, key_prefix, files, meta, version)"
                         " values (%s, %s, %s, '[]', '{}', 1)", (sid, k, f"stories/{sid}/{k}/1/"))
        return sid

    target = pipeline.add_story(conn, "demo", "one", format="shorts")
    assert pipeline.adopt_script(conn, target, "demo", "one", "shorts") is None   # no preview at all
    preview("one", "shorts", "active")                                           # still writing
    preview("one", "shorts", "parked")                                           # failed
    preview("one", "long", "done")                                               # other format
    preview("two", "shorts", "done")                                             # other idea
    sid = pipeline.add_story(conn, "demo", "one", format="shorts", meta={"preview": True})   # plain preview
    conn.execute("update stories set status = 'done' where id = %s", (sid,))
    assert pipeline.adopt_script(conn, target, "demo", "one", "shorts") is None
    old = preview("One", "shorts", "done")
    latest = preview("ONE", "shorts", "done")
    assert pipeline.adopt_script(conn, target, "demo", "one", "shorts") == latest
    rows = conn.execute("select kind, key_prefix from artifacts where story_id = %s order by kind",
                        (target,)).fetchall()
    assert [(r["kind"], r["key_prefix"]) for r in rows] == [
        ("review", f"stories/{latest}/review/1/"), ("script", f"stories/{latest}/script/1/")]
    assert old != latest
    # twice: nothing more (the story's own artifacts win)
    assert pipeline.adopt_script(conn, target, "demo", "one", "shorts") == latest
    assert conn.execute("select count(*) as n from artifacts where story_id = %s", (target,)).fetchone()["n"] == 2
    # a channel without formats (format null)
    plain = pipeline.add_story(conn, "demo", "three")
    src = preview("three", None, "done", kinds=("script",))
    assert pipeline.adopt_script(conn, plain, "demo", "three", None) == src
    assert channels  # the channel row exists for the foreign keys


# ---------- dashboard ----------

@needs_db
def test_dashboard_shows_script_previews(conn, tmp_path):  # noqa: F811
    from studio import refill
    from studio.dashboard import status
    from studio.providers.storage_local import LocalStorage
    from tests.test_dashboard import FakePostiz, run_overview
    channels = demo(conn, tmp_path, topics="one\ntwo\nthree\n")
    (tmp_path / "data").mkdir()
    sid = refill.write_script(conn, channels, SETTINGS, channels["demo"], "two", None)["story_id"]
    out = run_overview(conn, tmp_path, channels)
    up = {g["channel"]: g for g in out["upnext"]}
    assert up["demo"]["scripts"] == {"two": {"id": sid, "state": "writing"}}
    assert "two" in up["demo"]["topics"]                                        # still a waiting idea
    assert sid not in {i["id"] for k in ("production", "ready", "attention") for i in out.get(k, [])}
    scripts = status.Scripts(LocalStorage(tmp_path / "data"))
    v = status.video(conn, {}, channels, scripts, FakePostiz(), sid)
    assert v is not None and v["script_only"] is True and v["topic"] == "two"
    plain = pipeline.add_story(conn, "demo", "three", meta={"preview": True})
    assert status.video(conn, {}, channels, scripts, FakePostiz(), plain) is None   # plain previews stay hidden
    real = pipeline.add_story(conn, "demo", "one")
    assert status.video(conn, {}, channels, scripts, FakePostiz(), real)["script_only"] is False


SESSION: list[str] = []   # the signed-in cookie every request carries


@pytest.fixture
def server(conn, tmp_path):  # noqa: F811
    import threading
    from http.server import ThreadingHTTPServer

    from studio.dashboard.server import App, make_handler
    channels = demo(conn, tmp_path, formats={"shorts": {}})
    settings = {"database_url": URL, "channels_dir": str(tmp_path / "channels"),
                "storage": {"provider": "local", "path": str(tmp_path / "data")},
                "publish": {"provider": "none"}, "tts": {"provider": "fake"}, "limits": {},
                "llm": SETTINGS["llm"]}
    (tmp_path / "channels").mkdir(exist_ok=True)
    from studio.dashboard import auth
    auth.add_user(conn, "owner@example.com", "correct horse battery")   # the studio is set up (else /login)
    SESSION[:] = [f"{auth.COOKIE}={auth.sign_in(conn, 'owner@example.com', 'correct horse battery')}"]
    app = App(settings)
    app._channels, app._channels_at = channels, float("inf")
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(app))
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield httpd.server_address[1]
    httpd.shutdown()
    httpd.server_close()


def post(port, path, body, page=True):
    import http.client
    data = json.dumps(body).encode()
    headers = {"Content-Type": "application/json", "Content-Length": str(len(data))}
    if page:  # the page's own token (GET /api/hello) as header and cookie, from its own origin
        h = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
        try:
            h.request("GET", "/api/hello", headers={"Cookie": SESSION[0]})
            token = json.loads(h.getresponse().read())["token"]
        finally:
            h.close()
        headers.update({"X-Studio-Token": token, "Cookie": f"rs_token={token}",
                        "Origin": f"http://127.0.0.1:{port}"})
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        headers["Cookie"] = "; ".join(SESSION + [headers[k] for k in ["Cookie"] if k in headers])
        c.request("POST", path, body=data, headers=headers)
        r = c.getresponse()
        return r.status, json.loads(r.read() or b"{}")
    finally:
        c.close()


@needs_db
def test_post_script_route(server, conn):  # noqa: F811
    port = server
    body = {"channel": "demo", "topic": "one", "format": "shorts"}
    assert post(port, "/api/topics/script", body, page=False)[0] == 403
    code, _ = post(port, "/api/topics/script", dict(body, topic="never heard of it"))
    assert code == 409
    assert post(port, "/api/topics/script", dict(body, format="long"))[0] == 409
    assert post(port, "/api/topics/script", dict(body, channel="nope"))[0] == 400
    assert conn.execute("select count(*) as n from stories").fetchone()["n"] == 0

    code, out = post(port, "/api/topics/script", body)
    assert code == 200 and out["ok"] is True and out["channel"] == "demo" and out["state"] == "writing"
    story = conn.execute("select * from stories").fetchone()
    assert story["id"] == out["story_id"] and story["format"] == "shorts"
    assert story["meta"] == {"preview": True, "script_only": True}
    assert conn.execute("select stage from jobs").fetchone()["stage"] == "script"
    code, again = post(port, "/api/topics/script", body)
    assert code == 200 and again["story_id"] == out["story_id"]
    assert conn.execute("select count(*) as n from stories").fetchone()["n"] == 1
