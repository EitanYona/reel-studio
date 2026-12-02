"""How a series is told (series.telling): config, channel create, bible voices, fake LLM speakers."""
import copy
import re
from pathlib import Path

import pytest
import yaml

from studio import bible, bible_write, config, voices
from studio.providers.llm_fake import FakeLLM
from tests.test_cli import repo, run  # noqa: F401 - the CLI fixture and helper

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = {"templates_dir": str(ROOT / "templates"), "llm": {"models": {"write": "m"}}}
TEMPLATES = ROOT / "templates" / "niche" / "prompts" / "series"


def _make(capsys, slug="tales", *extra):
    rc, data, _ = run(capsys, "channel", "create", slug, "--niche", "true sea mysteries", "--audience", "adults",
                      "--format", "series", *extra, "--json")
    assert rc == 0, data
    return config.load_channel(Path(data["path"]) / "channel.yaml")


class Spy(FakeLLM):
    def __init__(self, cast=None):
        self.calls, self.cast = [], cast

    def complete_json(self, **kw):
        self.calls.append(kw)
        r = super().complete_json(**kw)
        if self.cast is not None and "arcs" in kw["schema"]["properties"]:
            r.data["cast"] = copy.deepcopy(self.cast)
        return r


# ---------- config and channel create ----------

def test_config_validates_telling(repo, capsys):  # noqa: F811
    ch = _make(capsys)
    assert ch["series"]["telling"] == "narrator" and voices.telling(ch) == "narrator"
    f = ch["dir"] / "channel.yaml"
    data = yaml.safe_load(f.read_text())
    for t in voices.TELLINGS:
        data["series"]["telling"] = t
        f.write_text(yaml.safe_dump(data))
        assert voices.telling(config.load_channel(f)) == t
    data["series"]["telling"] = "chorus"
    f.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match="series.telling"):
        config.load_channel(f)
    del data["series"]["telling"]                       # an older channel: narrator
    f.write_text(yaml.safe_dump(data))
    assert voices.telling(config.load_channel(f)) == "narrator"


def test_channel_create_telling_and_update_keeps_it(repo, capsys):  # noqa: F811
    ch = _make(capsys, "talk", "--telling", "dialogue")
    assert ch["series"]["telling"] == "dialogue"
    rc, data, _ = run(capsys, "channel", "create", "talk", "--niche", "true sea mysteries", "--audience",
                      "adults", "--format", "series", "--episodes", "6", "--update", "--json")
    assert rc == 0, data
    ch = config.load_channel(ch["dir"] / "channel.yaml")
    assert ch["series"]["telling"] == "dialogue" and ch["series"]["episodes"] == 6
    ch = _make(capsys, "talk", "--telling", "both", "--update")
    assert ch["series"]["telling"] == "both"
    rc, data, _ = run(capsys, "channel", "create", "plain", "--niche", "n", "--audience", "a",
                      "--telling", "dialogue", "--json")       # every format may choose (2026-12-02)
    assert rc == 0, data
    plain = config.load_channel(Path(data["path"]) / "channel.yaml")
    assert plain["telling"] == "dialogue" and "series" not in plain


def test_channel_show_says_telling(repo, capsys):  # noqa: F811
    _make(capsys, "talk", "--telling", "both")
    rc, _, cap = run(capsys, "channel", "show", "talk")
    assert rc == 0 and "telling: both" in cap.out


# ---------- bible voices ----------

def test_narrated_bible_has_empty_voices(repo, capsys):  # noqa: F811
    ch = _make(capsys)
    llm = Spy()
    b = bible_write.draft(SETTINGS, ch, season=1, episodes=3, llm=llm)
    assert all(c["voice"] == "" for c in b["cast"])
    p = llm.calls[0]["prompt"]
    assert "Narrator: one narrator" in p and "write \"\" for every cast member" in p
    assert not re.search(r"\{[a-z_]+\}", p)
    assert "voice" in bible.SCHEMA["properties"]["cast"]["items"]["required"]


def test_dialogue_bible_gets_distinct_voices(repo, capsys):  # noqa: F811
    ch = _make(capsys, "talk", "--telling", "dialogue")
    llm = Spy()
    b = bible_write.draft(SETTINGS, ch, season=1, episodes=3, llm=llm)
    vs = [c["voice"] for c in b["cast"]]
    assert vs == ["bf_emma", "am_michael"]                # the LLM's good picks are kept
    p = llm.calls[0]["prompt"]
    assert "Dialogue: the characters tell the story" in p and "- am_adam:" in p
    assert "- af_heart:" not in p and "never af_heart" in p   # the narrator's voice is not offered


