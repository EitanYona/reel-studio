"""Series told by a narrator, by the characters, or both: speakers in the script, one voice per
speaker, name tags in the built-in render and speakers in a skill's brief."""
import pytest
import json
import shutil
from pathlib import Path

from PIL import Image

from studio import bible, stages, voices
from studio.contracts import StageContext
from studio.providers.tts_fake import SECONDS_PER_WORD, FakeTTS
from studio.render.reel import Layout, Painter, caption_chunks
from tests.test_skills import FakeAgent, _ctx, _fake_probe, _writes_video


@pytest.fixture(autouse=True)
def _no_caption_burn(monkeypatch):
    """These skill renders write a stand-in final.mp4: skip the real caption burn
    (tests/test_captions.py covers it; a failed burn fails the video)."""
    from studio.render import captions
    monkeypatch.setattr(captions, "burn", lambda *a, **k: None)

CAST = [{"name": "Mara", "role": "keeper", "look": "red coat, grey braid", "wants": "keep it lit", "voice": "bf_emma"},
        {"name": "Tom", "role": "boy", "look": "yellow raincoat", "wants": "go home", "voice": "am_liam"}]

LINES = [{"speaker": "Narrator", "say": "The storm hit at night.", "screen": "storm"},
         {"speaker": "Mara", "say": "Hold the light.", "screen": "lamp"},
         {"speaker": "Mara", "say": "Do not let go.", "screen": "hands"},
         {"speaker": "Tom", "say": "I can't.", "screen": "boy"}]


def _channel(telling=None, **extra):
    ch = {"name": "Lamp", "slug": "lamp", "dir": Path("."), "voice": {"name": "am_michael"},
          "video": {"max_seconds": 60}, "pipeline": [], **extra}
    if telling:
        ch["series"] = {"episodes": 3, "telling": telling}
    return ch


def _ctx_for(channel, lines, tmp_path):
    saved = {}
    (tmp_path / "script.json").write_text(json.dumps({"title": "T", "lines": lines}))
    ctx = StageContext(story={"id": 1, "topic": "t", "meta": {}}, channel=channel, settings={},
                       workdir=tmp_path, llm=None, tts=FakeTTS(), storage=None, render=None,
                       stage={"stage": "voice"},
                       load_artifact=lambda kind: ({}, {"script.json": tmp_path / "script.json"})
                       if kind == "script" else None,
                       save_artifact=lambda kind, files, meta: saved.update(kind=kind, files=files, meta=meta))
    return ctx, saved


# ---------- script ----------

def test_schema_has_speaker_only_for_speaker_channels():
    for ch in (_channel(), _channel("narrator")):
        assert stages.script_schema(ch) is stages.SCRIPT_SCHEMA
    for t in ("dialogue", "both"):
        item = stages.script_schema(_channel(t))["properties"]["lines"]["items"]
        assert item["required"] == ["speaker", "say", "screen"] and "speaker" in item["properties"]
        assert item["additionalProperties"] is False
    assert "speaker" not in stages.SCRIPT_SCHEMA["properties"]["lines"]["items"]["properties"]   # not mutated


def test_telling_text_per_mode():
    assert stages.telling_text(_channel()) == stages.telling_text(_channel("narrator"))
    assert "one narrator" in stages.telling_text(_channel("narrator"))
    d = stages.telling_text(_channel("dialogue"))
    assert "NO narrator" in d and "stage directions" in d and "back-and-forth" in d
    b = stages.telling_text(_channel("both"))
    assert "Narrator" in b and "half" in b
    assert stages.telling_text(_channel("bogus")) == stages.telling_text(_channel("narrator"))


def test_cast_voices_value():
    assert stages.cast_voices_text(_channel(), CAST) == "none"
    assert stages.cast_voices_text(_channel("narrator"), CAST) == "none"
    d = stages.cast_voices_text(_channel("dialogue"), CAST)
    assert "- Mara: keeper" in d and "- Tom: boy" in d and "Narrator" not in d
    assert voices.VOICES["bf_emma"] in d
    assert "- Narrator: tells the story" in stages.cast_voices_text(_channel("both"), CAST)


