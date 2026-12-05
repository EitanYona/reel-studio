"""Draw a narrated vertical Reel with Pillow and encode it with ffmpeg.

Frames are drawn in Python and piped as raw RGB to ffmpeg (libx264). The narration and
a generated music bed are muxed in a second ffmpeg pass (see music.py).

Layout is designed at 1080x1920 and scaled for other sizes. Text stays inside the Reels
safe area: x 60-1020, y 250-1480.

Right-to-left languages (Hebrew, Arabic): the language comes from video["language"] or from the
letters of the script itself. Text is laid out by libraqm (bidi + shaping) with direction "rtl",
caption words run from right to left (the highlight follows the spoken word) and the progress
bar fills from the right. Left-to-right output is unchanged.
"""
from __future__ import annotations

import json
import logging
import math
import random
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from PIL import Image, ImageDraw

from studio.contracts import RenderResult, Script, Word

from . import music
from .fonts import detect_language, font, font_for, has_raqm, is_rtl, lang_code

log = logging.getLogger(__name__)

BASE_W, BASE_H = 1080, 1920
TRANSITION = 0.25      # seconds, push transition between scenes
POP = 0.4              # seconds, headline pop-in
END_CARD = 2.5         # seconds
TAIL = 0.5             # seconds of silence after the narration
PUNCT_END = re.compile(r"[.,!?;:—-]$")


# ---------- small helpers ----------

def _rgb(hex_colour: str) -> tuple[int, int, int]:
    h = hex_colour.lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _is_dark(rgb: tuple[int, int, int]) -> bool:
    """Dark text colour (a light look such as `paper`): captions and the progress bar flip to light."""
    r, g, b = rgb[:3]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b < 128


def _mix(a: tuple[int, int, int], b: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    return tuple(int(round(x + (y - x) * t)) for x, y in zip(a, b))  # type: ignore[return-value]


def _ease_out_back(x: float) -> float:
    c1 = 1.70158
    c3 = c1 + 1
    return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2


def _ease_in_out(x: float) -> float:
    return 0.5 - 0.5 * math.cos(math.pi * max(0.0, min(1.0, x)))


def _wrap(text: str, size: int, max_w: float, lay: "Layout | None" = None) -> list[str]:
    f = font(size, lay.font_path) if lay else font(size)
    tk = lay.tk if lay else {}
    lines: list[str] = []
    for para in (text.split("\n") if "\n" in text else [text]):   # an end card: line, then the address
        cur = ""
        for w in para.split():
            trial = f"{cur} {w}".strip()
            if not cur or f.getlength(trial, **tk) <= max_w:
                cur = trial
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
    return lines


def _fit(text: str, start_size: int, min_size: int, max_w: float, max_h: float,
         max_lines: int, leading: float = 1.12, lay: "Layout | None" = None) -> tuple[int, list[str]]:
    size = start_size
    tk = lay.tk if lay else {}
    while True:
        lines = _wrap(text, size, max_w, lay)
        f = font(size, lay.font_path) if lay else font(size)
        widest = max((f.getlength(l, **tk) for l in lines), default=0)
        height = len(lines) * size * leading
        if (len(lines) <= max_lines and widest <= max_w and height <= max_h) or size <= min_size:
            return size, lines
        size = max(min_size, int(size * 0.92))


def probe_duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", str(path)],
        check=True, capture_output=True, text=True,
    ).stdout
    return float(json.loads(out)["format"]["duration"])


# ---------- layout model ----------

@dataclass
class Shape:
    kind: str           # "circle" | "rect"
    x0: float
    y0: float
    r: float
    colour: tuple[int, int, int]
    amp: float
    period: float
    phase: float
    rise: float         # px per second upward drift


@dataclass
class Scene:
    start: float
    end: float
    bg: tuple[int, int, int]
    layer: Image.Image                  # RGBA headline layer
    layer_xy: tuple[int, int]           # top-left at full scale
    shapes: list[Shape] = field(default_factory=list)


@dataclass
class Chunk:
    words: list[str]
    starts: list[float]
    start: float
    end: float
    speaker: str = ""                   # who says it in a dialogue; "" for the narrator


NARRATOR = "narrator"


def _speaker(w: Word) -> str:
    sp = str(w.get("speaker") or "").strip()      # type: ignore[union-attr]
    return "" if sp.casefold() == NARRATOR else sp


