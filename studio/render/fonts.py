"""Find a bold sans-serif font for the renderer and cache loaded sizes.

font_for(language) picks a font that has the glyphs of the channel's language (Hebrew: the
bundled Heebo Bold, OFL, see assets/Heebo-OFL.txt). Other code (the caption burner) calls it
with a language code and gets a font file path back."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont, features

ASSETS = Path(__file__).parent / "assets"
# Heebo Bold (Hebrew + Latin + digits), the wght=700 instance of google/fonts ofl/heebo.
HEEBO_BOLD = ASSETS / "Heebo-Bold.ttf"

# Checked in order after the RENDER_FONT env var.
CANDIDATES = [
    # Debian/Ubuntu: fonts-inter
    "/usr/share/fonts/opentype/inter/Inter-Bold.otf",
    "/usr/share/fonts/truetype/inter/Inter-Bold.ttf",
    "/usr/share/fonts/opentype/inter/InterDisplay-Bold.otf",
    # Debian/Ubuntu: fonts-dejavu-core
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    # Debian/Ubuntu: fonts-liberation
    "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
    "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf",
    # Fedora / Alpine
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu-sans-fonts/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/ttf-dejavu/DejaVuSans-Bold.ttf",
    # macOS
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/Library/Fonts/Arial Bold.ttf",
    "/System/Library/Fonts/Supplemental/Verdana Bold.ttf",
]


class FontNotFound(RuntimeError):
    pass


@lru_cache(maxsize=1)
def find_font() -> Path:
    env = os.environ.get("RENDER_FONT")
    if env:
        p = Path(env)
        if p.is_file():
            return p
        raise FontNotFound(f"RENDER_FONT points to a missing file: {env}")
    for c in CANDIDATES:
        if Path(c).is_file():
            return Path(c)
    raise FontNotFound(
        "No bold sans font found. Set RENDER_FONT to a .ttf/.otf path, or install "
        "fonts-inter or fonts-dejavu-core (Debian). Looked in: " + ", ".join(CANDIDATES)
    )


@lru_cache(maxsize=128)
def font(size: int, path: str | Path | None = None) -> ImageFont.FreeTypeFont:
    """The bold font at a size; path picks another font file (e.g. font_for(language))."""
    return ImageFont.truetype(str(path or find_font()), max(8, int(size)))


# ---------- languages ----------

RTL_LANGUAGES = {"he", "yi", "ar", "fa", "ur", "ps", "ckb", "sd", "ug", "dv"}
# A letter each font must draw for the language to count as covered.
_SAMPLE = {"he": "\u05d0", "yi": "\u05d0", "ar": "\u0628", "fa": "\u0628", "ur": "\u0628",
           "ps": "\u0628", "ckb": "\u0628", "sd": "\u0628", "ug": "\u0628"}
_HEBREW_FONTS = [
    "/usr/share/fonts/truetype/noto/NotoSansHebrew-Bold.ttf",   # no Latin/digits: only if Heebo is gone
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/Library/Fonts/Arial Bold.ttf",
]
_ARABIC_FONTS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",     # Arabic + Latin in one file
    "/usr/share/fonts/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/noto/NotoSansArabic-Bold.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
]


def lang_code(language: str | None) -> str:
    """'he', 'he-IL', 'iw', 'Hebrew' -> 'he'; '' for nothing."""
    from studio.languages import code
    return code(language) if str(language or "").strip() else ""


def is_rtl(language: str | None) -> bool:
    return lang_code(language) in RTL_LANGUAGES


def detect_language(text: str) -> str:
    """The right-to-left script a text is written in ('he' or 'ar'), else ''. Cheap: looks at the letters."""
    for ch in text or "":
        o = ord(ch)
        if 0x0590 <= o <= 0x05FF or 0xFB1D <= o <= 0xFB4F:
            return "he"
        if 0x0600 <= o <= 0x06FF or 0x0750 <= o <= 0x077F or 0xFB50 <= o <= 0xFDFF or 0xFE70 <= o <= 0xFEFF:
            return "ar"
    return ""


def has_glyph(path: str | Path, char: str) -> bool:
    """True when the font draws char (not the empty .notdef box)."""
    try:
        f = ImageFont.truetype(str(path), 40)
    except OSError:
        return False
    return f.getmask(char).getbbox() is not None and f.getbbox(char) != f.getbbox("\uffff")


@lru_cache(maxsize=32)
def font_for(language: str) -> Path:
    """A bold font file with the glyphs of the language (stable API: the caption burner calls it).

    RENDER_FONT_<CODE> (e.g. RENDER_FONT_HE) overrides it per language. Hebrew gets the bundled
    Heebo Bold, Arabic-script languages a font with Arabic and Latin. Every other language gets
    find_font(), so English output does not change."""
    code = lang_code(language)
    env = os.environ.get(f"RENDER_FONT_{code.upper()}") if code else None
    if env:
        if Path(env).is_file():
            return Path(env)
        raise FontNotFound(f"RENDER_FONT_{code.upper()} points to a missing file: {env}")
    sample = _SAMPLE.get(code)
    if not sample:
        return find_font()
    candidates = ([str(HEEBO_BOLD)] + _HEBREW_FONTS) if sample == "\u05d0" else _ARABIC_FONTS
    default = os.environ.get("RENDER_FONT")
    if default:
        candidates = candidates + [default]
    for c in candidates:
        if Path(c).is_file() and has_glyph(c, sample):
            return Path(c)
    raise FontNotFound(f"No font with {code} letters found. Set RENDER_FONT_{code.upper()} to a "
                       ".ttf/.otf path. Looked in: " + ", ".join(candidates))


def has_raqm() -> bool:
    """Pillow's complex text layout (libraqm: bidi + shaping), needed for right-to-left text."""
    return bool(features.check("raqm"))