def test_base_values_have_telling_and_cast_voices(tmp_path):
    ctx, _ = _ctx_for(_channel(), LINES, tmp_path)
    v = stages._base_values(ctx)
    assert v["cast_voices"] == "" and v["telling"] == ""        # not a series: Reels prompts stay as before
    ctx.channel = _channel("narrator")
    v = stages._base_values(ctx)
    assert v["cast_voices"] == "none" and v["telling"] == stages.TELLING_TEXT["narrator"]
    ctx.channel = _channel("both")
    v = stages._base_values(ctx)
    assert v["telling"] == stages.TELLING_TEXT["both"] and "Narrator" in v["cast_voices"]


def test_speakers_cleaned_to_cast_names():
    data = {"lines": [{"speaker": "mara:", "say": "a"}, {"speaker": "", "say": "b"}, {"speaker": "narrator", "say": "c"},
                      {"speaker": "Stranger", "say": "d"}]}
    stages._clean_speakers(_channel("both"), data, CAST)
    assert [l["speaker"] for l in data["lines"]] == ["Mara", "Narrator", "Narrator", "Stranger"]


# ---------- voice ----------

def test_groups_join_consecutive_lines():
    assert stages.speaker_groups(LINES) == [("Narrator", "The storm hit at night."),
                                            ("Mara", "Hold the light. Do not let go."), ("Tom", "I can't.")]
    assert stages.is_dialogue(LINES) and not stages.is_dialogue([{"say": "x"}, {"speaker": "Narrator", "say": "y"}])


def test_voice_dialogue_offsets_gap_and_voices(tmp_path):
    calls = []

    class Spy(FakeTTS):
        def synthesize(self, *, text, voice, speed, out_path):
            calls.append((voice, text))
            return super().synthesize(text=text, voice=voice, speed=speed, out_path=out_path)
    vmap = voices.voices_for([l["speaker"] for l in LINES], CAST, "am_michael")
    out = tmp_path / "voice.mp3"
    durs = {0: 2.0, 1: 3.0, 2: 1.0}
    words = stages.voice_dialogue(Spy(), LINES, vmap, 1.0, 0.25, out,
                                  duration=lambda p: durs[int(p.stem[-2:])])
    assert calls == [("am_michael", "The storm hit at night."), ("bf_emma", "Hold the light. Do not let go."),
                     ("am_liam", "I can't.")]
    assert [w["speaker"] for w in words] == ["Narrator"] * 5 + ["Mara"] * 7 + ["Tom"] * 2
    assert words[5]["start"] == 2.25 and words[12]["start"] == 5.5           # 2.0 + gap, 2.0 + 3.0 + 2 gaps
    assert words[6]["start"] == round(2.25 + SECONDS_PER_WORD, 3)
    starts = [w["start"] for w in words]
    assert starts == sorted(starts)
    assert out.is_file() and not list(tmp_path.glob("*.part*"))


def test_voice_stage_dialogue_and_single_voice(tmp_path):
    ch = _channel("dialogue", voice={"name": "am_michael", "gap_seconds": 0.5})
    ctx, saved = _ctx_for(ch, LINES, tmp_path)
    stages.voice(ctx)
    words = json.loads(saved["files"]["words.json"].read_text())
    seconds = stages.probe(saved["files"]["voice.mp3"])["duration"]
    assert {w["speaker"] for w in words} == {"Narrator", "Mara", "Tom"}
    assert saved["meta"]["voices"]["Narrator"] == "am_michael"
    assert len(set(saved["meta"]["voices"].values())) == 3                 # no bible: free fallbacks, all distinct
    assert abs(seconds - (14 * SECONDS_PER_WORD + 2 * 0.5)) < 0.15           # three parts, two gaps
    # narrator-only lines (and old scripts without speakers): one call, no speaker, no voices meta
    old = tmp_path / "old"
    old.mkdir()
    ctx, saved = _ctx_for(_channel(), [{"say": l["say"], "screen": l["screen"]} for l in LINES], old)
    stages.voice(ctx)
    words = json.loads(saved["files"]["words.json"].read_text())
    assert "voices" not in saved["meta"] and all("speaker" not in w for w in words)
    assert words[5]["start"] == round(5 * SECONDS_PER_WORD, 3)


def test_fallback_voices_are_stable_and_distinct():
    a = voices.voices_for(["Narrator", "Ada", "Bo", "Cy"], [], "am_michael")
    assert a == voices.voices_for(["Narrator", "Ada", "Bo", "Cy"], [], "am_michael")
    assert a["Narrator"] == "am_michael" and len(set(a.values())) == 4 and all(v in voices.VOICES for v in a.values())
    clash = voices.voices_for(["Mara", "Tom"], [CAST[0], dict(CAST[1], voice="bf_emma")], "")
    assert clash["Mara"] == "bf_emma" and clash["Tom"] != "bf_emma"


