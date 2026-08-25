"""Shared rendering helpers for the synthetic test corpus.

The corpus exists because the spike needs *objective* recall measurement: every
visual state in these videos is known by construction, so "did we miss an
important visual state" is answerable by a script rather than by eyeballing.
See docs/EVALUATION.md for what synthetic ground truth does and does not prove.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field, asdict
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

WIDTH = 1280
HEIGHT = 720
FPS = 25

FONT_DIR = Path("/usr/share/fonts/truetype/liberation")
_FONT_CACHE: dict[tuple[str, int], ImageFont.FreeTypeFont] = {}


def font(name: str = "sans", size: int = 32, bold: bool = False) -> ImageFont.FreeTypeFont:
    face = {"sans": "LiberationSans", "mono": "LiberationMono", "serif": "LiberationSerif"}[name]
    style = "Bold" if bold else "Regular"
    key = (f"{face}-{style}", size)
    if key not in _FONT_CACHE:
        _FONT_CACHE[key] = ImageFont.truetype(str(FONT_DIR / f"{face}-{style}.ttf"), size)
    return _FONT_CACHE[key]


@dataclass
class GroundTruthState:
    """One distinct information-bearing visual state.

    A state may occur several times (a talking-head shot returns after each
    B-roll insert). Occurrences share a ``state_id`` so that recall counts
    *distinct information*, not screen time.
    """

    state_id: str
    label: str
    importance: str  # "high" = carries information; "low" = filler/background
    occurrences: list = field(default_factory=list)
    note: str = ""

    def add(self, start: float, end: float) -> None:
        self.occurrences.append([round(start, 3), round(end, 3)])


class GroundTruth:
    def __init__(self, video_id: str, description: str, category: str):
        self.video_id = video_id
        self.description = description
        self.category = category
        self.states: dict = {}

    def mark(self, state_id, start, end, label="", importance="high", note="") -> None:
        st = self.states.get(state_id)
        if st is None:
            st = GroundTruthState(state_id, label or state_id, importance, note=note)
            self.states[state_id] = st
        st.add(start, end)

    def to_dict(self, duration: float) -> dict:
        return {
            "video_id": self.video_id,
            "description": self.description,
            "category": self.category,
            "duration": round(duration, 3),
            "fps": FPS,
            "resolution": [WIDTH, HEIGHT],
            "states": [asdict(s) for s in self.states.values()],
        }


class VideoBuilder:
    """Pipes raw RGB frames into ffmpeg/x264.

    Real H.264 encoding matters: it introduces genuine macroblock noise, which
    is one of the main false-positive drivers a naive frame-diff detector trips
    on. Rendering to PNG stills would make the corpus unrealistically clean.
    """

    def __init__(self, out_path: Path, crf: int = 26, noise: int = 0, fps: int = FPS):
        self.out_path = out_path
        out_path.parent.mkdir(parents=True, exist_ok=True)
        cmd = [
            "ffmpeg", "-y", "-loglevel", "error",
            "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{WIDTH}x{HEIGHT}", "-r", str(fps), "-i", "-",
        ]
        if noise:
            cmd += ["-vf", f"noise=alls={noise}:allf=t+u"]
        cmd += [
            "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
            "-pix_fmt", "yuv420p", "-g", "50", "-movflags", "+faststart",
            str(out_path),
        ]
        self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
        self.n = 0

    def write(self, img: Image.Image) -> None:
        self.proc.stdin.write(img.tobytes())
        self.n += 1

    def close(self) -> None:
        self.proc.stdin.close()
        rc = self.proc.wait()
        if rc != 0:
            raise RuntimeError(f"ffmpeg failed with code {rc} for {self.out_path}")


# ---------------------------------------------------------------- drawing bits

DARK = (24, 26, 32)
LIGHT = (247, 247, 250)
INK = (28, 30, 36)
ACCENT = (37, 99, 235)
ACCENT2 = (219, 68, 55)
GREEN = (22, 140, 90)
AMBER = (200, 140, 20)
GREY = (128, 132, 140)


def blank(color=LIGHT) -> Image.Image:
    return Image.new("RGB", (WIDTH, HEIGHT), color)


def text(d, xy, s, f, fill=INK, anchor=None):
    d.text(xy, s, font=f, fill=fill, anchor=anchor)


def box(d, rect, fill=None, outline=INK, width=3, radius=10):
    d.rounded_rectangle(rect, radius=radius, fill=fill, outline=outline, width=width)


def arrow(d, p0, p1, fill=INK, width=4, head=14):
    import math

    d.line([p0, p1], fill=fill, width=width)
    ang = math.atan2(p1[1] - p0[1], p1[0] - p0[0])
    for s in (-0.4, 0.4):
        d.line(
            [p1, (p1[0] - head * math.cos(ang + s), p1[1] - head * math.sin(ang + s))],
            fill=fill,
            width=width,
        )


def bullet_list(d, x, y, items, f, fill=INK, gap=52, dot=ACCENT):
    for i, item in enumerate(items):
        yy = y + i * gap
        d.ellipse([x, yy + 14, x + 12, yy + 26], fill=dot)
        text(d, (x + 30, yy), item, f, fill=fill)


def bar_chart(d, rect, values, labels, title="", color=ACCENT):
    x0, y0, x1, y1 = rect
    if title:
        text(d, (x0, y0 - 46), title, font("sans", 30, bold=True))
    d.line([(x0, y1), (x1, y1)], fill=INK, width=3)
    d.line([(x0, y0), (x0, y1)], fill=INK, width=3)
    n = len(values)
    slot = (x1 - x0) / n
    top = max(values) * 1.15 if values else 1
    for i, (v, lab) in enumerate(zip(values, labels)):
        h = (v / top) * (y1 - y0)
        bx = x0 + i * slot + slot * 0.2
        bw = slot * 0.6
        d.rectangle([bx, y1 - h, bx + bw, y1], fill=color)
        text(d, (bx + bw / 2, y1 + 10), lab, font("sans", 22), anchor="ma")
        text(d, (bx + bw / 2, y1 - h - 30), str(v), font("sans", 22, bold=True), anchor="ma")


def line_chart(d, rect, series, title="", color=ACCENT2):
    x0, y0, x1, y1 = rect
    if title:
        text(d, (x0, y0 - 46), title, font("sans", 30, bold=True))
    d.line([(x0, y1), (x1, y1)], fill=INK, width=3)
    d.line([(x0, y0), (x0, y1)], fill=INK, width=3)
    top = max(series) * 1.15
    pts = [
        (x0 + i * (x1 - x0) / (len(series) - 1), y1 - (v / top) * (y1 - y0))
        for i, v in enumerate(series)
    ]
    d.line(pts, fill=color, width=4)
    for p in pts:
        d.ellipse([p[0] - 5, p[1] - 5, p[0] + 5, p[1] + 5], fill=color)
