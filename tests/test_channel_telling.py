"""Every channel picks its narration style (telling), not only series (owner 2026-12-02)."""
import re
from pathlib import Path

import pytest
import yaml

from studio import config, stages, voices
from studio.cli_common import transport
from studio.contracts import StageContext
from studio.providers.llm_fake import FakeLLM
from studio.providers.tts_fake import FakeTTS
from tests.test_cli import repo, run  # noqa: F401 - the CLI fixture and helper

ROOT = Path(__file__).resolve().parent.parent


def _create(capsys, slug, *extra):
    rc, data, _ = run(capsys, "channel", "create", slug, "--niche", "deep sea facts", "--audience", "adults",
                      *extra, "--json")
    assert rc == 0, data
    return config.load_channel(Path(data["path"]) / "channel.yaml")


class Spy(FakeLLM):
    def __init__(self):
        self.calls = []

    def complete_json(self, **kw):
        self.calls.append(kw)
        return super().complete_json(**kw)


def _ctx(view, tmp_path, stage, llm, saved, script=None):
    work = tmp_path / f"work-{stage['stage']}"
    work.mkdir(exist_ok=True)

    def load(kind):
        if kind == "script" and script is not None:
            return {}, {"script.json": script}
        return None
    return StageContext(story={"id": 1, "topic": "why the deep sea glows", "meta": {}}, channel=view,
                        settings={}, workdir=work, llm=llm, tts=FakeTTS(), storage=None, render=None,
                        stage=stage, load_artifact=load, add_cost=lambda r: None,
                        save_artifact=lambda kind, files, meta: saved.update({kind: (files, meta)}))


def _run_script(view, tmp_path):
    llm, saved = Spy(), {}
    entry = next(e for e in view["pipeline"] if e["stage"] == "script")
    stages.script(_ctx(view, tmp_path, entry, llm, saved))
    return llm.calls[-1], saved["script"][0]["script.json"]


# ---------- config ----------

def _yaml(tmp_path, data):
    d = tmp_path / "ch"
    d.mkdir(exist_ok=True)
    (d / "topics.txt").write_text("")
    for f in ("shorts", "long"):
        (d / "prompts" / f).mkdir(parents=True, exist_ok=True)
        for n in ("writer.md", "reviewer.md"):
            (d / "prompts" / f / n).write_text("x")
    (d / "channel.yaml").write_text(yaml.safe_dump(data))
    return d / "channel.yaml"


def _base():
    pipe = lambda f: [{"stage": "script", "role": "llm", "prompt": f"prompts/{f}/writer.md"},  # noqa: E731
                      {"stage": "voice", "role": "tts"}]
    return {"name": "X", "topics_file": "topics.txt", "voice": {"name": "af_heart"},
            "formats": {"shorts": {"pipeline": pipe("shorts"), "publish": {"slots": ["10:00"]}},
                        "long": {"pipeline": pipe("long"), "publish": {"slots": ["16:30"]}}}}


def test_telling_resolution(tmp_path):
    data = _base()
    ch = config.load_channel(_yaml(tmp_path, data))
    assert voices.telling(ch) == "narrator"
    assert voices.telling(config.channel_view(ch, "shorts")) == "narrator"
    data["telling"] = "dialogue"                                # top level
    ch = config.load_channel(_yaml(tmp_path, data))
    assert voices.telling(config.channel_view(ch, "shorts")) == "dialogue"
    assert voices.has_speakers(config.channel_view(ch, "long"))
    data["formats"]["long"]["telling"] = "both"                 # format block > top level
    ch = config.load_channel(_yaml(tmp_path, data))
    assert voices.telling(config.channel_view(ch, "long")) == "both"
    assert voices.telling(config.channel_view(ch, "shorts")) == "dialogue"
    # top level > series.telling > narrator
    assert voices.telling({"telling": "both", "series": {"telling": "dialogue"}}) == "both"
    assert voices.telling({"series": {"telling": "dialogue"}}) == "dialogue"
    assert voices.telling({}) == "narrator"
    for bad in ({"telling": "chorus"}, {"formats": {"shorts": {"telling": "chorus"}}}):
        d = _base()
        if "formats" in bad:
            d["formats"]["shorts"]["telling"] = "chorus"
        else:
            d.update(bad)
        with pytest.raises(ValueError, match="telling must be one of"):
            config.load_channel(_yaml(tmp_path, d))


