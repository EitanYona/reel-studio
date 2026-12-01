"""Design spike: parametric flat characters drawn in code from YAML (not wired into the app).

    python spikes/characters/characters.py            # writes spikes/characters/out/*.png

Everything is drawn with Pillow at SS x resolution and downscaled, so edges are smooth.
A character is a skeleton (hips, shoulders, neck) plus parts drawn around it; a pose is a
set of limb angles; an expression is a set of face parameters. The same YAML always gives
the same drawing, so a cast stays consistent across every shot and episode for free.
"""
from __future__ import annotations

import math
import sys
from dataclasses import dataclass
from pathlib import Path

import yaml
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = Path(__file__).parent
SS = 3  # supersampling factor

# ---------- poses: (upper, lower) angles in degrees, 0 = straight down, +90 = screen right ----------
POSES: dict[str, dict] = {
    "stand":  {"arm_l": (-10, -5),   "arm_r": (10, 5),     "leg_l": (-3, 0),   "leg_r": (3, 0)},
    "wave":   {"arm_l": (-10, -5),   "arm_r": (135, 170),  "leg_l": (-3, 0),   "leg_r": (3, 0)},
    "point":  {"arm_l": (-10, -5),   "arm_r": (95, 88),    "leg_l": (-4, 0),   "leg_r": (6, 2)},
    "think":  {"arm_l": (-22, 60),   "arm_r": (5, 205),   "leg_l": (-3, 0),   "leg_r": (3, 0), "head": -6},
    "cheer":  {"arm_l": (-150, -170), "arm_r": (150, 170), "leg_l": (-10, -4), "leg_r": (10, 4)},
    "shrug":  {"arm_l": (-35, -115), "arm_r": (35, 115),   "leg_l": (-3, 0),   "leg_r": (3, 0), "head": 8},
    "walk":   {"arm_l": (20, 40),    "arm_r": (-25, -10),  "leg_l": (-22, -5), "leg_r": (20, 35), "lean": 4},
}

# ---------- expressions ----------
EXPRESSIONS: dict[str, dict] = {
    #            eye open, pupil (dx, dy), brow (angle, lift), mouth
    "neutral":   {"eye": 1.0, "look": (0, 0),     "brow": (0, 0),     "mouth": "flat"},
    "happy":     {"eye": 0.9, "look": (0, 0),     "brow": (-6, 0.2),  "mouth": "smile"},
    "excited":   {"eye": 1.15, "look": (0, 0),    "brow": (-10, 0.6), "mouth": "grin"},
    "surprised": {"eye": 1.3, "look": (0, 0),     "brow": (0, 1.0),   "mouth": "o"},
    "worried":   {"eye": 1.0, "look": (0, 0.2),   "brow": (16, 0.4),  "mouth": "wobble"},
    "thinking":  {"eye": 0.8, "look": (0.35, -0.4), "brow": (-8, 0.5), "mouth": "side"},
    "angry":     {"eye": 0.85, "look": (0, 0),    "brow": (-22, -0.3), "mouth": "frown"},
}


def rgb(h: str) -> tuple[int, int, int]:
    h = h.lstrip("#")
    return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))


def shade(c: tuple[int, int, int], k: float) -> tuple[int, int, int]:
    return tuple(max(0, min(255, int(v * k))) for v in c)


def vec(angle: float, length: float) -> tuple[float, float]:
    a = math.radians(angle)
    return math.sin(a) * length, math.cos(a) * length


