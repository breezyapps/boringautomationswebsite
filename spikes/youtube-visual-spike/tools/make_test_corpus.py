#!/usr/bin/env python3
"""Render the synthetic test corpus with exact, machine-known ground truth.

Five videos spanning the content categories in the spike brief:

  A talking_head       mostly a speaker, occasional B-roll inserts
  B slide_deck         slides, charts, diagrams, some crossfades, bullet builds
  C software_tutorial  one long screen recording, few cuts, many UI state changes
  D progressive_diagram diagram built up incrementally + whiteboard write/erase
  E fast_cuts          rapid edits, zooms, B-roll, text cards

Every video carries deliberate false-positive bait (webcam grain and jitter,
a blinking text caret, a moving mouse cursor, real H.264 compression noise)
so the corpus tests precision as well as recall.

Usage:  python tools/make_test_corpus.py [--out DIR] [--only A,B,C]
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

sys.path.insert(0, str(Path(__file__).resolve().parent))
from corpus_common import (  # noqa: E402
    ACCENT, ACCENT2, AMBER, DARK, GREEN, GREY, INK, LIGHT,
    FPS, HEIGHT, WIDTH,
    GroundTruth, VideoBuilder,
    arrow, bar_chart, blank, box, bullet_list, font, line_chart, text,
)

RNG = random.Random(20260825)


# =============================================================== A talking head

def build_talking_head(out: Path) -> dict:
    """Speaker with periodic B-roll inserts.

    The point of this test: the speaker is in near-constant small motion, so a
    naive frame-differ produces endless near-identical portraits. A good
    detector returns ~1 frame for the speaker and 1 for each insert.
    """
    gt = GroundTruth("A_talking_head", "Talking head with B-roll inserts", "talking_head")
    duration = 210.0

    def speaker_base() -> Image.Image:
        img = Image.new("RGB", (WIDTH, HEIGHT), (38, 42, 54))
        d = ImageDraw.Draw(img)
        # soft studio backdrop
        for i in range(HEIGHT // 4):
            v = 38 + int(26 * (i / (HEIGHT / 4)))
            d.rectangle([0, i * 4, WIDTH, i * 4 + 4], fill=(v, v + 4, v + 14))
        d.ellipse([WIDTH - 420, -160, WIDTH + 80, 340], fill=(58, 70, 96))
        d.rectangle([70, 470, 300, HEIGHT], fill=(52, 58, 74))   # bookshelf blob
        for r in range(3):
            d.rectangle([84, 490 + r * 74, 286, 496 + r * 74], fill=(84, 92, 112))
        return img.filter(ImageFilter.GaussianBlur(2.2))

    base = speaker_base()

    def speaker_frame(t: float) -> Image.Image:
        img = base.copy()
        d = ImageDraw.Draw(img)
        bob = math.sin(t * 1.7) * 5
        sway = math.sin(t * 0.9) * 7
        cx = WIDTH * 0.5 + sway
        cy = 300 + bob
        d.ellipse([cx - 230, cy + 150, cx + 230, HEIGHT + 120], fill=(46, 78, 120))  # torso
        d.ellipse([cx - 92, cy - 118, cx + 92, cy + 96], fill=(206, 168, 140))       # head
        d.ellipse([cx - 100, cy - 150, cx + 100, cy - 40], fill=(58, 44, 36))        # hair
        d.ellipse([cx - 46, cy - 34, cx - 20, cy - 14], fill=INK)
        d.ellipse([cx + 20, cy - 34, cx + 46, cy - 14], fill=INK)
        mouth = 5 + 11 * abs(math.sin(t * 6.1))  # talking
        d.ellipse([cx - 26, cy + 34 - mouth / 2, cx + 26, cy + 34 + mouth / 2], fill=(120, 62, 58))
        d.rectangle([60, 590, 560, 664], fill=(20, 22, 30))
        text(d, (82, 602), "Dr. Anna Petrova", font("sans", 30, bold=True), fill=LIGHT)
        text(d, (82, 636), "Head of Platform Engineering", font("sans", 20), fill=(190, 194, 205))
        return img

    def make_chart_insert() -> Image.Image:
        img = blank()
        d = ImageDraw.Draw(img)
        text(d, (80, 60), "Incident volume after rollout", font("sans", 44, bold=True))
        bar_chart(d, (140, 200, 1120, 580), [148, 131, 96, 54, 31, 22],
                  ["Jan", "Feb", "Mar", "Apr", "May", "Jun"], color=ACCENT)
        text(d, (140, 630), "Source: internal incident tracker, 2025-2026", font("sans", 22), fill=GREY)
        return img

    def make_quote_insert() -> Image.Image:
        img = blank((28, 32, 44))
        d = ImageDraw.Draw(img)
        text(d, (110, 190), "“We cut mean time to", font("serif", 58, bold=True), fill=LIGHT)
        text(d, (110, 262), "recovery from 4h to 26min", font("serif", 58, bold=True), fill=LIGHT)
        text(d, (110, 334), "without adding headcount.”", font("serif", 58, bold=True), fill=LIGHT)
        text(d, (110, 448), "— Platform retro, Q2", font("sans", 30), fill=(160, 190, 240))
        return img

    def make_dashboard_insert() -> Image.Image:
        img = blank((246, 247, 250))
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, WIDTH, 76], fill=(30, 34, 46))
        text(d, (32, 24), "observability › service health", font("sans", 26, bold=True), fill=LIGHT)
        cards = [("p99 latency", "312 ms", GREEN), ("error rate", "0.24 %", GREEN),
                 ("saturation", "71 %", AMBER), ("open incidents", "2", ACCENT2)]
        for i, (lab, val, col) in enumerate(cards):
            x = 44 + i * 300
            box(d, [x, 120, x + 260, 260], fill=(255, 255, 255), outline=(220, 222, 228), width=2)
            text(d, (x + 22, 142), lab, font("sans", 22), fill=GREY)
            text(d, (x + 22, 178), val, font("sans", 46, bold=True), fill=col)
        line_chart(d, (100, 340, 1180, 620), [42, 55, 48, 71, 66, 90, 78, 61, 54, 40, 36, 33],
                   title="Requests per second (last 12h)", color=ACCENT)
        return img

    def make_diagram_insert() -> Image.Image:
        img = blank()
        d = ImageDraw.Draw(img)
        text(d, (80, 54), "Where the automation sits", font("sans", 42, bold=True))
        box(d, [120, 210, 400, 350], fill=(226, 236, 255), outline=ACCENT, width=4)
        text(d, (260, 262), "Event bus", font("sans", 30, bold=True), anchor="ma")
        box(d, [500, 210, 780, 350], fill=(226, 245, 233), outline=GREEN, width=4)
        text(d, (640, 246), "Rules", font("sans", 30, bold=True), anchor="ma")
        text(d, (640, 286), "engine", font("sans", 30, bold=True), anchor="ma")
        box(d, [880, 210, 1160, 350], fill=(255, 235, 232), outline=ACCENT2, width=4)
        text(d, (1020, 262), "Actions", font("sans", 30, bold=True), anchor="ma")
        arrow(d, (400, 280), (500, 280))
        arrow(d, (780, 280), (880, 280))
        box(d, [500, 460, 780, 590], fill=(250, 244, 224), outline=AMBER, width=4)
        text(d, (640, 505), "Audit log", font("sans", 30, bold=True), anchor="ma")
        arrow(d, (640, 350), (640, 460))
        return img

    inserts = {
        "A_chart": (make_chart_insert(), 46.0, 58.0, "Incident volume bar chart"),
        "A_quote": (make_quote_insert(), 88.0, 98.0, "Pull quote card"),
        "A_dashboard": (make_dashboard_insert(), 128.0, 142.0, "Observability dashboard"),
        "A_diagram": (make_diagram_insert(), 172.0, 186.0, "Architecture diagram"),
    }

    def title_card() -> Image.Image:
        img = blank((18, 22, 34))
        d = ImageDraw.Draw(img)
        text(d, (WIDTH / 2, 280), "Cutting incident load", font("sans", 68, bold=True), fill=LIGHT, anchor="ma")
        text(d, (WIDTH / 2, 366), "with boring automation", font("sans", 68, bold=True), fill=ACCENT, anchor="ma")
        text(d, (WIDTH / 2, 470), "A field report", font("sans", 30), fill=(150, 156, 172), anchor="ma")
        return img

    def end_card() -> Image.Image:
        img = blank((18, 22, 34))
        d = ImageDraw.Draw(img)
        text(d, (WIDTH / 2, 300), "Takeaways", font("sans", 54, bold=True), fill=LIGHT, anchor="ma")
        bullet_list(d, 380, 380, ["Automate the boring 80%", "Measure MTTR, not tickets",
                                  "Keep humans on the exceptions"], font("sans", 30), fill=LIGHT)
        return img

    title, end = title_card(), end_card()

    gt.mark("A_title", 0.0, 6.0, "Opening title card", "high")
    gt.mark("A_end", 196.0, duration, "Closing takeaways card", "high")
    for sid, (_img, s, e, lab) in inserts.items():
        gt.mark(sid, s, e, lab, "high")
    # the speaker shot recurs; one covering frame is enough for the whole group
    for s, e in [(6.0, 46.0), (58.0, 88.0), (98.0, 128.0), (142.0, 172.0), (186.0, 196.0)]:
        gt.mark("A_speaker", s, e, "Presenter to camera", "low",
                note="recurs 5x; one candidate covering any occurrence is sufficient")

    vb = VideoBuilder(out, crf=25, noise=7)   # webcam-ish grain
    n = int(duration * FPS)
    for i in range(n):
        t = i / FPS
        if t < 6.0:
            img = title
        elif t >= 196.0:
            img = end
        else:
            img = None
            for _sid, (ins, s, e, _l) in inserts.items():
                if s <= t < e:
                    img = ins
                    break
            if img is None:
                img = speaker_frame(t)
        vb.write(img)
    vb.close()
    return gt.to_dict(duration)


# ================================================================ B slide deck

def build_slide_deck(out: Path) -> dict:
    """Slides with charts, diagrams, bullet builds and a few crossfades."""
    gt = GroundTruth("B_slide_deck", "Conference-style slide deck", "slide_deck")

    def shell(title_str: str, kicker: str = "") -> tuple[Image.Image, ImageDraw.ImageDraw]:
        img = blank()
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, WIDTH, 12], fill=ACCENT)
        text(d, (80, 62), title_str, font("sans", 46, bold=True))
        if kicker:
            text(d, (80, 126), kicker, font("sans", 26), fill=GREY)
        text(d, (WIDTH - 80, HEIGHT - 52), "boringautomations.io", font("sans", 20), fill=GREY, anchor="ra")
        return img, d

    slides: list[tuple[str, str, Image.Image, float]] = []  # (state_id, label, image, seconds)

    img, d = shell("Reliable automation for messy work")
    text(d, (80, 300), "Part 2: measuring what matters", font("sans", 34), fill=GREY)
    slides.append(("B01", "Title slide", img, 11))

    img, d = shell("Agenda")
    bullet_list(d, 110, 220, ["Where automation actually fails", "Four metrics worth tracking",
                              "A worked example", "What to do on Monday"], font("sans", 34))
    slides.append(("B02", "Agenda slide", img, 13))

    # --- a bullet build: three separately-informative states on "one slide"
    build_items = ["Silent failures beat loud ones", "Retries hide root causes",
                   "Nobody owns the happy path", "Dashboards rot faster than code"]
    for k in range(1, 5):
        img, d = shell("Where automation actually fails", "the four patterns we keep seeing")
        bullet_list(d, 110, 240, build_items[:k], font("sans", 34))
        slides.append((f"B03_build{k}", f"Failure patterns, {k} of 4 bullets revealed", img, 9))

    img, d = shell("Failure share by category")
    bar_chart(d, (150, 230, 1130, 570), [41, 27, 18, 9, 5],
              ["Silent", "Retry", "Ownership", "Drift", "Other"], color=ACCENT2)
    slides.append(("B04", "Failure share bar chart", img, 15))

    img, d = shell("Cost of a silent failure over time")
    line_chart(d, (150, 230, 1130, 560), [3, 5, 9, 16, 28, 47, 73, 96], color=ACCENT2)
    text(d, (150, 600), "Detection delay (hours) vs remediation cost (relative)", font("sans", 24), fill=GREY)
    slides.append(("B05", "Cost-over-time line chart", img, 14))

    img, d = shell("The four metrics")
    cols = [("Coverage", "% of runs\nwith assertions", ACCENT),
            ("Signal", "alerts that\nled to action", GREEN),
            ("Latency", "detect → fix\nelapsed", AMBER),
            ("Toil", "human minutes\nper 100 runs", ACCENT2)]
    for i, (h, sub, col) in enumerate(cols):
        x = 80 + i * 292
        box(d, [x, 230, x + 250, 470], fill=(252, 252, 254), outline=col, width=4)
        text(d, (x + 125, 262), h, font("sans", 32, bold=True), fill=col, anchor="ma")
        for j, ln in enumerate(sub.split("\n")):
            text(d, (x + 125, 330 + j * 34), ln, font("sans", 22), anchor="ma")
    slides.append(("B06", "Four metrics cards", img, 16))

    img, d = shell("Worked example: invoice ingestion")
    box(d, [90, 230, 330, 350], fill=(226, 236, 255), outline=ACCENT, width=4)
    text(d, (210, 276), "Inbox", font("sans", 28, bold=True), anchor="ma")
    box(d, [430, 230, 670, 350], fill=(226, 236, 255), outline=ACCENT, width=4)
    text(d, (550, 276), "Extract", font("sans", 28, bold=True), anchor="ma")
    box(d, [770, 230, 1010, 350], fill=(226, 245, 233), outline=GREEN, width=4)
    text(d, (890, 276), "Validate", font("sans", 28, bold=True), anchor="ma")
    box(d, [430, 450, 670, 570], fill=(255, 235, 232), outline=ACCENT2, width=4)
    text(d, (550, 496), "Human queue", font("sans", 24, bold=True), anchor="ma")
    arrow(d, (330, 290), (430, 290)); arrow(d, (670, 290), (770, 290))
    arrow(d, (890, 350), (670, 450))
    slides.append(("B07", "Invoice pipeline diagram", img, 17))

    img, d = shell("Results after 90 days")
    rows = [("Runs per week", "1,240", "4,910"), ("Human minutes / 100 runs", "84", "11"),
            ("Silent failures", "17", "1"), ("Median detect → fix", "6h 20m", "22m")]
    text(d, (110, 220), "Metric", font("sans", 26, bold=True), fill=GREY)
    text(d, (720, 220), "Before", font("sans", 26, bold=True), fill=GREY)
    text(d, (960, 220), "After", font("sans", 26, bold=True), fill=GREY)
    d.line([(110, 258), (1170, 258)], fill=GREY, width=2)
    for i, (m, b, a) in enumerate(rows):
        y = 288 + i * 68
        text(d, (110, y), m, font("sans", 28))
        text(d, (720, y), b, font("sans", 28), fill=ACCENT2)
        text(d, (960, y), a, font("sans", 28, bold=True), fill=GREEN)
        d.line([(110, y + 52), (1170, y + 52)], fill=(226, 228, 234), width=1)
    slides.append(("B08", "Before/after results table", img, 18))

    img, d = shell("Code: the assertion wrapper")
    d.rectangle([90, 210, 1190, 600], fill=(30, 33, 42))
    code = ["@guarded(timeout=30, on_fail=queue.human)", "def ingest(invoice: Invoice) -> Result:",
            "    parsed = extract(invoice.pdf)", "    assert parsed.total > 0, 'no total found'",
            "    assert parsed.supplier in KNOWN, 'unknown supplier'",
            "    return post_to_ledger(parsed)"]
    for i, ln in enumerate(code):
        text(d, (120, 240 + i * 42), ln, font("mono", 26), fill=(220, 226, 238))
    slides.append(("B09", "Code slide: assertion wrapper", img, 16))

    img, d = shell("What to do on Monday")
    bullet_list(d, 110, 240, ["Pick one workflow that already runs",
                              "Add one assertion and one alert",
                              "Route failures to a human queue",
                              "Review the queue weekly for a month"], font("sans", 34))
    slides.append(("B10", "Monday actions slide", img, 15))

    img, d = shell("Questions")
    text(d, (WIDTH / 2, 340), "anna@boringautomations.io", font("sans", 40, bold=True), anchor="ma", fill=ACCENT)
    slides.append(("B11", "Questions / contact slide", img, 12))

    # crossfade indices (into `slides`) — a fade must not produce a mushy candidate
    fade_before = {6, 9, 12}
    fade_secs = 0.8

    duration = sum(s[3] for s in slides)
    vb = VideoBuilder(out, crf=24, noise=2)
    t = 0.0
    for idx, (sid, label, img, secs) in enumerate(slides):
        importance = "high"
        gt.mark(sid, t + (fade_secs if idx in fade_before else 0.0), t + secs, label, importance)
        n = int(secs * FPS)
        for i in range(n):
            if idx in fade_before and i < int(fade_secs * FPS):
                a = i / (fade_secs * FPS)
                vb.write(Image.blend(slides[idx - 1][2], img, a))
            else:
                vb.write(img)
        t += secs
    vb.close()
    return gt.to_dict(duration)


# ========================================================== C software tutorial

def build_software_tutorial(out: Path) -> dict:
    """One long screen recording: few cuts, many localised UI state changes.

    This is the hardest and most important test. A dialog opening changes ~4%
    of the frame; a whole-frame metric dilutes that to nothing. A blinking
    caret and a moving cursor are present throughout as false-positive bait.
    """
    gt = GroundTruth("C_software_tutorial", "IDE screen recording", "software_tutorial")

    CHROME = (44, 48, 60)
    PANEL = (30, 33, 42)
    EDITOR = (24, 26, 34)
    TXT = (216, 222, 236)

    CODE = [
        "import csv, pathlib",
        "",
        "def load(path: pathlib.Path) -> list[dict]:",
        "    with path.open() as fh:",
        "        return list(csv.DictReader(fh))",
        "",
        "def totals(rows):",
        "    out = {}",
        "    for r in rows:",
        "        out[r['supplier']] = out.get(r['supplier'], 0) + float(r['amount'])",
        "    return out",
        "",
        "if __name__ == '__main__':",
        "    rows = load(pathlib.Path('invoices.csv'))",
        "    for k, v in sorted(totals(rows).items()):",
        "        print(f'{k:20s} {v:10.2f}')",
    ]

    def ide(lines, *, tab="untitled-1", theme="dark", terminal=None, dialog=None,
            menu=False, settings=False, sidebar_sel=0) -> Image.Image:
        bg, panel, editor, txt = (CHROME, PANEL, EDITOR, TXT)
        if theme == "light":
            bg, panel, editor, txt = ((228, 230, 236), (242, 243, 247), (253, 253, 255), (34, 36, 44))
        img = Image.new("RGB", (WIDTH, HEIGHT), editor)
        d = ImageDraw.Draw(img)
        d.rectangle([0, 0, WIDTH, 40], fill=bg)
        for i, m in enumerate(["File", "Edit", "View", "Run", "Help"]):
            text(d, (24 + i * 78, 9), m, font("sans", 20), fill=txt)
        d.rectangle([0, 40, 220, HEIGHT], fill=panel)                       # sidebar
        for i, f in enumerate(["invoices.csv", "report.py", "README.md"]):
            if i == sidebar_sel:
                d.rectangle([0, 60 + i * 34, 220, 92 + i * 34], fill=(60, 90, 150))
            text(d, (18, 64 + i * 34), f, font("sans", 20), fill=txt)
        d.rectangle([220, 40, WIDTH, 78], fill=panel)                       # tab bar
        d.rectangle([228, 44, 228 + 210, 78], fill=editor)
        text(d, (244, 50), tab, font("sans", 20), fill=txt)
        ed_bottom = HEIGHT - (210 if terminal is not None else 0)
        for i, ln in enumerate(lines):
            y = 96 + i * 30
            if y > ed_bottom - 30:
                break
            text(d, (238, y), f"{i + 1:>3}", font("mono", 20), fill=(110, 116, 132))
            text(d, (290, y), ln, font("mono", 22), fill=txt)
        if terminal is not None:
            d.rectangle([220, HEIGHT - 210, WIDTH, HEIGHT], fill=panel)
            d.line([(220, HEIGHT - 210), (WIDTH, HEIGHT - 210)], fill=(90, 96, 112), width=2)
            text(d, (238, HEIGHT - 200), "TERMINAL", font("sans", 18, bold=True), fill=(150, 156, 172))
            for i, ln in enumerate(terminal):
                col = ACCENT2 if ln.startswith("Traceback") or "Error" in ln else txt
                text(d, (238, HEIGHT - 168 + i * 28), ln, font("mono", 20), fill=col)
        if menu:
            d.rectangle([12, 40, 262, 250], fill=(58, 62, 76), outline=(110, 116, 132), width=2)
            for i, m in enumerate(["New File", "Open…", "Save", "Save As…", "Close"]):
                text(d, (28, 52 + i * 38), m, font("sans", 20), fill=LIGHT)
        if dialog:
            d.rectangle([340, 210, 940, 500], fill=(52, 56, 70), outline=(130, 136, 152), width=3)
            text(d, (368, 230), dialog["title"], font("sans", 26, bold=True), fill=LIGHT)
            text(d, (368, 290), dialog["label"], font("sans", 20), fill=(190, 196, 210))
            d.rectangle([368, 322, 912, 366], fill=(30, 33, 42), outline=(130, 136, 152), width=2)
            text(d, (382, 330), dialog["value"], font("mono", 22), fill=LIGHT)
            d.rectangle([700, 420, 800, 466], fill=(80, 86, 102)); text(d, (750, 432), "Cancel", font("sans", 20), fill=LIGHT, anchor="ma")
            d.rectangle([812, 420, 912, 466], fill=ACCENT); text(d, (862, 432), "Save", font("sans", 20), fill=LIGHT, anchor="ma")
        if settings:
            d.rectangle([300, 120, 1180, 640], fill=(46, 50, 62), outline=(130, 136, 152), width=3)
            text(d, (328, 142), "Settings", font("sans", 30, bold=True), fill=LIGHT)
            opts = [("Theme", "Dark"), ("Font size", "22"), ("Tab width", "4"),
                    ("Format on save", "On"), ("Telemetry", "Off")]
            for i, (k, v) in enumerate(opts):
                y = 214 + i * 68
                text(d, (330, y), k, font("sans", 24), fill=(200, 206, 220))
                d.rectangle([760, y - 6, 1140, y + 40], fill=(30, 33, 42), outline=(110, 116, 132), width=2)
                text(d, (778, y), v, font("sans", 24), fill=LIGHT)
        return img

    # ---- state timeline: (state_id, label, seconds, image-kwargs, caret_pos)
    empty = []
    typed = [CODE[:k] for k in range(1, len(CODE) + 1)]
    states = [
        ("C01", "Empty editor, project open", 10, dict(lines=empty), (290, 96)),
        ("C02", "First function typed (load)", 14, dict(lines=typed[4]), (290, 96 + 5 * 30)),
        ("C03", "Second function typed (totals)", 16, dict(lines=typed[10]), (290, 96 + 11 * 30)),
        ("C04", "Full script typed", 14, dict(lines=CODE), (290, 96 + 16 * 30)),
        ("C05", "File menu open", 6, dict(lines=CODE, menu=True), None),
        ("C06", "Save As dialog open", 10,
         dict(lines=CODE, dialog={"title": "Save As", "label": "File name", "value": "report.py"}), (382, 330)),
        ("C07", "Saved: tab renamed to report.py", 10, dict(lines=CODE, tab="report.py", sidebar_sel=1), None),
        ("C08", "Terminal panel opened", 8,
         dict(lines=CODE, tab="report.py", sidebar_sel=1, terminal=["$ "]), (262, HEIGHT - 168)),
        ("C09", "Command typed in terminal", 8,
         dict(lines=CODE, tab="report.py", sidebar_sel=1, terminal=["$ python report.py"]), None),
        ("C10", "Traceback: KeyError in output", 16,
         dict(lines=CODE, tab="report.py", sidebar_sel=1,
              terminal=["$ python report.py", "Traceback (most recent call last):",
                        "  File 'report.py', line 10, in totals",
                        "KeyError: 'supplier'"]), None),
        ("C11", "Code edited to fix the KeyError", 16,
         dict(lines=CODE[:9] + ["        key = r.get('supplier') or r.get('vendor')",
                                "        out[key] = out.get(key, 0) + float(r['amount'])"] + CODE[10:],
              tab="report.py", sidebar_sel=1,
              terminal=["$ python report.py", "Traceback (most recent call last):",
                        "  File 'report.py', line 10, in totals",
                        "KeyError: 'supplier'"]), (290, 96 + 9 * 30)),
        ("C12", "Successful run output", 18,
         dict(lines=CODE[:9] + ["        key = r.get('supplier') or r.get('vendor')",
                                "        out[key] = out.get(key, 0) + float(r['amount'])"] + CODE[10:],
              tab="report.py", sidebar_sel=1,
              terminal=["$ python report.py", "Acme Supplies           4210.55",
                        "Borland Freight         1180.00", "Contoso Ltd            12904.20"]), None),
        ("C13", "Settings panel open", 12,
         dict(lines=CODE, tab="report.py", sidebar_sel=1, settings=True), None),
        ("C14", "Light theme applied (whole UI changes)", 14,
         dict(lines=CODE, tab="report.py", sidebar_sel=1, theme="light",
              terminal=["$ python report.py", "Acme Supplies           4210.55",
                        "Borland Freight         1180.00", "Contoso Ltd            12904.20"]), None),
        ("C15", "README opened in light theme", 12,
         dict(lines=["# Invoice report", "", "Run `python report.py` after dropping",
                     "the latest export into invoices.csv.", "",
                     "Totals are grouped by supplier."],
              tab="README.md", sidebar_sel=2, theme="light"), (290, 96 + 6 * 30)),
    ]

    bases = {sid: ide(**kw) for sid, _l, _s, kw, _c in states}
    duration = float(sum(s[2] for s in states))

    vb = VideoBuilder(out, crf=23, noise=1)
    t = 0.0
    cursor_path = [(640, 400), (300, 200), (900, 300), (500, 620), (1100, 500), (250, 120)]
    for sid, label, secs, _kw, caret in states:
        gt.mark(sid, t, t + secs, label, "high")
        n = int(secs * FPS)
        for i in range(n):
            tt = t + i / FPS
            img = bases[sid].copy()
            d = ImageDraw.Draw(img)
            if caret and int(tt * 2) % 2 == 0:          # blinking caret, 0.5s period
                cx, cy = caret
                d.rectangle([cx, cy, cx + 3, cy + 26], fill=(240, 244, 255))
            # mouse cursor drifting along a slow path
            u = (tt / 9.0) % len(cursor_path)
            p0 = cursor_path[int(u)]
            p1 = cursor_path[(int(u) + 1) % len(cursor_path)]
            f = u - int(u)
            mx = p0[0] + (p1[0] - p0[0]) * f
            my = p0[1] + (p1[1] - p0[1]) * f
            d.polygon([(mx, my), (mx, my + 20), (mx + 6, my + 15), (mx + 13, my + 22),
                       (mx + 17, my + 19), (mx + 10, my + 12), (mx + 16, my + 11)],
                      fill=(255, 255, 255), outline=(20, 20, 20))
            vb.write(img)
        t += secs
    vb.close()
    return gt.to_dict(duration)


# ======================================================== D progressive diagram

def build_progressive_diagram(out: Path) -> dict:
    """Diagram built up element by element, then a whiteboard written and erased.

    The erase is deliberate: the pre-erase state is information that disappears
    forever, so a detector that only keeps "settled final states" loses it.
    """
    gt = GroundTruth("D_progressive_diagram", "Incrementally built diagram + whiteboard",
                     "progressive_diagram")

    def diagram(step: int) -> Image.Image:
        img = blank((252, 252, 250))
        d = ImageDraw.Draw(img)
        text(d, (80, 50), "Order fulfilment, end to end", font("sans", 42, bold=True))
        if step >= 1:
            box(d, [90, 220, 330, 340], fill=(226, 236, 255), outline=ACCENT, width=4)
            text(d, (210, 266), "Storefront", font("sans", 28, bold=True), anchor="ma")
        if step >= 2:
            box(d, [470, 220, 710, 340], fill=(226, 236, 255), outline=ACCENT, width=4)
            text(d, (590, 266), "Order API", font("sans", 28, bold=True), anchor="ma")
        if step >= 3:
            arrow(d, (330, 280), (470, 280))
        if step >= 4:
            box(d, [850, 220, 1090, 340], fill=(226, 245, 233), outline=GREEN, width=4)
            text(d, (970, 266), "Warehouse", font("sans", 28, bold=True), anchor="ma")
            arrow(d, (710, 280), (850, 280))
        if step >= 5:
            box(d, [470, 450, 710, 570], fill=(250, 244, 224), outline=AMBER, width=4)
            text(d, (590, 496), "Payments", font("sans", 28, bold=True), anchor="ma")
            arrow(d, (590, 340), (590, 450))
        if step >= 6:
            box(d, [850, 450, 1090, 570], fill=(255, 235, 232), outline=ACCENT2, width=4)
            text(d, (970, 480), "Exceptions", font("sans", 26, bold=True), anchor="ma")
            text(d, (970, 516), "queue", font("sans", 26, bold=True), anchor="ma")
            arrow(d, (970, 340), (970, 450))
        if step >= 7:
            text(d, (400, 240), "REST", font("sans", 20), fill=GREY)
            text(d, (760, 240), "gRPC", font("sans", 20), fill=GREY)
            text(d, (604, 386), "webhook", font("sans", 20), fill=GREY)
            text(d, (984, 386), "on failure", font("sans", 20), fill=GREY)
        if step >= 8:
            d.rectangle([90, 620, 1160, 690], fill=(255, 249, 226), outline=AMBER, width=3)
            text(d, (110, 638), "Bottleneck: payments confirm before the warehouse reserves stock",
                 font("sans", 26, bold=True), fill=(150, 100, 10))
        if step >= 9:
            box(d, [470, 450, 710, 570], fill=(255, 226, 226), outline=ACCENT2, width=7)
            text(d, (590, 496), "Payments", font("sans", 28, bold=True), anchor="ma", fill=ACCENT2)
        return img

    def whiteboard(lines, highlight=None) -> Image.Image:
        img = blank((250, 250, 246))
        d = ImageDraw.Draw(img)
        d.rectangle([40, 40, WIDTH - 40, HEIGHT - 40], outline=(200, 200, 196), width=6)
        for i, ln in enumerate(lines):
            col = ACCENT2 if highlight == i else (40, 44, 60)
            text(d, (100, 110 + i * 66), ln, font("serif", 40, bold=(highlight == i)), fill=col)
        return img

    wb1 = ["throughput = arrivals × (1 - loss)", "loss = timeouts / attempts",
           "timeouts ≈ queue_depth / rate"]
    wb2 = ["cost = human_min × rate + infra", "human_min = exceptions × handling_time",
           "so: cut exceptions, not salaries"]

    timeline = []
    for step in range(1, 10):
        timeline.append((f"D_diagram{step}", f"Diagram step {step} of 9", diagram(step), 14.0))
    for k in range(1, 4):
        timeline.append((f"D_wb1_{k}", f"Whiteboard set 1, line {k} of 3", whiteboard(wb1[:k]), 9.0))
    timeline.append(("D_wb1_highlight", "Whiteboard set 1 with third line emphasised",
                     whiteboard(wb1, highlight=2), 10.0))
    timeline.append(("D_wb_erased", "Whiteboard wiped clean", whiteboard([]), 5.0))
    for k in range(1, 4):
        timeline.append((f"D_wb2_{k}", f"Whiteboard set 2, line {k} of 3", whiteboard(wb2[:k]), 9.0))

    duration = float(sum(s[3] for s in timeline))
    vb = VideoBuilder(out, crf=24, noise=2)
    t = 0.0
    for sid, label, img, secs in timeline:
        importance = "low" if sid == "D_wb_erased" else "high"
        note = ""
        if sid == "D_wb1_highlight":
            note = "last state before the board is wiped; the information is gone afterwards"
        gt.mark(sid, t, t + secs, label, importance, note=note)
        for _ in range(int(secs * FPS)):
            vb.write(img)
        t += secs
    vb.close()
    return gt.to_dict(duration)


# ================================================================== E fast cuts

def build_fast_cuts(out: Path) -> dict:
    """Rapid edits with zooms and text cards — the candidate-explosion test."""
    gt = GroundTruth("E_fast_cuts", "Fast-edited YouTube style", "fast_cuts")

    palette = [(228, 74, 62), (44, 116, 206), (34, 150, 108), (232, 168, 40),
               (126, 74, 190), (30, 34, 46), (238, 240, 244), (198, 60, 130)]

    def broll(seed: int) -> Image.Image:
        r = random.Random(seed)
        base = palette[seed % len(palette)]
        img = Image.new("RGB", (WIDTH, HEIGHT), base)
        d = ImageDraw.Draw(img)
        for _ in range(14):
            x, y = r.randrange(-100, WIDTH), r.randrange(-100, HEIGHT)
            s = r.randrange(90, 460)
            shade = tuple(min(255, max(0, c + r.randrange(-46, 46))) for c in base)
            if r.random() < 0.5:
                d.ellipse([x, y, x + s, y + s], fill=shade)
            else:
                d.rectangle([x, y, x + s, y + s * 0.7], fill=shade)
        return img.filter(ImageFilter.GaussianBlur(1.2))

    def card(title_str: str, sub: str, bg) -> Image.Image:
        img = Image.new("RGB", (WIDTH, HEIGHT), bg)
        d = ImageDraw.Draw(img)
        fg = LIGHT if sum(bg) < 380 else INK
        text(d, (WIDTH / 2, 300), title_str, font("sans", 62, bold=True), fill=fg, anchor="ma")
        text(d, (WIDTH / 2, 392), sub, font("sans", 32), fill=fg, anchor="ma")
        return img

    facts = [
        ("Rule 1", "Automate what you already do twice"),
        ("Rule 2", "Every run writes an audit line"),
        ("Rule 3", "Failures go to a human, not a log"),
        ("Rule 4", "If it needs a runbook, it needs a test"),
        ("Rule 5", "Delete automations nobody reads"),
        ("Rule 6", "Boring beats clever, every time"),
        ("62%", "of tasks were retried at least once"),
        ("11 min", "median human handling time"),
        ("4.9k", "runs per week after 90 days"),
        ("1 in 40", "runs still needs a person"),
    ]

    shots: list[tuple[str, str, Image.Image, float, str, bool]] = []
    fi = 0
    for i in range(64):
        if i % 6 == 2 and fi < len(facts):
            t_, s_ = facts[fi]
            shots.append((f"E_card{fi:02d}", f"Text card: {t_} — {s_}",
                          card(t_, s_, palette[(i + 3) % len(palette)]), RNG.uniform(2.0, 3.2),
                          "high", False))
            fi += 1
        else:
            shots.append((f"E_broll{i:02d}", f"B-roll shot {i}", broll(i),
                          RNG.uniform(1.2, 2.6), "low", RNG.random() < 0.35))

    duration = float(sum(s[3] for s in shots))
    vb = VideoBuilder(out, crf=25, noise=5)
    t = 0.0
    for sid, label, img, secs, importance, zoom in shots:
        gt.mark(sid, t, t + secs, label, importance)
        n = int(secs * FPS)
        for i in range(n):
            if zoom:
                z = 1.0 + 0.16 * (i / max(1, n - 1))
                cw, ch = WIDTH / z, HEIGHT / z
                x0, y0 = (WIDTH - cw) / 2, (HEIGHT - ch) / 2
                vb.write(img.resize((WIDTH, HEIGHT), Image.BILINEAR,
                                    box=(x0, y0, x0 + cw, y0 + ch)))
            else:
                vb.write(img)
        t += secs
    vb.close()
    return gt.to_dict(duration)


BUILDERS = {
    "A": ("A_talking_head", build_talking_head),
    "B": ("B_slide_deck", build_slide_deck),
    "C": ("C_software_tutorial", build_software_tutorial),
    "D": ("D_progressive_diagram", build_progressive_diagram),
    "E": ("E_fast_cuts", build_fast_cuts),
}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", default="corpus", help="output directory")
    ap.add_argument("--only", default="", help="comma-separated subset, e.g. A,C")
    args = ap.parse_args()

    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    wanted = [k.strip().upper() for k in args.only.split(",") if k.strip()] or list(BUILDERS)

    for key in wanted:
        name, fn = BUILDERS[key]
        video_path = out_dir / f"{name}.mp4"
        t0 = time.time()
        print(f"[{key}] rendering {video_path} ...", flush=True)
        gt = fn(video_path)
        gt["source_file"] = str(video_path)
        gt["size_bytes"] = video_path.stat().st_size
        (out_dir / f"{name}.groundtruth.json").write_text(json.dumps(gt, indent=2))
        n_states = len(gt["states"])
        n_high = sum(1 for s in gt["states"] if s["importance"] == "high")
        print(f"[{key}] done in {time.time() - t0:6.1f}s  "
              f"{gt['duration']:6.1f}s video  {n_states} states ({n_high} high)  "
              f"{gt['size_bytes'] / 1e6:.1f} MB", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