# ---------- prompts ----------

def test_narrator_shorts_prompts_are_unchanged(repo, capsys, tmp_path):  # noqa: F811
    ch = _create(capsys, "plainch", "--format", "both")
    assert "telling" not in ch
    for fmt in ("shorts", "long"):
        view = config.channel_view(ch, fmt)
        call, _ = _run_script(view, tmp_path)
        text = (Path(ch["dir"]) / f"prompts/{fmt}/writer.md").read_text()
        assert "{telling}{cast_voices}" in text
        values = stages._base_values(_ctx(view, tmp_path, view["pipeline"][0], None, {}))
        assert values["telling"] == "" and values["cast_voices"] == ""
        before = stages.fill(text.replace("{telling}{cast_voices}", ""), values)
        assert call["prompt"] == before
        assert "speaker" not in call["schema"]["properties"]["lines"]["items"]["properties"]
    # every template set's writer and reviewer render the same without the block
    for f in [*ROOT.glob("templates/*/prompts/*.md"), *ROOT.glob("templates/niche/prompts/*/*.md")]:
        if f.parent.name == "series" or f.name not in ("writer.md", "reviewer.md"):
            continue
        assert f.read_text().count("{telling}{cast_voices}") == 1, f


def test_dialogue_shorts_gets_speakers_and_voices(repo, capsys, tmp_path):  # noqa: F811
    ch = _create(capsys, "talky", "--format", "shorts", "--telling", "dialogue")
    assert ch["telling"] == "dialogue"
    view = config.channel_view(ch, "shorts")
    call, script = _run_script(view, tmp_path)
    assert "there is NO narrator" in call["prompt"] and "Invent a small cast" in call["prompt"]
    assert "- am_adam:" in call["prompt"] and "- af_heart:" not in call["prompt"]   # narrator's voice not offered
    assert not re.search(r"\{(telling|cast_voices)\}", call["prompt"])
    items = call["schema"]["properties"]["lines"]["items"]
    assert items["required"][0] == "speaker"
    import json
    data = json.loads(Path(script).read_text())
    speakers = [l["speaker"] for l in data["lines"]]
    assert set(speakers) == {"Mara", "Tobi"}
    saved = {}
    ctx = _ctx(view, tmp_path, {"stage": "voice"}, None, saved, script=Path(script))
    stages.voice(ctx)
    vmap = saved["voice"][1]["voices"]
    assert set(vmap) == {"Mara", "Tobi"} and len(set(vmap.values())) == 2
    assert vmap == voices.voices_for(["Mara", "Tobi"], [], "af_heart")        # stable picks
    # the reviewer gets the same block
    rv = Spy()
    stages.review(_ctx(view, tmp_path, view["pipeline"][1], rv, {}, script=Path(script)))
    assert "there is NO narrator" in rv.calls[0]["prompt"]


def test_both_long_has_narrator_and_cast(repo, capsys, tmp_path):  # noqa: F811
    ch = _create(capsys, "mixed", "--format", "long", "--telling", "both")
    call, script = _run_script(config.channel_view(ch, "long"), tmp_path)
    import json
    speakers = {l["speaker"] for l in json.loads(Path(script).read_text())["lines"]}
    assert speakers == {"Narrator", "Mara", "Tobi"} and "a narrator and a few characters" in call["prompt"]


def test_old_prompt_without_block_gets_it_appended(repo, capsys, tmp_path):  # noqa: F811
    ch = _create(capsys, "oldie", "--format", "shorts", "--telling", "dialogue")
    w = Path(ch["dir"]) / "prompts/shorts/writer.md"
    w.write_text(w.read_text().replace("{telling}{cast_voices}", ""))      # copied before 2026-12-02
    call, script = _run_script(config.channel_view(ch, "shorts"), tmp_path)
    assert "there is NO narrator" in call["prompt"] and "- am_adam:" in call["prompt"]


