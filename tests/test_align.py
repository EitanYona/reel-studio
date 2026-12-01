import sys
import types

import httpx
import pytest

import studio.align as align
from studio.align import (EvenAligner, OpenAIAligner, WhisperAligner, make_aligner,
                          map_to_script)
from studio.contracts import ProviderError, Word

FAKE_KEY = "test-key-not-real"


def W(word, start, end):
    return Word(word=word, start=start, end=end)


def assert_valid(words, script, duration):
    assert [w["word"] for w in words] == script
    prev = 0.0
    for w in words:
        assert prev <= w["start"] <= w["end"] <= duration
        prev = w["end"]


def test_exact_match_takes_heard_timings():
    script = "Hello brave new world.".split()
    heard = [W("hello", 0.1, 0.4), W("brave", 0.5, 0.8), W("new", 0.9, 1.0), W("world", 1.1, 1.6)]
    out = map_to_script(script, heard, 2.0)
    assert_valid(out, script, 2.0)
    assert [(w["start"], w["end"]) for w in out] == [(0.1, 0.4), (0.5, 0.8), (0.9, 1.0), (1.1, 1.6)]
    assert out[-1]["word"] == "world."  # script spelling and punctuation kept


def test_recogniser_splits_a_word():
    script = "It costs twenty-five dollars".split()
    heard = [W("It", 0.0, 0.2), W("costs", 0.2, 0.6), W("twenty", 0.6, 0.9), W("five", 0.9, 1.2),
             W("dollars", 1.2, 1.7)]
    out = map_to_script(script, heard, 2.0)
    assert_valid(out, script, 2.0)
    assert out[2]["word"] == "twenty-five"
    assert (out[2]["start"], out[2]["end"]) == (0.6, 1.2)
    assert out[3]["start"] == 1.2


def test_recogniser_merges_words():
    script = "a cup of to go".split()
    heard = [W("a", 0.0, 0.1), W("cup", 0.1, 0.4), W("of", 0.4, 0.5), W("togo", 0.5, 1.1)]
    out = map_to_script(script, heard, 1.5)
    assert_valid(out, script, 1.5)
    assert out[3]["start"] == 0.5 and out[4]["end"] == 1.1
    assert out[3]["end"] == out[4]["start"]


def test_missing_words_are_interpolated():
    script = "one two three four five".split()
    heard = [W("one", 0.0, 0.5), W("five", 2.0, 2.5)]
    out = map_to_script(script, heard, 3.0)
    assert_valid(out, script, 3.0)
    assert out[1]["start"] == 0.5 and out[3]["end"] == 2.0
    assert out[1]["end"] == out[2]["start"]


def test_missing_at_edges_and_clamped_to_duration():
    script = "first middle last".split()
    heard = [W("middle", 1.0, 1.5)]
    out = map_to_script(script, heard, 2.0)
    assert_valid(out, script, 2.0)
    assert out[0]["start"] == 0.0 and out[0]["end"] == 1.0
    assert out[2]["start"] == 1.5 and out[2]["end"] == 2.0


def test_punctuation_only_tokens_and_overlaps_stay_monotonic():
    script = "Wait — what? Really!".split()
    heard = [W("wait", 0.0, 0.5), W("what", 0.4, 0.9), W("really", 0.8, 3.0)]
    out = map_to_script(script, heard, 2.0)
    assert_valid(out, script, 2.0)
    assert out[1]["word"] == "—"


def test_nothing_heard_falls_back_to_even():
    script = "alpha beta gamma".split()
    out = map_to_script(script, [], 3.0)
    assert_valid(out, script, 3.0)
    assert out[0]["start"] == 0.0 and out[-1]["end"] == pytest.approx(3.0, abs=0.01)


def test_no_match_falls_back_to_even():
    script = "alpha beta".split()
    out = map_to_script(script, [W("zzz", 0.0, 0.2)], 1.0)
    assert_valid(out, script, 1.0)
    assert out[-1]["end"] == pytest.approx(1.0, abs=0.01)  # even timings, not the 0.2s heard span


def test_empty_script():
    assert map_to_script([], [W("x", 0, 1)], 1.0) == []


def test_even_aligner(monkeypatch, tmp_path):
    monkeypatch.setattr(align, "_mp3_duration", lambda p: 2.0)
    out = EvenAligner().align(tmp_path / "a.mp3", "one two three")
    assert_valid(out, ["one", "two", "three"], 2.0)


