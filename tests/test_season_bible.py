"""Season bibles: writing them with the LLM and the `season` CLI."""
import json
import re
from pathlib import Path

import pytest
import yaml

from studio import bible, bible_write, config
from studio.cli_common import transport
from studio.contracts import LLMResult
from studio.providers.llm_fake import FakeLLM
from tests.test_cli import repo, run  # noqa: F401 - the CLI fixture and helper

ROOT = Path(__file__).resolve().parent.parent
SETTINGS = {"templates_dir": str(ROOT / "templates"), "llm": {"models": {"write": "m"}}}


def _make(capsys, slug="tales", *extra):
    rc, data, _ = run(capsys, "channel", "create", slug, "--niche", "true sea mysteries", "--audience", "adults",
                      "--format", "series", *extra, "--json")
    assert rc == 0, data
    return config.load_channel(Path(data["path"]) / "channel.yaml")


class Spy(FakeLLM):
    def __init__(self):
        self.calls = []

    def complete_json(self, **kw):
        self.calls.append(kw)
        return super().complete_json(**kw)


class Short(Spy):
    """Returns one episode too few `bad` times, then the right count."""
    def __init__(self, bad):
        super().__init__()
        self.bad = bad

    def complete_json(self, **kw):
        r = super().complete_json(**kw)
        if len(self.calls) <= self.bad:
            r.data["arcs"][-1]["episodes"].pop()
        return r


# ---------- bible_write.draft ----------

def test_draft_without_a_premise_picks_from_research_and_topics(repo, capsys):  # noqa: F811
    ch = _make(capsys)
    (ch["dir"] / "research.md").write_text("## Trending now\n- A ghost ship seen off Ireland\n")
    (ch["dir"] / "topics.txt").write_text("The lighthouse that went dark\n")
    llm = Spy()
    b = bible_write.draft(SETTINGS, ch, season=1, episodes=12, llm=llm)
    assert len(bible.episodes(b)) == 12 and [len(a["episodes"]) for a in b["arcs"]] == [5, 5, 2]
    p = llm.calls[0]["prompt"]
    assert "exactly 12 episodes" in p and "3 arcs of about 5 episodes" in p
    assert "ghost ship" in p and "The lighthouse that went dark" in p and "Not given" in p
    assert "Niche: true sea mysteries" in p and not re.search(r"\{[a-z_]+\}", p)
    assert llm.calls[0]["schema"] is bible.SCHEMA and set(b) <= set(bible.SCHEMA["properties"])


def test_draft_with_a_premise(repo, capsys):  # noqa: F811
    ch = _make(capsys)
    llm = Spy()
    bible_write.draft(SETTINGS, ch, season=1, episodes=3, premise="Two divers find a sealed hatch", llm=llm)
    p = llm.calls[0]["prompt"]
    assert "Two divers find a sealed hatch" in p and "Not given" not in p and "one arc" in p


def test_draft_retries_once_on_a_wrong_count(repo, capsys):  # noqa: F811
    ch = _make(capsys)
    llm = Short(bad=1)
    b = bible_write.draft(SETTINGS, ch, season=1, episodes=6, llm=llm)
    assert len(llm.calls) == 2 and len(bible.episodes(b)) == 6
    assert "had 5 episodes" in llm.calls[1]["prompt"]
    with pytest.raises(bible_write.BibleError, match="5 episodes, not 6"):
        bible_write.draft(SETTINGS, ch, season=1, episodes=6, llm=Short(bad=2))


def test_draft_rejects_a_bible_with_no_arcs(repo, capsys):  # noqa: F811
    ch = _make(capsys)

    class Empty:
        def complete_json(self, **kw):
            return LLMResult(data={"arcs": []}, model="x", input_tokens=0, output_tokens=0, usd=0.0)
    with pytest.raises(bible_write.BibleError, match="no arcs"):
        bible_write.draft(SETTINGS, ch, season=1, episodes=4, llm=Empty())


def test_draft_uses_the_template_for_an_old_channel(repo, capsys):  # noqa: F811
    ch = _make(capsys)
    (ch["dir"] / "prompts" / "series" / "bible.md").unlink()
    llm = Spy()
    bible_write.draft(SETTINGS, ch, season=1, episodes=4, llm=llm)
    assert "writers' room" in llm.calls[0]["prompt"]


def test_template_rules():
    text = (ROOT / "templates/niche/prompts/series/bible.md").read_text()
    for phrase in ("two to four", "cliffhanger", "one-sentence recap", "No call to action",
                   "trending", "exactly {episodes} episodes", "{reference}", "{revision}"):
        assert phrase in text, phrase


# ---------- the CLI ----------

def _lines(cap):
    return cap.out.splitlines()


