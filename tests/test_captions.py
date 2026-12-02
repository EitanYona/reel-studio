"""Captions on every video by default (owner 2026-12-02): the .ass file, the skill prompt, the burn
after a skill render, the channel switch and the built-in renderer's off switch."""
import json
import re
import shutil
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from studio import config, stages
from studio.render import captions, reel
from studio.providers.agent_fake import FakeAgent
from tests.test_formats import multi, write_channel
from tests.test_skills import _ctx, _fake_probe, _writes_video

V916 = {"width": 1080, "height": 1920, "palette": ["#0F172A", "#1E293B"], "accent": "#FACC15", "text": "#FFFFFF"}
WORDS = [
    {"word": "Mars", "start": 0.0, "end": 0.3}, {"word": "is", "start": 0.3, "end": 0.45},
    {"word": "red.", "start": 0.45, "end": 0.9},
    {"word": "Why", "start": 1.0, "end": 1.2, "speaker": "Mia"},
    {"word": "שלום", "start": 1.2, "end": 1.6, "speaker": "Mia"},
    {"word": "עולם", "start": 1.6, "end": 2.0, "speaker": "Mia"},
]


def events(ass: str) -> list[list[str]]:
    return [line.split(",", 9) for line in ass.splitlines() if line.startswith("Dialogue:")]


# ---------- the .ass file ----------

def test_chunks_break_on_punctuation_speaker_and_size():
    cs = captions.chunks(WORDS)
    assert [c.words for c in cs] == [["Mars", "is", "red."], ["Why", "שלום", "עולם"]]
    assert cs[0].speaker == "" and cs[1].speaker == "Mia"
    assert cs[0].end == pytest.approx(1.0)          # held until the next chunk, not over it
    long = [{"word": w, "start": i * 0.2, "end": i * 0.2 + 0.18} for i, w in enumerate("a b c d e f g".split())]
    assert all(2 <= len(c.words) <= 4 for c in captions.chunks(long)[:-1])
    assert captions.chunks([{"word": " ", "start": 0, "end": 1}]) == []
    narr = [{"word": "Hi", "start": 0, "end": 0.2, "speaker": "Narrator"}]
    assert captions.chunks(narr)[0].speaker == ""


def test_ass_timing_highlight_speaker_and_rtl():
    ass = captions.build_ass(WORDS, V916, "Inter")
    assert "PlayResX: 1080" in ass and "PlayResY: 1920" in ass
    ev = events(ass)
    caps = [e for e in ev if e[3] == "Caption"]
    # one event per spoken word, back to back, the spoken word in the accent colour
    assert [(e[1], e[2]) for e in caps[:3]] == [("0:00:00.00", "0:00:00.30"), ("0:00:00.30", "0:00:00.45"),
                                               ("0:00:00.45", "0:00:01.00")]
    accent = captions.ass_colour((0xFA, 0xCC, 0x15))
    assert caps[0][9].startswith("{\\c" + accent + "}MARS{")
    assert caps[1][9].count(accent) == 1 and "{\\c" + accent + "}IS{" in caps[1][9]
    # the Hebrew words stay in spoken (logical) order, unchanged: libass/fribidi lays them out
    heb = caps[4][9]
    assert "שלום" in heb and "עולם" in heb and heb.index("שלום") < heb.index("עולם")
    assert re.sub(r"\{[^}]*\}", "", heb) == "WHY שלום עולם"
    # speaker tag only for the dialogue chunk, above the line
    tags = [e for e in ev if e[3] == "Speaker"]
    assert len(tags) == 1 and tags[0][9] == "MIA" and tags[0][1] == "0:00:01.00"
    style = {l.split(",")[0][7:]: l.split(",") for l in ass.splitlines() if l.startswith("Style:")}
    assert int(style["Speaker"][21]) > int(style["Caption"][21])
    assert style["Caption"][1] == "Inter" and style["Caption"][3] == "&H00FFFFFF"


def test_safe_zone_numbers():
    v = captions.layout(1080, 1920)
    assert v["margin_v"] == 440 and v["bottom"] == 1480 and v["margin_l"] == v["margin_r"] == 120
    assert 1920 - v["margin_v"] - v["size"] * 2 > 1920 * 0.6        # lower third, above the UI
    h = captions.layout(1920, 1080)
    assert h["margin_v"] == 97 and h["margin_l"] == 192 and h["size"] == 65
    small = captions.layout(540, 960)
    assert small["margin_v"] == 220 and small["size"] == 38
    assert captions.keep_clear_from({"width": 1080, "height": 1920}) == 1480 - 3 * 76
    ass = captions.build_ass(WORDS, {"width": 1920, "height": 1080})
    assert ",2,192,192,97,-1" in ass                                   # bottom centre, 16:9 margins