def script_language(script: Script, video: dict[str, Any]) -> str:
    """The language to draw a script in: the letters of the script win (Hebrew text always gets a
    Hebrew font), then video["language"]."""
    lines = script.get("lines") or []
    text = " ".join([str(script.get("title") or ""), str(script.get("hook") or "")]
                    + [f"{l.get('screen', '')} {l.get('say', '')}" for l in lines])
    return detect_language(text) or lang_code(video.get("language"))


def _bidi(text: str) -> str:
    """Visual order without libraqm (python-bidi if installed); shaping of Arabic needs libraqm."""
    try:
        from bidi.algorithm import get_display  # type: ignore[import-not-found]
    except ImportError:
        return text[::-1]
    return get_display(text, base_dir="R")


class Layout:
    def __init__(self, w: int, h: int, video: dict[str, Any], language: str | None = None):
        self.w, self.h = w, h
        lang = lang_code(language if language is not None else video.get("language"))
        self.rtl = is_rtl(lang)
        # Left-to-right: the default font and no layout options, exactly as before.
        self.font_path = str(font_for(lang)) if self.rtl else None
        self.raqm = self.rtl and has_raqm()
        if self.rtl and not self.raqm:
            log.warning("Pillow has no libraqm: right-to-left text uses a plain reorder")
        self.tk: dict[str, Any] = {"direction": "rtl"} if self.raqm else {}
        self.s = min(w / BASE_W, h / BASE_H)
        sx, sy = w / BASE_W, h / BASE_H
        self.safe_l, self.safe_r = 60 * sx, 1020 * sx
        self.safe_t, self.safe_b = 250 * sy, 1480 * sy
        self.palette = [_rgb(c) for c in (video.get("palette") or ["#0F172A"])]
        self.accent = _rgb(video.get("accent", "#FACC15"))
        self.text = _rgb(video.get("text", "#FFFFFF"))
        self.headline_cy = 520 * sy        # centre of the headline block (upper third)
        self.headline_max_h = 520 * sy
        self.caption_cy = 1290 * sy        # centre of the caption pill (bottom third)

    def font(self, size: int):
        return font(size, self.font_path) if self.font_path else font(size)

    def vis(self, text: str) -> str:
        """Text as drawn: unchanged with libraqm (it does the bidi), reordered without it."""
        return _bidi(text) if self.rtl and not self.raqm else text


def _shapes(lay: Layout, bg: tuple[int, int, int], seed: int) -> list[Shape]:
    rnd = random.Random(seed * 7919 + 17)
    white = (255, 255, 255)
    out = []
    for i in range(7):
        r = rnd.uniform(90, 360) * lay.s
        tint = rnd.choice([0.06, 0.09, 0.12, 0.16])
        colour = _mix(bg, lay.accent, 0.18) if i == 0 else _mix(bg, white, tint)
        out.append(Shape(
            kind=rnd.choice(["circle", "circle", "rect"]),
            x0=rnd.uniform(-0.1, 1.1) * lay.w,
            y0=rnd.uniform(0, 1) * lay.h,
            r=r, colour=colour,
            amp=rnd.uniform(30, 110) * lay.s,
            period=rnd.uniform(4, 9),
            phase=rnd.uniform(0, math.tau),
            rise=rnd.uniform(25, 80) * lay.s,
        ))
    return out


