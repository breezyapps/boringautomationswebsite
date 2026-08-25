"""Checks for the claims this spike rests on.

Run with:  python -m pytest tests/ -q      (or: python tests/test_spike.py)
"""

from __future__ import annotations

import sys
from pathlib import Path

import cv2
import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.config import Config                                    # noqa: E402
from src.errors import InvalidYouTubeUrl                          # noqa: E402
from src.visual.metrics import (                                  # noqa: E402
    ChangeMetrics, compare, is_significant, phash, phash_distance, prepare,
)
from src.youtube.url import extract_video_id                      # noqa: E402
from src.youtube.video_source import _classify                    # noqa: E402


def _cfg():
    return Config.load()


# ---------------------------------------------------------------- url parsing

def test_url_forms_accepted():
    for url in [
        "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
        "https://youtu.be/dQw4w9WgXcQ",
        "https://www.youtube.com/shorts/dQw4w9WgXcQ",
        "https://www.youtube.com/embed/dQw4w9WgXcQ",
        "https://m.youtube.com/watch?v=dQw4w9WgXcQ&t=42s",
        "https://www.youtube.com/live/dQw4w9WgXcQ",
        "dQw4w9WgXcQ",
    ]:
        assert extract_video_id(url) == "dQw4w9WgXcQ", url


def test_url_forms_rejected():
    for url in ["", "https://vimeo.com/12345", "https://www.youtube.com/playlist?list=PL1",
                "https://www.youtube.com/watch?v=tooshort"]:
        try:
            extract_video_id(url)
        except InvalidYouTubeUrl:
            continue
        raise AssertionError(f"{url!r} should have been rejected")


# ------------------------------------------------------- error classification

def test_error_classification():
    cases = [
        ("Sign in to confirm you're not a bot", "YouTubeAccessChallenge"),
        ("unable to download video data: HTTP Error 403: Forbidden", "YouTubeAccessChallenge"),
        ("HTTP Error 429: Too Many Requests", "YouTubeAccessChallenge"),
        ("formats have been skipped as they are missing a url", "YouTubeAccessChallenge"),
        ("Video unavailable. This video has been removed by the uploader", "VideoUnavailable"),
        ("Join this channel to get access to members-only content", "VideoUnavailable"),
        ("The uploader has not made this video available in your country", "VideoUnavailable"),
        ("No video formats found", "UnsupportedFormat"),
        # A broken proxy also says "403 Forbidden"; it must NOT be read as an
        # access challenge, because the remedies are opposite (retry vs do not).
        ("Unable to connect to proxy, Tunnel connection failed: 403 Forbidden",
         "VideoRetrievalFailed"),
        ("Temporary failure in name resolution", "VideoRetrievalFailed"),
    ]
    for message, expected in cases:
        got = type(_classify(message, "vid")).__name__
        assert got == expected, f"{message!r}: expected {expected}, got {got}"


# --------------------------------------------------------------------- phash

def test_phash_matches_reference():
    """Our phash tracks imagehash closely enough for published thresholds."""
    imagehash = __import__("imagehash")
    from PIL import Image

    rng = np.random.default_rng(3)
    worst = 0
    for _ in range(12):
        img = cv2.GaussianBlur(rng.integers(0, 255, (270, 480), dtype=np.uint8), (9, 9), 0)
        d = int(np.count_nonzero(phash(img) != imagehash.phash(Image.fromarray(img)).hash.flatten()))
        worst = max(worst, d)
    assert worst <= 2, f"phash drifted {worst} bits from imagehash"


def test_phash_distance_bounds():
    a = np.array([True] * 64)
    assert phash_distance(a, a) == 0.0
    assert phash_distance(a, ~a) == 1.0


# ---------------------------------------------- the central detection claim

def _slide(text="slide content"):
    img = np.full((720, 1280), 200, np.uint8)
    cv2.putText(img, text, (100, 300), cv2.FONT_HERSHEY_SIMPLEX, 3, (20,), 4)
    return img


