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
    turns += [{"role": "claude", "text": "Who is it for?"}, {"role": "user", "text": "grown-ups"}]
    rc, data = run(capsys, "idea", "chat", "--turns", json.dumps(turns), "--json")
    assert data["draft"] and data["reply"]
    for bad in ("not json", "[]", json.dumps([{"role": "bot", "text": "x"}]),
                json.dumps([{"role": "user", "text": "a"}, {"role": "claude", "text": "b"}])):
        rc, data = run(capsys, "idea", "chat", "--turns", bad, "--json")
        assert rc == 1 and data["ok"] is False


def test_turns_limit():
    with pytest.raises(ValueError, match="at most"):
        ideas._turns([{"role": "user", "text": "x"}] * (ideas.MAX_TURNS + 1))
