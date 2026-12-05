"""Burned-in captions for videos the built-in renderer did not draw (a channel's own skill made them).

words.json -> an .ass subtitle file (2-4 word chunks timed to the voice, the spoken word in the
accent colour, the speaker's name above dialogue lines), then ffmpeg + libass burns it into the
video. libass lays out right-to-left text (Hebrew, Arabic) itself through fribidi, so words stay
in their spoken (logical) order here.
"""
from __future__ import annotations

import json
import logging
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

log = logging.getLogger(__name__)

NARRATOR = "narrator"
PUNCT_END = re.compile(r"[.,!?;:—…،؛؟׃-]$")   # incl. Arabic/Hebrew marks
MAX_WORDS, MAX_CHARS, PAUSE, HOLD = 4, 18, 0.35, 0.8
END_CARD_SECONDS = 2.5      # the channel's ending (studio/ending.py) on a card over the last seconds


def enabled(channel: dict[str, Any]) -> bool:
    """captions: true|false on the channel (or its format view); on unless switched off."""
    return channel.get("captions", True) is not False


@dataclass
class Chunk:
    words: list[str]
    starts: list[float]
    start: float
    end: float
    speaker: str = ""                    # "" for the narrator
    ends: list[float] = field(default_factory=list)


def _speaker(w: dict[str, Any]) -> str:
    sp = str(w.get("speaker") or "").strip()
    return "" if sp.casefold() == NARRATOR else sp


def chunks(words: list[dict[str, Any]]) -> list[Chunk]:
    """2-4 word chunks, broken on punctuation, pauses, speaker changes and length."""
    words = sorted((w for w in words if str(w.get("word") or "").strip()), key=lambda w: float(w["start"]))
    out: list[Chunk] = []
    cur: list[dict[str, Any]] = []

    def flush():
        if cur:
            out.append(Chunk(words=[str(w["word"]).strip() for w in cur],
                             starts=[float(w["start"]) for w in cur],
                             ends=[float(w["end"]) for w in cur],
                             start=float(cur[0]["start"]), end=float(cur[-1]["end"]),
                             speaker=_speaker(cur[0])))
            cur.clear()

    for i, w in enumerate(words):
        if cur and _speaker(w) != _speaker(cur[0]):
            flush()
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        text = str(w["word"]).strip()
        chars = sum(len(str(x["word"]).strip()) + 1 for x in cur)
        if (len(cur) >= MAX_WORDS or PUNCT_END.search(text)
                or (nxt is not None and float(nxt["start"]) - float(w["end"]) > PAUSE)
                or (nxt is not None and len(cur) >= 2 and chars + len(str(nxt["word"]).strip()) > MAX_CHARS)):
            flush()
    flush()
    for i, c in enumerate(out):        # hold a chunk briefly, never over the next one
        nxt_start = out[i + 1].start if i + 1 < len(out) else c.end + HOLD
        c.end = max(c.start + 0.05, min(nxt_start, c.end + HOLD))
    return out


# ---------- look and layout ----------

def _rgb(hex_colour: str) -> tuple[int, int, int]:
    h = str(hex_colour).strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    except (ValueError, IndexError):
        return 255, 255, 255


def _luma(rgb: tuple[int, int, int]) -> float:
    r, g, b = rgb
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def ass_colour(rgb: tuple[int, int, int], alpha: int = 0) -> str:
    """ASS colours are &HAABBGGRR (alpha 0 = opaque)."""
    r, g, b = rgb
    return f"&H{alpha:02X}{b:02X}{g:02X}{r:02X}"


def layout(width: int, height: int) -> dict[str, int]:
    """Where the captions go, in video pixels. 9:16: the bottom edge of the text sits at 1480/1920
    (above the Reels/Shorts/TikTok caption and button area), 120/1080 in from each side (clear of
    the like/comment column). 16:9 and square: a classic lower third, 9 % up from the bottom."""
    w, h = int(width), int(height)
    if h > w:
        sx, sy = w / 1080, h / 1920
        size = round(76 * sy)
        return {"size": size, "margin_v": round(440 * sy), "margin_l": round(120 * sx),
                "margin_r": round(120 * sx), "outline": max(2, round(6 * sy)), "bottom": round(1480 * sy)}
    size = round(h * 0.06)
    margin_v = round(h * 0.09)
    return {"size": size, "margin_v": margin_v, "margin_l": round(w * 0.1), "margin_r": round(w * 0.1),
            "outline": max(2, round(h * 0.004)), "bottom": h - margin_v}


