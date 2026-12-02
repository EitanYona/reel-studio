"""ElevenLabs TTS with mocked HTTP only: no request ever leaves the process."""
import base64
import json

import httpx
import pytest

from studio import cli, envfile, voices
from studio.contracts import ProviderError
from studio.providers import make_tts
from studio.providers.tts_elevenlabs import DEFAULT_MODEL, ElevenLabsTTS, words_from_alignment

FAKE_KEY = "el-test-" + "k" * 24          # built at run time, not a real key
VOICE = "A" * 10 + "b" * 10               # a 20-character voice id


def alignment(text: str, step: float = 0.1) -> dict:
    chars = list(text)
    return {"characters": chars,
            "character_start_times_seconds": [round(i * step, 3) for i in range(len(chars))],
            "character_end_times_seconds": [round((i + 1) * step, 3) for i in range(len(chars))]}


def answer(text: str, audio: bytes = b"ID3audio") -> httpx.Response:
    return httpx.Response(200, json={"audio_base64": base64.b64encode(audio).decode(),
                                     "alignment": alignment(text), "normalized_alignment": None})


def make(handler, **conf):
    conf = {"api_key": FAKE_KEY, "base_url": "https://el.test", **conf}
    return ElevenLabsTTS(conf, client=httpx.Client(transport=httpx.MockTransport(handler)))


@pytest.fixture(autouse=True)
def _clean_voices(monkeypatch):
    monkeypatch.setattr(voices, "_settings", None)
    monkeypatch.delenv("TTS_PROVIDER", raising=False)
    voices.clear_cache()
    yield
    voices.clear_cache()


# ---------- alignment -> words ----------

def test_alignment_to_words_english():
    words = words_from_alignment(alignment("Hi,  there friend."))
    assert [w["word"] for w in words] == ["Hi,", "there", "friend."]
    assert words[0] == {"word": "Hi,", "start": 0.0, "end": 0.3}
    assert words[1]["start"] == 0.5 and words[1]["end"] == 1.0          # two spaces skipped
    assert words_from_alignment(alignment("a b"), offset=2.0)[1] == {"word": "b", "start": 2.2, "end": 2.3}
    assert words_from_alignment(None) == [] and words_from_alignment({}) == []


def test_alignment_to_words_hebrew():
    text = "שלום, עולם! מה נשמע?"
    words = words_from_alignment(alignment(text))
    assert [w["word"] for w in words] == ["שלום,", "עולם!", "מה", "נשמע?"]
    assert all(w["end"] > w["start"] for w in words)
    assert [w["start"] for w in words] == sorted(w["start"] for w in words)


# ---------- synthesize ----------

def test_request_shape_and_output(tmp_path):
    seen = []

    def handler(req):
        seen.append(req)
        return answer("שלום עולם")

    tts = make(handler)
    out = tmp_path / "sub" / "voice.mp3"
    words = tts.synthesize(text="שלום עולם", voice=VOICE, speed=1.0, out_path=out)
    (req,) = seen
    assert req.method == "POST"
    assert req.url.path == f"/v1/text-to-speech/{VOICE}/with-timestamps"
    assert req.url.params["output_format"] == "mp3_44100_128"
    assert req.headers["xi-api-key"] == FAKE_KEY and "authorization" not in req.headers
    assert json.loads(req.content) == {"text": "שלום עולם", "model_id": DEFAULT_MODEL}
    assert DEFAULT_MODEL == "eleven_v3"
    assert out.read_bytes() == b"ID3audio"
    assert [w["word"] for w in words] == ["שלום", "עולם"]


