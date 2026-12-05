"""topics sample: each line's role and the checks the setup screen shows, computed in Python."""
import json

from studio import cli, topics
from tests.test_cli import write_settings


def rows_of(*spec, wps=2.7):
    """rows from (role, words) pairs."""
    script = {"lines": [{"say": " ".join(["w"] * n), "role": r, "beat": "", "screen": ""} for r, n in spec]}
    return topics.sample_rows({"script": script}, "en")


def test_roles_from_the_writer_or_the_beat():
    lines = [{"say": "a", "beat": "Hook"}, {"say": "b", "beat": "The picture"}, {"say": "c", "beat": "Rehook"},
             {"say": "d", "beat": "Who and how much"}, {"say": "e", "beat": "The turn"},
             {"say": "f", "beat": "Cliffhanger"}, {"say": "g", "role": "loop", "beat": "Hook again"},
             {"say": "h", "beat": "???"}]
    roles = [r["role"] for r in topics.sample_rows({"script": {"lines": lines}})]
    assert roles == ["hook", "picture", "rehook", "who", "turn", "cliffhanger", "loop", "payoff"]


def test_checks_good_and_bad():
    good = rows_of(("hook", 8), ("picture", 20), ("rehook", 12), ("how", 15), ("turn", 12), ("payoff", 10))
    c = topics.sample_checks(good)
    assert c["hook_s"] == 3.0 and c["rehooks"] == [good[2]["start"]] and c["ending"] == "payoff_loop"
    assert c["longest_gap_s"] <= 12 and c["ok"] is True
    assert good[0]["time"] == "0–2 s" and good[1]["start"] == 3.0
    slow = topics.sample_checks(rows_of(("hook", 20), ("how", 60), ("payoff", 5)))
    assert slow["hook_s"] > 4 and slow["longest_gap_s"] > 12 and slow["ok"] is False
    cliff = topics.sample_checks(rows_of(("hook", 8), ("rehook", 20), ("cliffhanger", 8)))
    assert cliff["ending"] == "cliffhanger"
    none = topics.sample_checks(rows_of(("hook", 8), ("how", 8)))
    assert none["ending"] == "none" and none["ok"] is False
    assert topics.sample_checks([])["ok"] is False


def test_topics_sample_json_has_rows_and_checks(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STUDIO_CONFIG", str(write_settings(tmp_path)))
    assert cli.main(["channel", "create", "c", "--niche", "n", "--audience", "a", "--json"]) == 0
    capsys.readouterr()
    assert cli.main(["topics", "sample", "c", "the lost ship", "--json"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert [r["role"] for r in data["rows"]][0] == "hook" and data["rows"][-1]["role"] == "payoff"
    assert set(data["rows"][0]) >= {"beat", "role", "say", "screen", "start", "end", "time"}
    assert set(data["checks"]) >= {"hook_s", "rehooks", "longest_gap_s", "ending", "ok"}
    assert data["checks"]["ending"] == "payoff_loop" and isinstance(data["seconds"], int)
