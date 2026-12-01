from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest
import yaml

from studio import slots
from studio.config import _publish_block

CONF = {"timezone": "Europe/Berlin", "slots": ["10:30", "14:00", "17:00"], "days_ahead": 2, "lead_minutes": 15}
BERLIN = ZoneInfo("Europe/Berlin")


def test_parse_time_handles_yaml_sexagesimal():
    raw = yaml.safe_load("slots: [10:30, 09:30, '17:00']")["slots"]
    assert raw[0] == 630                                   # what PyYAML makes of an unquoted 10:30
    assert [slots.parse_time(t).strftime("%H:%M") for t in raw] == ["10:30", "09:30", "17:00"]
    with pytest.raises(ValueError):
        slots.parse_time("25:00")


def test_candidates_skip_past_and_lead_time():
    now = datetime(2026, 12, 1, 10, 20, tzinfo=BERLIN)    # 10:30 is within the 15 min lead
    got = slots.candidate_slots(now, CONF)
    assert got[0] == datetime(2026, 12, 1, 14, 0, tzinfo=BERLIN)
    assert got[-1] <= now.replace(day=3)
    assert len(got) == 5                                   # 14:00, 17:00 today; 10:30, 14:00, 17:00 tomorrow
    assert all(a < b for a, b in zip(got, got[1:]))


def test_window_reopens_when_next_slot_enters():
    now = datetime(2026, 12, 1, 10, 20, tzinfo=BERLIN)
    # window ends Dec 3 10:20; the next slot after it is Dec 3 10:30, which enters 10 minutes from now
    assert slots.window_reopens(now, CONF) == datetime(2026, 12, 1, 10, 30, tzinfo=BERLIN)


def test_dst_change_keeps_local_time():
    conf = dict(CONF, days_ahead=3)
    now = datetime(2026, 10, 24, 18, 0, tzinfo=timezone.utc)
    got = [s.astimezone(BERLIN).strftime("%H:%M") for s in slots.candidate_slots(now, conf)]
    assert set(got) == {"10:30", "14:00", "17:00"}


def test_publish_block_normalises_and_validates():
    block = _publish_block({"slots": [630, "9:05"], "timezone": "Asia/Jerusalem",
                            "platforms": [{"platform": "youtube"}]}, "x")
    assert block["slots"] == ["10:30", "09:05"] and block["days_ahead"] == 7
    with pytest.raises(ValueError, match="time zone"):
        _publish_block({"timezone": "Mars/Base"}, "x")
    with pytest.raises(ValueError, match="platforms"):
        _publish_block({"platforms": ["youtube"]}, "x")