def _headline_layer(lay: Layout, text: str, start_size: float, accent_bar: bool) -> tuple[Image.Image, tuple[int, int]]:
    max_w = (lay.safe_r - lay.safe_l) - 40 * lay.s
    size, lines = _fit(text, int(start_size * lay.s), int(44 * lay.s), max_w,
                       lay.headline_max_h, max_lines=4, lay=lay)
    f = lay.font(size)
    tk = lay.tk
    lead = size * 1.12
    widest = max((f.getlength(l, **tk) for l in lines), default=1)
    bar_h = int(14 * lay.s) if accent_bar else 0
    gap = int(34 * lay.s) if accent_bar else 0
    shadow = max(2, int(6 * lay.s))
    lw = int(widest + 2 * shadow + 4)
    lh = int(len(lines) * lead + gap + bar_h + 2 * shadow + 4)
    img = Image.new("RGBA", (lw, lh), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        cy = shadow + lead * (i + 0.5)
        line = lay.vis(line)
        d.text((lw / 2, cy + shadow), line, font=f, fill=(0, 0, 0, 90), anchor="mm", **tk)
        d.text((lw / 2, cy), line, font=f, fill=lay.text + (255,), anchor="mm", **tk)
    if accent_bar:
        bw = int(min(widest * 0.35, 220 * lay.s))
        y = int(shadow + len(lines) * lead + gap)
        d.rounded_rectangle(((lw - bw) // 2, y, (lw + bw) // 2, y + bar_h),
                            radius=bar_h // 2, fill=lay.accent + (255,))
    x = int(lay.w / 2 - lw / 2)
    y = int(lay.headline_cy - lh / 2)
    y = max(int(lay.safe_t), min(y, int(lay.safe_b - lh)))
    return img, (x, y)


# ---------- timing ----------

def scene_starts(lines: list[str], words: list[Word], duration: float) -> list[float]:
    """Start time of each line: the first word of the line, matched by word count.

    If the TTS word list has a different length than the script's word count
    (punctuation, numbers split differently), positions are scaled proportionally.
    Without word timings, lines are spread by their share of words.
    """
    counts = [max(1, len(l.split())) for l in lines]
    total = sum(counts)
    starts: list[float] = []
    cum = 0
    for c in counts:
        if words:
            idx = cum if total == len(words) else round(cum * len(words) / total)
            idx = min(max(idx, 0), len(words) - 1)
            starts.append(float(words[idx]["start"]))
        else:
            starts.append(duration * cum / total)
        cum += c
    starts[0] = 0.0
    for i in range(1, len(starts)):
        starts[i] = max(starts[i], starts[i - 1])
    return starts


def caption_chunks(words: list[Word], boundaries: list[float]) -> list[Chunk]:
    """Group words into 2-4 word chunks, breaking on punctuation, pauses and scene changes."""
    chunks: list[Chunk] = []
    cur: list[Word] = []

    def scene_of(t: float) -> int:
        return sum(1 for b in boundaries if b <= t + 1e-6)

    def flush():
        if cur:
            chunks.append(Chunk(
                words=[w["word"].strip() for w in cur],
                starts=[float(w["start"]) for w in cur],
                start=float(cur[0]["start"]),
                end=float(cur[-1]["end"]),
                speaker=_speaker(cur[0]),
            ))
            cur.clear()

    for i, w in enumerate(words):
        if not w["word"].strip():
            continue
        if cur and (scene_of(float(w["start"])) != scene_of(float(cur[0]["start"]))
                    or _speaker(w) != _speaker(cur[0])):
            flush()
        cur.append(w)
        nxt = words[i + 1] if i + 1 < len(words) else None
        pause = nxt is not None and float(nxt["start"]) - float(w["end"]) > 0.35
        punct = bool(PUNCT_END.search(w["word"].strip()))
        chars = sum(len(x["word"].strip()) + 1 for x in cur)
        too_long = nxt is not None and chars + len(nxt["word"].strip()) > 18 and len(cur) >= 2
        if len(cur) >= 4 or (len(cur) >= 3 and not (nxt and len(nxt["word"]) <= 3)) \
                or too_long or punct or pause:
            flush()
    flush()
    for i, c in enumerate(chunks):
        nxt_start = chunks[i + 1].start if i + 1 < len(chunks) else c.end + 0.8
        c.end = min(nxt_start, c.end + 0.8)
    return chunks


# ---------- drawing ----------

class Painter:
    def __init__(self, lay: Layout):
        self.lay = lay
        self._caption_cache: dict[tuple[int, int], tuple[Image.Image, Image.Image]] = {}
        self.cap_size = int(70 * lay.s)

    def background(self, img: Image.Image, scene: Scene, t: float, dx: int = 0) -> None:
        d = ImageDraw.Draw(img)
        d.rectangle((0, 0, self.lay.w, self.lay.h), fill=scene.bg)
        span = self.lay.h
        for sh in scene.shapes:
            x = sh.x0 + sh.amp * math.sin(math.tau * t / sh.period + sh.phase) + dx
            y = (sh.y0 - sh.rise * t) % (span + 2 * sh.r) - sh.r
            box = (x - sh.r, y - sh.r, x + sh.r, y + sh.r)
            if sh.kind == "circle":
                d.ellipse(box, fill=sh.colour)
            else:
                d.rounded_rectangle(box, radius=int(sh.r * 0.35), fill=sh.colour)

    def headline(self, img: Image.Image, scene: Scene, local_t: float, dx: int = 0) -> None:
        p = min(1.0, max(0.0, local_t / POP))
        layer = scene.layer
        x, y = scene.layer_xy
        if p < 1.0:
            sc = 0.55 + 0.45 * _ease_out_back(p)
            nw, nh = max(1, int(layer.width * sc)), max(1, int(layer.height * sc))
            small = layer.resize((nw, nh), Image.BILINEAR)
            if p < 0.4:  # fade in during the first part of the pop
                a = small.getchannel("A").point(lambda v, k=p / 0.4: int(v * k))
                small.putalpha(a)
            x += (layer.width - nw) // 2
            y += (layer.height - nh) // 2
            layer = small
        img.paste(layer, (x + dx, y), layer)

    def _tag_img(self, name: str) -> Image.Image:
        """Small name tag over a dialogue caption: accent pill, text dark or light to stay readable."""
        lay = self.lay
        f = lay.font(max(14, int(38 * lay.s)))
        tk = lay.tk
        label = lay.vis(name.upper())
        pad_x, pad_y = int(22 * lay.s), int(10 * lay.s)
        tw = f.getlength(label, **tk)
        asc, desc = f.getmetrics()
        w, h = int(tw + 2 * pad_x), int(asc + desc + 2 * pad_y)
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.rounded_rectangle((0, 0, w - 1, h - 1), radius=h // 2, fill=lay.accent + (255,))
        ink = (255, 255, 255) if _is_dark(lay.accent) else (12, 12, 16)
        d.text((w / 2, h / 2), label, font=f, fill=ink + (255,), anchor="mm", **tk)
        return img

    def _caption_img(self, ci: int, chunk: Chunk, active: int) -> tuple[Image.Image, Image.Image | None]:
        key = (ci, active)
        if key in self._caption_cache:
            return self._caption_cache[key]
        lay = self.lay
        words = [lay.vis(w.upper()) for w in chunk.words]
        tk = lay.tk
        pad_x, pad_y = int(38 * lay.s), int(24 * lay.s)
        max_w = (lay.safe_r - lay.safe_l) - 2 * pad_x
        size = self.cap_size
        while True:
            f = lay.font(size)
            space = f.getlength(" ")
            rows: list[list[int]] = [[]]
            row_w = 0.0
            for i, w in enumerate(words):
                wl = f.getlength(w, **tk)
                if rows[-1] and row_w + space + wl > max_w:
                    rows.append([])
                    row_w = 0.0
                row_w += (space if rows[-1] else 0) + wl
                rows[-1].append(i)
            widths = [sum(f.getlength(words[i], **tk) for i in r) + space * (len(r) - 1) for r in rows]
            fits = max(widths) <= max_w
            if (fits and (len(rows) == 1 or size <= self.cap_size * 0.78)) or size <= 30 * lay.s:
                break
            size = int(size * 0.9)
        lead = size * 1.2
        pw = int(max(widths) + 2 * pad_x)
        ph = int(len(rows) * lead + 2 * pad_y)
        img = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        box = (246, 246, 242, 230) if _is_dark(lay.text) else (12, 12, 16, 225)   # light looks: light box
        d.rounded_rectangle((0, 0, pw - 1, ph - 1), radius=int(min(ph / 2, 36 * lay.s)), fill=box)
        for ri, r in enumerate(rows):
            cy = pad_y + lead * (ri + 0.5)
            if lay.rtl:      # first word on the right, the next ones to its left
                x = (pw + widths[ri]) / 2
                for i in r:
                    colour = lay.accent if i == active else lay.text
                    d.text((x, cy), words[i], font=f, fill=colour + (255,), anchor="rm", **tk)
                    x -= f.getlength(words[i], **tk) + space
                continue
            x = (pw - widths[ri]) / 2
            for i in r:
                colour = lay.accent if i == active else lay.text
                d.text((x, cy), words[i], font=f, fill=colour + (255,), anchor="lm")
                x += f.getlength(words[i]) + space
        res = (img, self._tag_img(chunk.speaker) if chunk.speaker else None)
        self._caption_cache[key] = res
        return res

    def caption(self, img: Image.Image, chunks: list[Chunk], t: float, hint: list[int]) -> None:
        # hint[0] = index of the chunk to start searching from (time only moves forward)
        i = hint[0]
        while i < len(chunks) and chunks[i].end <= t:
            i += 1
        hint[0] = i
        if i >= len(chunks) or chunks[i].start > t:
            return
        c = chunks[i]
        active = 0
        for k, st in enumerate(c.starts):
            if st <= t:
                active = k
        cap, tag = self._caption_img(i, c, active)
        lay = self.lay
        rise = 1 - _ease_in_out((t - c.start) / 0.12)
        x = int(lay.w / 2 - cap.width / 2)
        y = int(lay.caption_cy - cap.height / 2 + rise * 24 * lay.s)
        y = max(int(lay.safe_t), min(y, int(lay.safe_b - cap.height)))
        img.paste(cap, (x, y), cap)
        if tag is not None:      # dialogue: who is talking, just above the caption (narrator: no tag)
            ty = max(int(lay.safe_t), y - tag.height - int(10 * lay.s))
            img.paste(tag, (int(lay.w / 2 - tag.width / 2), ty), tag)

    def progress(self, img: Image.Image, t: float, total: float) -> None:
        lay = self.lay
        d = ImageDraw.Draw(img)
        y = int(lay.safe_t - 30 * lay.s)
        h = max(2, int(8 * lay.s))
        x0, x1 = int(lay.safe_l), int(lay.safe_r)
        rim, track = ((40, 40, 48), (225, 225, 220)) if _is_dark(lay.text) else ((255, 255, 255), (40, 40, 48))
        d.rounded_rectangle((x0, y, x1, y + h), radius=h // 2, fill=rim)
        img_bg = (x0 + 2, y + 2, x1 - 2, y + h - 2) if h > 4 else None
        if img_bg:
            d.rounded_rectangle(img_bg, radius=max(1, h // 2 - 2), fill=track)
        if lay.rtl:          # right-to-left languages: the bar fills from the right
            xs = x1 - int((x1 - x0) * min(1.0, t / max(total, 0.01)))
            if xs < x1 - h:
                d.rounded_rectangle((xs, y, x1, y + h), radius=h // 2, fill=lay.accent)
            return
        xe = x0 + int((x1 - x0) * min(1.0, t / max(total, 0.01)))
        if xe > x0 + h:
            d.rounded_rectangle((x0, y, xe, y + h), radius=h // 2, fill=lay.accent)


# ---------- main entry ----------

def _build_scenes(lay: Layout, script: Script, words: list[Word], total: float,
                  narration: float, end_text: str = "") -> list[Scene]:
    """end_text: the channel's ending (studio/ending.py card_text) on the end card instead of the title."""
    lines = script.get("lines") or [{"say": script.get("hook", ""), "screen": script.get("title", "")}]
    starts = scene_starts([l.get("say", "") for l in lines], words, narration)
    end_card_at = max(0.0, total - END_CARD)
    scenes: list[Scene] = []
    for i, line in enumerate(lines):
        st = starts[i]
        if st >= end_card_at and i > 0:
            break
        bg = lay.palette[i % len(lay.palette)]
        layer, xy = _headline_layer(lay, line.get("screen", "") or " ", 150, accent_bar=True)
        scenes.append(Scene(start=st, end=0.0, bg=bg, layer=layer, layer_xy=xy,
                            shapes=_shapes(lay, bg, i)))
    # end card: the channel's ending when it shows on screen, else the title
    bg = lay.palette[0]
    layer, xy = _headline_layer(lay, end_text or script.get("title", "") or " ", 110 if end_text else 140,
                                accent_bar=True)
    scenes.append(Scene(start=end_card_at, end=total, bg=bg, layer=layer, layer_xy=xy,
                        shapes=_shapes(lay, bg, 99)))
    # drop scenes of zero length (two lines starting at the same word)
    scenes = [s for i, s in enumerate(scenes)
              if i == len(scenes) - 1 or scenes[i + 1].start - s.start > 0.05]
    for i, s in enumerate(scenes[:-1]):
        s.end = scenes[i + 1].start
    scenes[0].start = 0.0
    return scenes


def _frames(lay: Layout, scenes: list[Scene], chunks: list[Chunk], total: float, fps: int):
    painter = Painter(lay)
    n = int(round(total * fps))
    frame = Image.new("RGB", (lay.w, lay.h))
    incoming = Image.new("RGB", (lay.w, lay.h))
    si = 0
    hint = [0]
    for fi in range(n):
        t = fi / fps
        while si + 1 < len(scenes) and scenes[si + 1].start <= t:
            si += 1
        cur = scenes[si]
        lt = t - cur.start
        if si > 0 and lt < TRANSITION:
            prev = scenes[si - 1]
            p = _ease_in_out(lt / TRANSITION)
            off = int(round(lay.w * p))
            painter.background(frame, prev, t - prev.start, dx=-off)
            painter.headline(frame, prev, t - prev.start, dx=-off)
            painter.background(incoming, cur, lt)
            painter.headline(incoming, cur, lt)
            if off > 0:
                frame.paste(incoming.crop((0, 0, off, lay.h)), (lay.w - off, 0))
        else:
            painter.background(frame, cur, lt)
            painter.headline(frame, cur, lt)
        painter.progress(frame, t, total)
        painter.caption(frame, chunks, t, hint)
        yield frame.tobytes()


def _run(cmd: list[str], **kw) -> None:
    r = subprocess.run(cmd, capture_output=True, **kw)
    if r.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({r.returncode}): {r.stderr.decode(errors='replace')[-1500:]}")


def make_cover(script: Script, video: dict[str, Any], out_path: Path) -> Path:
    w, h = int(video.get("width", BASE_W)), int(video.get("height", BASE_H))
    lay = Layout(w, h, video, script_language(script, video))
    bg = lay.palette[0]
    layer, xy = _headline_layer(lay, script.get("title", "") or " ", 150, accent_bar=True)
    scene = Scene(start=0, end=1, bg=bg, layer=layer, layer_xy=(xy[0], int(lay.h / 2 - layer.height / 2)),
                  shapes=_shapes(lay, bg, 1234))
    img = Image.new("RGB", (w, h))
    p = Painter(lay)
    p.background(img, scene, 0.0)
    img.paste(layer, scene.layer_xy, layer)
    img.save(out_path, "JPEG", quality=90)
    return out_path


def render_reel(*, script: Script, audio: Path, words: list[Word], out_dir: Path,
                video: dict[str, Any]) -> RenderResult:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    if not shutil.which("ffmpeg"):
        raise RuntimeError("ffmpeg is not on PATH")
    w, h = int(video.get("width", BASE_W)), int(video.get("height", BASE_H))
    w, h = w - w % 2, h - h % 2
    fps = int(video.get("fps", 30))
    max_s = float(video.get("max_seconds", 60))

    narration = probe_duration(Path(audio))
    total = narration + TAIL
    if total > max_s:
        log.warning("narration is %.1fs, longer than max_seconds %.1fs; the video is cut", narration, max_s)
        total = max_s

    lay = Layout(w, h, video, script_language(script, video))
    words = sorted((dict(x) for x in words), key=lambda x: float(x["start"]))  # type: ignore[misc]
    words = [x for x in words if float(x["start"]) < total]
    scenes = _build_scenes(lay, script, words, total, narration,  # type: ignore[arg-type]
                           end_text=str(video.get("end_card") or "").strip())
    chunks = caption_chunks(words, [s.start for s in scenes[1:]])  # type: ignore[arg-type]
    if video.get("captions") is False:      # channel captions: false (studio/stages.py sets it)
        chunks = []

    silent = out_dir / "_video.mp4"
    enc = subprocess.Popen(
        ["ffmpeg", "-y", "-loglevel", "error",
         "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
         "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
         "-r", str(fps), str(silent)],
        stdin=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    assert enc.stdin is not None
    try:
        for buf in _frames(lay, scenes, chunks, total, fps):
            enc.stdin.write(buf)
    except BrokenPipeError:
        pass
    finally:
        enc.stdin.close()
        err = enc.stderr.read().decode(errors="replace") if enc.stderr else ""
        enc.wait()
    if enc.returncode != 0:
        raise RuntimeError(f"ffmpeg encode failed ({enc.returncode}): {err[-1500:]}")

    final = out_dir / "final.mp4"
    _run(["ffmpeg", "-y", "-loglevel", "error", "-i", str(silent), "-i", str(audio),
          "-filter_complex", music.mix_filter("1:a", total, "aout"),
          "-map", "0:v", "-map", "[aout]",
          "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", "48000",
          "-t", f"{total:.3f}", "-movflags", "+faststart", str(final)])
    silent.unlink(missing_ok=True)

    cover = make_cover(script, video, out_dir / "cover.jpg")
    return RenderResult(video=final, cover=cover)