def test_model_language_and_speed_settings(tmp_path):
    bodies = []

    def handler(req):
        bodies.append(json.loads(req.content))
        return answer("hello")

    tts = make(handler, model="eleven_multilingual_v2", language="he")
    tts.synthesize(text="hello", voice=VOICE, speed=1.1, out_path=tmp_path / "a.mp3")
    tts.synthesize(text="hello", voice=VOICE, speed=2.0, out_path=tmp_path / "b.mp3")
    assert bodies[0] == {"text": "hello", "model_id": "eleven_multilingual_v2", "language_code": "he",
                         "voice_settings": {"speed": 1.1}}
    assert bodies[1]["voice_settings"] == {"speed": 1.2}                  # clamped to 0.7..1.2


def test_make_tts_reads_elevenlabs_block(monkeypatch):
    tts = make_tts({"tts": {"provider": "elevenlabs", "elevenlabs": {"api_key": FAKE_KEY, "model": "m1"}}})
    assert isinstance(tts, ElevenLabsTTS) and tts.model == "m1" and tts.api_key == FAKE_KEY
    assert make_tts({"tts": {"provider": "elevenlabs"}}).model == DEFAULT_MODEL


def test_voice_name_resolves_to_id(tmp_path):
    paths = []

    def handler(req):
        paths.append(req.url.path)
        if req.url.path == "/v2/voices":
            return httpx.Response(200, json={"voices": [{"voice_id": VOICE, "name": "Noa"}], "has_more": False})
        return answer("x")

    tts = make(handler)
    tts.synthesize(text="x", voice="noa", speed=1.0, out_path=tmp_path / "v.mp3")
    assert paths == ["/v2/voices", f"/v1/text-to-speech/{VOICE}/with-timestamps"]
    with pytest.raises(ProviderError, match="no voice named") as e:
        tts.synthesize(text="x", voice="Nobody", speed=1.0, out_path=tmp_path / "v.mp3")
    assert e.value.retryable is False


# ---------- errors ----------

@pytest.mark.parametrize("status,detail,match,retryable", [
    (401, {"status": "invalid_api_key", "message": "Invalid API key"}, "rejected the API key", False),
    (401, {"status": "quota_exceeded", "message": "This request exceeds your quota"}, "quota used up", False),
    (400, {"status": "voice_not_found", "message": "A voice with that ID was not found"}, "no voice", False),
    (404, {"status": "not_found", "message": "nope"}, "no voice", False),
    (422, [{"loc": ["body", "text"], "msg": "field required"}], "field required", False),
    (429, {"status": "too_many_concurrent_requests", "message": "slow down"}, "429", True),
    (503, {"status": "system_busy", "message": "busy"}, "503", True),
])
def test_errors(tmp_path, status, detail, match, retryable):
    tts = make(lambda req: httpx.Response(status, json={"detail": detail}))
    with pytest.raises(ProviderError, match=match) as e:
        tts.synthesize(text="hi", voice=VOICE, speed=1.0, out_path=tmp_path / "v.mp3")
    assert e.value.retryable is retryable
    assert FAKE_KEY not in str(e.value)


def test_missing_key_unreachable_and_bad_answer(tmp_path):
    with pytest.raises(ProviderError, match="ELEVENLABS_API_KEY") as e:
        ElevenLabsTTS({}).synthesize(text="hi", voice=VOICE, speed=1.0, out_path=tmp_path / "v.mp3")
    assert e.value.retryable is False

    def down(req):
        raise httpx.ConnectError("refused")
    with pytest.raises(ProviderError, match="unreachable") as e:
        make(down).synthesize(text="hi", voice=VOICE, speed=1.0, out_path=tmp_path / "v.mp3")
    assert e.value.retryable is True
    with pytest.raises(ProviderError, match="unreadable"):
        make(lambda r: httpx.Response(200, json={"audio_base64": "!!not base64!!"})).synthesize(
            text="hi", voice=VOICE, speed=1.0, out_path=tmp_path / "v.mp3")
    with pytest.raises(ProviderError, match="no ElevenLabs voice"):
        make(lambda r: answer("hi")).synthesize(text="hi", voice="", speed=1.0, out_path=tmp_path / "v.mp3")