def test_text_is_escaped_and_light_looks_flip_the_outline():
    ass = captions.build_ass([{"word": "a{\\b1}b", "start": 0, "end": 1}], {"width": 1080, "height": 1920})
    assert "A(/B1)B" in ass
    light = captions.build_ass(WORDS, {**V916, "palette": ["#F5F0E6"], "text": "#111111"})
    style = [l for l in light.splitlines() if l.startswith("Style: Caption")][0].split(",")
    assert style[5] == "&H00E6F0F5"         # outline: the light palette colour behind dark text


# ---------- the skill prompt ----------

def test_skill_prompt_with_and_without_captions():
    on = stages.skill_prompt("Space", "red-look", 2.0, {"width": 1080, "height": 1920}, True)
    assert "Do NOT draw captions" in on and f"y={1480 - 3 * 76} px" in on
    assert "timing\n  pictures to the voice" in on
    off = stages.skill_prompt("Space", "red-look", 2.0, {"width": 1080, "height": 1920}, False)
    assert "Do NOT draw" not in off and "reel-studio burns" not in off
    assert "pictures and captions to the voice" in off and "{top}" not in off


# ---------- the burn after a skill render ----------

def test_burn_runs_after_the_skill_and_is_skipped_when_off(tmp_path):
    calls = []

    def burn(final, words, video, language=None):
        calls.append((final.name, words.name, video["width"], language,
                      (final.parent / "cover.jpg").read_bytes()))
    agent = FakeAgent(_writes_video)
    ctx, *_ = _ctx(tmp_path, agent)
    data = stages._media_script(ctx)[1]
    voice = ctx.load_artifact("voice")[1]
    _, _, meta = stages.render_with_skill(ctx, data, voice, probe_fn=_fake_probe([2.1]), burn_fn=burn)
    assert calls == [("final.mp4", "words.json", 64, None, b"jpg")] and meta["captions"] == "burned"
    assert "Do NOT draw captions" in agent.calls[0]["prompt"]
    brief = json.loads((ctx.workdir / "skill-job" / "brief.json").read_text())
    assert brief["captions"]["by"] == "reel-studio"

    calls.clear()
    agent2 = FakeAgent(_writes_video)
    ctx2, *_ = _ctx(tmp_path / "b", agent2)
    ctx2.channel["captions"] = False
    _, _, meta2 = stages.render_with_skill(ctx2, data, voice, probe_fn=_fake_probe([2.1]), burn_fn=burn)
    assert calls == [] and "captions" not in meta2
    assert "caption" not in agent2.calls[0]["prompt"].replace("pictures and captions", "")
    assert "captions" not in json.loads((ctx2.workdir / "skill-job" / "brief.json").read_text())


def test_a_failed_burn_fails_the_video(tmp_path):
    def burn(*a, **k):
        raise RuntimeError("no libass")
    ctx, *_ = _ctx(tmp_path, FakeAgent(_writes_video))
    data = stages._media_script(ctx)[1]
    with pytest.raises(stages.ProviderError, match="captions could not be burned") as e:
        stages.render_with_skill(ctx, data, ctx.load_artifact("voice")[1],
                                 probe_fn=_fake_probe([2.1]), burn_fn=burn)
    assert e.value.retryable is False


