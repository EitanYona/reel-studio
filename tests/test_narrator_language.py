"""The narrator's language is the one rule: what is written follows it, and the voice must speak it."""
import json
from types import SimpleNamespace

import pytest
import yaml

from studio import cli, config, ending, ideas, languages, stages, topics, voices
from studio.contracts import LLMResult
from studio.onboard import actions
from studio.providers.tts_elevenlabs import ElevenLabsTTS
from tests.test_cli import write_settings
from tests.test_queue import URL, conn  # noqa: F401 - fixture


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STUDIO_CONFIG", str(write_settings(tmp_path)))
    return tmp_path


def provider(monkeypatch, name):
    monkeypatch.setattr(voices, "provider", lambda settings=None: name)


def run(capsys, *argv):
    rc = cli.main([*argv, "--json"])
    return rc, json.loads(capsys.readouterr().out)


def create(capsys, *extra):
    return run(capsys, "channel", "create", "c", "--niche", "n", "--audience", "a", *extra)


def yml(repo):
    return yaml.safe_load(next(repo.rglob("c/channel.yaml")).read_text())


def test_the_rule():
    assert voices.voice_problem("kokoro", "af_heart", "en") is None
    assert voices.voice_problem("kokoro", "af_heart", "en-GB") is None
    assert "English only" in voices.voice_problem("kokoro", "", "he")
    assert "cannot narrate a Spanish channel" in voices.voice_problem("kokoro", "af_heart", "es")
    assert "English Kokoro voice" in voices.voice_problem("elevenlabs", "af_heart", "he")
    assert voices.voice_problem("elevenlabs", "21m00Tcm4TlvDq8ikWAM", "he") is None
    assert voices.voice_problem("openai", "nova", "he") is None
    assert voices.voice_problem("fake", "af_heart", "he") is None


def test_create_refuses_kokoro_for_hebrew(repo, capsys, monkeypatch):
    provider(monkeypatch, "kokoro")
    rc, data = create(capsys, "--language", "he")
    assert rc == 1 and "Kokoro" in data["error"] and "Hebrew" in data["error"] and "auth elevenlabs" in data["hint"]
    assert not list(repo.rglob("c/channel.yaml"))
    # setup saves the channel before its voice step: no voice yet, never an English one
    rc, data = create(capsys, "--language", "he", "--voice-later", "--ending", "follow")
    assert rc == 0, data
    assert yml(repo)["voice"]["name"] == "" and yml(repo)["ending"]["line"] == ending.default_lines("he")["follow"]
    assert data["ending_lines"] == ending.default_lines("he")


def test_create_update_to_another_language_drops_the_old_research(repo, capsys, monkeypatch):
    provider(monkeypatch, "fake")
    assert create(capsys)[0] == 0
    research = next(repo.rglob("c/channel.yaml")).parent / topics.RESEARCH_FILE
    research.write_text("english research")
    assert create(capsys, "--update")[0] == 0 and research.exists()
    assert create(capsys, "--language", "he", "--update")[0] == 0 and not research.exists()


def test_changing_the_language_or_voice_keeps_them_consistent(repo, capsys, monkeypatch):
    provider(monkeypatch, "kokoro")
    assert create(capsys, "--ending", "follow")[0] == 0
    rc, data = run(capsys, "channel", "edit", "c", "--language", "he")
    assert rc == 1 and "English only" in data["error"] and yml(repo)["language"] == "en"

    provider(monkeypatch, "elevenlabs")
    rc, data = run(capsys, "channel", "edit", "c", "--language", "he")     # the stored voice is an English one
    assert rc == 1 and "af_heart" in data["error"]
    folder = next(repo.rglob("c/channel.yaml")).parent
    (folder / topics.RESEARCH_FILE).write_text("english research")
    rc, data = run(capsys, "channel", "edit", "c", "--language", "he", "--voice", "21m00Tcm4TlvDq8ikWAM")
    assert rc == 0, data
    assert yml(repo)["ending"]["line"] == ending.default_lines("he")["follow"]
    assert not (folder / topics.RESEARCH_FILE).exists()                    # researched again, for Israel
    rc, data = run(capsys, "channel", "edit", "c", "--voice", "am_adam")
    assert rc == 1 and "English Kokoro voice" in data["error"]

    provider(monkeypatch, "kokoro")                                        # back to English and the free voice
    rc, data = run(capsys, "channel", "edit", "c", "--language", "en")
    assert rc == 0, data
    assert yml(repo)["voice"]["name"] == "af_heart" and yml(repo)["ending"]["line"] == ending.DEFAULT_LINES["follow"]
    assert run(capsys, "channel", "edit", "c", "--niche", "other")[0] == 0   # other edits are never blocked


