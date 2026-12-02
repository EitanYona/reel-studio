"""The channel's language reaches every prompt, and right-to-left text renders right to left."""
import re
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageDraw, ImageFont, ImageStat

from studio import languages, topics
from studio.render import fonts, reel

TEMPLATES = Path(__file__).resolve().parent.parent / "templates"
PROMPTS = sorted(TEMPLATES.glob("*/prompts/**/*.md"))
HE_SCRIPT = {"title": "למה השמיים כחולים",
             "lines": [{"say": "השמיים בכלל לא כחולים.", "screen": "בכלל לא כחולים?"}]}
EN_SCRIPT = {"title": "Why the sky is blue",
             "lines": [{"say": "The sky is not blue.", "screen": "Not really blue?"}]}
VIDEO = {"palette": ["#0F172A"], "accent": "#FACC15", "text": "#FFFFFF"}


# ---------- prompts ----------

def test_every_prompt_template_has_the_language_rule():
    assert len(PROMPTS) >= 15
    for p in PROMPTS:
        text = p.read_text()
        block = text.split("\nLanguage\n", 1)
        assert len(block) == 2, f"{p} has no Language section"
        rule = block[1]
        assert "channel's language" in rule and "Israeli Hebrew" in rule, p
        assert "{" not in rule.split("Return only")[0], f"{p}: the language rule adds a placeholder"
        assert text.rstrip().splitlines()[-1].startswith("Return only the JSON"), p
        if p.name in ("writer.md", "reviewer.md"):
            assert "2.3 words per second" in rule and "words in that language" in rule, p
            assert "title" in rule and "hashtag" in rule, p


def test_no_unfilled_language_placeholder():
    """stages.fill does not fill a language placeholder: the prompts rely on the system prompt."""
    for p in PROMPTS:
        found = set(re.findall(r"\{([a-z_]+)\}", p.read_text()))
        assert not any("lang" in x for x in found), (p, found)


def test_topic_prompts_carry_the_language(tmp_path):
    he = {"slug": "s", "name": "S", "dir": tmp_path, "topics_file": "t.txt", "niche": "history",
          "language": "he"}
    text = topics.prompt(he, 3, [])
    assert "Language: Hebrew (he)" in text and "Israeli Hebrew" in text and "Israel" in text
    desc = "\n".join(topics.describe(he))
    assert "Hebrew" in desc and "never translated English" in desc
    for system in (topics.RESEARCH_SYSTEM, topics.RESEARCH_SYSTEM_OFFLINE, topics.PROPOSE_SYSTEM,
                   topics.SYSTEM, topics.SERIES_SYSTEM):
        assert "channel's language" in system
    assert "search in that language" in topics.RESEARCH_SYSTEM
    en = dict(he, language="en")
    assert "native" not in topics.prompt(en, 3, []) and "native" not in "\n".join(topics.describe(en))


def test_language_helpers():
    assert languages.code("he-IL") == languages.code("iw") == languages.code("Hebrew") == "he"
    assert languages.code("") == "en" and languages.language_name("he") == "Hebrew"
    assert languages.words_per_second("he") == 2.3 and languages.audience_region("he") == "Israel"
    assert fonts.is_rtl("he") and fonts.is_rtl("ar-EG") and not fonts.is_rtl("en") and not fonts.is_rtl("")
    assert fonts.detect_language("שלום world") == "he" and fonts.detect_language("hello 1948") == ""


# ---------- fonts ----------

def test_font_for_hebrew_has_hebrew_latin_and_digits():
    fonts.font_for.cache_clear()
    path = fonts.font_for("he")
    assert path.is_file() and fonts.font_for("he-IL") == path
    for ch in "אשת0A?":
        assert fonts.has_glyph(path, ch), ch


def test_font_for_english_is_the_default_font():
    fonts.font_for.cache_clear()
    assert fonts.font_for("en") == fonts.find_font() == fonts.font_for("")


# ---------- rendering ----------

def _accent_columns(img: Image.Image, accent=(250, 204, 21)) -> list[int]:
    px = img.convert("RGB").load()
    cols = []
    for x in range(img.width):
        for y in range(img.height):
            r, g, b = px[x, y]
            if abs(r - accent[0]) < 40 and abs(g - accent[1]) < 40 and abs(b - accent[2]) < 60:
                cols.append(x)
                break
    return cols


def _caption(script, words):
    lay = reel.Layout(540, 960, VIDEO, reel.script_language(script, VIDEO))
    chunk = reel.Chunk(words=words, starts=[0.0, 0.3, 0.6], start=0.0, end=1.0)
    return lay, reel.Painter(lay)._caption_img(0, chunk, 0)[0]


def test_hebrew_caption_runs_right_to_left_with_the_highlight_on_the_first_word():
    lay, img = _caption(HE_SCRIPT, ["השמיים", "בכלל", "לא"])
    assert lay.rtl and lay.font_path
    cols = _accent_columns(img)
    assert cols and min(cols) > img.width / 2 and max(cols) > img.width * 0.8   # first word: the right end


def test_english_caption_unchanged_left_to_right():
    lay, img = _caption(EN_SCRIPT, ["THE", "SKY", "IS"])
    assert not lay.rtl and lay.font_path is None and lay.tk == {}
    cols = _accent_columns(img)
    assert cols and max(cols) < img.width / 2 and min(cols) < img.width * 0.2


@pytest.mark.skipif(not fonts.has_raqm(), reason="Pillow without libraqm")
def test_hebrew_glyph_order_is_right_to_left():
    """Drawn with the renderer's options, a Hebrew word looks like its letters reversed drawn plainly."""
    lay = reel.Layout(300, 200, VIDEO, "he")
    plain = ImageFont.truetype(lay.font_path, 60, layout_engine=ImageFont.Layout.BASIC)

    def draw(text, f, **kw):
        im = Image.new("L", (300, 100), 0)
        ImageDraw.Draw(im).text((150, 50), text, font=f, fill=255, anchor="mm", **kw)
        return im

    word = "שלום"
    rtl = draw(word, lay.font(60), **lay.tk)
    def diff(other):      # mean pixel difference (kerning may move a glyph by a pixel)
        return ImageStat.Stat(ImageChops.difference(rtl, other)).mean[0]

    assert diff(draw(word[::-1], plain)) * 4 < diff(draw(word, plain))
