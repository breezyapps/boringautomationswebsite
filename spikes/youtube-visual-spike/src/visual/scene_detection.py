"""Category A: conventional scene transitions, via PySceneDetect 0.7.1.

This handles hard cuts well and nothing else. It is deliberately only one of
the signals feeding the candidate list — see visual_change_detection.py for why
no detector in this library can catch a small element appearing on an otherwise
unchanged slide.
"""

from __future__ import annotations

import csv
import logging
from dataclasses import dataclass
from pathlib import Path

from ..errors import VideoDecodeFailed
from .decode import ProxyVideo

log = logging.getLogger(__name__)


@dataclass
class SceneCut:
    timestamp: float
    detector: str
    score: float = 0.0


def build_detector(cfg):
    """Construct the configured detector with `min_scene_len` in *frames*."""
    from scenedetect.detectors import (
        AdaptiveDetector, ContentDetector, HashDetector, HistogramDetector,
    )

    s = cfg.scene_detection
    min_len = max(1, int(round(s.min_scene_len_s * cfg.proxy.fps)))
    name = (s.detector or "none").lower()
    weights = ContentDetector.Components(*s.weights) if getattr(s, "weights", None) else None
    if name == "adaptive":
        kwargs = dict(
            adaptive_threshold=s.adaptive_threshold,
            min_content_val=s.min_content_val,
            window_width=s.window_width,
            min_scene_len=min_len,
            luma_only=bool(getattr(s, "luma_only", False)),
        )
        if weights is not None:
            kwargs["weights"] = weights
        return AdaptiveDetector(**kwargs), name
    if name == "content":
        kwargs = dict(threshold=s.content_threshold, min_scene_len=min_len,
                      luma_only=bool(getattr(s, "luma_only", False)))
        if weights is not None:
            kwargs["weights"] = weights
        return ContentDetector(**kwargs), name
    if name == "hash":
        return HashDetector(threshold=s.hash_threshold, min_scene_len=min_len), name
    if name == "histogram":
        return HistogramDetector(threshold=s.histogram_threshold, min_scene_len=min_len), name
    if name == "none":
        return None, name
    raise ValueError(f"Unknown scene_detection.detector {s.detector!r}")


def detect_scene_cuts(proxy: ProxyVideo, cfg, stats_path: Path | None = None
                      ) -> tuple[list[SceneCut], list[dict]]:
    """Return the detected cuts plus the per-frame score trace for diagnostics.

    The score trace is what makes a missed cut diagnosable: it shows whether the
    detector saw a bump at all and the threshold rejected it, or whether it
    never registered anything.
    """
    detector, name = build_detector(cfg)
    if detector is None:
        return [], []

    import scenedetect

    try:
        scenes = scenedetect.detect(
            str(proxy.path), detector,
            stats_file_path=str(stats_path) if stats_path else None,
            show_progress=False,
        )
    except Exception as exc:  # PySceneDetect raises a variety of backend errors
        raise VideoDecodeFailed(
            f"Scene detection failed on {proxy.path.name}.", cause=repr(exc)) from exc

    cuts = [SceneCut(timestamp=round(start.get_seconds(), 3), detector=name)
            for start, _end in scenes[1:]]

    trace: list[dict] = []
    if stats_path and stats_path.exists():
        with stats_path.open() as fh:
            for row in csv.DictReader(fh):
                try:
                    # 0.7.1 writes "Frame Number"/"Timecode"; derive seconds from
                    # the frame index, which is exact for the CFR proxy.
                    t = int(row["Frame Number"]) / proxy.fps
                except (KeyError, TypeError, ValueError):
                    continue
                entry = {"t": round(t, 3)}
                for key, value in row.items():
                    if key in ("Frame Number", "Timecode", "Timecode Seconds"):
                        continue
                    try:
                        entry[key] = round(float(value), 4)
                    except (TypeError, ValueError):
                        pass
                trace.append(entry)
    log.info("scene detection (%s): %d cuts", name, len(cuts))
    return cuts, trace
