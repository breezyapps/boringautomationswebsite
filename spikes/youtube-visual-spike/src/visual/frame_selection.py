"""Choosing which frame to actually keep once a change has been detected.

The frame at the detected transition is usually the worst one available: it can
be mid-fade, motion-blurred, a half-drawn animation or a slide still sliding in.
A clean frame normally exists a fraction of a second later.

So each event opens a short window *after* it, skips any fade, finds the first
run of frames that are stable with respect to each other, and picks the
sharpest frame in that run. The window is decoded from the source at output
resolution, which means the frame that gets scored is the identical frame that
gets saved — there is no second seek that could land somewhere else.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import cv2
import numpy as np

from .decode import decode_window
from .metrics import prepare, sharpness

log = logging.getLogger(__name__)


@dataclass
class SelectedFrame:
    requested_t: float
    timestamp: float               # the frame's REAL presentation time in the source
    image: np.ndarray              # BGR, at output resolution
    small_gray: np.ndarray         # cached for dedup, so it is computed once
    selection: dict = field(default_factory=dict)


def _pct_changed(a: np.ndarray, b: np.ndarray, tolerance: int, kernel: int) -> float:
    mask = (cv2.absdiff(a, b) > tolerance).astype(np.uint8)
    if kernel and kernel > 1:
        k = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel, kernel))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, k)
    return float(mask.sum()) / mask.size


def select_frame(src, event_t: float, cfg, direction: str = "after") -> SelectedFrame | None:
    """Pick the representative frame for a change detected at `event_t`.

    `direction="before"` searches *backwards* instead, for events whose whole
    purpose is the state that existed before the change — a pre-erasure capture.
    Searching forwards there would reliably capture the wiped board rather than
    what was on it, which is the exact opposite of what the event is for.
    """
    f = cfg.frame_selection
    if direction == "before":
        return _select_before(src, event_t, cfg)
    start = max(0.0, event_t - 0.2)
    end = event_t + f.settle_max_s
    frames = decode_window(src, start, end, f.window_fps,
                           max_height=cfg.output.max_frame_height)
    if not frames:
        frames = decode_window(src, max(0.0, event_t - 0.1), event_t + 0.6,
                               f.window_fps, max_height=cfg.output.max_frame_height)
    if not frames:
        return None

    if not f.stability_enabled:
        idx = next((i for i, (ts, _) in enumerate(frames) if ts >= event_t + f.settle_min_s),
                   len(frames) - 1)
        ts, img = frames[idx]
        small = prepare(cv2.resize(img, (cfg.proxy.width,
                                         int(img.shape[0] * cfg.proxy.width / img.shape[1])),
                                   interpolation=cv2.INTER_AREA), cfg.within_scene.blur_kernel)
        return SelectedFrame(round(event_t, 3), round(ts, 3), img, small,
                             {"strategy": "fixed_offset", "settle_offset_s": round(ts - event_t, 3)})

    smalls = [prepare(cv2.resize(img, (cfg.proxy.width,
                                       int(img.shape[0] * cfg.proxy.width / img.shape[1])),
                                 interpolation=cv2.INTER_AREA),
                      cfg.within_scene.blur_kernel)
              for _t, img in frames]
    contrasts = np.array([g.std() for g in smalls])

    # --- fade / dissolve detection ---
    # A cross-dissolve is a blend of two images, so its contrast troughs; a fade
    # to black or white collapses contrast to nothing. Contrast relative to the
    # settled part of the window catches all three. Mean luminance deliberately
    # is NOT tested on its own: a white slide deck sits at mean luma ~239 and a
    # dark editor theme near the floor, so an absolute-luma test would classify
    # every frame of the target content as a fade.
    tail = max(1, len(contrasts) // 3)
    baseline = float(np.median(contrasts[-tail:])) or 1.0
    in_fade = contrasts < f.fade_contrast_ratio * baseline

    first_allowed = 0
    for i, (ts, _img) in enumerate(frames):
        if ts >= event_t + f.settle_min_s and not in_fade[i]:
            first_allowed = i
            break
    else:
        first_allowed = len(frames) - 1
    fade_skipped = bool(in_fade[:first_allowed].any())

    # --- first run of mutually stable frames ---
    need = max(1, int(round(f.min_stable_run_s * f.window_fps)))
    deltas = [
        _pct_changed(smalls[i - 1], smalls[i],
                     cfg.within_scene.pixel_delta_tolerance, f.morph_open_kernel)
        for i in range(1, len(smalls))
    ]
    run_start = None
    run = 0
    for i in range(max(1, first_allowed), len(smalls)):
        if deltas[i - 1] < f.stability_pixel_fraction:
            run = run + 1 if run else 1
            if run == 1:
                run_start = i - 1
            if run >= need:
                break
        else:
            run, run_start = 0, None

    if run >= need and run_start is not None:
        lo, hi = run_start, min(len(smalls) - 1, run_start + run)
        strategy = "stable_run"
    else:
        lo, hi = first_allowed, len(smalls) - 1
        strategy = "no_stable_run_sharpest"

    scores = [sharpness(smalls[i]) for i in range(lo, hi + 1)]
    best = lo + int(np.argmax(scores)) if scores else first_allowed

    ts, img = frames[best]
    return SelectedFrame(
        requested_t=round(event_t, 3),
        timestamp=round(ts, 3),
        image=img,
        small_gray=smalls[best],
        selection={
            "strategy": strategy,
            "settle_offset_s": round(ts - event_t, 3),
            "stable_run_s": round(run / f.window_fps, 3) if strategy == "stable_run" else 0.0,
            "sharpness": round(float(scores[best - lo]) if scores else 0.0, 2),
            "fade_skipped": fade_skipped,
            "mean_luma": round(float(smalls[best].mean()), 2),
            "window_frames": len(frames),
        },
    )


def _select_before(src, event_t: float, cfg) -> SelectedFrame | None:
    """Take the last settled frame at or before `event_t`.

    Used for pre-erasure capture. The content is known to have been on screen
    and stable right up to the change, so the newest frame in the stable run
    that ends at the event is the best record of it.
    """
    f = cfg.frame_selection
    frames = decode_window(src, max(0.0, event_t - f.settle_max_s),
                           event_t + 1.0 / f.window_fps, f.window_fps,
                           max_height=cfg.output.max_frame_height)
    frames = [(ts, img) for ts, img in frames if ts <= event_t + 1e-3]
    if not frames:
        return None

    smalls = [prepare(cv2.resize(img, (cfg.proxy.width,
                                       int(img.shape[0] * cfg.proxy.width / img.shape[1])),
                                 interpolation=cv2.INTER_AREA),
                      cfg.within_scene.blur_kernel)
              for _ts, img in frames]
    deltas = [
        _pct_changed(smalls[i - 1], smalls[i],
                     cfg.within_scene.pixel_delta_tolerance, f.morph_open_kernel)
        for i in range(1, len(smalls))
    ]
    # walk backwards from the event while the picture is unchanged
    lo = len(smalls) - 1
    while lo > 0 and deltas[lo - 1] < f.stability_pixel_fraction:
        lo -= 1
    scores = [sharpness(smalls[i]) for i in range(lo, len(smalls))]
    best = lo + int(np.argmax(scores)) if scores else len(smalls) - 1

    ts, img = frames[best]
    return SelectedFrame(
        requested_t=round(event_t, 3),
        timestamp=round(ts, 3),
        image=img,
        small_gray=smalls[best],
        selection={
            "strategy": "pre_change_last_stable",
            "settle_offset_s": round(ts - event_t, 3),
            "stable_run_s": round((len(smalls) - lo) / f.window_fps, 3),
            "sharpness": round(float(scores[best - lo]) if scores else 0.0, 2),
            "fade_skipped": False,
            "mean_luma": round(float(smalls[best].mean()), 2),
            "window_frames": len(frames),
        },
    )

