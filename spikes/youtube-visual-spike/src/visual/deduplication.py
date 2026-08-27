"""Near-duplicate suppression.

The hard requirement is asymmetric: collapsing three shots of the same slide is
worth doing, but collapsing "diagram with two boxes" into "diagram with six
boxes" destroys exactly the progressive detail this pipeline exists to capture.

The rule is therefore the same one the detector uses: a candidate is a duplicate
when the difference between it and an already-kept frame **would not have
counted as a change in the first place**. That keeps one definition of "new
visual information" instead of two threshold families that can disagree — and
they did disagree: a separate changed-area threshold of 0.012 silently dropped a
genuine diagram step measuring 0.0098.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .metrics import compare, is_significant, phash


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
            if kept_gray.shape != small_gray.shape:
                continue
            m = compare(kept_gray, small_gray, self.cfg, kept_hash, h)
            pd, area = m.phash_distance, m.changed_area
            significant, _reasons = is_significant(m, self.cfg)
            if not significant:
                return DedupVerdict(True, kept_id, round(pd, 4), round(area, 5))
            if pd < best.phash_distance:
                best = DedupVerdict(False, kept_id, round(pd, 4), round(area, 5))

        self._accept(frame_id, small_gray, h)
        return best

    def _accept(self, frame_id: str, small_gray: np.ndarray, h) -> None:
        self._kept.append((frame_id, small_gray, h))
        if len(self._kept) > self.keep_last * 4:
            self._kept = self._kept[-self.keep_last * 2:]
