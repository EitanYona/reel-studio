"""channel parse, idea refine, idea chat: one LLM call each (the fake LLM here), nothing written."""
import json

import pytest

from studio import cli, ideas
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


def test_channel_parse(repo, capsys):
    rc, data = run(capsys, "channel", "parse", "--text", "Strange true history for grown-ups", "--json")
    assert rc == 0 and data["niche"].startswith("Strange true history")
    assert data["read_as"] == "true stories · for grown-ups" and data["chips"] == ["true stories", "for grown-ups"]
    assert data["language"] == "en" and data["language_name"] == "English"
    assert set(data) >= {"niche", "audience", "tone", "avoid", "language", "idea", "read_as"}
    assert not list((repo / "channels").iterdir())
    rc, data = run(capsys, "channel", "parse", "--text", "   ", "--json")
    assert rc == 1 and "empty" in data["error"]


def test_idea_refine(repo, capsys):
    rc, data = run(capsys, "idea", "refine", "--text", "odd history", "--style", "punchier", "--json")
    assert rc == 0 and data["text"] == "ODD HISTORY"
    rc, data = run(capsys, "idea", "refine", "--text", "odd histroy", "--style", "spelling", "--json")
    assert data["text"] == "odd histroy"
    with pytest.raises(SystemExit):
        cli.main(["idea", "refine", "--text", "x", "--style", "louder", "--json"])
    assert json.loads(capsys.readouterr().out)["ok"] is False


def test_idea_chat(repo, capsys):
    turns = [{"role": "user", "text": "something about history"}]
    rc, data = run(capsys, "idea", "chat", "--turns", json.dumps(turns), "--json")
    assert rc == 0 and data["reply"] == "Who is it for?" and data["draft"] is None
    assert data["suggestions"] == ["Grown-ups", "Teens", "Kids"]
    turns += [{"role": "claude", "text": "Who is it for?"}, {"role": "user", "text": "grown-ups"}]
    rc, data = run(capsys, "idea", "chat", "--turns", json.dumps(turns), "--json")
    assert data["draft"] and data["reply"] and data["suggestions"] == []
    for bad in ("not json", "[]", json.dumps([{"role": "bot", "text": "x"}]),
                json.dumps([{"role": "user", "text": "a"}, {"role": "claude", "text": "b"}])):
        rc, data = run(capsys, "idea", "chat", "--turns", bad, "--json")
        assert rc == 1 and data["ok"] is False


class Answer:
    def __init__(self, **data):
        self.data = data

    def complete_json(self, **kw):
        return self


@pytest.mark.parametrize("raw, want", [
    (None, []), ("Yes or no", []), ({"a": 1}, []), (["only one"], []), (["a", "A "], []),
    ([1, None, "", "  Nerds ", "Curious\n people", {"x": 1}, "y" * 200], ["Nerds", "Curious people"]),
    (["a", "b", "c", "d", "e", "f"], ["a", "b", "c", "d"]),
    (["חובבי חלל", "סקרנים"], ["חובבי חלל", "סקרנים"]),
])
def test_chat_suggestions_never_break_the_chat(raw, want):
    res = ideas.chat({}, [{"role": "user", "text": "black holes"}],
                     llm=Answer(reply="Who is it for?", draft="", suggestions=raw))
    assert res == {"reply": "Who is it for?", "draft": None, "suggestions": want}


def test_chat_without_a_suggestions_key_or_with_a_draft():
    turns = [{"role": "user", "text": "black holes"}]
    assert ideas.chat({}, turns, llm=Answer(reply="Who?", draft=""))["suggestions"] == []
    assert ideas.chat({}, turns, llm=Answer(reply="Here.", draft="Space.", suggestions=["a", "b"]))["suggestions"] == []


def test_turns_limit():
    with pytest.raises(ValueError, match="at most"):
        ideas._turns([{"role": "user", "text": "x"}] * (ideas.MAX_TURNS + 1))


def test_fake_llm_is_never_passed_off_as_claude(repo, capsys, monkeypatch):
    """LLM_PROVIDER=fake without STUDIO_FAKE_LLM=1: each Claude feature says Claude isn't connected and
    gives the fix, instead of the fake LLM's canned text."""
    monkeypatch.delenv("STUDIO_FAKE_LLM")
    turns = json.dumps([{"role": "user", "text": "software for clinics, for clinic owners"}])
    for argv in (["idea", "chat", "--turns", turns], ["idea", "refine", "--text", "x", "--style", "clearer"],
                 ["channel", "parse", "--text", "clinic software tips"]):
        rc, data = run(capsys, *argv, "--json")
        assert rc == 1 and data["ok"] is False, argv
        assert "Claude isn't connected" in data["error"] and "LLM_PROVIDER=fake" in data["error"]
        assert data["hint"] == "./studio.sh auth claude-code, then ./studio.sh init --llm claude-code"
        assert "history" not in json.dumps(data).lower()
    monkeypatch.setenv("STUDIO_FAKE_LLM", "1")
    run(capsys, "channel", "create", "space", "--niche", "space facts", "--audience", "teens", "--json")
    monkeypatch.delenv("STUDIO_FAKE_LLM")
    rc, data = run(capsys, "topics", "generate", "space", "--count", "3", "--json")
    assert rc == 1 and "Claude isn't connected" in data["error"] and "auth claude-code" in data["hint"]
    rc = cli.main(["idea", "chat", "--turns", turns])                    # plain text too, no traceback
    out = capsys.readouterr()
    assert rc == 1 and "Claude isn't connected" in out.out + out.err and "Traceback" not in out.out + out.err


def test_doctor_warns_on_the_fake_llm(repo, capsys, monkeypatch):
    monkeypatch.delenv("STUDIO_FAKE_LLM")
    cli.main(["doctor", "--json"])                      # no database here: other checks fail, llm still shows
    data = json.loads(capsys.readouterr().out)
    llm = next(c for c in data["checks"] if c["name"] == "llm")
    assert llm["ok"] is True and llm["warning"] is True and "fake" in llm["detail"]
    assert "auth claude-code" in llm["fix"]
