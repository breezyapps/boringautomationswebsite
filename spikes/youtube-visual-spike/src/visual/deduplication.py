"""Near-duplicate suppression.

The hard requirement is asymmetric: collapsing three shots of the same slide is
worth doing, but collapsing "diagram with two boxes" into "diagram with six
boxes" destroys exactly the progressive detail this pipeline exists to capture.

So a candidate is only dropped when it is similar by BOTH measures — a small
perceptual-hash distance AND a small changed area. A progressive diagram step
has a low hash distance (the layout barely moves) but a clearly non-zero
changed area, so it survives. A re-shot of the same slide is low on both.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np

from .metrics import phash, phash_distance


@dataclass
class DedupVerdict:
    duplicate: bool
    duplicate_of: str = ""
    phash_distance: float = 1.0
    changed_area: float = 1.0


class Deduplicator:
    def __init__(self, cfg):
        self.cfg = cfg
        self.enabled = cfg.dedup.enabled
        self.keep_last = max(1, int(cfg.dedup.compare_last_n))
        self._kept: list = []          # (frame_id, small_gray, phash)

    def check(self, frame_id: str, small_gray: np.ndarray) -> DedupVerdict:
        h = phash(small_gray)
        if not self.enabled or not self._kept:
            self._accept(frame_id, small_gray, h)
            return DedupVerdict(False)

        best = DedupVerdict(False, phash_distance=1.0, changed_area=1.0)
        for kept_id, kept_gray, kept_hash in self._kept[-self.keep_last:]:
            pd = phash_distance(kept_hash, h)
            if kept_gray.shape != small_gray.shape:
                continue
            mask = (cv2.absdiff(kept_gray, small_gray)
                    > self.cfg.within_scene.pixel_delta_tolerance)
            area = float(mask.sum()) / mask.size
            if pd <= self.cfg.dedup.phash_distance and area <= self.cfg.dedup.changed_area_fraction:
                return DedupVerdict(True, kept_id, round(pd, 4), round(area, 5))
            if pd < best.phash_distance:
                best = DedupVerdict(False, kept_id, round(pd, 4), round(area, 5))

        self._accept(frame_id, small_gray, h)
        return best

    def _accept(self, frame_id: str, small_gray: np.ndarray, h) -> None:
        self._kept.append((frame_id, small_gray, h))
        if len(self._kept) > self.keep_last * 4:
            self._kept = self._kept[-self.keep_last * 2:]