def test_bad_voices_are_fixed_without_a_retry(repo, capsys):  # noqa: F811
    ch = _make(capsys, "talk", "--telling", "both")
    cast = [{"name": "Mara", "role": "lead", "look": "red hair", "wants": "x", "voice": "af_heart"},  # narrator's
            {"name": "Tobi", "role": "friend", "look": "cap", "wants": "y", "voice": "am_adam"},
            {"name": "Ines", "role": "rival", "look": "coat", "wants": "z", "voice": "am_adam"},     # duplicate
            {"name": "Olek", "role": "boss", "look": "suit", "wants": "w", "voice": "zz_nobody"},   # unknown
            {"name": "Pia", "role": "kid", "look": "boots", "wants": "v"}]                          # missing
    llm = Spy(cast)
    b = bible_write.draft(SETTINGS, ch, season=1, episodes=3, llm=llm)
    assert len(llm.calls) == 1
    vs = [c["voice"] for c in b["cast"]]
    assert len(set(vs)) == 5 and all(v in voices.VOICES for v in vs) and "af_heart" not in vs
    assert vs[1] == "am_adam"
    again = bible_write.draft(SETTINGS, ch, season=1, episodes=3, llm=Spy(cast))
    assert [c["voice"] for c in again["cast"]] == vs        # the same picks every time


def test_render_md_and_prompt_text_show_voices(tmp_path):
    b = {"season": 1, "title": "T", "premise": "P", "logline": "L", "rules": [], "places": [],
         "cast": [{"name": "Mara", "role": "lead", "look": "red hair", "wants": "x", "voice": "bf_emma"},
                  {"name": "Old", "role": "friend", "look": "cap", "wants": "y"}],   # a bible from before voices
         "arcs": [{"title": "A", "summary": "S", "episodes": [{"title": "E", "beats": "B", "cliffhanger": "C"}]}]}
    md = bible.render_md(b)
    assert "Voice: bf_emma." in md and "**Old** (friend). Looks: cap. Wants: y.\n" in md
    pt = bible.prompt_text(b, 1)
    assert "- Mara (lead): looks red hair; wants x; voice bf_emma" in pt
    assert "- Old (friend): looks cap; wants y\n" in pt
    ch = {"dir": tmp_path}
    bible.save(ch, 1, b)
    assert bible.load(ch, 1)["cast"][1].get("voice") is None


# ---------- templates ----------

def test_series_templates_have_telling_blocks():
    for name in ("writer.md", "reviewer.md"):
        text = (TEMPLATES / name).read_text()
        assert "How this series is told:\n{telling}" in text and "Speakers you may use: {cast_voices}" in text
        assert "{bible}" in text and "{script_json}" in text and "{previously}" in text
    text = (TEMPLATES / "bible.md").read_text()
    assert "{telling}" in text and "{voices}" in text


# ---------- fake LLM ----------

def _script_schema(speaker):
    req = (["speaker"] if speaker else []) + ["say", "screen"]
    props = {"say": {"type": "string"}, "screen": {"type": "string"}}
    if speaker:
        props["speaker"] = {"type": "string"}
    return {"type": "object", "properties": {
        "title": {}, "hook": {}, "caption": {}, "hashtags": {},
        "lines": {"type": "array", "items": {"type": "object", "required": req, "properties": props}}}}


def test_fake_llm_alternates_speakers():
    llm = FakeLLM()
    r = llm.complete_json(system="", prompt="topic: x\nSpeakers you may use: Mara, Tobi\n",
                          schema=_script_schema(True), model="m", effort="low")
    assert [l["speaker"] for l in r.data["lines"]][:4] == ["Mara", "Tobi", "Mara", "Tobi"]
    block = "topic: x\nSpeakers you may use: Speakers (use these names):\n- Narrator: tells it\n- Mara: lead\n\nmore"
    r = llm.complete_json(system="", prompt=block, schema=_script_schema(True), model="m", effort="low")
    assert [l["speaker"] for l in r.data["lines"]][:3] == ["Narrator", "Mara", "Narrator"]
    r = llm.complete_json(system="", prompt="topic: x\nSpeakers you may use: none\n",
                          schema=_script_schema(True), model="m", effort="low")
    assert {l["speaker"] for l in r.data["lines"]} == {"Narrator"}
    r = llm.complete_json(system="", prompt="topic: x", schema=_script_schema(False), model="m", effort="low")
    assert "speaker" not in r.data["lines"][0]