def test_openai_aligner_request_shape(monkeypatch, tmp_path):
    monkeypatch.setattr(align, "_mp3_duration", lambda p: 2.0)
    audio = tmp_path / "voice.mp3"
    audio.write_bytes(b"ID3fake")
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["auth"] = req.headers.get("authorization")
        seen["ctype"] = req.headers["content-type"]
        seen["body"] = req.read()
        return httpx.Response(200, json={"text": "hi there", "duration": 2.0, "words": [
            {"word": " Hi", "start": 0.1, "end": 0.5}, {"word": "there", "start": 0.6, "end": 1.2}]})

    a = OpenAIAligner("http://tts.test/v1/", FAKE_KEY, client=httpx.Client(
        transport=httpx.MockTransport(handler)))
    out = a.align(audio, "Hi there!")
    assert seen["url"] == "http://tts.test/v1/audio/transcriptions"
    assert seen["auth"] == f"Bearer {FAKE_KEY}"
    assert seen["ctype"].startswith("multipart/form-data")
    body = seen["body"]
    for part in (b'name="model"', b"whisper-1", b'name="response_format"', b"verbose_json",
                 b'name="timestamp_granularities[]"', b"word", b'name="file"', b"ID3fake"):
        assert part in body
    assert out == [W("Hi", 0.1, 0.5), W("there!", 0.6, 1.2)]


def test_openai_aligner_errors(tmp_path):
    audio = tmp_path / "voice.mp3"
    audio.write_bytes(b"x")

    def client(status, text=""):
        return httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(status, text=text)))

    with pytest.raises(ProviderError) as e:
        bad = client(401, f"bad key {FAKE_KEY}")
        OpenAIAligner("http://tts.test", FAKE_KEY, client=bad).align(audio, "x")
    assert not e.value.retryable and FAKE_KEY not in str(e.value) and "OPENAI_API_KEY" in str(e.value)
    with pytest.raises(ProviderError) as e:
        OpenAIAligner("http://tts.test", FAKE_KEY, client=client(503)).align(audio, "x")
    assert e.value.retryable


def _fake_whisper_module(calls):
    class Model:
        def __init__(self, name, **kw):
            calls.append((name, kw))

        def transcribe(self, path, word_timestamps):
            assert word_timestamps is True
            seg = types.SimpleNamespace(words=[types.SimpleNamespace(word=" Hello", start=0.0, end=0.4),
                                               types.SimpleNamespace(word=" world", start=0.5, end=0.9)])
            return iter([seg]), None

    return types.SimpleNamespace(WhisperModel=Model)


def test_whisper_aligner_loads_model_once(monkeypatch, tmp_path):
    calls = []
    monkeypatch.setitem(sys.modules, "faster_whisper", _fake_whisper_module(calls))
    monkeypatch.setattr(WhisperAligner, "_models", {})
    monkeypatch.setattr(align, "_mp3_duration", lambda p: 1.0)
    monkeypatch.setattr(align, "_decode_16k", lambda p: "samples")
    monkeypatch.setenv("STORAGE_PATH", str(tmp_path))
    a = WhisperAligner(model="tiny")
    assert a.align(tmp_path / "a.mp3", "Hello, world.") == [W("Hello,", 0.0, 0.4), W("world.", 0.5, 0.9)]
    WhisperAligner(model="tiny").align(tmp_path / "a.mp3", "Hello world")
    assert len(calls) == 1
    assert calls[0][1]["download_root"] == str(tmp_path / "models" / "whisper")


def test_whisper_missing_gives_install_hint(monkeypatch):
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    with pytest.raises(ProviderError) as e:
        WhisperAligner()
    assert not e.value.retryable and "reel-studio[whisper]" in str(e.value)


def test_make_aligner(monkeypatch):
    monkeypatch.setitem(sys.modules, "faster_whisper", None)
    assert isinstance(make_aligner({}), EvenAligner)
    assert isinstance(make_aligner({"provider": "auto"}), EvenAligner)
    assert isinstance(make_aligner({"provider": ""}), EvenAligner)
    assert isinstance(make_aligner({"provider": "even"}), EvenAligner)
    oa = make_aligner({"provider": "openai", "base_url": "http://x.test/v1", "api_key": FAKE_KEY,
                       "model": ""})
    assert isinstance(oa, OpenAIAligner) and oa.model == "whisper-1"
    with pytest.raises(ProviderError):
        make_aligner({"provider": "whisper"})
    with pytest.raises(ValueError):
        make_aligner({"provider": "nope"})
    monkeypatch.setitem(sys.modules, "faster_whisper", _fake_whisper_module([]))
    w = make_aligner({"provider": "auto", "model": ""})
    assert isinstance(w, WhisperAligner) and w.model == "base"
