"""`voices sample`, `voices design`, `voices save`. ElevenLabs only through a mocked HTTP
transport: no request ever leaves the process."""
import base64
import json

import httpx
import pytest
import yaml

from studio import cli, voices
from studio.providers.tts_elevenlabs import DESIGN_MODEL

FAKE_KEY = "el-test-" + "k" * 24          # built at run time, not a real key
DESC = "a warm, calm woman in her forties, slow and clear"
SAVED_ID = "S" * 10 + "v" * 10             # a 20-character voice id
REAL_CLIENT = httpx.Client


@pytest.fixture
def repo(tmp_path, monkeypatch):
    from tests.test_cli import write_settings
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STUDIO_CONFIG", str(write_settings(tmp_path)))
    voices.clear_cache()
    return tmp_path


def run(capsys, *argv):
    rc = cli.main(list(argv))
    cap = capsys.readouterr()
    return rc, (json.loads(cap.out) if "--json" in argv and cap.out.strip() else None), cap


def use_elevenlabs(repo, monkeypatch, handler):
    path = repo / "studio.yaml"
    s = yaml.safe_load(path.read_text())
    s["tts"] = {"provider": "elevenlabs", "elevenlabs": {"api_key": FAKE_KEY, "base_url": "https://el.test"}}
    path.write_text(yaml.safe_dump(s))
    seen = []

    def client(*a, **kw):
        def spy(req):
            seen.append(req)
            return handler(req)
        return REAL_CLIENT(transport=httpx.MockTransport(spy))
    monkeypatch.setattr("studio.providers.tts_elevenlabs.httpx.Client", client)
    return seen


# ---------- sample ----------

def test_sample_writes_and_reuses(repo, capsys):
    rc, data, _ = run(capsys, "voices", "sample", "af_heart", "am_adam", "--json")
    assert rc == 0 and data["ok"] and data["provider"] == "fake"
    assert data["samples"] == [{"voice": "af_heart", "file": "previews/voices/fake-af_heart.mp3"},
                               {"voice": "am_adam", "file": "previews/voices/fake-am_adam.mp3"}]
    f = repo / "previews/voices/fake-af_heart.mp3"
    assert f.stat().st_size > 0
    f.write_bytes(b"kept")                       # reused unless --force
    rc, data, _ = run(capsys, "voices", "sample", "af_heart", "--json")
    assert rc == 0 and f.read_bytes() == b"kept"
    rc, data, _ = run(capsys, "voices", "sample", "af_heart", "--force", "--text", "Hello there.",
                      "--out", "elsewhere", "--json")
    assert rc == 0 and data["samples"][0]["file"] == "elsewhere/fake-af_heart.mp3"
    assert (repo / "elsewhere/fake-af_heart.mp3").stat().st_size > 0


def test_sample_unknown_voice(repo, capsys):
    rc, data, _ = run(capsys, "voices", "sample", "af_heart", "nobody", "--json")
    assert rc == 1 and "nobody" in data["error"] and "voices list" in data["hint"]
    assert not (repo / "previews/voices").exists()


# ---------- design ----------

def design_handler(req):
    if req.url.path == "/v1/text-to-voice/design":
        body = json.loads(req.content)
        return httpx.Response(200, json={"text": body.get("text") or "An auto text.", "previews": [
            {"generated_voice_id": "gen/1", "audio_base_64": base64.b64encode(b"ID3one").decode(),
             "media_type": "audio/mpeg", "duration_secs": 4.2},
            {"generated_voice_id": "gen2", "audio_base_64": base64.b64encode(b"ID3two").decode(),
             "media_type": "audio/mpeg", "duration_secs": 3.0}]})
    if req.url.path == "/v1/text-to-voice":
        return httpx.Response(200, json={"voice_id": SAVED_ID, "name": "Bedtime"})
    return httpx.Response(404, json={"detail": {"status": "not_found", "message": "no"}})


def test_design_writes_previews(repo, capsys, monkeypatch):
    seen = use_elevenlabs(repo, monkeypatch, design_handler)
    rc, data, cap = run(capsys, "voices", "design", "--describe", DESC, "--json")
    assert rc == 0 and data["ok"] and data["text"] == "An auto text."
    assert data["previews"] == [
        {"id": "gen/1", "file": "previews/voices/design-gen_1.mp3", "seconds": 4.2},
        {"id": "gen2", "file": "previews/voices/design-gen2.mp3", "seconds": 3.0}]
    assert (repo / "previews/voices/design-gen_1.mp3").read_bytes() == b"ID3one"
    req = seen[-1]
    assert req.method == "POST" and req.url.path == "/v1/text-to-voice/design"
    assert req.url.params["output_format"] == "mp3_44100_128"
    assert req.headers["xi-api-key"] == FAKE_KEY
    assert json.loads(req.content) == {"voice_description": DESC, "model_id": DESIGN_MODEL,
                                       "auto_generate_text": True}
    assert FAKE_KEY not in cap.out
    text = "This is the sample text the designed voices read aloud, long enough for ElevenLabs to take it as is."
    rc, data, _ = run(capsys, "voices", "design", "--describe", DESC, "--text", text, "--json")
    assert rc == 0 and json.loads(seen[-1].content)["text"] == text and data["text"] == text
    assert "auto_generate_text" not in json.loads(seen[-1].content)


def test_design_errors(repo, capsys, monkeypatch):
    rc, data, _ = run(capsys, "voices", "design", "--describe", DESC, "--json")      # fake provider
    assert rc == 1 and "ElevenLabs" in data["error"] and data["hint"] == "./studio.sh auth elevenlabs"
    seen = use_elevenlabs(repo, monkeypatch, design_handler)
    rc, data, _ = run(capsys, "voices", "design", "--describe", "too short", "--json")
    assert rc == 1 and "20 to 1000" in data["error"]
    rc, data, _ = run(capsys, "voices", "design", "--describe", DESC, "--text", "short", "--json")
    assert rc == 1 and "100 to 1000" in data["error"]
    assert not seen
    use_elevenlabs(repo, monkeypatch, lambda r: httpx.Response(
        401, json={"detail": {"status": "invalid_api_key", "message": "bad"}}))
    rc, data, _ = run(capsys, "voices", "design", "--describe", DESC, "--json")
    assert rc == 1 and "rejected" in data["error"] and "auth elevenlabs" in data["hint"]
    assert FAKE_KEY not in json.dumps(data)


# ---------- save ----------

def test_save_returns_voice_id(repo, capsys, monkeypatch):
    seen = use_elevenlabs(repo, monkeypatch, design_handler)
    rc, data, _ = run(capsys, "voices", "save", "gen2", "--name", "Bedtime", "--describe", DESC, "--json")
    assert rc == 0 and data == {"ok": True, "voice_id": SAVED_ID, "name": "Bedtime"}
    req = seen[-1]
    assert req.method == "POST" and req.url.path == "/v1/text-to-voice"
    assert req.headers["xi-api-key"] == FAKE_KEY
    assert json.loads(req.content) == {"voice_name": "Bedtime", "voice_description": DESC,
                                       "generated_voice_id": "gen2"}
    # the saved id works as a channel voice: an id is used as is, without a lookup
    from studio.providers.tts_elevenlabs import ElevenLabsTTS
    assert ElevenLabsTTS({"api_key": FAKE_KEY}).resolve(SAVED_ID) == SAVED_ID


def test_save_needs_elevenlabs(repo, capsys):
    rc, data, _ = run(capsys, "voices", "save", "gen2", "--name", "Bedtime", "--describe", DESC, "--json")
    assert rc == 1 and data["hint"] == "./studio.sh auth elevenlabs"