@dataclass
class Pen:
    d: ImageDraw.ImageDraw
    ox: float   # screen x of the feet centre
    oy: float   # screen y of the ground
    u: float    # pixels per unit (character height = 1 unit * height factor)
    line: tuple[int, int, int]
    lw: float   # outline width in px

    def p(self, x: float, y: float) -> tuple[float, float]:
        return self.ox + x * self.u, self.oy - y * self.u

    def capsule(self, a, b, width, fill):
        (x0, y0), (x1, y1) = self.p(*a), self.p(*b)
        w = width * self.u
        for col, ww in ((self.line, w + 2 * self.lw), (fill, w)):
            self.d.line((x0, y0, x1, y1), fill=col, width=int(ww))
            for x, y in ((x0, y0), (x1, y1)):
                r = ww / 2
                self.d.ellipse((x - r, y - r, x + r, y + r), fill=col)

    def chain(self, pts, widths, fills):
        """Two-segment limb: all outlines first, then all fills, so joints have no seam."""
        sp = [self.p(*q) for q in pts]
        for k in (0, 1):
            for i in range(len(sp) - 1):
                w = widths[i] * self.u + (2 * self.lw if k == 0 else 0)
                col = self.line if k == 0 else fills[i]
                (x0, y0), (x1, y1) = sp[i], sp[i + 1]
                self.d.line((x0, y0, x1, y1), fill=col, width=int(w))
                for x, y in ((x0, y0), (x1, y1)):
                    self.d.ellipse((x - w / 2, y - w / 2, x + w / 2, y + w / 2), fill=col)

    def circle(self, c, r, fill, outline=True):
        x, y = self.p(*c)
        rr = r * self.u
        if outline:
            R = rr + self.lw
            self.d.ellipse((x - R, y - R, x + R, y + R), fill=self.line)
        self.d.ellipse((x - rr, y - rr, x + rr, y + rr), fill=fill)

    def ellipse(self, c, rx, ry, fill, outline=True):
        x, y = self.p(*c)
        ax, ay = rx * self.u, ry * self.u
        if outline:
            self.d.ellipse((x - ax - self.lw, y - ay - self.lw, x + ax + self.lw, y + ay + self.lw), fill=self.line)
        self.d.ellipse((x - ax, y - ay, x + ax, y + ay), fill=fill)

    def poly(self, pts, fill, outline=True):
        sp = [self.p(*q) for q in pts]
        self.d.polygon(sp, fill=fill, outline=self.line if outline else None,
                       width=int(self.lw * 2) if outline else 0)

    def stroke(self, pts, width_px, fill=None):
        sp = [self.p(*q) for q in pts]
        self.d.line(sp, fill=fill or self.line, width=int(width_px), joint="curve")
        for x, y in (sp[0], sp[-1]):
            r = width_px / 2
            self.d.ellipse((x - r, y - r, x + r, y + r), fill=fill or self.line)


def torso_points(cx, y_bot, y_top, w_top, w_bot, n=4.0, steps=72):
    """A superellipse whose half-width blends from w_bot (hips) to w_top (shoulders)."""
    cy, hh = (y_bot + y_top) / 2, (y_top - y_bot) / 2
    pts = []
    for i in range(steps):
        t = math.tau * i / steps
        u, v = math.cos(t), math.sin(t)
        px = math.copysign(abs(u) ** (2 / n), u)
        py = math.copysign(abs(v) ** (2 / n), v)
        hw = w_bot + (w_top - w_bot) * (py + 1) / 2
        pts.append((cx + px * hw, cy + py * hh))
    return pts


BODY = {  # shoulder half-width, hip half-width, torso squareness
    "bean":  (0.10, 0.125, 3.2),
    "block": (0.13, 0.12, 5.0),
    "pear":  (0.085, 0.15, 3.0),
    "round": (0.13, 0.13, 2.2),
    "slim":  (0.09, 0.085, 4.0),
}