def test_burn_command_mocked(tmp_path):
    video = tmp_path / "final.mp4"
    video.write_bytes(b"x")
    words = tmp_path / "words.json"
    words.write_text(json.dumps(WORDS, ensure_ascii=False))
    seen = []

    def run(cmd, **kw):
        seen.append(cmd)
        Path(cmd[-1]).write_bytes(b"captioned")
        return SimpleNamespace(returncode=0, stderr="")
    ass = captions.burn(video, words, V916, run=run, audio_codec=lambda p: "aac")
    cmd = seen[0]
    vf = cmd[cmd.index("-vf") + 1]
    assert vf.startswith("subtitles=filename=") and "captions.ass" in vf and "fontsdir=" in vf
    assert cmd[cmd.index("-c:v") + 1] == "libx264" and cmd[cmd.index("-c:a") + 1] == "copy"
    assert video.read_bytes() == b"captioned" and "שלום" in ass.read_text(encoding="utf-8")
    captions.burn(video, words, V916, run=run, audio_codec=lambda p: "mp3")
    assert seen[1][seen[1].index("-c:a") + 1] == "aac"
    with pytest.raises(RuntimeError, match="could not burn"):
        captions.burn(video, words, V916, run=lambda *a, **k: SimpleNamespace(returncode=1, stderr="bad"),
                      audio_codec=lambda p: "aac")


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_real_burn_keeps_size_length_and_audio(tmp_path):
    video = tmp_path / "final.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=navy:s=108x192:r=10:d=2",
                    "-f", "lavfi", "-i", "sine=d=2", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(video)], check=True)
    words = tmp_path / "words.json"
    words.write_text(json.dumps(WORDS, ensure_ascii=False))
    captions.burn(video, words, {**V916, "width": 108, "height": 192})
    got = stages.probe(video)
    assert (got["width"], got["height"], got["audio"]) == (108, 192, True)
    assert abs(got["duration"] - 2.0) < 0.2


# ---------- config ----------

def test_config_captions_default_and_validation(tmp_path):
    ch = config.load_channel(write_channel(tmp_path / "a", multi()))
    assert ch["captions"] is True and "captions" not in ch["formats"]["shorts"]
    data = multi(captions=False)
    data["formats"]["long"]["captions"] = True
    ch = config.load_channel(write_channel(tmp_path / "b", data))
    assert ch["captions"] is False
    assert config.channel_view(ch, "shorts")["captions"] is False
    assert config.channel_view(ch, "long")["captions"] is True
    with pytest.raises(ValueError, match="captions must be true or false"):
        config.load_channel(write_channel(tmp_path / "c", multi(captions="yes")))
    bad = multi()
    bad["formats"]["shorts"]["captions"] = 1
    with pytest.raises(ValueError, match=r"formats\.shorts\.captions must be true or false"):
        config.load_channel(write_channel(tmp_path / "d", bad))
    assert captions.enabled({}) and not captions.enabled({"captions": False})


# ---------- the built-in renderer ----------

def test_builtin_render_passes_the_switch(tmp_path):
    seen = {}

    def render(**kw):
        seen.update(kw)
        (kw["out_dir"] / "final.mp4").write_bytes(b"v")
        (kw["out_dir"] / "cover.jpg").write_bytes(b"c")
        return SimpleNamespace(video=kw["out_dir"] / "final.mp4", cover=kw["out_dir"] / "cover.jpg")
    ctx, saved, *_ = _ctx(tmp_path, None)
    ctx.stage.pop("skill")
    ctx.render = render
    stages.render(ctx)
    assert seen["video"]["captions"] is True and "captions" not in ctx.channel["video"]
    ctx2, *_ = _ctx(tmp_path / "b", None)
    ctx2.stage.pop("skill")
    ctx2.render = render
    ctx2.channel["captions"] = False
    stages.render(ctx2)
    assert seen["video"]["captions"] is False


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
@pytest.mark.parametrize("on", [True, False])
def test_reel_draws_no_captions_when_off(tmp_path, monkeypatch, on):
    audio = tmp_path / "voice.mp3"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "sine=d=1", str(audio)], check=True)
    got = {}

    class Stop(Exception):
        pass

    def frames(lay, scenes, chunks, total, fps):
        got["chunks"] = chunks
        raise Stop
    monkeypatch.setattr(reel, "_frames", frames)
    with pytest.raises((Stop, RuntimeError)):
        reel.render_reel(script={"title": "T", "hook": "H", "lines": [{"say": "Mars is red", "screen": "x"}]},
                         audio=audio, words=WORDS[:3], out_dir=tmp_path / "out",
                         video={"width": 108, "height": 192, "fps": 10, "captions": on})
    assert bool(got["chunks"]) is on


def test_caption_font_follows_the_language_or_the_letters():
    from studio.render import fonts
    assert captions.font_path("en", "Mars is red") == Path(fonts.find_font())
    if hasattr(fonts, "font_for"):
        he = Path(fonts.font_for("he"))
        assert captions.font_path("he", "") == he
        assert captions.font_path(None, "Mars שלום") == he       # no language set: the letters decide
