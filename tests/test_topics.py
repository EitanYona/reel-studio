from studio import topics
from studio.contracts import LLMResult
from studio.providers.llm_fake import FakeLLM

SETTINGS = {"llm": {"models": {"write": "m"}, "effort": {"check": "low"}}}


def channel(tmp_path, text=None, **kw):
    if text is not None:
        (tmp_path / "topics.txt").write_text(text)
    return {"slug": "space", "name": "Space", "dir": tmp_path, "topics_file": "topics.txt",
            "niche": "space facts", "audience": "teens", **kw}


def test_read_skips_comments_and_blank(tmp_path):
    assert topics.read(channel(tmp_path, "# c\nOne\n\n  Two  \n")) == ["One", "Two"]
    assert topics.read(channel(tmp_path / "missing")) == []


def test_add_dedupes_case_insensitively(tmp_path):
    ch = channel(tmp_path, "Black holes")
    added = topics.add(ch, ["black HOLES", "1. Neutron  stars", "- Comets", "Comets", "  "])
    assert added == ["Neutron stars", "Comets"]
    assert topics.read(ch) == ["Black holes", "Neutron stars", "Comets"]
    assert topics.add(ch, ["comets"]) == []


class Recorder:
    def __init__(self, items):
        self.items, self.calls = items, []

    def complete_json(self, **kw):
        self.calls.append(kw)
        return LLMResult(data={"topics": self.items}, model="x", input_tokens=0, output_tokens=0, usd=0.0)


def test_generate_uses_channel_and_dedupes(tmp_path):
    ch = channel(tmp_path, "Mars\n", formats={"shorts": {}, "long": {}})
    llm = Recorder(["mars", "Venus", "Venus", "Jupiter", "Saturn"])
    got = topics.generate(SETTINGS, ch, 2, llm=llm)
    assert got == ["Venus", "Jupiter"]
    prompt = llm.calls[0]["prompt"]
    assert "space facts" in prompt and "teens" in prompt and "- Mars" in prompt and "longer landscape" in prompt
    assert llm.calls[0]["model"] == "m" and llm.calls[0]["effort"] == "low"


def test_fake_llm_topics_continue_numbering(tmp_path):
    ch = channel(tmp_path, "")
    first = topics.add(ch, topics.generate(SETTINGS, ch, 3, llm=FakeLLM()))
    second = topics.add(ch, topics.generate(SETTINGS, ch, 2, llm=FakeLLM()))
    assert len(first) == 3 and len(second) == 2 and not set(first) & set(second)
    assert first[0] == "space facts: idea 1" and second[0] == "space facts: idea 4"


def test_generate_for_a_series_channel_asks_for_premises(tmp_path):
    ch = channel(tmp_path, "", series={"episodes": 5},
                 pipeline=[{"stage": "outline", "role": "llm", "prompt": "prompts/series/outline.md"}])
    assert topics.is_series(ch) and not topics.is_series(channel(tmp_path, formats={"shorts": {}}))
    llm = Recorder(["A lighthouse keeper finds a door that was not there yesterday"])
    assert topics.generate(SETTINGS, ch, 1, llm=llm) == ["A lighthouse keeper finds a door that was not there yesterday"]
    call = llm.calls[0]
    assert call["system"] == topics.SERIES_SYSTEM and "mini-series of 5" in call["prompt"]
    assert "under a minute" not in call["prompt"]