def test_season_draft_prints_the_lines_setup_reads(repo, capsys):  # noqa: F811
    _make(capsys, "tales", "--episodes", "7")
    rc, _, cap = run(capsys, "season", "draft", "tales", "--premise", "A lighthouse keeper vanishes")
    assert rc == 0, cap.err
    lines = _lines(cap)
    assert lines[0] == "season: 1" and lines[1].startswith("title: ") and lines[2].startswith("logline: ")
    assert lines[3] == "episodes: 7"
    assert lines[4] == "cast: Mara (lead), Tobi (friend)"
    assert lines[5] == "arc 1: Arc 1 (episodes 1-5)" and lines[6] == "arc 2: Arc 2 (episodes 6-7)"
    assert lines[7] == "file: channels/tales/seasons/01/bible.md" and len(lines) == 8
    md = (repo / "channels/tales/seasons/01/bible.md").read_text()
    assert md.startswith("# Season 1: The Long Night (7 episodes)") and "Not approved yet" in md
    saved = json.loads((repo / "channels/tales/seasons/01/bible.json").read_text())
    assert saved["approved_at"] is None and saved["season"] == 1


def test_season_draft_json_and_rewrite_while_unapproved(repo, capsys):  # noqa: F811
    _make(capsys)
    rc, data, _ = run(capsys, "season", "draft", "tales", "--episodes", "4", "--json")
    assert rc == 0 and data["season"] == 1 and data["file"] == "channels/tales/seasons/01/bible.md"
    assert len(bible.episodes(data["bible"])) == 4 and data["episodes"] == 4
    rc, data, _ = run(capsys, "season", "draft", "tales", "--json")         # still season 1, default count
    assert rc == 0 and data["season"] == 1 and data["episodes"] == 10
    rc, data, _ = run(capsys, "season", "draft", "tales", "--episodes", "61", "--json")
    assert rc == 1 and "--episodes" in data["error"]


def test_continue_and_reference(repo, capsys):  # noqa: F811
    ch = _make(capsys)
    rc, data, _ = run(capsys, "season", "draft", "tales", "--continue", "--json")
    assert rc == 1 and "no season before" in data["error"]
    run(capsys, "season", "draft", "tales", "--episodes", "3", "--json")
    run(capsys, "season", "approve", "tales", "--json")
    seen = []
    orig = FakeLLM.complete_json

    def spy(self, **kw):
        seen.append(kw["prompt"])
        return orig(self, **kw)
    FakeLLM.complete_json = spy
    try:
        rc, data, _ = run(capsys, "season", "draft", "tales", "--continue", "--episodes", "4", "--json")
        assert rc == 0 and data["season"] == 2, data
        assert "already told" in seen[-1] and "# Season 1: The Long Night" in seen[-1]
        assert data["bible"]["continues"] == 1 and "season 1" in data["bible"]["reference"]
        ref = ch["dir"] / "seasons" / "other.md"
        ref.write_text("# Season 1: Borrowed\n\nCast: Ilan, a ferryman.\n")
        rc, data, _ = run(capsys, "season", "draft", "tales", "--reference", str(ref), "--json")
        assert rc == 0 and data["season"] == 2 and data["bible"]["reference"] == "channels/tales/seasons/other.md"
        assert "Ilan, a ferryman" in seen[-1] and "already told" not in seen[-1]
        js = ch["dir"] / "seasons" / "ref.json"
        js.write_text(json.dumps(bible.load(ch, 1)))
        rc, data, _ = run(capsys, "season", "draft", "tales", "--reference", "channels/tales/seasons/ref.json", "--json")
        assert rc == 0 and "# Season 1: The Long Night" in seen[-1]
    finally:
        FakeLLM.complete_json = orig
    outside = repo.parent / "outside-bible.md"
    outside.write_text("x")
    rc, data, _ = run(capsys, "season", "draft", "tales", "--reference", str(outside), "--json")
    assert rc == 1 and "outside the repo" in data["error"] and "channels/<slug>/seasons/" in data["hint"]
    rc, data, _ = run(capsys, "season", "draft", "tales", "--reference", "studio.yaml", "--json")
    assert rc == 1 and ".md" in data["error"]
    rc, data, _ = run(capsys, "season", "draft", "tales", "--continue", "--reference", str(ref), "--json")
    assert rc == 1 and "together" in data["error"]


