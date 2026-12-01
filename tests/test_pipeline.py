from datetime import datetime, timedelta

from studio.pipeline import next_stage

T0 = datetime(2026, 1, 1, 12, 0, 0)
CHANNEL = {
    "slug": "demo",
    "review": {"max_rounds": 2},
    "pipeline": [
        {"stage": "script", "role": "llm"},
        {"stage": "review", "role": "llm", "on_fail": "script"},
        {"stage": "voice", "role": "tts"},
        {"stage": "render", "role": "render"},
    ],
}
STORY = {"id": 1, "topic": "x"}


def art(minute, version=1, **meta):
    return {"created_at": T0 + timedelta(minutes=minute), "version": version, "meta": meta}


def test_fresh_story_starts_with_script():
    assert next_stage(STORY, {}, CHANNEL)[0] == "script"


def test_script_done_goes_to_review():
    assert next_stage(STORY, {"script": art(1)}, CHANNEL)[0] == "review"


def test_review_fail_sends_back_to_script():
    stage, detail = next_stage(STORY, {"script": art(1), "review": art(2, passed=False)}, CHANNEL)
    assert stage == "script" and "1/2" in detail


def test_rewritten_script_makes_review_stale():
    arts = {"script": art(3, version=2), "review": art(2, passed=False)}
    assert next_stage(STORY, arts, CHANNEL) == ("review", "stale")


def test_rounds_exhausted_parks():
    arts = {"script": art(5, version=3), "review": art(6, version=3, passed=False)}
    assert next_stage(STORY, arts, CHANNEL)[0] == "parked"


def test_last_allowed_round_still_rewrites():
    arts = {"script": art(5, version=2), "review": art(6, version=2, passed=False)}
    assert next_stage(STORY, arts, CHANNEL)[0] == "script"


def test_review_pass_goes_to_voice_then_render():
    arts = {"script": art(1), "review": art(2, passed=True)}
    assert next_stage(STORY, arts, CHANNEL)[0] == "voice"
    arts["voice"] = art(3)
    assert next_stage(STORY, arts, CHANNEL)[0] == "render"


def test_all_done():
    arts = {"script": art(1), "review": art(2, passed=True), "voice": art(3), "video": art(4)}
    assert next_stage(STORY, arts, CHANNEL)[0] == "done"


def test_new_review_after_voice_revoices():
    arts = {"script": art(5, version=2), "review": art(6, version=2, passed=True),
            "voice": art(3), "video": art(4)}
    assert next_stage(STORY, arts, CHANNEL)[0] == "voice"