def test_check_lists_models():
    def handler(req):
        assert req.url.path == "/v1/models"
        return httpx.Response(200, json=[{"model_id": "eleven_v3", "languages": [
            {"language_id": "en"}, {"language_id": "he"}]}])
    assert "Hebrew" in make(handler).check()
    with pytest.raises(ProviderError, match="no model"):
        make(handler, model="eleven_nope").check()


# ---------- voices ----------

VOICES_PAGE_1 = {"voices": [
    {"voice_id": VOICE, "name": "Noa", "category": "premade",
     "labels": {"gender": "female", "age": "young", "accent": "israeli", "language": "he",
                "use_case": "narrative_story"}},
    {"voice_id": "B" * 20, "name": "Dan", "category": "cloned", "labels": {}, "description": "Deep  calm\nvoice"},
], "has_more": True, "next_page_token": "p2"}
VOICES_PAGE_2 = {"voices": [{"voice_id": "C" * 20, "name": "Avi", "labels": {"gender": "male"}}],
                 "has_more": False, "next_page_token": None}


def voices_handler(calls):
    def handler(req):
        calls.append(req)
        assert req.url.path == "/v2/voices" and req.headers["xi-api-key"] == FAKE_KEY
        return httpx.Response(200, json=VOICES_PAGE_2 if req.url.params.get("next_page_token") == "p2"
                              else VOICES_PAGE_1)
    return handler


def test_list_voices_parses_labels_and_pages():
    calls = []
    rows = make(voices_handler(calls)).list_voices()
    assert len(calls) == 2 and calls[0].url.params["page_size"] == "100"
    assert rows[0] == {"id": VOICE, "name": "Noa",
                       "description": "female, young, israeli, he, narrative story (premade)"}
    assert rows[1]["description"] == "Deep calm voice (cloned)"
    assert [r["id"] for r in rows] == [VOICE, "B" * 20, "C" * 20]


def test_available_per_provider_and_cached():
    assert voices.available({"tts": {"provider": "kokoro"}}) == voices.VOICES
    assert voices.available({"tts": {"provider": "fake"}}) == voices.VOICES
    assert "alloy" in voices.available({"tts": {"provider": "openai"}})
    calls = []
    s = {"tts": {"provider": "elevenlabs", "elevenlabs": {"api_key": FAKE_KEY, "base_url": "https://el.test"}}}
    client = httpx.Client(transport=httpx.MockTransport(voices_handler(calls)))
    got = voices.available(s, client=client)
    assert list(got) == [VOICE, "B" * 20, "C" * 20] and got[VOICE].startswith("Noa: female")
    assert voices.available(s) == got and len(calls) == 2              # second call from the cache
    assert f"- {VOICE}: Noa" in voices.voice_list(s)


def test_voices_for_uses_the_provider_list(monkeypatch):
    el = {VOICE: "Noa", "B" * 20: "Dan", "C" * 20: "Avi"}
    cast = [{"name": "Mara", "voice": "B" * 20}, {"name": "Tom", "voice": "am_adam"}]
    got = voices.voices_for(["Narrator", "Mara", "Tom"], cast, VOICE, choices=el)
    assert got["Narrator"] == VOICE and got["Mara"] == "B" * 20
    assert got["Tom"] == "C" * 20                                       # Kokoro voice swapped for a free EL one
    # default stays Kokoro: the old signature and behaviour
    k = voices.voices_for(["Mara", "Tom"], cast, "af_heart")
    assert k["Tom"] == "am_adam" and k["Mara"] in voices.VOICES
    # the remembered provider (make_tts calls voices.use) picks its list
    voices.use({"tts": {"provider": "openai"}})
    o = voices.voices_for(["Mara", "Tom"], cast, "alloy")
    assert set(o.values()) <= set(voices.OPENAI_VOICES) and "alloy" not in o.values()


