"""Channels whose videos the user's own Claude Code skill makes: channel create --skill, the config
it writes, and the render stage that runs the skill on an agent (scripted here)."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

from studio import channelgen, config, skills, stages
from studio.contracts import ProviderError, StageContext
from studio.providers.agent_fake import FakeAgent


@pytest.fixture(autouse=True)
def _no_caption_burn(monkeypatch):
    """These skill renders write a stand-in final.mp4: skip the real caption burn
    (tests/test_captions.py covers it; a failed burn fails the video)."""
    from studio.render import captions
    monkeypatch.setattr(captions, "burn", lambda *a, **k: None)

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = {"templates_dir": str(ROOT / "templates")}
SHORTS = {"shorts": {"per_day": 3, "platforms": ["youtube"]}}


def skill_dir(root: Path, name: str = "my-look", body: str = "Make videos.") -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "SKILL.md").write_text(f"---\nname: {name}\ndescription: a video look\n---\n{body}\n")
    (root / "render.py").write_text("print('hi')\n")
    return root


def create(tmp_path, source, **kw):
    args = dict(niche="space facts", audience="curious teens", formats=SHORTS)
    args.update(kw)
    return channelgen.create_channel(SETTINGS, "space", dest_root=tmp_path / "channels",
                                     skill_source=source, **args)


# ---------- channel create --skill ----------

def test_skill_md_at_the_root(tmp_path):
    src = skill_dir(tmp_path / "mine")
    (src / ".git").mkdir()
    (src / ".git" / "HEAD").write_text("x")
    dest = create(tmp_path, str(src))
    assert (dest / "skill" / "SKILL.md").is_file() and (dest / "skill" / "render.py").is_file()
    assert not (dest / "skill" / ".git").exists()
    raw = yaml.safe_load((dest / "channel.yaml").read_text())
    assert raw["look"] == {"colors": "midnight", "skill": "skill", "source": str(src)}
    ch = config.load_channel(dest / "channel.yaml")
    shorts = config.channel_view(ch, "shorts")
    render = [e for e in shorts["pipeline"] if e["stage"] == "render"][0]
    assert render == {"stage": "render", "role": "agent", "skill": "skill"}
    assert shorts["video"]["palette"] and shorts["video"]["accent"]       # colours kept for covers
    assert skills.channel_skills(ch) == ["skill"]
    assert create(tmp_path, str(src)) == dest                             # same answers: no change


def test_one_skill_in_a_subfolder_is_picked(tmp_path):
    repo = tmp_path / "repo"
    skill_dir(repo / "skills" / "neon", name="Neon Look")
    skill_dir(repo / ".git" / "x")                                         # ignored
    skill_dir(repo / "skills" / "neon" / "examples" / "inner")            # inside the skill: kept as a file
    dest = create(tmp_path, str(repo))
    assert (dest / "skill" / "examples" / "inner" / "SKILL.md").is_file()
    assert skills.skill_name(dest / "skill") == "neon-look"


def test_several_skills_need_a_choice(tmp_path):
    repo = tmp_path / "repo"
    skill_dir(repo / "skills" / "a", name="a")
    skill_dir(repo / "skills" / "b", name="b")
    with pytest.raises(skills.SkillError, match="2 skills: skills/a, skills/b") as e:
        create(tmp_path, str(repo))
    assert "--skill" in e.value.hint
    assert not (tmp_path / "channels" / "space").exists()                  # nothing left behind
    dest = create(tmp_path, str(repo / "skills" / "b"))                    # a path to the subfolder
    assert skills.skill_name(dest / "skill") == "b"
    # a URL fetched by ./studio.sh (--skill-from) with #subdir picks one; --update replaces the skill
    dest = create(tmp_path, "https://github.com/someone/looks#skills/a", skill_from=repo, update=True)
    assert skills.skill_name(dest / "skill") == "a"
    assert not (dest / "skill.old").exists() and not (dest / "skill.new").exists()
    assert yaml.safe_load((dest / "channel.yaml").read_text())["look"]["source"].endswith("#skills/a")


def test_no_skill_md_is_refused_with_a_hint(tmp_path):
    empty = tmp_path / "nothing"
    empty.mkdir()
    (empty / "README.md").write_text("hi")
    with pytest.raises(skills.SkillError, match="no SKILL.md") as e:
        create(tmp_path, str(empty))
    assert "SKILL.md" in e.value.hint
    with pytest.raises(skills.SkillError, match="not found"):
        create(tmp_path, str(tmp_path / "missing"))
    assert not (tmp_path / "channels" / "space").exists()


def test_update_keeps_or_drops_the_skill(tmp_path):
    dest = create(tmp_path, str(skill_dir(tmp_path / "mine")))
    (dest / "topics.txt").write_text("kept\n")
    dest = create(tmp_path, None, update=True, name="Other")   # no --skill: kept
    assert (dest / "skill" / "SKILL.md").is_file()
    assert yaml.safe_load((dest / "channel.yaml").read_text())["look"]["skill"] == "skill"
    dest = create(tmp_path, None, update=True, no_skill=True)
    raw = yaml.safe_load((dest / "channel.yaml").read_text())
    assert raw["look"] == "midnight" and not (dest / "skill").exists()
    assert all(e["role"] != "agent" for e in raw["formats"]["shorts"]["pipeline"])
    assert (dest / "topics.txt").read_text() == "kept\n"


def test_a_failed_update_puts_the_old_skill_back(tmp_path):
    dest = create(tmp_path, str(skill_dir(tmp_path / "mine", name="first")))
    with pytest.raises(skills.SkillError):
        create(tmp_path, str(tmp_path / "missing"), update=True)
    assert skills.skill_name(dest / "skill") == "first"


def test_series_channel_with_a_skill(tmp_path):
    dest = create(tmp_path, str(skill_dir(tmp_path / "mine")), formats={"series": {"episodes": 3}})
    ch = config.load_channel(dest / "channel.yaml")
    assert [e for e in ch["pipeline"] if e["stage"] == "render"][0]["role"] == "agent"


def test_config_checks_skill_stages(tmp_path):
    dest = create(tmp_path, str(skill_dir(tmp_path / "mine")))
    file = dest / "channel.yaml"
    raw = yaml.safe_load(file.read_text())
    pipe = raw["formats"]["shorts"]["pipeline"]
    pipe[3].update(model="opus", timeout_minutes=90)
    file.write_text(yaml.safe_dump(raw))
    assert config.channel_view(config.load_channel(file), "shorts")["pipeline"][3]["model"] == "opus"
    for change, msg in (({"skill": "nope"}, "no SKILL.md"), ({"role": "render"}, "needs role: agent"),
                        ({"skill": "../x"}, "inside the channel folder"),
                        ({"timeout_minutes": 0}, "timeout_minutes")):
        bad = json.loads(json.dumps(raw))
        bad["formats"]["shorts"]["pipeline"][3].update(change)
        file.write_text(yaml.safe_dump(bad))
        with pytest.raises(ValueError, match=msg):
            config.load_channel(file)
    bad = json.loads(json.dumps(raw))
    bad["formats"]["shorts"]["pipeline"][3].pop("skill")
    file.write_text(yaml.safe_dump(bad))
    with pytest.raises(ValueError, match="role agent is for a render stage with skill"):
        config.load_channel(file)


def test_parse_source():
    assert skills.parse_source("https://github.com/o/r") == ("https://github.com/o/r", None, "")
    assert skills.parse_source("https://github.com/o/r#skills/x/") == ("https://github.com/o/r", None, "skills/x")
    assert skills.parse_source("https://github.com/o/r/tree/main/skills/x") == \
        ("https://github.com/o/r", "main", "skills/x")
    assert skills.parse_source("./my#skill") == ("./my#skill", None, "")
    with pytest.raises(skills.SkillError):
        skills.parse_source("https://github.com/o/r#../../etc")


# ---------- the render stage with a skill ----------

SCRIPT = {"title": "Why Mars is red", "hook": "Rust.", "caption": "Mars!", "hashtags": ["space"],
          "lines": [{"say": "Mars is rusty.", "screen": "red planet"}]}
VIDEO = {"width": 64, "height": 112, "fps": 10, "max_seconds": 55}


def _ctx(tmp_path, agent, stage_extra=None):
    chdir = tmp_path / "chan"
    skill_dir(chdir / "skill", name="red-look")
    art = tmp_path / "art"
    art.mkdir()
    (art / "script.json").write_text(json.dumps(SCRIPT))
    (art / "voice.mp3").write_bytes(b"not really audio")
    (art / "words.json").write_text(json.dumps([{"word": "Mars", "start": 0.0, "end": 2.0}]))
    saved, notes, costs = {}, [], []
    work = tmp_path / "work"
    work.mkdir()
    ctx = StageContext(
        story={"id": 7, "meta": {}}, workdir=work, llm=None, tts=None, storage=None, render=None,
        channel={"name": "Space", "slug": "space", "dir": chdir, "niche": "space", "audience": "teens",
                 "video": dict(VIDEO, palette=["#000000"], accent="#FF0000")},
        settings={}, stage={"stage": "render", "role": "agent", "skill": "skill", **(stage_extra or {})},
        load_artifact=lambda kind: ({}, {"script.json": art / "script.json"}) if kind == "script" else
        ({}, {"voice.mp3": art / "voice.mp3", "words.json": art / "words.json"}),
        save_artifact=lambda kind, files, meta: saved.update(kind=kind, files=files, meta=meta),
        add_cost=costs.append, notify=lambda ev, text, video=None: notes.append((ev, text, video)),
        extra={"agent": agent})
    return ctx, saved, notes, costs


def _fake_probe(durations):
    """voice.mp3 is 2.0 s; final.mp4 takes the next duration each time it is checked."""
    seq = iter(durations)

    def probe(path):
        if path.name == "voice.mp3":
            return {"duration": 2.0, "width": None, "height": None, "audio": True}
        return {"duration": next(seq), "width": 64, "height": 112, "audio": True}
    return probe


def _writes_video(prompt, cwd, resume):
    (cwd / "out" / "final.mp4").write_bytes(b"mp4")
    (cwd / "out" / "cover.jpg").write_bytes(b"jpg")
    return "made it"


def test_render_with_skill_passes(tmp_path):
    seen = {}

    def act(prompt, cwd, resume):
        seen.update(skill=(cwd / ".claude" / "skills" / "red-look" / "SKILL.md").is_file(),
                    files=sorted(p.name for p in cwd.iterdir()),
                    brief=json.loads((cwd / "brief.json").read_text()))
        return _writes_video(prompt, cwd, resume)
    agent = FakeAgent(act)
    ctx, saved, notes, costs = _ctx(tmp_path, agent, {"model": "opus"})
    data = stages._media_script(ctx)[1]
    video, cover, meta = stages.render_with_skill(ctx, data, ctx.load_artifact("voice")[1],
                                                  probe_fn=_fake_probe([2.3]))
    stages._finish_render(ctx, data, video, cover, meta)
    assert seen["skill"] and {"brief.json", "script.json", "voice.mp3", "words.json", "out"} <= set(seen["files"])
    assert seen["brief"]["video"]["seconds"] == 2.0 and seen["brief"]["channel"]["niche"] == "space"
    call = agent.calls[0]
    assert call["model"] == "opus" and "Skill" in call["tools"] and "`red-look`" in call["prompt"]
    assert "64x112" in call["prompt"] and "2.00" in call["prompt"]
    assert saved["kind"] == "video" and set(saved["files"]) == {"final.mp4", "cover.jpg", "post.txt"}
    assert saved["meta"] == {"title": "Why Mars is red", "skill": "red-look", "skill_tries": 1,
                             "captions": "burned"}
    assert notes[0][0] == "produced" and len(costs) == 1 and len(agent.calls) == 1


def test_render_with_skill_resumes_once_then_fails(tmp_path):
    agent = FakeAgent(_writes_video)
    ctx, saved, _, costs = _ctx(tmp_path, agent)
    data = stages._media_script(ctx)[1]
    voice = ctx.load_artifact("voice")[1]
    # wrong length, then fixed after the agent is sent back
    video, _, meta = stages.render_with_skill(ctx, data, voice, probe_fn=_fake_probe([9.0, 2.1]))
    assert meta["skill_tries"] == 2 and agent.calls[1]["resume"] == "fake-1"
    assert "9.00 s long" in agent.calls[1]["prompt"] and len(costs) == 2
    # still wrong after the second try: the job fails with what is wrong
    agent2 = FakeAgent(_writes_video)
    ctx2, *_ = _ctx(tmp_path / "b", agent2)
    with pytest.raises(ProviderError, match="after 2 tries.*9.00 s long") as e:
        stages.render_with_skill(ctx2, data, voice, probe_fn=_fake_probe([9.0, 9.0]))
    assert e.value.retryable is False and len(agent2.calls) == 2


def test_render_with_skill_needs_an_agent_and_a_video(tmp_path):
    ctx, *_ = _ctx(tmp_path, None)
    with pytest.raises(ProviderError, match="agent workers"):
        stages.render(ctx)
    ctx, *_ = _ctx(tmp_path / "b", FakeAgent())          # the agent writes nothing
    with pytest.raises(ProviderError, match="was not written"):
        stages.render(ctx)


@pytest.mark.skipif(not shutil.which("ffmpeg"), reason="needs ffmpeg")
def test_check_with_real_ffprobe(tmp_path):
    out = tmp_path / "out"
    out.mkdir()
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=red:s=64x112:r=10:d=2",
                    "-f", "lavfi", "-i", "sine=d=2", "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", str(out / "final.mp4")], check=True)
    assert stages.check_skill_video(out, VIDEO, 2.0) == []
    problems = stages.check_skill_video(out, {"width": 1080, "height": 1920}, 5.0)
    assert any("must be 1080x1920" in p for p in problems) and any("5.00 s" in p for p in problems)
    stages._cover_from_video(out / "final.mp4", out / "cover.jpg", 2.0)
    assert (out / "cover.jpg").stat().st_size > 0


# ---------- a GitHub Pages link to a skill or one of its styles ----------

def test_resolve_pages():
    r = skills.resolve_pages
    assert r("https://lemomo-ai.github.io/lemo-opuscar/styles/scifi-toon/") == \
        ("https://github.com/lemomo-ai/lemo-opuscar", "scifi-toon")
    assert r("https://lemomo-ai.github.io/lemo-opuscar/") == ("https://github.com/lemomo-ai/lemo-opuscar", None)
    assert r("https://o.github.io/r/a/b/index.html?x=1") == ("https://github.com/o/r", "b")
    assert r("https://o.github.io/") == ("https://github.com/o/o.github.io", None)
    assert r("https://o.github.io/index.html") == ("https://github.com/o/o.github.io", None)
    for same in ("https://github.com/o/r", "~/my-skill", "https://example.com/o/r"):
        assert r(same) == (same, None)


def test_skill_style_is_saved_and_kept(tmp_path):
    src = skill_dir(tmp_path / "mine")
    dest = create(tmp_path, str(src), skill_style="scifi-toon")
    look = yaml.safe_load((dest / "channel.yaml").read_text())["look"]
    assert look == {"colors": "midnight", "skill": "skill", "source": str(src), "style": "scifi-toon"}
    config.load_channel(dest / "channel.yaml")                     # the style key is allowed
    dest = create(tmp_path, None, update=True)                     # an update keeps skill and style
    assert yaml.safe_load((dest / "channel.yaml").read_text())["look"]["style"] == "scifi-toon"


def test_skill_prompt_names_the_style():
    video = {"width": 1080, "height": 1920}
    assert '"scifi-toon"' in stages.skill_prompt("Dino", "lemo-opuscar", 30, video, True, style="scifi-toon")
    assert "style" not in stages.skill_prompt("Dino", "lemo-opuscar", 30, video, True).split("No captions")[0]


def test_render_settings_defaults_work_without_a_gpu():
    assert stages.render_settings(None) == {"gpu": False, "browsers": 1, "long_side": 1920}
    assert stages.render_settings({"agent": {"render": {"gpu": True}}})["browsers"] == 2
    assert stages.render_settings({"agent": {"render": {"browsers": "x", "long_side": 10}}}) == \
        {"gpu": False, "browsers": 1, "long_side": 240}
    assert stages.render_size(1080, 1920, 1280) == (720, 1280)
    assert stages.render_size(1920, 1080, 1280) == (1280, 720)
    assert stages.render_size(720, 1280, 1280) == (720, 1280)


def test_skill_prompt_says_how_to_render_and_wait():
    video = {"width": 1080, "height": 1920, "fps": 30}
    cpu = stages.skill_prompt("Dino", "lemo-opuscar", 30, video, True)
    assert "no graphics card" in cpu and "at most 1 at a time" in cpu and "at 1080x1920." in cpu
    assert "scale=" not in cpu and "$PLAYWRIGHT_CHROME" in cpu
    small = stages.skill_prompt("Dino", "x", 30, video, True, render=stages.render_settings(
        {"agent": {"render": {"long_side": 1280}}}))
    assert "720x1280" in small and "scale=1080:1920" in small
    assert "render.exit" in cpu and "pgrep" in cpu and "timeout 52m" in cpu
    gpu = stages.skill_prompt("Dino", "lemo-opuscar", 30, video, True, timeout_minutes=90,
                              render=stages.render_settings({"agent": {"render": {"gpu": True}}}))
    assert "no graphics card" not in gpu and "at most 2 at a time" in gpu and "timeout 82m" in gpu


def test_render_with_skill_uses_the_studio_render_settings(tmp_path):
    agent = FakeAgent(_writes_video)
    ctx, *_ = _ctx(tmp_path, agent)
    ctx.settings["agent"] = {"render": {"browsers": 3, "long_side": 240}}
    data = stages._media_script(ctx)[1]
    stages.render_with_skill(ctx, data, ctx.load_artifact("voice")[1], probe_fn=_fake_probe([2.1]))
    prompt = agent.calls[0]["prompt"]
    assert "at most 3 at a time" in prompt and "draw the frames at 64x112" in prompt


def test_render_with_skill_tells_the_style(tmp_path):
    agent = FakeAgent(_writes_video)
    ctx, *_ = _ctx(tmp_path, agent)
    ctx.channel["look"] = {"colors": "midnight", "skill": "skill", "style": "scifi-toon"}
    data = stages._media_script(ctx)[1]
    stages.render_with_skill(ctx, data, ctx.load_artifact("voice")[1], probe_fn=_fake_probe([2.1]))
    assert 'style "scifi-toon"' in agent.calls[0]["prompt"]


def test_a_repo_with_helper_skills_picks_the_one_named_after_it(tmp_path):
    skill_dir(tmp_path / "repo" / "plugin" / "skills" / "lemo-opuscar", name="lemo-opuscar")
    skill_dir(tmp_path / "repo" / "tools" / "directory", name="directory")
    got = skills.pick(tmp_path / "repo", source="https://github.com/lemomo-ai/lemo-opuscar")
    assert got == tmp_path / "repo" / "plugin" / "skills" / "lemo-opuscar"
    with pytest.raises(skills.SkillError, match="2 skills"):        # a folder: still asks
        skills.pick(tmp_path / "repo", source=str(tmp_path / "repo"))