# ---------- CLI ----------

def test_create_update_keeps_telling(repo, capsys):  # noqa: F811
    _create(capsys, "keep", "--telling", "both")
    ch = _create(capsys, "keep", "--per-day", "2", "--update")
    assert ch["telling"] == "both"
    ch = _create(capsys, "keep", "--per-day", "2", "--telling", "narrator", "--update")
    assert ch["telling"] == "narrator"


def test_channel_telling_command(repo, capsys):  # noqa: F811
    ch = _create(capsys, "styl", "--format", "both")
    file = Path(ch["dir"]) / "channel.yaml"
    rc, data, _ = run(capsys, "channel", "telling", "styl", "--json")
    assert rc == 0 and data["telling"] == "narrator"
    rc, data, _ = run(capsys, "channel", "telling", "styl", "dialogue", "--json")
    assert rc == 0 and data["changed"] and data["previous"] == "narrator"
    text = file.read_text()
    assert "\ntelling: dialogue\ntopics_file:" in text and text.startswith("# Made by")
    assert config.load_channel(file)["telling"] == "dialogue"
    # the same as `channel create --telling dialogue` would write: a re-run changes nothing
    rc, data, _ = run(capsys, "channel", "create", "styl", "--niche", "deep sea facts", "--audience", "adults",
                      "--format", "both", "--telling", "dialogue", "--json")
    assert rc == 0, data
    assert file.read_text() == text
    rc, data, _ = run(capsys, "channel", "telling", "styl", "both", "--json")
    assert rc == 0 and file.read_text() == text.replace("telling: dialogue", "telling: both")
    with pytest.raises(SystemExit):
        run(capsys, "channel", "telling", "styl", "chorus", "--json")
    capsys.readouterr()
    rc, data, _ = run(capsys, "channel", "telling", "nope", "both", "--json")
    assert rc == 1 and "unknown channel" in data["error"]


def test_channel_telling_series_edits_series_block(repo, capsys):  # noqa: F811
    rc, data, _ = run(capsys, "channel", "create", "ser", "--niche", "n", "--audience", "a", "--format", "series",
                      "--json")
    assert rc == 0
    file = Path(data["path"]) / "channel.yaml"
    rc, data, _ = run(capsys, "channel", "telling", "ser", "both", "--json")
    assert rc == 0
    ch = config.load_channel(file)
    assert ch["series"]["telling"] == "both" and "telling" not in ch
    old = file.read_text().replace("  telling: both\n", "")              # an older series: no telling
    file.write_text(old)
    run(capsys, "channel", "telling", "ser", "dialogue", "--json")
    assert config.load_channel(file)["series"]["telling"] == "dialogue"


def test_channel_telling_read_only_and_transport(repo, capsys, monkeypatch):  # noqa: F811
    ch = _create(capsys, "ro")
    file = Path(ch["dir"]) / "channel.yaml"
    assert transport("channel telling") == "plain"        # the stack mounts channels/ read-only
    real = Path.write_text

    def read_only(self, *a, **kw):
        if Path(self).resolve() == file.resolve():
            raise OSError(30, "Read-only file system")
        return real(self, *a, **kw)
    with monkeypatch.context() as m:
        m.setattr(Path, "write_text", read_only)
        rc, data, _ = run(capsys, "channel", "telling", "ro", "dialogue", "--json")
    assert rc == 1 and "Read-only" in data["error"]
    assert "read-only inside the stack" in data["hint"] and "./studio.sh channel telling ro dialogue" in data["hint"]
    assert "telling" not in config.load_channel(file)


def test_setup_sh_asks_every_channel():
    text = (ROOT / "setup.sh").read_text()
    body = text[text.index("cq_tell() {"):]
    body = body[:body.index("\n}\n")]
    assert "return 4" not in body and "How is each video told?" in body and "How is the story told?" in body
    assert 'CH_ARGS+=(--telling "$tell")' in text
    import subprocess
    assert subprocess.run(["bash", "-n", str(ROOT / "setup.sh")]).returncode == 0