class Recorder:
    def __init__(self):
        self.calls = []

    def complete_json(self, *, system, prompt, schema, **kw):
        self.calls.append((system, prompt))
        props = schema.get("properties") or {}
        data = {"passed": True, "notes": []} if "passed" in props else \
            {"title": "כותרת", "hook": "וו", "lines": [{"say": "שלום", "screen": "שלום"}], "caption": "תיאור",
             "hashtags": ["היסטוריה"]} if "lines" in props else {"reply": "r", "draft": "d"}
        return LLMResult(data=data, model="rec", input_tokens=0, output_tokens=0, usd=0.0)


@pytest.mark.parametrize("language, hebrew", [("he", True), ("en", False)])
def test_sample_writer_and_reviewer_prompts_follow_the_language(repo, capsys, monkeypatch, language, hebrew):
    provider(monkeypatch, "fake")
    assert create(capsys, "--language", language, "--format", "shorts")[0] == 0
    ch = config.load_channel(next(repo.rglob("c/channel.yaml")))
    llm = Recorder()
    topics.sample(config.load_settings(write_settings(repo)), ch, "a topic", llm=llm)
    view = config.channel_view(ch, "shorts")
    for stage in ("script", "review"):                                     # the worker's writer and reviewer
        entry = next(e for e in view["pipeline"] if e["stage"] == stage)
        ctx = SimpleNamespace(stage=entry, channel=view, settings={}, llm=llm, workdir=repo, add_cost=lambda r: None)
        stages._llm_call(ctx, {}, stages.REVIEW_SCHEMA if stage == "review" else stages.script_schema(view))
    assert len(llm.calls) == 3                                             # sample, writer, reviewer
    for system, prompt in llm.calls:
        assert ("in Hebrew" in system and "Israeli Hebrew" in system) is hebrew
        assert f"(language: {language})" in system
        assert "Language\n" in prompt
    if not hebrew:
        assert llm.calls[0][0] == stages.SYSTEM.replace("{name}", "C").replace("{language}", "en")


def test_english_channel_described_in_hebrew_still_writes_english():
    ch = {"language": "en", "niche": "היסטוריה"}
    assert "in English" in languages.language_brief(ch, "every topic")[0]
    assert languages.language_brief({"language": "en", "niche": "café history"}, "x") == []


def test_length_target_uses_the_language_pace():
    values = {"target_set": True, "target_seconds": 30, "max_seconds": 60}
    assert "2.3 words per second, in Hebrew" in stages.append_length("", "p", values, "he")
    assert "in English" in stages.append_length("", "p", values)


def test_idea_chat_proposes_in_the_chosen_language():
    llm = Recorder()
    turns = [{"role": "user", "text": "history"}]
    ideas.chat({}, turns, llm=llm, language="he")
    ideas.chat({}, turns, llm=llm)
    assert "write `draft` in Hebrew" in llm.calls[0][0] and llm.calls[1][0] == ideas.CHAT_SYSTEM


def test_setup_actions_pass_the_language(tmp_path):
    spec = actions.build("idea_chat", {"turns": [{"role": "user", "text": "x"}], "language": "he"}, tmp_path)
    assert spec.argv[spec.argv.index("--language") + 1] == "he"
    base = {"niche": "n", "audience": "a", "format": "shorts", "per_day": 1, "language": "he"}
    assert "--voice-later" in actions.build("channel_create", base, tmp_path).argv
    assert "--voice-later" not in actions.build("channel_create", {**base, "voice": "21m00Tcm4TlvDq8ikWAM"}, tmp_path).argv


def test_elevenlabs_sends_the_channels_language_not_the_configured_one():
    tts = ElevenLabsTTS({"api_key": "k", "language": "he"})
    assert voices.tts_for(tts, {"language": "en-US"}).language == "en" and tts.language == "he"
    plain = ElevenLabsTTS({"api_key": "k"})
    assert voices.tts_for(plain, {"language": "he"}) is plain


@pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set")
def test_doctor_and_channel_on_refuse_a_voice_that_cannot_speak(tmp_path, monkeypatch, capsys, conn):  # noqa: F811
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STUDIO_CONFIG", str(write_settings(tmp_path, URL)))
    provider(monkeypatch, "fake")
    assert create(capsys, "--language", "he", "--voice", "af_heart")[0] == 0
    provider(monkeypatch, "kokoro")                                       # a channel from before the rule
    checks = {c["name"]: c for c in run(capsys, "doctor")[1]["checks"]}
    assert checks["voice language: c"]["warning"]                         # off: `up` is not held back
    conn.execute("insert into channels (slug, enabled) values ('c', true) on conflict (slug) do update set enabled = true")
    checks = {c["name"]: c for c in run(capsys, "doctor")[1]["checks"]}
    assert checks["voice language: c"]["ok"] is False and "Hebrew" in checks["voice language: c"]["detail"]
    rc, data = run(capsys, "channel", "on", "c")
    assert rc == 1 and "English only" in data["error"]
