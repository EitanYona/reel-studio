"""Built-in looks: colours for a channel by name."""
from pathlib import Path

import pytest
from PIL import Image

from studio import looks


def luminance(hex_colour):
    h = hex_colour.lstrip("#")
    r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def test_five_looks_with_readable_text():
    assert list(looks.LOOKS) == ["midnight", "ocean", "ember", "forest", "paper"]
    for name, look in looks.LOOKS.items():
        assert len(look["palette"]) == 5 and look["accent"] and look["description"], name
        gap = min(abs(luminance(look["text"]) - luminance(c)) for c in look["palette"])
        assert gap > 120, f"{name}: text too close to a background"
    assert luminance(looks.LOOKS["paper"]["text"]) < 80          # light look, dark text


def test_resolve_fills_only_what_is_unset():
    assert looks.resolve({"width": 1}, None) == {"width": 1}
    video = looks.resolve({"width": 1, "accent": "#123456"}, "ember")
    assert video["accent"] == "#123456" and video["palette"] == looks.LOOKS["ember"]["palette"]
    assert video["text"] == looks.LOOKS["ember"]["text"]
    video["palette"].append("#000000")
    assert len(looks.LOOKS["ember"]["palette"]) == 5             # the table is not shared
    with pytest.raises(ValueError, match="unknown look"):
        looks.resolve({}, "neon")


def test_render_samples(tmp_path):
    paths = looks.render_samples(tmp_path)
    assert [p.name for p in paths] == [f"{n}.png" for n in looks.LOOKS]
    with Image.open(paths[0]) as img:
        assert img.size == (1080, 1920) and img.format == "PNG"
    (wide,) = looks.render_samples(tmp_path / "wide", ["paper"], orientation="landscape")
    with Image.open(wide) as img:
        assert img.size == (1920, 1080)
        assert luminance("#%02x%02x%02x" % img.getpixel((5, 5))[:3]) > 200      # light background
    with pytest.raises(ValueError):
        looks.render_samples(Path(tmp_path), ["neon"])