def test_localised_change_is_detected_where_whole_frame_metrics_fail():
    """A 200x100 dialog on 1280x720 must be caught.

    It moves a whole-frame mean absolute difference by only ~2/255 — an order of
    magnitude below ContentDetector's default threshold of 27 — so this is
    exactly the case conventional scene detection cannot see.
    """
    cfg = _cfg()
    base = _slide()
    with_dialog = base.copy()
    cv2.rectangle(with_dialog, (500, 300), (700, 400), (40,), -1)

    m = compare(prepare(base), prepare(with_dialog), cfg)
    assert m.mean_delta < 8.0, "premise broken: the change should be small frame-wide"
    assert m.kind == "local", f"expected a localised change, got {m.kind}"
    significant, reasons = is_significant(m, cfg)
    assert significant and "localised_change" in reasons


def test_compression_noise_is_not_a_change():
    cfg = _cfg()
    rng = np.random.default_rng(11)
    base = _slide()
    noisy = np.clip(base.astype(np.int16) + rng.normal(0, 4, base.shape), 0, 255).astype(np.uint8)
    m = compare(prepare(base), prepare(noisy), cfg)
    assert not is_significant(m, cfg)[0], f"noise was treated as change ({m.to_dict()})"


def test_exposure_drift_is_suppressed_not_reported():
    """A uniform brightness shift lights up every tile a little and none a lot."""
    cfg = _cfg()
    base = _slide()
    brighter = np.clip(base.astype(np.int16) + 14, 0, 255).astype(np.uint8)
    m = compare(prepare(base), prepare(brighter), cfg)
    assert m.kind == "global_drift"
    significant, reasons = is_significant(m, cfg)
    assert not significant and reasons == ["global_drift_suppressed"]


def test_hard_cut_is_detected():
    cfg = _cfg()
    m = compare(prepare(_slide()), prepare(np.full((720, 1280), 60, np.uint8)), cfg)
    assert m.kind == "cut"
    assert is_significant(m, cfg)[0]


def test_cursor_sized_speck_is_filtered_out():
    """A ~17x22 mouse cursor must not register as new information."""
    cfg = _cfg()
    base = _slide()
    moved = base.copy()
    cv2.rectangle(moved, (900, 500), (917, 522), (255,), -1)
    m = compare(prepare(base), prepare(moved), cfg)
    assert not is_significant(m, cfg)[0], f"cursor treated as change ({m.to_dict()})"


# ---------------------------------------------------------- dedup asymmetry

def test_dedup_keeps_progressive_diagram_steps():
    """Collapsing 'two boxes' into 'six boxes' would defeat the whole point."""
    from src.visual.deduplication import Deduplicator

    cfg = _cfg()
    dd = Deduplicator(cfg)
    canvas = np.full((270, 480), 245, np.uint8)

    step1 = canvas.copy()
    cv2.rectangle(step1, (30, 60), (130, 120), (30,), 3)
    step2 = step1.copy()
    cv2.rectangle(step2, (170, 60), (270, 120), (30,), 3)
    cv2.arrowedLine(step2, (130, 90), (170, 90), (30,), 3)

    assert not dd.check("frame_0001", prepare(step1)).duplicate
    assert not dd.check("frame_0002", prepare(step2)).duplicate, \
        "a new diagram element was wrongly collapsed as a duplicate"


def test_dedup_collapses_a_repeated_shot():
    from src.visual.deduplication import Deduplicator

    cfg = _cfg()
    dd = Deduplicator(cfg)
    rng = np.random.default_rng(5)
    shot = np.full((270, 480), 245, np.uint8)
    cv2.putText(shot, "same slide", (20, 140), cv2.FONT_HERSHEY_SIMPLEX, 1.6, (30,), 3)
    again = np.clip(shot.astype(np.int16) + rng.normal(0, 2, shot.shape), 0, 255).astype(np.uint8)

    assert not dd.check("frame_0001", prepare(shot)).duplicate
    assert dd.check("frame_0002", prepare(again)).duplicate


# ------------------------------------------------------------------- config

def test_config_overrides_and_validation():
    cfg = Config.load(overrides=["within_scene.tile_hot_delta=30"])
    assert cfg.within_scene.tile_hot_delta == 30
    for bad in ["nosuchsection.key=1", "dedup.nosuchkey=1", "malformed"]:
        try:
            Config.load(overrides=[bad])
        except ValueError:
            continue
        raise AssertionError(f"{bad!r} should have been rejected")


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"  PASS  {name}")
            except AssertionError as exc:
                failures += 1
                print(f"  FAIL  {name}: {exc}")
    print(f"\n{failures} failure(s)")
    raise SystemExit(1 if failures else 0)