def keep_clear_from(video: dict[str, Any]) -> int:
    """The y (px) from which a skill keeps the frame free for the captions: room for two caption
    rows and the speaker tag above the caption's bottom edge."""
    lay = layout(int(video.get("width") or 1080), int(video.get("height") or 1920))
    return max(0, lay["bottom"] - 3 * lay["size"])


def font_path(language: str | None = None, text: str = "") -> Path:
    """The renderer's font for the channel's language (fonts.font_for), or for the right-to-left
    script the words are written in when the channel sets no such language; else its default."""
    from studio.render import fonts
    for_lang = getattr(fonts, "font_for", None)
    detect = getattr(fonts, "detect_language", None)
    lang = language or ""
    if detect and not (getattr(fonts, "is_rtl", lambda _l: False)(lang)):
        lang = detect(text) or lang
    if callable(for_lang) and lang:
        try:
            return Path(for_lang(lang))
        except Exception as e:  # noqa: BLE001 - fall back to the default font
            log.warning("no caption font for %r (%s); using the default font", lang, e)
    return Path(fonts.find_font())


def font_family(path: Path) -> str:
    try:
        from PIL import ImageFont
        return ImageFont.truetype(str(path), 12).getname()[0] or path.stem
    except Exception:  # noqa: BLE001
        return path.stem.split("-")[0]


def _ts(t: float) -> str:
    cs = max(0, int(round(t * 100)))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", str(text).replace("\\", "/").replace("{", "(").replace("}", ")")).strip()