def test_revise_only_while_unapproved(repo, capsys):  # noqa: F811
    _make(capsys)
    rc, data, _ = run(capsys, "season", "revise", "tales", "--notes", "darker", "--json")
    assert rc == 1 and "no season" in data["error"]
    run(capsys, "season", "draft", "tales", "--episodes", "5", "--json")
    seen = []
    orig = FakeLLM.complete_json
    FakeLLM.complete_json = lambda self, **kw: (seen.append(kw["prompt"]), orig(self, **kw))[1]
    try:
        rc, _, cap = run(capsys, "season", "revise", "tales", "--notes", "make Tobi braver")
    finally:
        FakeLLM.complete_json = orig
    assert rc == 0 and _lines(cap)[0] == "season: 1" and _lines(cap)[3] == "episodes: 5"
    assert "make Tobi braver" in seen[-1] and '"title": "The Long Night"' in seen[-1]
    run(capsys, "season", "approve", "tales", "--json")
    rc, data, _ = run(capsys, "season", "revise", "tales", "--notes", "x", "--json")
    assert rc == 1 and "approved" in data["error"]


def test_approve_order_show_and_list(repo, capsys):  # noqa: F811
    ch = _make(capsys)
    rc, data, _ = run(capsys, "season", "approve", "tales", "--json")
    assert rc == 1 and "no season" in data["error"]
    run(capsys, "season", "draft", "tales", "--episodes", "3", "--json")
    b1 = bible.load(ch, 1)
    bible.save(ch, 2, {k: v for k, v in b1.items() if k != "season"})     # an unapproved season 2 too
    rc, data, _ = run(capsys, "season", "approve", "tales", "2", "--json")
    assert rc == 1 and "season 1 is not approved" in data["error"] and "approve tales 1" in data["hint"]
    rc, _, cap = run(capsys, "season", "approve", "tales", "1")
    assert rc == 0 and _lines(cap)[0] == "season: 1" and _lines(cap)[1].startswith("approved: ")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\+00:00", bible.load(ch, 1)["approved_at"])
    assert "Approved 20" in (ch["dir"] / "seasons/01/bible.md").read_text()
    rc, data, _ = run(capsys, "season", "approve", "tales", "1", "--json")
    assert rc == 1 and "already approved" in data["error"]
    rc, _, cap = run(capsys, "season", "list", "tales")
    lines = _lines(cap)
    assert lines[0].startswith("season 1: The Long Night  3 episodes  approved 20")
    assert lines[1] == "season 2: The Long Night  3 episodes  not approved"
    rc, data, _ = run(capsys, "season", "list", "tales", "--json")
    assert [(s["season"], s["approved"]) for s in data["seasons"]] == [(1, True), (2, False)]
    rc, _, cap = run(capsys, "season", "show", "tales", "1")
    assert rc == 0 and cap.out.startswith("# Season 1: The Long Night (3 episodes)")
    rc, data, _ = run(capsys, "season", "show", "tales", "--json")
    assert data["season"] == 2 and data["file"] == "channels/tales/seasons/02/bible.md"
    rc, data, _ = run(capsys, "season", "show", "tales", "9", "--json")
    assert rc == 1 and "no season 9" in data["error"]
    assert bible.latest_approved(ch)["season"] == 1


def test_season_needs_a_series_channel(repo, capsys):  # noqa: F811
    rc, data, _ = run(capsys, "channel", "create", "space", "--niche", "space", "--audience", "teens", "--json")
    rc, data, _ = run(capsys, "season", "list", "space", "--json")
    assert rc == 1 and "not a series channel" in data["error"]


def test_transports():
    for cmd in ("season draft", "season revise", "season approve"):
        assert transport(cmd) == "stack-write"
    for cmd in ("season show", "season list"):
        assert transport(cmd) == "plain"


# ---------- channel config ----------

def test_channel_create_writes_bible_and_accepts_30_episodes(repo, capsys):  # noqa: F811
    ch = _make(capsys, "tales", "--episodes", "30")
    assert ch["series"] == {"episodes": 30, "bible": True, "telling": "narrator"} and bible.uses_bible(ch)
    assert (ch["dir"] / "prompts" / "series" / "bible.md").is_file()
    rc, data, _ = run(capsys, "channel", "create", "big", "--niche", "n", "--audience", "a",
                      "--format", "series", "--episodes", "61", "--json")
    assert rc == 1 and "--episodes" in data["error"]


def test_config_validates_series_bible(repo, capsys):  # noqa: F811
    ch = _make(capsys)
    f = ch["dir"] / "channel.yaml"
    data = yaml.safe_load(f.read_text())
    data["series"] = {"episodes": 4}                       # an old series channel: no bible key
    f.write_text(yaml.safe_dump(data))
    assert not bible.uses_bible(config.load_channel(f))
    data["series"] = {"episodes": 4, "bible": "yes"}
    f.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match="series.bible"):
        config.load_channel(f)
    data["series"] = {"episodes": 70, "bible": True}
    f.write_text(yaml.safe_dump(data))
    with pytest.raises(ValueError, match="series.episodes"):
        config.load_channel(f)