def draw_character(img: Image.Image, spec: dict, pose: str, expr: str, x: float, ground: float,
                   height_px: float, style: dict, facing: int = 1) -> None:
    """Draw `spec` onto img with feet centred at (x, ground)."""
    tall = spec.get("height", 1.0)
    u = height_px * tall
    d = ImageDraw.Draw(img)
    pen = Pen(d, x, ground, u, rgb(style.get("outline", "#1d1d2b")), style.get("outline_px", 3) * SS)
    P = dict(POSES[pose])
    if facing < 0:  # mirror the pose
        P = {"arm_l": tuple(-a for a in P["arm_r"]), "arm_r": tuple(-a for a in P["arm_l"]),
             "leg_l": tuple(-a for a in P["leg_r"]), "leg_r": tuple(-a for a in P["leg_l"]),
             "head": -P.get("head", 0), "lean": -P.get("lean", 0)}
    E = EXPRESSIONS[expr]
    skin = rgb(spec["skin"])
    top = rgb(spec["outfit"]["top"])
    bottom = rgb(spec["outfit"]["bottom"])
    shoes = rgb(spec["outfit"].get("shoes", "#2b2b33"))
    sw, hw, sq = BODY[spec.get("body", "bean")]
    width = spec.get("width", 1.0)
    sw, hw = sw * width, hw * width
    head_r = 0.12 * spec.get("head", 1.0)
    limb = 0.072 * spec.get("limbs", 1.0)
    leg_len = 0.42 * spec.get("legs", 1.0)
    hip_y = leg_len + 0.02
    sh_y = hip_y + 0.30
    lean = P.get("lean", 0) / 100
    hip = (0.0, hip_y)
    shoulder_c = (lean, sh_y)

    def leg(side, angs):
        hx = hip[0] + side * hw * 0.5
        a = (hx, hip[1])
        dx, dy = vec(angs[0], leg_len / 2)
        knee = (a[0] + dx, a[1] - dy)
        dx, dy = vec(angs[1], leg_len / 2)
        foot = (knee[0] + dx, knee[1] - dy)
        pen.chain([a, knee, foot], [limb * 1.15, limb * 1.1], [bottom, bottom])
        pen.ellipse((foot[0] + facing * 0.025, foot[1] - 0.005), 0.05, 0.028, shoes)

    def arm(side, angs, sleeve_long):
        a = (shoulder_c[0] + side * (sw - limb * 0.3), shoulder_c[1] - 0.03)
        dx, dy = vec(angs[0], 0.16)
        elbow = (a[0] + dx, a[1] - dy)
        dx, dy = vec(angs[1], 0.15)
        hand = (elbow[0] + dx, elbow[1] - dy)
        pen.chain([a, elbow, hand], [limb, limb * 0.92], [top, top if sleeve_long else skin])
        pen.circle(hand, limb * 0.62, skin)
        return hand

    long_sleeves = spec["outfit"].get("sleeves", "long") == "long"
    # back limbs first
    leg(-1, P["leg_l"]); leg(1, P["leg_r"])
    back, front = ("arm_l", -1), ("arm_r", 1)
    if facing < 0:
        back, front = front, back
    arm(back[1], P[back[0]], long_sleeves)

    # torso
    tp = torso_points(lean / 2, hip_y - 0.05, sh_y + 0.02, sw, hw, sq)
    pen.poly(tp, top)
    acc = spec.get("accessories", [])
    if "tie" in acc:
        pen.poly([(lean - 0.018, sh_y - 0.01), (lean + 0.018, sh_y - 0.01), (lean + 0.026, sh_y - 0.16),
                  (lean, sh_y - 0.19), (lean - 0.026, sh_y - 0.16)], rgb(spec.get("accent", "#d64545")))
    if "belt" in acc:
        pen.poly([(-hw * 0.95, hip_y + 0.02), (hw * 0.95, hip_y + 0.02), (hw * 0.95, hip_y - 0.01),
                  (-hw * 0.95, hip_y - 0.01)], shade(bottom, 0.6), outline=False)
    if "satchel" in acc:
        pen.stroke([(lean - sw * 0.8, sh_y - 0.01), (hw * 0.7, hip_y + 0.05)], 0.018 * u * SS / SS,
                   fill=shade(rgb(spec.get("accent", "#a0522d")), 0.8))
        pen.poly([(hw * 0.45, hip_y + 0.08), (hw * 1.15, hip_y + 0.08), (hw * 1.15, hip_y - 0.01),
                  (hw * 0.45, hip_y - 0.01)], rgb(spec.get("accent", "#a0522d")))
    if "scarf" in acc:
        sc = rgb(spec.get("accent", "#e0a800"))
        pen.ellipse((lean, sh_y + 0.01), sw * 0.85, 0.035, sc)
        pen.poly([(lean + 0.02, sh_y), (lean + 0.06, sh_y), (lean + 0.07, sh_y - 0.12), (lean + 0.035, sh_y - 0.12)], sc)

    # head
    tilt = P.get("head", 0) / 100
    neck = (lean, sh_y + 0.02)
    hc = (neck[0] + tilt * 0.5, neck[1] + head_r * 0.95)
    hair = spec.get("hair", {})
    hcol = rgb(hair.get("colour", "#3b2a20"))
    style_h = hair.get("style", "short")
    if style_h == "long":
        pen.poly([(hc[0] - head_r * 1.08, hc[1] + head_r * 0.2), (hc[0] + head_r * 1.08, hc[1] + head_r * 0.2),
                  (hc[0] + head_r * 1.15, hc[1] - head_r * 1.5), (hc[0] - head_r * 1.15, hc[1] - head_r * 1.5)], hcol)
    if style_h == "bun":
        pen.circle((hc[0] - facing * head_r * 0.2, hc[1] + head_r * 1.15), head_r * 0.42, hcol)
    hx = head_r * spec.get("head_width", 1.0)
    pen.ellipse(hc, hx, head_r, skin)
    # hair cap
    if style_h in ("short", "long", "bun", "spiky", "curly"):
        cap = []
        for i in range(0, 37):
            t = math.pi * i / 36
            cap.append((hc[0] + math.cos(t) * hx * 1.04, hc[1] + math.sin(t) * head_r * 1.05))
        fringe = head_r * (0.5 if style_h != "spiky" else 0.42)
        cap += [(hc[0] - hx * 1.04, hc[1] + head_r * 0.15),
                (hc[0] - hx * 0.4, hc[1] + fringe), (hc[0] + hx * 0.2, hc[1] + fringe * 1.4),
                (hc[0] + hx * 1.04, hc[1] + head_r * 0.15)]
        pen.poly(cap, hcol)
        if style_h == "spiky":
            for k in (-0.6, -0.2, 0.2, 0.6):
                bx = hc[0] + k * hx
                pen.poly([(bx - 0.03, hc[1] + head_r * 0.85), (bx + 0.03, hc[1] + head_r * 0.85),
                          (bx + k * 0.03, hc[1] + head_r * 1.35)], hcol)
        if style_h == "curly":
            for k in range(7):
                t = math.pi * (k + 0.5) / 7
                pen.circle((hc[0] + math.cos(t) * hx, hc[1] + math.sin(t) * head_r * 1.02), head_r * 0.28, hcol)

    # face
    look_x = facing * 0.12 * head_r
    ey = hc[1] - head_r * 0.02
    eo = E["eye"]
    eye_style = spec.get("eyes", "oval")
    for s in (-1, 1):
        ex = hc[0] + look_x + s * hx * 0.38
        if eye_style == "dot":
            pen.ellipse((ex, ey), head_r * 0.09, head_r * 0.11 * eo, pen.line, outline=False)
        else:
            pen.ellipse((ex, ey), head_r * 0.17, head_r * 0.21 * eo, (255, 255, 255), outline=True)
            lx, ly = E["look"]
            pen.ellipse((ex + (lx + facing * 0.15) * head_r * 0.08, ey - ly * head_r * 0.08),
                        head_r * 0.09, head_r * 0.11 * min(eo, 1.1), pen.line, outline=False)
        # brows
        ang, lift = E["brow"]
        by = ey + head_r * (0.3 + 0.1 * lift) * max(eo, 0.9)
        half = head_r * 0.17
        dy = -math.tan(math.radians(ang)) * half * s
        pen.stroke([(ex - half, by - dy), (ex + half, by + dy)], head_r * u * 0.07,
                   fill=pen.line)
    # glasses
    if "glasses" in acc:
        for s in (-1, 1):
            ex = hc[0] + look_x + s * hx * 0.38
            gx, gy = pen.p(ex, ey)
            r = head_r * 0.27 * u
            d.ellipse((gx - r, gy - r, gx + r, gy + r), outline=pen.line, width=int(head_r * u * 0.07))
        a, b = pen.p(hc[0] + look_x - hx * 0.12, ey), pen.p(hc[0] + look_x + hx * 0.12, ey)
        d.line((a, b), fill=pen.line, width=int(head_r * u * 0.06))
    # cheeks
    if spec.get("blush", False):
        for s in (-1, 1):
            pen.ellipse((hc[0] + look_x + s * hx * 0.55, ey - head_r * 0.3), head_r * 0.13, head_r * 0.07,
                        shade(skin, 0.88), outline=False)
    # mouth
    mx, my = hc[0] + look_x, hc[1] - head_r * 0.45
    mw = head_r * 0.32
    lw = head_r * u * 0.07
    m = E["mouth"]
    if m == "flat":
        pen.stroke([(mx - mw * 0.6, my), (mx + mw * 0.6, my)], lw)
    elif m == "smile":
        pen.stroke([(mx - mw * 0.8 + i * mw * 0.8 / 6, my + 0.3 * mw * ((i / 6 - 1) ** 2 - 1)) for i in range(13)], lw)
    elif m == "frown":
        pen.stroke([(mx - mw * 0.7 + i * mw * 0.7 / 6, my - 0.25 * mw * ((i / 6 - 1) ** 2 - 1)) for i in range(13)], lw)
    elif m == "grin":
        pts = [(mx - mw, my + mw * 0.15)] + [(mx + mw * math.cos(t), my + mw * 0.15 + mw * 0.8 * math.sin(t))
                                             for t in [math.pi + k * math.pi / 12 for k in range(13)]]
        pen.poly(pts, (150, 40, 50))
    elif m == "o":
        pen.ellipse((mx, my - mw * 0.1), mw * 0.35, mw * 0.45, (150, 40, 50))
    elif m == "wobble":
        pen.stroke([(mx - mw * 0.7 + i * mw * 0.7 / 4, my + (0.06 if i % 2 else -0.06) * mw) for i in range(9)], lw)
    elif m == "side":
        pen.stroke([(mx - mw * 0.2, my), (mx + mw * 0.6, my + mw * 0.2)], lw)

    # hats
    hat = spec.get("hat")
    if hat:
        hcol2 = rgb(spec.get("hat_colour", spec.get("accent", "#444")))
        crown = hc[1] + head_r * 0.68
        if hat == "cap":
            pen.poly([(hc[0] + math.cos(t) * hx * 1.06, crown + math.sin(t) * head_r * 0.55)
                      for t in [math.pi * k / 24 for k in range(25)]], hcol2)
            pen.poly([(hc[0] + facing * hx * 0.3, crown + 0.005), (hc[0] + facing * hx * 1.55, crown - 0.01),
                      (hc[0] + facing * hx * 1.5, crown + 0.02), (hc[0] + facing * hx * 0.3, crown + 0.03)], shade(hcol2, 0.8))
        elif hat == "beanie":
            pen.poly([(hc[0] + math.cos(t) * hx * 1.07, crown - 0.01 + math.sin(t) * head_r * 0.7)
                      for t in [math.pi * k / 24 for k in range(25)]], hcol2)
            pen.circle((hc[0], crown + head_r * 0.72), head_r * 0.16, shade(hcol2, 1.15))
        elif hat == "top":
            pen.poly([(hc[0] - hx * 0.7, crown), (hc[0] + hx * 0.7, crown), (hc[0] + hx * 0.65, crown + head_r * 1.2),
                      (hc[0] - hx * 0.65, crown + head_r * 1.2)], hcol2)
            pen.ellipse((hc[0], crown), hx * 1.2, head_r * 0.12, hcol2)

    arm(front[1], P[front[0]], long_sleeves)


