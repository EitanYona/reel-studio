"""channel slots / channel posting: posting times, auto or hold, posting days (and slots honour them)."""
import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest
import yaml

from studio import cli, config, slots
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


def make(capsys, *extra):
    rc, data = run(capsys, "channel", "create", "c", "--niche", "n", "--audience", "a", *extra, "--json")
    assert rc == 0, data


def test_slots_show_add_remove_set(repo, capsys):
    make(capsys)
    rc, data = run(capsys, "channel", "slots", "c", "--json")
    assert rc == 0 and data["slots"] == ["10:00", "14:00", "18:00"] and data["timezone"] == "UTC"
    rc, data = run(capsys, "channel", "slots", "c", "--add", "9:15", "--remove", "14:00", "--json")
    assert rc == 0 and data["slots"] == ["09:15", "10:00", "18:00"] and data["changed"]
    rc, data = run(capsys, "channel", "slots", "c", "--set", "10:30, 14:00", "--json")
    assert data["slots"] == ["10:30", "14:00"]
    rc, data = run(capsys, "channel", "slots", "c", "--remove", "11:11", "--json")
    assert rc == 1 and "not a posting time" in data["error"]
    rc, data = run(capsys, "channel", "slots", "c", "--add", "25:00", "--json")
    assert rc == 1 and "not a time" in data["error"]
    rc, data = run(capsys, "channel", "slots", "c", "--set", "10:30", "--remove", "10:30", "--json")
    assert rc == 1 and "at least one" in data["error"]
    # --update with the same pace keeps the times; another pace derives new ones
    make(capsys, "--update")
    assert run(capsys, "channel", "slots", "c", "--json")[1]["slots"] == ["10:30", "14:00"]
    make(capsys, "--per-day", "2", "--update")
    assert run(capsys, "channel", "slots", "c", "--json")[1]["slots"] == ["10:00", "18:00"]


def test_slots_of_a_second_format_must_not_clash(repo, capsys):
    make(capsys, "--format", "both")
    rc, data = run(capsys, "channel", "slots", "c", "--format", "long", "--json")
    assert data["slots"] == ["16:30"] and data["format"] == "long"
    rc, data = run(capsys, "channel", "slots", "c", "--format", "long", "--set", "14:00", "--json")
    assert rc == 1 and "both post at" in data["error"]
    assert run(capsys, "channel", "slots", "c", "--format", "long", "--json")[1]["slots"] == ["16:30"]


def test_posting_auto_hold_and_days(repo, capsys):
    make(capsys)
    rc, data = run(capsys, "channel", "posting", "c", "--json")
    assert rc == 0 and data["auto"] is True and len(data["days"]) == 7
    rc, data = run(capsys, "channel", "posting", "c", "--hold", "--days", "fri,Mon,wed", "--json")
    assert rc == 0 and data["auto"] is False and data["days"] == ["mon", "wed", "fri"]
    raw = yaml.safe_load((repo / "channels/c/channel.yaml").read_text())
    assert raw["publish"]["auto"] is False and raw["publish"]["days"] == ["mon", "wed", "fri"]
    assert raw["niche"] == "n" and raw["formats"]["shorts"]["per_day"] == 3       # the rest is kept
    rc, data = run(capsys, "channel", "posting", "c", "--days", "funday", "--json")
    assert rc == 1 and "funday" in data["error"]
    # --update keeps auto and days
    make(capsys, "--update")
    ch = config.load_channel(repo / "channels/c/channel.yaml")
    assert ch["publish"]["auto"] is False and ch["publish"]["days"] == ["mon", "wed", "fri"]
    assert config.channel_view(ch, "shorts")["publish"]["days"] == ["mon", "wed", "fri"]
    rc, data = run(capsys, "channel", "posting", "c", "--auto", "--days", "mon,tue,wed,thu,fri,sat,sun", "--json")
    assert data["auto"] is True and "days" not in yaml.safe_load((repo / "channels/c/channel.yaml").read_text())["publish"]


def test_config_validates_publish_days_and_auto():
    assert config._publish_block({"days": "Mon, fri"}, "x")["days"] == ["mon", "fri"]
    for bad in ({"days": []}, {"days": ["xyz"]}, {"auto": "yes"}):
        with pytest.raises(ValueError):
            config._publish_block(bad, "x")


def test_candidate_slots_honour_days():
    berlin = ZoneInfo("Europe/Berlin")
    conf = {"timezone": "Europe/Berlin", "slots": ["10:30"], "days_ahead": 7, "lead_minutes": 15,
            "days": ["mon", "thu"]}
    now = datetime(2026, 12, 1, 9, 0, tzinfo=berlin)                    # a Tuesday
    got = slots.candidate_slots(now, conf)
    assert [s.strftime("%a %d") for s in got] == ["Thu 03", "Mon 07"]
    assert slots.candidate_slots(now, {**conf, "days": None})[0].day == 1
    # every slot of the window taken: it reopens when the next posting day's slot enters it
    reopen = slots.window_reopens(now, conf)
    assert reopen == datetime(2026, 12, 10, 10, 30, tzinfo=berlin) - (datetime(2026, 12, 8, 9, 0, tzinfo=berlin) - now)