def test_voices_for_keeps_bible_voices_when_list_unavailable(monkeypatch):
    voices.use({"tts": {"provider": "elevenlabs", "elevenlabs": {}}})   # no key: listing fails
    cast = [{"name": "Mara", "voice": VOICE}, {"name": "Tom", "voice": VOICE}, {"name": "Ada"}]
    got = voices.voices_for(["Mara", "Tom", "Ada"], cast, "")
    assert got == {"Mara": VOICE, "Tom": "", "Ada": ""}


def test_bible_fix_voices_uses_provider_list():
    from studio import bible_write
    s = {"tts": {"provider": "openai"}}
    ch = {"series": {"telling": "dialogue"}, "voice": {"name": "alloy"}}
    data = {"cast": [{"name": "Mara", "voice": "af_heart"}, {"name": "Tom", "voice": "nova"}]}
    bible_write.fix_voices(data, ch, s)
    vs = [c["voice"] for c in data["cast"]]
    assert all(v in voices.OPENAI_VOICES for v in vs) and "alloy" not in vs and len(set(vs)) == 2
    text = bible_write.voices_text(ch, s)
    assert "- nova:" in text and "- alloy:" not in text and "af_heart" not in text


# ---------- CLI: init, auth, voices list ----------

@pytest.fixture
def repo(tmp_path, monkeypatch):
    from tests.test_cli import write_settings
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STUDIO_CONFIG", str(write_settings(tmp_path)))
    return tmp_path


def run(capsys, *argv):
    rc = cli.main(list(argv))
    cap = capsys.readouterr()
    return rc, (json.loads(cap.out) if "--json" in argv and cap.out.strip() else None), cap


def test_init_and_auth_elevenlabs(repo, capsys, monkeypatch):
    rc, data, _ = run(capsys, "init", "--tts", "elevenlabs", "--json")
    assert rc == 0 and envfile.read(repo / ".env")["TTS_PROVIDER"] == "elevenlabs"
    rc, data, _ = run(capsys, "auth", "status", "--json")
    assert data["secrets"]["ELEVENLABS_API_KEY"] is False
    assert any(m["key"] == "ELEVENLABS_API_KEY" and m["command"] == "./studio.sh auth elevenlabs"
               for m in data["missing"])
    monkeypatch.setenv("EL", FAKE_KEY)
    rc, data, cap = run(capsys, "auth", "elevenlabs", "--from-env", "EL", "--language", "he", "--json")
    assert rc == 0 and data["saved"] == ["ELEVENLABS_API_KEY", "ELEVENLABS_LANGUAGE", "TTS_PROVIDER"]
    assert FAKE_KEY not in cap.out and FAKE_KEY not in cap.err
    env = envfile.read(repo / ".env")
    assert env["ELEVENLABS_API_KEY"] == FAKE_KEY and env["ELEVENLABS_LANGUAGE"] == "he"
    rc, data, _ = run(capsys, "auth", "status", "--json")
    assert data["secrets"]["ELEVENLABS_API_KEY"] is True and data["providers"]["tts"] == "elevenlabs"
    rc, data, _ = run(capsys, "auth", "elevenlabs", "--from-env", "EL", "--language", "hebrew", "--json")
    assert rc == 1 and "ISO 639-1" in data["error"]


def test_voices_list_kokoro_plain_and_json(repo, capsys, monkeypatch):
    from tests.test_cli import write_settings
    rc, _, cap = run(capsys, "voices", "list")            # fake provider -> Kokoro's list
    lines = cap.out.strip().splitlines()
    assert rc == 0 and len(lines) == len(voices.VOICES)
    assert lines[0].split("\t") == ["af_heart", "af_heart", voices.VOICES["af_heart"]]
    rc, data, _ = run(capsys, "voices", "list", "--json")
    assert data["ok"] and data["provider"] == "fake" and data["voices"][0]["id"] == "af_heart"


