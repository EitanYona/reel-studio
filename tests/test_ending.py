"""How every video ends: channel.yaml ending:, the {ending} prompt block, the end card and the caption link."""
import json

import pytest
import yaml

from studio import cli, config, ending, topics
from studio.providers.llm_fake import FakeLLM
from studio.render import captions, reel
from tests.test_cli import write_settings


@pytest.fixture
def repo(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STUDIO_CONFIG", str(write_settings(tmp_path)))
    return tmp_path


def run(capsys, *argv):
    rc = cli.main(list(argv))
    out = capsys.readouterr().out
    return rc, (json.loads(out) if out.strip() else None)


def test_check_and_build():
    assert ending.check(None) is None
    e = ending.build("link", url="https://example.com/news")
    assert e == {"kind": "link", "line": ending.DEFAULT_LINES["link"], "mode": "voice+screen",
                 "url": "https://example.com/news"}
    assert ending.build(None, line="Read more there.", old=e)["line"] == "Read more there."
    assert ending.build("follow", old=e) == {"kind": "follow", "line": ending.DEFAULT_LINES["follow"],
                                              "mode": "voice+screen", "url": ""}
    assert ending.build("none", old=e)["line"] == ""
    for bad in ({"kind": "shout"}, {"kind": "link"}, {"kind": "link", "url": "ftp://x"},
                {"kind": "follow", "mode": "loud"}, {"kind": "follow", "line": "x" * 200}, {"color": 1}):
        with pytest.raises(ValueError):
            ending.check(bad)


def test_texts():
    e = {"kind": "link", "line": "The whole story is in my newsletter.", "mode": "voice+screen",
         "url": "https://www.example.com/news/"}
    assert ending.card_text(e) == "The whole story is in my newsletter.\nexample.com/news"
    assert ending.caption_with_link("A caption.", e) == "A caption.\n\nhttps://www.example.com/news/"
    assert ending.caption_with_link("See https://www.example.com/news/", e) == "See https://www.example.com/news/"
    assert ending.caption_with_link("A caption.", {**e, "kind": "follow", "url": ""}) == "A caption."
    assert "Never read out a web address" in ending.prompt_text({"ending": e})
    assert "Do NOT say it" in ending.prompt_text({"ending": {**e, "mode": "screen"}})
    assert ending.prompt_text({}) == "" and ending.prompt_text({"ending": {"kind": "none"}}) == ""
    assert ending.append_blocks("{topic}", "P", {"ending": "", "website": ""}) == "P"
    assert ending.append_blocks("{topic}", "P", {"ending": "\n\nEND\n", "website": ""}) == "P\n\nEND\n"
    assert ending.append_blocks("{topic} {ending}", "P END", {"ending": "END", "website": ""}) == "P END"


def test_channel_create_and_ending_command(repo, capsys):
    rc, data = run(capsys, "channel", "create", "c", "--niche", "odd history", "--audience", "adults",
                   "--ending", "link", "--ending-url", "https://example.com/n", "--json")
    assert rc == 0, data
    ch = config.load_channel(repo / "channels/c/channel.yaml")
    assert ch["ending"]["kind"] == "link" and ch["ending"]["url"] == "https://example.com/n"
    rc, data = run(capsys, "channel", "ending", "c", "--json")
    assert rc == 0 and data["ending"]["kind"] == "link" and data["changed"] is False
    rc, data = run(capsys, "channel", "ending", "c", "--ending-mode", "screen", "--ending-line", "Link below.", "--json")
    assert rc == 0 and data["ending"] == {"kind": "link", "line": "Link below.", "mode": "screen",
                                          "url": "https://example.com/n"} and data["changed"]
    # --update without --ending* keeps it
    run(capsys, "channel", "create", "c", "--niche", "odd history", "--audience", "grown-ups", "--update", "--json")
    assert config.load_channel(repo / "channels/c/channel.yaml")["ending"]["line"] == "Link below."
    rc, data = run(capsys, "channel", "ending", "c", "--ending", "product", "--ending-url", "nope", "--json")
    assert rc == 1 and "--ending-url" in data["error"]
    rc, data = run(capsys, "channel", "ending", "c", "--ending", "none", "--json")
    assert data["ending"]["kind"] == "none"
    assert ending.prompt_text(config.load_channel(repo / "channels/c/channel.yaml")) == ""
    raw = (repo / "channels/c/channel.yaml").read_text()
    assert raw.startswith("# Made by") and yaml.safe_load(raw)["audience"] == "grown-ups"


def test_config_rejects_a_bad_ending(repo, capsys):
    run(capsys, "channel", "create", "c", "--niche", "n", "--audience", "a", "--json")
    f = repo / "channels/c/channel.yaml"
    f.write_text(f.read_text() + "ending: {kind: link}\n")
    with pytest.raises(ValueError, match="needs a url"):
        config.load_channel(f)


class Spy(FakeLLM):
    def __init__(self):
        self.prompts = []

    def complete_json(self, **kw):
        self.prompts.append(kw["prompt"])
        return super().complete_json(**kw)


def test_ending_reaches_the_writer_prompt_once(repo, capsys):
    settings = config.load_settings(repo / "studio.yaml")
    run(capsys, "channel", "create", "c", "--niche", "n", "--audience", "a", "--ending", "follow",
        "--ending-line", "Follow for part two.", "--json")
    ch = config.load_channel(repo / "channels/c/channel.yaml")
    spy = Spy()
    topics.sample(settings, ch, "the lost ship", llm=spy)
    assert spy.prompts[-1].count("Follow for part two.") == 1
    # a prompt that places {ending} itself gets it there, not appended again
    p = repo / "channels/c/prompts/shorts/writer.md"
    p.write_text("Topic: {topic}\n{ending}\nWrite it.\n")
    spy = Spy()
    topics.sample(settings, ch, "the lost ship", llm=spy)
    assert spy.prompts[-1].count("Follow for part two.") == 1 and spy.prompts[-1].index("Follow") < spy.prompts[-1].index("Write it.")
    # no ending: the prompt is exactly as before
    run(capsys, "channel", "ending", "c", "--ending", "none", "--json")
    p.write_text("Topic: {topic}{ending}{website}\n")
    spy = Spy()
    topics.sample(settings, config.load_channel(repo / "channels/c/channel.yaml"), "x", llm=spy)
    assert spy.prompts[-1].startswith("Topic: x\n")


def test_end_card_in_burned_captions():
    words = [{"word": "Hello", "start": 0.0, "end": 0.5}, {"word": "world.", "start": 0.6, "end": 4.0}]
    video = {"width": 1080, "height": 1920}
    plain = captions.build_ass(words, video)
    assert "EndCard" not in plain
    ass = captions.build_ass(words, {**video, "end_card": "Read more.\nexample.com/n"})
    assert "Style: EndCard," in ass and "Read more.\\Nexample.com/n" in ass
    line = next(l for l in ass.splitlines() if l.startswith("Dialogue: 2,"))
    assert line.startswith("Dialogue: 2,0:00:01.50,0:00:06.50,EndCard")
    assert ass.index("Style: EndCard") < ass.index("[Events]")


def test_end_card_in_the_built_in_render():
    lay = reel.Layout(1080, 1920, {})
    script = {"title": "The title", "lines": [{"say": "one two three", "screen": "one"}]}
    words = [{"word": w, "start": i * 0.5, "end": i * 0.5 + 0.4} for i, w in enumerate(["one", "two", "three"])]
    plain = reel._build_scenes(lay, script, words, 6.0, 5.5)
    card = reel._build_scenes(lay, script, words, 6.0, 5.5, end_text="Read more.\nexample.com/n")
    assert plain[-1].layer.tobytes() != card[-1].layer.tobytes()
    assert reel._wrap("Read more.\nexample.com/n", 60, 2000) == ["Read more.", "example.com/n"]
    assert reel._wrap("one two", 60, 2000) == ["one two"]