# ---------- render ----------

def _words(speakers):
    return [{"word": f"w{i}.", "start": i * 0.5, "end": i * 0.5 + 0.4, **({"speaker": s} if s else {})}
            for i, s in enumerate(speakers)]


def test_render_tag_only_on_dialogue_lines():
    chunks = caption_chunks(_words(["Narrator", "Mara", "Mara", None]), [])
    assert [c.speaker for c in chunks] == ["", "Mara", "Mara", ""]
    lay = Layout(270, 480, {"palette": ["#0F172A"], "accent": "#FACC15"})
    painter = Painter(lay)
    assert painter._caption_img(0, chunks[0], 0)[1] is None
    assert painter._caption_img(1, chunks[1], 0)[1] is not None

    def frame(cs):
        img = Image.new("RGB", (lay.w, lay.h), (0, 0, 0))
        Painter(lay).caption(img, cs, 0.2, [0])
        return img
    narr = caption_chunks(_words([None]), [])
    talk = caption_chunks(_words(["Tom"]), [])
    a, b = frame(narr), frame(talk)
    box_a, box_b = a.getbbox(), b.getbbox()
    assert box_b[1] < box_a[1] and box_b[3] == box_a[3]                     # tag above, caption not moved
    assert a.crop((0, box_a[1], lay.w, lay.h)).tobytes() == b.crop((0, box_a[1], lay.w, lay.h)).tobytes()


def test_skill_brief_has_speakers_voices_and_looks(tmp_path):
    seen = {}

    def act(prompt, cwd, resume):
        seen["brief"] = json.loads((cwd / "brief.json").read_text())
        seen["prompt"] = prompt
        return _writes_video(prompt, cwd, resume)
    ctx, *_ = _ctx(tmp_path, FakeAgent(act))
    ctx.channel.update(series={"bible": True, "telling": "both"}, voice={"name": "am_michael"})
    b = {"title": "S", "premise": "p", "logline": "l", "cast": CAST, "places": [], "rules": [],
         "arcs": [{"title": "A", "summary": "s", "episodes": [{"title": "E", "beats": "b", "cliffhanger": "c"}]}],
         "approved_at": "2026-12-02T10:00:00Z"}
    bible.save(ctx.channel, 1, b)
    ctx.story.update(episode=1, meta={"season": 1})
    data = {"title": "T", "lines": LINES}
    stages.render_with_skill(ctx, data, ctx.load_artifact("voice")[1], probe_fn=_fake_probe([2.1]))
    br = seen["brief"]
    assert br["voices"] == {"Narrator": "am_michael", "Mara": "bf_emma", "Tom": "am_liam"}
    assert [l["speaker"] for l in br["lines"]] == ["Narrator", "Mara", "Mara", "Tom"]
    mara = next(s for s in br["speakers"] if s["name"] == "Mara")
    assert mara["look"] == "red coat, grey braid" and mara["voice"] == "bf_emma"
    assert br["season"]["cast"][0]["name"] == "Mara" and br["telling"] == "both"
    assert "speakers" in seen["prompt"]
    # the voice stage's own map wins over a recomputed one
    shutil.rmtree(ctx.workdir / "skill-job")
    stages.render_with_skill(ctx, data, ctx.load_artifact("voice")[1], probe_fn=_fake_probe([2.1]),
                             voices={"Narrator": "x", "Mara": "y", "Tom": "z"})
    assert seen["brief"]["voices"]["Tom"] == "z"


def test_skill_brief_unchanged_for_narrated_channels(tmp_path):
    seen = {}

    def act(prompt, cwd, resume):
        seen["brief"] = json.loads((cwd / "brief.json").read_text())
        return _writes_video(prompt, cwd, resume)
    ctx, *_ = _ctx(tmp_path, FakeAgent(act))
    data = stages._media_script(ctx)[1]
    stages.render_with_skill(ctx, data, ctx.load_artifact("voice")[1], probe_fn=_fake_probe([2.1]))
    assert not {"voices", "speakers", "lines", "telling"} & set(seen["brief"])