def test_voices_list_elevenlabs(repo, capsys, monkeypatch):
    import yaml
    path = repo / "studio.yaml"
    s = yaml.safe_load(path.read_text())
    s["tts"] = {"provider": "elevenlabs", "elevenlabs": {"api_key": FAKE_KEY, "base_url": "https://el.test"}}
    path.write_text(yaml.safe_dump(s))
    calls = []
    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: real(transport=httpx.MockTransport(voices_handler(calls))))
    rc, _, cap = run(capsys, "voices", "list")
    assert rc == 0
    assert cap.out.splitlines()[0] == f"{VOICE}\tNoa\tfemale, young, israeli, he, narrative story (premade)"
    rc, data, _ = run(capsys, "voices", "list", "--json")
    assert data["provider"] == "elevenlabs" and [v["name"] for v in data["voices"]] == ["Noa", "Dan", "Avi"]
    monkeypatch.setattr(httpx, "Client", lambda *a, **k: real(transport=httpx.MockTransport(
        lambda r: httpx.Response(401, json={"detail": {"status": "invalid_api_key", "message": "bad"}}))))
    rc, data, _ = run(capsys, "voices", "list", "--json")
    assert rc == 1 and "rejected" in data["error"] and "auth elevenlabs" in data["hint"]
    assert FAKE_KEY not in json.dumps(data)


# ---------- `auth check` / `auth unset` (setup falls back to Kokoro on a bad key) ----------

def _cli_env(tmp_path, monkeypatch, handler, key=FAKE_KEY):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".env").write_text(f"TTS_PROVIDER=elevenlabs\nELEVENLABS_API_KEY={key}\n"
                                   "ELEVENLABS_BASE_URL=https://el.test\nPOSTGRES_PASSWORD=pw\n")
    real = httpx.Client
    seen = []

    def client(*a, **kw):
        def spy(req):
            seen.append(req)
            return handler(req)
        return real(transport=httpx.MockTransport(spy))
    monkeypatch.setattr("studio.providers.tts_elevenlabs.httpx.Client", client)
    return seen


def test_auth_check_accepts_a_good_key(tmp_path, monkeypatch, capsys):
    seen = _cli_env(tmp_path, monkeypatch, lambda r: httpx.Response(200, json={"voices": []}))
    rc = cli.main(["auth", "check", "elevenlabs", "--json"])
    out = capsys.readouterr().out
    assert rc == 0 and json.loads(out)["valid"] is True
    assert seen[0].url.path == "/v2/voices" and seen[0].headers["xi-api-key"] == FAKE_KEY
    assert FAKE_KEY not in out


@pytest.mark.parametrize("status,code,rc,valid", [(401, "invalid_api_key", 3, False),
                                                   (503, "system_busy", 4, None)])
def test_auth_check_rejected_or_unreachable(tmp_path, monkeypatch, capsys, status, code, rc, valid):
    body = {"detail": {"status": code, "message": f"bad key {FAKE_KEY}"}}
    _cli_env(tmp_path, monkeypatch, lambda r: httpx.Response(status, json=body))
    assert cli.main(["auth", "check", "elevenlabs", "--json"]) == rc
    cap = capsys.readouterr()
    data = json.loads(cap.out)
    assert data["ok"] is False and data["valid"] is valid
    assert FAKE_KEY not in cap.out + cap.err                    # the key never shows


def test_auth_check_missing_key_and_unset(tmp_path, monkeypatch, capsys):
    seen = _cli_env(tmp_path, monkeypatch, lambda r: httpx.Response(200, json={"voices": []}))
    assert cli.main(["auth", "unset", "elevenlabs", "--json"]) == 0
    assert json.loads(capsys.readouterr().out)["removed"] == ["ELEVENLABS_API_KEY"]
    env = envfile.read(tmp_path / ".env")
    assert not envfile.is_set(env, "ELEVENLABS_API_KEY") and env["POSTGRES_PASSWORD"] == "pw"
    assert cli.main(["auth", "check", "elevenlabs", "--json"]) == 3
    assert json.loads(capsys.readouterr().out)["reason"] == "missing" and not seen
