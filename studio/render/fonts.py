"""Find a bold sans-serif font for the renderer and cache loaded sizes."""
from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path

from PIL import ImageFont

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


@lru_cache(maxsize=64)
def font(size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(find_font()), max(8, int(size)))
