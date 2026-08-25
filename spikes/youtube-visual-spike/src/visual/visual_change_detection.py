"""Categories B and C: meaningful change *inside* an apparent scene, plus
sparse safety sampling of long stable stretches.

This is the part conventional scene detection cannot do. Measured on the test
corpus, the best-performing PySceneDetect configuration finds 9/13 slide
changes, 11/14 software-tutorial states and 5/16 progressive-diagram steps,
because every detector it ships reduces the frame to a single whole-frame
statistic. A 200x100 dialog on a 1280x720 screen moves such a statistic by
about 2 units out of 255.

Four independent signals run here, none of which touch the transcript:

  localised change   a tile grid plus a connected-component test on the change
                     mask — spatial concentration is what separates a real edit
                     from compression noise and from exposure drift
  accumulated drift  change measured against the LAST EMITTED frame rather than
                     the previous sample, which is the only way to catch slow
                     accretion (a whiteboard filling one stroke at a time, where
                     every individual sample delta is below any threshold)
  pre-erasure        a large drop in ink coverage means content is about to be
                     lost forever, so the frame *before* the drop is captured
  safety sample      a floor on coverage when nothing has fired for a long time
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field

import numpy as np

from .decode import ProxyVideo, iter_frames
from .metrics import (
    ChangeMetrics, compare, edge_density, ink_coverage, is_significant, phash, prepare,
)

log = logging.getLogger(__name__)


@dataclass
class ChangeEvent:
    timestamp: float
    reasons: list
    metrics: dict
    origin: str                      # within_scene | drift | pre_erasure | safety | scene_cut

    def merge_reason(self, reason: str) -> None:
        if reason not in self.reasons:
            self.reasons.append(reason)


@dataclass
class RejectedEvent:
    timestamp: float
    reason: str
    metrics: dict
    origin: str


@dataclass
class _Feat:
    t: float
    gray: np.ndarray
    hash: np.ndarray
    edges: float
    ink: float


@dataclass
class _Pending:
    t: float
    base: _Feat          # the frame before the change
    at: _Feat            # the frame the change was first seen on
    metrics: ChangeMetrics
    reasons: list
    resolve_at: int


@dataclass
class DetectionResult:
    events: list = field(default_factory=list)
    rejected: list = field(default_factory=list)
    trace: list = field(default_factory=list)
    samples_examined: int = 0
    seconds: float = 0.0


def detect_within_scene_changes(proxy: ProxyVideo, cfg) -> DetectionResult:
    import time

    t0 = time.time()
    w, d, er, safety = cfg.within_scene, cfg.drift, cfg.erasure, cfg.safety_sampling
    stride = max(1, int(w.compare_stride))

    result = DetectionResult()
    prev: _Feat | None = None
    ref: _Feat | None = None          # last emitted frame — the drift reference
    pending: _Pending | None = None
    settled = True                    # is the picture currently holding still?
    settled_since: float | None = None
    last_emit_t = -1e9
    sample_index = 0

    def emit(t: float, reasons: list, metrics: ChangeMetrics | None, origin: str,
             feat: _Feat | None) -> None:
        nonlocal ref, last_emit_t
        result.events.append(ChangeEvent(
            timestamp=round(t, 3),
            reasons=list(reasons),
            metrics=metrics.to_dict() if metrics else {},
            origin=origin,
        ))
        last_emit_t = t
        if feat is not None:
            ref = feat

    for index, t, frame in iter_frames(proxy.path):
        if index % stride:
            continue
        gray = prepare(frame, w.blur_kernel)
        cur = _Feat(t=t, gray=gray, hash=phash(gray),
                    edges=edge_density(gray), ink=ink_coverage(gray))
        sample_index += 1
        result.samples_examined += 1

        if prev is not None:
            m = compare(prev.gray, gray, cfg, prev.hash, cur.hash, prev.edges, cur.edges)
            result.trace.append({
                "t": round(t, 3),
                "mean_delta": round(m.mean_delta, 4),
                "changed_area": round(m.changed_area, 5),
                "hot_tiles": m.hot_tiles,
                "component_area": round(m.component_area, 5),
                "phash_distance": round(m.phash_distance, 4),
                "edge_delta": round(m.edge_delta, 5),
                "kind": m.kind,
            })

            # --- content about to be erased: keep the state before the wipe ---
            if er.enabled and prev.ink >= er.min_ink_coverage:
                drop = (prev.ink - cur.ink) / prev.ink
                if drop >= er.ink_drop_fraction:
                    emit(prev.t, ["pre_erasure"], m, "pre_erasure", prev)

            significant, reasons = is_significant(m, cfg)
            settled = not significant
            if settled:
                if settled_since is None:
                    settled_since = t
            else:
                settled_since = None
            if significant and pending is None:
                pending = _Pending(t=t, base=prev, at=cur, metrics=m, reasons=reasons,
                                   resolve_at=sample_index + max(1, int(w.persistence_samples)))
            elif not significant and m.kind == "global_drift":
                result.rejected.append(RejectedEvent(
                    round(t, 3), "global_drift", m.to_dict(), "within_scene"))

        # --- persistence AND settling ---
        # Two questions, and a candidate has to answer yes to both:
        #   has the change stuck?      base -> now must still differ
        #   has it settled?            the moment of change -> now must NOT differ
        # The second is what separates a new visual state from continuous
        # motion. A slide change, a new diagram element or an opened dialog
        # reaches a new state and stays there. A speaker's head and mouth never
        # stop moving, so every sample differs from the last and, without this
        # test, every one of them looks like fresh information.
        if pending is not None and sample_index >= pending.resolve_at:
            m2 = compare(pending.base.gray, gray, cfg, pending.base.hash, cur.hash,
                         pending.base.edges, cur.edges)
            still_there, _ = is_significant(m2, cfg)
            m3 = compare(pending.at.gray, gray, cfg, pending.at.hash, cur.hash,
                         pending.at.edges, cur.edges)
            still_moving, _ = is_significant(m3, cfg)
            if still_there and not still_moving:
                emit(pending.t, pending.reasons, pending.metrics, "within_scene", cur)
            elif not still_there:
                result.rejected.append(RejectedEvent(
                    round(pending.t, 3), "transient_change_did_not_persist",
                    pending.metrics.to_dict(), "within_scene"))
            else:
                result.rejected.append(RejectedEvent(
                    round(pending.t, 3), "continuous_motion_never_settled",
                    m3.to_dict(), "within_scene"))
            pending = None

        # --- accumulated drift since the last emitted frame ---
        # Only from a settled picture. Drift measured mid-motion is just the
        # subject moving: on a talking head every sample drifts from the last
        # kept frame, which without this test yields a candidate every few
        # seconds for a shot that never changes.
        held_long_enough = (settled_since is not None
                            and (t - settled_since) >= getattr(d, "hold_s", 0.0))
        if d.enabled and ref is not None and pending is None and held_long_enough:
            dm = compare(ref.gray, gray, cfg, ref.hash, cur.hash, ref.edges, cur.edges)
            if dm.kind != "global_drift" and (
                dm.changed_area >= d.changed_area_fraction
                or dm.phash_distance >= d.phash_distance
            ):
                emit(t, ["accumulated_drift"], dm, "drift", cur)
                settled_since = t

        # --- coverage floor for long visually stable stretches ---
        if safety.enabled and (t - last_emit_t) >= safety.max_gap_s:
            emit(t, ["safety_sample"], None, "safety", cur)

        if ref is None:
            ref = cur
            if not result.events:
                emit(t, ["first_frame"], None, "within_scene", cur)
        prev = cur

    result.seconds = round(time.time() - t0, 2)
    log.info("within-scene: %d events, %d rejected, %d samples in %.1fs",
             len(result.events), len(result.rejected), result.samples_examined, result.seconds)
    return result


def merge_events(scene_cuts, detection: DetectionResult, merge_window: float) -> list:
    """Combine scene cuts and within-scene events into one ordered candidate list.

    Events closer together than `merge_window` collapse into one candidate that
    carries the union of their reasons, so a hard cut that both detectors saw is
    one candidate labelled with both rather than two near-identical frames.
    """
    events = list(detection.events)
    for cut in scene_cuts:
        events.append(ChangeEvent(
            timestamp=round(cut.timestamp, 3),
            reasons=[f"{cut.detector}_scene_change"],
            metrics={"detector_score": cut.score} if cut.score else {},
            origin="scene_cut",
        ))
    events.sort(key=lambda e: e.timestamp)

    def looks_backward(e) -> bool:
        return "pre_erasure" in e.reasons

    merged: list = []
    for ev in events:
        # A pre-erasure event points at the state BEFORE the change and every
        # other event points at the state after it. Merging them keeps only one
        # side, and a transition to a sparser slide reads as an erasure — so the
        # merged candidate would capture the outgoing slide and lose the
        # incoming one entirely.
        if merged and (ev.timestamp - merged[-1].timestamp) <= merge_window \
                and looks_backward(ev) == looks_backward(merged[-1]):
            for reason in ev.reasons:
                merged[-1].merge_reason(reason)
            for key, value in ev.metrics.items():
                merged[-1].metrics.setdefault(key, value)
            if merged[-1].origin != "scene_cut" and ev.origin == "scene_cut":
                merged[-1].origin = "scene_cut"
        else:
            merged.append(ev)
    return merged
