"""Cheap local image metrics. No AI, no learned models.

The important one is :func:`compare` — specifically its spatially-aware part.
Whole-frame statistics (what every PySceneDetect detector computes) cannot see
a small localised change: a 200x100 dialog on a 1280x720 screen is 2.2% of the
frame, so even a high-contrast change moves a frame-wide mean absolute
difference by only ~2 units out of 255 — an order of magnitude below
ContentDetector's default threshold of 27, and well inside the range where
compression noise lives.

The fix is to aggregate spatially *before* thresholding rather than after.
Noise is small-magnitude and spread over the whole frame; a real content change
is large-magnitude and concentrated. A tile grid plus a connected-component
test on the change mask separates those two cases cleanly, which a global
average destroys by construction.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict

import cv2
import numpy as np
from PIL import Image


def to_gray(frame: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)


def prepare(frame: np.ndarray, blur_kernel: int = 5) -> np.ndarray:
    """Grayscale + light blur. The blur is what stops compression noise from
    dominating the per-pixel difference."""
    gray = to_gray(frame) if frame.ndim == 3 else frame
    if blur_kernel and blur_kernel > 1:
        k = blur_kernel if blur_kernel % 2 == 1 else blur_kernel + 1
        gray = cv2.GaussianBlur(gray, (k, k), 0)
    return gray


# ------------------------------------------------------------ perceptual hash

def phash(gray: np.ndarray, hash_size: int = 8, highfreq_factor: int = 4) -> np.ndarray:
    """64-bit perceptual hash (DCT, median-thresholded low-frequency block).

    Matches `imagehash.phash` exactly on 185 of 200 real corpus frames; the rest
    differ by 2 of the 64 bits, where two DCT coefficients tie at the median.
    Thresholds quoted in Hamming-distance terms therefore transfer directly.
    The Lanczos resample is load-bearing for that agreement — resampling with
    `cv2.INTER_AREA` instead shifts 2-8 bits.
    """
    size = hash_size * highfreq_factor
    small = np.asarray(
        Image.fromarray(gray).resize((size, size), Image.LANCZOS)
    ).astype(np.float32)
    low = cv2.dct(small)[:hash_size, :hash_size]
    return (low > np.median(low)).flatten()


def phash_distance(a: np.ndarray, b: np.ndarray) -> float:
    """Normalised Hamming distance in [0, 1]."""
    return float(np.count_nonzero(a != b)) / a.size


# ---------------------------------------------------------------- single-frame

def edge_density(gray: np.ndarray, lo: int = 50, hi: int = 150) -> float:
    edges = cv2.Canny(gray, lo, hi)
    return float(np.count_nonzero(edges)) / edges.size


def sharpness(gray: np.ndarray) -> float:
    """Variance of the Laplacian.

    Only meaningful *within* one candidate window — the score is a function of
    how much edge content the scene happens to have, so a sharp photo of a
    blank wall scores below a blurred photo of a code editor. Never compare
    across scenes.
    """
    return float(cv2.Laplacian(gray, cv2.CV_64F).var())


def ink_coverage(gray: np.ndarray, tolerance: int = 24) -> float:
    """Fraction of pixels that differ from the background level.

    Used to detect erasure: a whiteboard being wiped is a large *drop* in ink,
    which a symmetric difference metric cannot distinguish from content being
    added.
    """
    background = float(np.median(gray))
    return float(np.count_nonzero(np.abs(gray.astype(np.int16) - background) > tolerance)) / gray.size


def luma_stats(gray: np.ndarray) -> tuple[float, float]:
    return float(gray.mean()), float(gray.std())


# ------------------------------------------------------------------ comparison

@dataclass
class ChangeMetrics:
    """Everything one frame-pair comparison produces.

    Recorded verbatim in frames.json so thresholds can be re-tuned later
    without re-running the pipeline.
    """

    changed_area: float = 0.0        # fraction of pixels beyond the noise tolerance
    hot_tiles: int = 0               # tiles whose mean delta exceeds tile_hot_delta
    total_tiles: int = 0
    hot_tile_fraction: float = 0.0
    max_tile_delta: float = 0.0
    mean_delta: float = 0.0          # the whole-frame metric, kept for comparison
    component_area: float = 0.0      # largest connected change blob, as a fraction
    component_extent: float = 0.0    # blob area / bbox area — low means speckle
    phash_distance: float = 0.0
    edge_delta: float = 0.0
    kind: str = "none"               # none | local | global_drift | cut

    def to_dict(self) -> dict:
        return {k: (round(v, 5) if isinstance(v, float) else v)
                for k, v in asdict(self).items()}


def compare(prev_gray: np.ndarray, gray: np.ndarray, cfg,
            prev_hash=None, cur_hash=None,
            prev_edges: float | None = None, cur_edges: float | None = None) -> ChangeMetrics:
    """Compare two prepared (grayscale, blurred) frames."""
    w = cfg.within_scene
    delta = cv2.absdiff(prev_gray, gray)

    mask = (delta > w.pixel_delta_tolerance).astype(np.uint8)
    k = w.morph_open_kernel if hasattr(w, "morph_open_kernel") else 3
    if k and k > 1:
        kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (k, k))
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, kernel)

    m = ChangeMetrics()
    m.changed_area = float(mask.sum()) / mask.size
    m.mean_delta = float(delta.mean())

    # --- tile grid: where did the change happen, not just how much ---
    cols, rows = w.tile_grid
    h, wd = delta.shape
    th, tw = h // rows, wd // cols
    if th > 0 and tw > 0:
        block = delta[:rows * th, :cols * tw].reshape(rows, th, cols, tw)
        tile_means = block.mean(axis=(1, 3))
        m.total_tiles = int(tile_means.size)
        m.max_tile_delta = float(tile_means.max())
        hot = tile_means > w.tile_hot_delta
        m.hot_tiles = int(hot.sum())
        m.hot_tile_fraction = m.hot_tiles / m.total_tiles

    # --- largest connected change blob, and how solid it is ---
    if mask.any():
        merged = mask
        mk = getattr(w, "component_merge_kernel", None)
        if mk:
            merged = cv2.dilate(mask, cv2.getStructuringElement(cv2.MORPH_RECT, tuple(mk)))
        n_labels, _labels, stats, _cent = cv2.connectedComponentsWithStats(merged, connectivity=8)
        if n_labels > 1:
            areas = stats[1:, cv2.CC_STAT_AREA]
            idx = int(np.argmax(areas)) + 1
            area = float(stats[idx, cv2.CC_STAT_AREA])
            bbox = float(stats[idx, cv2.CC_STAT_WIDTH] * stats[idx, cv2.CC_STAT_HEIGHT])
            m.component_area = area / merged.size
            m.component_extent = area / bbox if bbox > 0 else 0.0

    if prev_hash is not None and cur_hash is not None:
        m.phash_distance = phash_distance(prev_hash, cur_hash)
    if prev_edges is not None and cur_edges is not None:
        m.edge_delta = abs(cur_edges - prev_edges)

    m.kind = _classify(m, w)
    return m


def _classify(m: ChangeMetrics, w) -> str:
    """Separate a real localised change from a whole-frame drift.

    Three-way rule:
      few tiles hot, high magnitude   -> a localised content change
      most tiles hot                  -> a cut (whole frame replaced)
      most tiles warm but none hot    -> exposure/white-balance drift, ignore
    """
    if m.total_tiles == 0:
        return "none"
    if m.hot_tile_fraction >= w.global_drift_tile_fraction:
        return "cut"
    # Deliberately NOT gated on a tile being "hot". Text and line art spread
    # thinly across many tiles without pushing any single tile's mean delta over
    # the threshold — a whole handwritten line leaves every tile cold. The
    # connected-component area and extent tests are the real noise
    # discriminator; compression noise leaves no component at all once the
    # opening has run.
    if m.component_area >= w.min_component_area_fraction \
            and m.component_extent >= w.min_component_extent:
        return "local"
    if m.hot_tiles == 0 and m.mean_delta > w.pixel_delta_tolerance * 0.5:
        return "global_drift"
    return "none"


def is_significant(m: ChangeMetrics, cfg) -> tuple[bool, list[str]]:
    """Does this comparison represent new visual information?

    Returns the verdict plus the list of signals that fired, which is what ends
    up in the `reason` field of frames.json.
    """
    w = cfg.within_scene
    reasons: list[str] = []
    if m.kind == "global_drift":
        return False, ["global_drift_suppressed"]
    if m.kind == "cut":
        reasons.append("whole_frame_change")
    if m.kind == "local":
        reasons.append("localised_change")

    # The hash and edge signals only count when the pixels corroborate them.
    # Without this gate a static near-uniform frame (a wiped whiteboard, a blank
    # slide) fires `perceptual_change` on almost every comparison, because its
    # perceptual hash is decided by noise rather than by content.
    if m.changed_area >= w.min_evidence_area:
        if m.phash_distance >= w.phash_distance_threshold:
            reasons.append("perceptual_change")
        if m.edge_delta >= w.edge_density_delta:
            reasons.append("edge_density_change")
    return bool(reasons), reasons