def build_ass(words: list[dict[str, Any]], video: dict[str, Any], font_name: str = "DejaVu Sans") -> str:
    """The whole .ass file for these word times on this channel's video (size and colours)."""
    w, h = int(video.get("width") or 1080), int(video.get("height") or 1920)
    lay = layout(w, h)
    text_rgb = _rgb(video.get("text") or "#FFFFFF")
    accent_rgb = _rgb(video.get("accent") or "#FACC15")
    palette = [_rgb(c) for c in (video.get("palette") or ["#0F172A"])]
    light_text = _luma(text_rgb) >= 128
    # outline: the darkest palette colour behind light text, the lightest behind dark text
    pick = min(palette, key=_luma) if light_text else max(palette, key=_luma)
    if abs(_luma(pick) - _luma(text_rgb)) < 90:
        pick = (0, 0, 0) if light_text else (255, 255, 255)
    accent = accent_rgb if abs(_luma(accent_rgb) - _luma(pick)) >= 60 else text_rgb
    tag_text = (17, 17, 17) if _luma(accent_rgb) >= 140 else (255, 255, 255)
    tag_size = max(10, round(lay["size"] * 0.58))
    tag_margin = lay["margin_v"] + round(lay["size"] * 1.45)
    # Encoding -1: libass takes each line's base direction from its text, so a right-to-left line
    # split into colour runs (the spoken word) still reads right to left (with 1 the runs go LTR)
    T, A, O = ass_colour(text_rgb), ass_colour(accent), ass_colour(pick)
    head = [
        "[Script Info]", "; made by reel-studio (studio/render/captions.py)", "ScriptType: v4.00+",
        f"PlayResX: {w}", f"PlayResY: {h}", "WrapStyle: 0", "ScaledBorderAndShadow: yes", "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold,"
        " Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow,"
        " Alignment, MarginL, MarginR, MarginV, Encoding",
        f"Style: Caption,{font_name},{lay['size']},{T},{A},{O},{ass_colour(pick, 0x60)},-1,0,0,0,100,100,0,0,"
        f"1,{lay['outline']},{max(1, lay['outline'] // 2)},2,{lay['margin_l']},{lay['margin_r']},{lay['margin_v']},-1",
        f"Style: Speaker,{font_name},{tag_size},{ass_colour(tag_text)},{ass_colour(tag_text)},"
        f"{ass_colour(accent_rgb)},{ass_colour(accent_rgb)},-1,0,0,0,100,100,0,0,"
        f"3,{max(4, round(tag_size * 0.28))},0,2,{lay['margin_l']},{lay['margin_r']},{tag_margin},-1",
        "", "[Events]", "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    events = []
    for c in chunks(words):
        up = [_clean(x).upper() for x in c.words]
        for k in range(len(up)):          # one event per spoken word: that word in the accent colour
            start = c.start if k == 0 else c.starts[k]
            end = c.starts[k + 1] if k + 1 < len(up) else c.end
            if end <= start:
                continue
            text = " ".join(f"{{\\c{A}}}{x}{{\\c{T}}}" if i == k else x for i, x in enumerate(up))
            events.append(f"Dialogue: 0,{_ts(start)},{_ts(end)},Caption,,0,0,0,,{text}")
        if c.speaker:
            events.append(f"Dialogue: 1,{_ts(c.start)},{_ts(c.end)},Speaker,,0,0,0,,{_clean(c.speaker).upper()}")
    card = str(video.get("end_card") or "").strip()
    if card:       # the channel's ending, boxed in the middle of the frame over the last seconds
        size = max(12, round(lay["size"] * 0.9))
        head.insert(head.index("[Events]") - 1,
                    f"Style: EndCard,{font_name},{size},{ass_colour(tag_text)},{ass_colour(tag_text)},"
                    f"{ass_colour(accent_rgb)},{ass_colour(accent_rgb)},-1,0,0,0,100,100,0,0,"
                    f"3,{max(6, round(size * 0.45))},0,5,{lay['margin_l']},{lay['margin_r']},0,-1")
        last = max((float(w.get("end") or 0) for w in words), default=0.0)
        start = max(0.0, last - END_CARD_SECONDS)
        text = "\\N".join(_clean(part) for part in card.splitlines() if part.strip())
        events.append(f"Dialogue: 2,{_ts(start)},{_ts(last + END_CARD_SECONDS)},EndCard,,0,0,0,,{text}")
    return "\n".join(head + events) + "\n"


# ---------- burning ----------

def _filter_path(p: Path | str) -> str:
    """A path inside an ffmpeg filter argument: escape \\ : ' , [ ]."""
    s = str(p)
    for ch in ("\\", ":", "'", ",", "[", "]", ";"):
        s = s.replace(ch, "\\" + ch)
    return s


def _audio_codec(video: Path) -> str:
    proc = subprocess.run(["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries",
                           "stream=codec_name", "-of", "default=nw=1:nk=1", str(video)],
                          capture_output=True, text=True, timeout=60)
    return proc.stdout.strip()


def burn(video_path: Path, words_path: Path, video: dict[str, Any], language: str | None = None,
         run: Callable[..., Any] | None = None, audio_codec: Callable[[Path], str] | None = None,
         timeout: float = 1800) -> Path:
    """Burn captions for words.json into video_path in place (H.264 + the audio as it is when it is
    AAC, else AAC). Returns the .ass file it wrote next to the video. Raises RuntimeError."""
    run = run or subprocess.run
    video_path, words_path = Path(video_path), Path(words_path)
    words = json.loads(words_path.read_text() or "[]")
    fpath = font_path(language, " ".join(str(w.get("word") or "") for w in words))
    ass = video_path.with_name("captions.ass")
    ass.write_text(build_ass(words, video, font_family(fpath)), encoding="utf-8")
    tmp = video_path.with_name(video_path.stem + ".captioned.mp4")
    audio = ["-c:a", "copy"] if (audio_codec or _audio_codec)(video_path) == "aac" \
        else ["-c:a", "aac", "-b:a", "192k"]
    vf = f"subtitles=filename={_filter_path(ass)}:fontsdir={_filter_path(fpath.parent)}:charenc=UTF-8"
    cmd = ["ffmpeg", "-v", "error", "-y", "-i", str(video_path), "-vf", vf,
           "-map", "0:v:0", "-map", "0:a:0?", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
           "-pix_fmt", "yuv420p", *audio, "-movflags", "+faststart", str(tmp)]
    proc = run(cmd, capture_output=True, text=True, timeout=timeout)
    if getattr(proc, "returncode", 1) != 0:
        tmp.unlink(missing_ok=True)
        raise RuntimeError(f"ffmpeg could not burn captions: {(getattr(proc, 'stderr', '') or '')[-400:]}")
    if tmp.is_file() and tmp.stat().st_size > 0:
        tmp.replace(video_path)
    return ass
