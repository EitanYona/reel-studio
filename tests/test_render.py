import json
import shutil
import subprocess
from pathlib import Path

import pytest

from studio.render import render_reel
from studio.render.reel import caption_chunks, scene_starts

pytestmark = pytest.mark.skipif(not shutil.which("ffmpeg"), reason="ffmpeg not installed")

SCRIPT = {
    "title": "Why the sky is blue",
    "hook": "The sky is not really blue.",
    "lines": [
        {"say": "The sky is not really blue.", "screen": "Not really blue?"},
        {"say": "Sunlight holds every colour, mixed together.", "screen": "Light is a mix"},
        {"say": "Air scatters the blue part the most.", "screen": "Blue scatters most"},
    ],
    "caption": "A tiny fact about the sky.",
    "hashtags": ["#facts", "#science", "#sky"],
}


def fake_words(script, duration=5.4):
    tokens = " ".join(l["say"] for l in script["lines"]).split()
    step = duration / len(tokens)
    return [{"word": w, "start": round(i * step, 3), "end": round(i * step + step * 0.85, 3)}
            for i, w in enumerate(tokens)]


def probe(path: Path) -> dict:
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries",
                          "stream=codec_type,width,height:format=duration", "-of", "json", str(path)],
                         check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def test_render_small(tmp_path):
    audio = tmp_path / "voice.mp3"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "anullsrc=r=24000:cl=mono", "-t", "6", "-c:a", "libmp3lame", str(audio)], check=True)
    video = {"width": 360, "height": 640, "fps": 15, "max_seconds": 45,
             "palette": ["#0F172A", "#1E3A8A", "#7C3AED"], "accent": "#FACC15", "text": "#FFFFFF"}
    res = render_reel(script=SCRIPT, audio=audio, words=fake_words(SCRIPT), out_dir=tmp_path / "out",
                      video=video)
    assert res.video.exists() and res.video.name == "final.mp4"
    assert res.cover.exists() and res.cover.name == "cover.jpg"
    info = probe(res.video)
    kinds = {s["codec_type"] for s in info["streams"]}
    assert kinds == {"video", "audio"}
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"]) == (360, 640)
    assert abs(float(info["format"]["duration"]) - 6.5) < 0.35


def test_scene_starts_tolerates_count_mismatch():
    lines = ["one two three", "four five", "six"]
    words = [{"word": f"w{i}", "start": float(i), "end": i + 0.5} for i in range(12)]
    starts = scene_starts(lines, words, 12.0)
    assert starts[0] == 0.0 and starts == sorted(starts) and len(starts) == 3
    assert scene_starts(lines, [], 6.0) == [0.0, 3.0, 5.0]


def test_caption_chunks_are_short():
    chunks = caption_chunks(fake_words(SCRIPT), [1.0, 3.0])
    assert chunks and all(1 <= len(c.words) <= 4 for c in chunks)
