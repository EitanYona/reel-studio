import json
import subprocess
from pathlib import Path

import httpx
import pytest

from studio.align import EvenAligner
from studio.contracts import ProviderError, Word
from studio.providers.tts_kokoro import _mp3_duration
from studio.providers.tts_openai import MAX_CHARS, OpenAITTS, split_text

FAKE_KEY = "test-key-not-real"


class RecordingAligner:
    name = "recording"

    def __init__(self):
        self.calls = []

    def align(self, audio: Path, text: str) -> list[Word]:
        self.calls.append((audio, text))
        return [Word(word=t, start=float(i), end=float(i) + 0.5) for i, t in enumerate(text.split())]


def tiny_mp3(tmp_path: Path, seconds: float = 0.3) -> bytes:
    out = tmp_path / f"tiny{seconds}.mp3"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i",
                    "anullsrc=r=24000:cl=mono", "-t", str(seconds), "-q:a", "9", str(out)],
                   check=True)
    return out.read_bytes()


def make(handler, conf=None, aligner=None):
    conf = {"base_url": "http://tts.test/v1", "api_key": FAKE_KEY, **(conf or {})}
    return OpenAITTS(conf, client=httpx.Client(transport=httpx.MockTransport(handler)),
                     aligner=aligner or RecordingAligner())


def test_speech_request_and_alignment(tmp_path):
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, content=b"ID3audio")

    al = RecordingAligner()
    tts = make(handler, aligner=al)
    out = tmp_path / "sub" / "voice.mp3"
    words = tts.synthesize(text="Hello there.", voice="nova", speed=1.1, out_path=out)
    (req,) = seen
    assert str(req.url) == "http://tts.test/v1/audio/speech"
    assert req.headers["authorization"] == f"Bearer {FAKE_KEY}"
    assert json.loads(req.content) == {"model": "gpt-4o-mini-tts", "input": "Hello there.",
                                       "voice": "nova", "speed": 1.1, "response_format": "mp3"}
    assert out.read_bytes() == b"ID3audio"
    assert al.calls == [(out, "Hello there.")]
    assert [w["word"] for w in words] == ["Hello", "there."]


def test_instructions_sent_only_when_set_and_no_key_no_header(tmp_path):
    seen = []

    def handler(req):
        seen.append(req)
        return httpx.Response(200, content=b"x")

    make(handler, {"instructions": "Calm and warm.", "api_key": "", "model": "tts-1"}).synthesize(
        text="Hi", voice="", speed=1.0, out_path=tmp_path / "a.mp3")
    body = json.loads(seen[0].content)
    assert body["instructions"] == "Calm and warm." and body["model"] == "tts-1"
    assert body["voice"] == "alloy"
    assert "authorization" not in seen[0].headers
    make(handler, {"instructions": ""}).synthesize(text="Hi", voice="nova", speed=1.0,
                                                   out_path=tmp_path / "b.mp3")
    assert "instructions" not in json.loads(seen[1].content)


@pytest.mark.parametrize("status,retryable", [(400, False), (401, False), (403, False), (404, False),
                                              (429, True), (500, True), (503, True)])
def test_errors(tmp_path, status, retryable):
    tts = make(lambda r: httpx.Response(status, text=f"error for key {FAKE_KEY}"))
    with pytest.raises(ProviderError) as e:
        tts.synthesize(text="Hi", voice="nova", speed=1.0, out_path=tmp_path / "a.mp3")
    assert e.value.retryable is retryable
    assert FAKE_KEY not in str(e.value)


def test_network_error_is_retryable(tmp_path):
    def handler(req):
        raise httpx.ConnectError("refused", request=req)

    with pytest.raises(ProviderError) as e:
        make(handler).synthesize(text="Hi", voice="nova", speed=1.0, out_path=tmp_path / "a.mp3")
    assert e.value.retryable and FAKE_KEY not in str(e.value)


def test_split_text():
    assert split_text("One. Two!") == ["One. Two!"]
    sentence = ("word " * 300).strip() + "."
    text = " ".join([sentence] * 5)
    chunks = split_text(text)
    assert len(chunks) > 1
    assert all(len(c) < MAX_CHARS for c in chunks)
    assert " ".join(chunks).split() == text.split()
    assert all(c.endswith(".") for c in chunks)
    long_one = "x" * 10 + " " + "word " * 1500
    chunks = split_text(long_one)
    assert all(len(c) < MAX_CHARS for c in chunks)
    assert " ".join(chunks).split() == long_one.split()


def test_long_text_is_chunked_and_concatenated(tmp_path):
    mp3 = tiny_mp3(tmp_path, 0.4)
    inputs = []

    def handler(req):
        inputs.append(json.loads(req.content)["input"])
        return httpx.Response(200, content=mp3)

    sentence = ("word " * 300).strip() + "."
    text = " ".join([sentence] * 5)
    al = RecordingAligner()
    out = tmp_path / "voice.mp3"
    make(handler, aligner=al).synthesize(text=text, voice="nova", speed=1.0, out_path=out)
    assert len(inputs) > 1 and all(len(i) < MAX_CHARS for i in inputs)
    assert al.calls == [(out, text)]  # aligned once over the whole file
    assert _mp3_duration(out) == pytest.approx(0.4 * len(inputs), abs=0.15)
    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(["voice.mp3", "tiny0.4.mp3"])


def test_even_aligner_end_to_end(tmp_path):
    mp3 = tiny_mp3(tmp_path, 1.0)
    out = tmp_path / "voice.mp3"
    words = make(lambda r: httpx.Response(200, content=mp3), aligner=EvenAligner()).synthesize(
        text="one two three", voice="nova", speed=1.0, out_path=out)
    assert [w["word"] for w in words] == ["one", "two", "three"]
    assert words[-1]["end"] <= _mp3_duration(out)


def test_default_aligner_inherits_url_and_key(monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    tts = OpenAITTS({"base_url": "http://tts.test/v1", "api_key": FAKE_KEY,
                     "align": {"provider": "openai", "base_url": "", "api_key": ""}})
    assert tts.aligner.base_url == "http://tts.test/v1" and tts.aligner.api_key == FAKE_KEY
    assert isinstance(OpenAITTS({}).aligner, EvenAligner)
    assert OpenAITTS({"base_url": ""}).base_url == "https://api.openai.com/v1"


def test_check(tmp_path):
    seen = []

    def ok(req):
        seen.append(req)
        return httpx.Response(200, json={"data": []})

    msg = make(ok).check()
    assert str(seen[0].url) == "http://tts.test/v1/models"
    assert seen[0].headers["authorization"] == f"Bearer {FAKE_KEY}"
    assert msg == "openai-compatible TTS at http://tts.test/v1, model gpt-4o-mini-tts, align recording"
    assert "models list not available" in make(lambda r: httpx.Response(404)).check()
    with pytest.raises(ProviderError) as e:
        make(lambda r: httpx.Response(401, text=f"Incorrect API key provided: {FAKE_KEY}")).check()
    assert not e.value.retryable and "OPENAI_API_KEY" in str(e.value) and FAKE_KEY not in str(e.value)