# ---------- scene: a code-drawn set with a label, at 1080x1920 ----------

def font(size: int):
    for p in ("/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        if Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def draw_set(img: Image.Image, set_spec: dict, style: dict) -> float:
    """Draw a simple parametric set; returns the ground y."""
    W, H = img.size
    d = ImageDraw.Draw(img)
    sky = [rgb(c) for c in set_spec["sky"]]
    for y in range(0, H, SS):
        t = y / H
        c = tuple(int(sky[0][i] + (sky[1][i] - sky[0][i]) * t) for i in range(3))
        d.rectangle((0, y, W, y + SS), fill=c)
    ground = H * set_spec.get("ground", 0.72)
    kind = set_spec["kind"]
    line = rgb(style.get("outline", "#1d1d2b"))
    if kind == "outdoor":
        sun = rgb(set_spec.get("sun", "#ffd166"))
        d.ellipse((W * 0.68, H * 0.12, W * 0.88, H * 0.12 + W * 0.2), fill=sun)
        for i, (hx, hh) in enumerate(((0.1, 0.2), (0.45, 0.14), (0.85, 0.24))):
            col = shade(rgb(set_spec["hills"]), 1 - 0.08 * i)
            d.ellipse((W * (hx - 0.45), ground - H * hh, W * (hx + 0.45), ground + H * hh), fill=col)
        d.rectangle((0, ground, W, H), fill=rgb(set_spec["floor"]))
        # a tree prop
        tx = W * 0.12
        d.rectangle((tx - 22 * SS, ground - 330 * SS, tx + 22 * SS, ground), fill=(110, 76, 52), outline=line, width=3 * SS)
        for dx, dy, r in ((0, -400, 140), (-90, -320, 110), (90, -320, 110)):
            d.ellipse((tx + dx * SS - r * SS, ground + dy * SS - r * SS, tx + dx * SS + r * SS, ground + dy * SS + r * SS),
                      fill=rgb(set_spec.get("foliage", "#3a9d5d")), outline=line, width=3 * SS)
    elif kind == "room":
        d.rectangle((0, ground, W, H), fill=rgb(set_spec["floor"]))
        d.line((0, ground, W, ground), fill=shade(rgb(set_spec["floor"]), 0.7), width=6 * SS)
        # window
        wx0, wy0, wx1, wy1 = W * 0.58, H * 0.2, W * 0.9, H * 0.42
        d.rectangle((wx0, wy0, wx1, wy1), fill=rgb(set_spec.get("window", "#bde0fe")), outline=line, width=5 * SS)
        d.line(((wx0 + wx1) / 2, wy0, (wx0 + wx1) / 2, wy1), fill=line, width=5 * SS)
        d.line((wx0, (wy0 + wy1) / 2, wx1, (wy0 + wy1) / 2), fill=line, width=5 * SS)
        # a desk prop with a lamp
        dx0, dx1, dy = W * 0.05, W * 0.38, ground - 260 * SS
        d.rectangle((dx0, dy, dx1, dy + 26 * SS), fill=rgb(set_spec.get("wood", "#b07d4f")), outline=line, width=4 * SS)
        for lx in (dx0 + 20 * SS, dx1 - 40 * SS):
            d.rectangle((lx, dy + 26 * SS, lx + 20 * SS, ground), fill=shade(rgb(set_spec.get("wood", "#b07d4f")), 0.8), outline=line, width=3 * SS)
        lx = dx0 + 120 * SS
        d.polygon([(lx - 60 * SS, dy - 140 * SS), (lx + 60 * SS, dy - 140 * SS), (lx + 30 * SS, dy - 210 * SS), (lx - 30 * SS, dy - 210 * SS)],
                  fill=rgb(set_spec.get("accent", "#ef8354")), outline=line, width=3 * SS)
        d.line((lx, dy - 140 * SS, lx, dy), fill=line, width=6 * SS)
    return ground


def label(img: Image.Image, text: str, style: dict) -> None:
    W, H = img.size
    d = ImageDraw.Draw(img)
    f = font(64 * SS)
    tw = d.textlength(text, font=f)
    pad = 34 * SS
    x0, y0 = (W - tw) / 2 - pad, H * 0.80
    box = (x0, y0, x0 + tw + 2 * pad, y0 + 64 * SS + 2 * pad * 0.8)
    d.rounded_rectangle(box, radius=24 * SS, fill=rgb(style.get("label_bg", "#ffffff")),
                        outline=rgb(style.get("outline", "#1d1d2b")), width=5 * SS)
    d.text((x0 + pad, y0 + pad * 0.6), text, font=f, fill=rgb(style.get("label_text", "#1d1d2b")))


def frame(cast: dict, set_spec: dict, placements: list[tuple], caption: str, style: dict) -> Image.Image:
    W, H = 1080 * SS, 1920 * SS
    img = Image.new("RGB", (W, H))
    ground = draw_set(img, set_spec, style)
    for name, pose, expr, xfrac, facing in placements:
        # soft shadow
        sh = Image.new("L", (W, H), 0)
        ImageDraw.Draw(sh).ellipse((W * xfrac - 130 * SS, ground - 18 * SS, W * xfrac + 130 * SS, ground + 18 * SS), fill=90)
        img.paste((0, 0, 0), mask=sh.filter(ImageFilter.GaussianBlur(10 * SS)))
        draw_character(img, cast[name], pose, expr, W * xfrac, ground, 760 * SS, style, facing)
    label(img, caption, style)
    return img.resize((1080, 1920), Image.LANCZOS)


def contact_sheet(cast: dict, style: dict, out: Path) -> None:
    poses = list(POSES)
    exprs = list(EXPRESSIONS)
    cell_w, cell_h = 260, 380
    names = list(cast)
    rows = len(names) * 2
    cols = max(len(poses), len(exprs))
    sheet = Image.new("RGB", (cols * cell_w, rows * cell_h + 60), (245, 243, 238))
    d = ImageDraw.Draw(sheet)
    d.text((16, 14), "Parametric cast spike: row 1 per character = poses (happy), row 2 = expressions (stand)",
           font=font(28), fill=(40, 40, 50))
    for ci, name in enumerate(names):
        for kind, items in (("pose", poses), ("expr", exprs)):
            r = ci * 2 + (kind == "expr")
            for k, it in enumerate(items):
                cell = Image.new("RGB", (cell_w * SS, cell_h * SS), (245, 243, 238) if r % 2 == 0 else (236, 240, 245))
                pose, expr = (it, "happy") if kind == "pose" else ("stand", it)
                draw_character(cell, cast[name], pose, expr, cell_w * SS / 2, cell_h * SS * 0.88,
                               cell_h * SS * 0.62, style)
                cell = cell.resize((cell_w, cell_h), Image.LANCZOS)
                ImageDraw.Draw(cell).text((8, cell_h - 30), f"{name}: {it}", font=font(20), fill=(60, 60, 70))
                sheet.paste(cell, (k * cell_w, 60 + r * cell_h))
    sheet.save(out)


def close_up(cast: dict, style: dict, out: Path) -> None:
    exprs = list(EXPRESSIONS)
    cell = 300
    names = list(cast)
    sheet = Image.new("RGB", (cell * len(exprs), cell * len(names)), (250, 248, 244))
    for r, name in enumerate(names):
        for c, e in enumerate(exprs):
            big = Image.new("RGB", (cell * SS, cell * SS), (250, 248, 244))
            # draw a tall character so the head fills the cell
            draw_character(big, cast[name], "stand", e, cell * SS / 2, cell * SS * 2.2, cell * SS * 1.9, style)
            sheet.paste(big.resize((cell, cell), Image.LANCZOS), (c * cell, r * cell))
    sheet.save(out)


def main() -> int:
    cast = yaml.safe_load((HERE / "cast.yaml").read_text())["cast"]
    style = yaml.safe_load((HERE / "cast.yaml").read_text())["style"]
    sets = yaml.safe_load((HERE / "cast.yaml").read_text())["sets"]
    out = HERE / "out"
    out.mkdir(exist_ok=True)
    contact_sheet(cast, style, out / "contact_sheet.png")
    close_up(cast, style, out / "faces.png")
    names = list(cast)
    frame(cast, sets["park"], [(names[0], "wave", "excited", 0.36, 1), (names[1], "think", "thinking", 0.7, -1)],
          "WHY IS THE SKY BLUE?", style).save(out / "shot_park.png")
    frame(cast, sets["study"], [(names[2], "point", "happy", 0.62, -1)],
          "LIGHT SCATTERS", style).save(out / "shot_study.png")
    frame(cast, sets["park"], [(names[1], "shrug", "worried", 0.3, 1), (names[2], "cheer", "excited", 0.72, -1)],
          "SO WHO WAS RIGHT?", style).save(out / "shot_park2.png")
    import time
    t0 = time.perf_counter()
    for _ in range(5):
        spr = Image.new("RGBA", (500 * SS, 900 * SS), (0, 0, 0, 0))
        draw_character(spr, cast[names[0]], "wave", "happy", 250 * SS, 880 * SS, 760 * SS, style)
        spr.resize((500, 900), Image.LANCZOS)
    print(f"one 760px-tall sprite at SS={SS}: {(time.perf_counter() - t0) / 5 * 1000:.0f} ms")
    print("wrote", *sorted(p.name for p in out.glob("*.png")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
