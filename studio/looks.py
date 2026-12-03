"""Built-in looks: named colour sets for the renderer. A channel picks one with `look: <name>`;
colours set in its `video:` block (palette, accent, text) still win."""
from __future__ import annotations

import tempfile
from pathlib import Path
from typing import Any

LOOKS: dict[str, dict[str, Any]] = {
    "midnight": {"palette": ["#0F172A", "#1E3A8A", "#312E81", "#0E7490", "#1F2937"],
                 "accent": "#FACC15", "text": "#FFFFFF",
                 "description": "deep blues with a yellow accent; calm and clear"},
    "ocean": {"palette": ["#082F49", "#0C4A6E", "#115E59", "#164E63", "#1E3A8A"],
              "accent": "#5EEAD4", "text": "#F0FDFA",
              "description": "teal and sea blues with a mint accent; fresh and light-hearted"},
    "ember": {"palette": ["#1C1917", "#7C2D12", "#9A3412", "#78350F", "#450A0A"],
              "accent": "#FB923C", "text": "#FFF7ED",
              "description": "warm browns and reds with an orange accent; dramatic stories"},
    "forest": {"palette": ["#052E16", "#14532D", "#365314", "#064E3B", "#1C1917"],
               "accent": "#A3E635", "text": "#F7FEE7",
               "description": "dark greens with a lime accent; nature and the outdoors"},
    "paper": {"palette": ["#FAF7F0", "#F1EBDD", "#E7EEF3", "#F3E8E2", "#EAF0E4"],
              "accent": "#C2410C", "text": "#1F2937",
              "description": "light paper tones with dark text and a rust accent; calm explainers"},
}

SAMPLE_TITLE = "Why octopuses have three hearts"
SIZES = {"portrait": (1080, 1920), "landscape": (1920, 1080)}


def colors_of(look: Any) -> str | None:
    """The built-in look name: `look: midnight`, or `look: {colors: midnight, skill: ...}` for a
    channel whose videos a skill makes (the colours still go to captions, covers and samples)."""
    if isinstance(look, dict):
        unknown = sorted(set(look) - {"colors", "skill", "source", "style"})
        if unknown:
            raise ValueError(f"look: unknown key(s) {', '.join(unknown)}; allowed: colors, skill, source, style")
        return look.get("colors")
    return look


def resolve(video: dict[str, Any], look: Any) -> dict[str, Any]:
    """video with the look's colours filled in where the channel set none. No look: unchanged."""
    look = colors_of(look)
    if not look:
        return video
    if look not in LOOKS:
        raise ValueError(f"unknown look {look!r}; available: {', '.join(LOOKS)}")
    out = dict(video)
    for key in ("palette", "accent", "text"):
        if out.get(key) in (None, "", []):
            out[key] = list(LOOKS[look][key]) if key == "palette" else LOOKS[look][key]
    return out


def render_samples(out_dir: Path, names: list[str] | None = None,
                   orientation: str = "portrait") -> list[Path]:
    """One PNG title card per look (<name>.png), drawn like a video's cover."""
    from PIL import Image

    from studio.render.reel import make_cover
    if orientation not in SIZES:
        raise ValueError(f"orientation must be {' or '.join(SIZES)}")
    names = list(names or LOOKS)
    for name in names:
        if name not in LOOKS:
            raise ValueError(f"unknown look {name!r}; available: {', '.join(LOOKS)}")
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    w, h = SIZES[orientation]
    paths = []
    with tempfile.TemporaryDirectory() as tmp:
        for name in names:
            jpg = make_cover({"title": SAMPLE_TITLE}, resolve({"width": w, "height": h}, name),
                             Path(tmp) / f"{name}.jpg")
            png = out_dir / f"{name}.png"
            with Image.open(jpg) as img:
                img.save(png, "PNG")
            paths.append(png)
    return paths
