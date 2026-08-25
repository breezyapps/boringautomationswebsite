"""Pipeline orchestration.

Two independent branches run off one acquired video file:

    VideoSource.acquire_for_analysis()
             |
        +----+--------------------------+
        |                               |
    transcript branch              visual branch
    (captions, may fail)           (proxy -> detect -> select -> dedup)
        |                               |
        +----+--------------------------+
             |
        transcript.json, frames.json, contact_sheet.html

The visual branch never reads the transcript. It does not receive it as an
argument and does not import the transcript module — so it runs identically
whether captions exist, fail to download, or are disabled entirely.
"""

from __future__ import annotations

import json
import logging
import subprocess
import time
from dataclasses import asdict
from pathlib import Path

import cv2

from .config import Config
from .errors import ProcessingInterrupted, SpikeError, TranscriptUnavailable
from .output.contact_sheet import build_contact_sheet
from .output.frame_writer import frame_id, write_frames_json, write_image, write_rejected_json
from .output.transcript_writer import write_transcript
from .visual.decode import build_proxy
from .visual.deduplication import Deduplicator
from .visual.frame_selection import select_frame
from .visual.scene_detection import detect_scene_cuts
from .visual.visual_change_detection import (
    DetectionResult, detect_within_scene_changes, merge_events,
)

log = logging.getLogger(__name__)


def _score_coverage(cells: list, kept_frames: list, out_dir: Path, threshold: float) -> list:
    """Mark each filmstrip cell covered/uncovered by visual similarity.

    This is what makes the coverage view a false-negative detector rather than
    decoration: a cell that looks like nothing in the candidate set is content
    the downstream model would never see.
    """
    from .visual.metrics import phash, phash_distance

    kept_hashes = []
    for f in kept_frames:
        img = cv2.imread(str(out_dir / f["file"]), cv2.IMREAD_GRAYSCALE)
        if img is not None:
            kept_hashes.append((f["id"], phash(img)))
    for cell in cells:
        img = cv2.imread(str(out_dir / cell["file"]), cv2.IMREAD_GRAYSCALE)
        if img is None or not kept_hashes:
            cell["covered"], cell["distance"], cell["nearest"] = False, 1.0, ""
            continue
        h = phash(img)
        fid, dist = min(((i, phash_distance(kh, h)) for i, kh in kept_hashes),
                        key=lambda x: x[1])
        cell["distance"] = round(dist, 4)
        cell["nearest"] = fid
        cell["covered"] = dist <= threshold
    return cells


def _build_filmstrip(src: Path, out_dir: Path, interval: float, width: int) -> list:
    """Uniform thumbnails across the whole video, for the coverage view."""
    strip_dir = out_dir / "frames" / "filmstrip"
    strip_dir.mkdir(parents=True, exist_ok=True)
    for old in strip_dir.glob("*.jpg"):
        old.unlink()
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(src),
        "-vf", f"fps=1/{interval},scale={width}:-2", "-q:v", "6",
        str(strip_dir / "strip_%04d.jpg"),
    ]
    subprocess.run(cmd, capture_output=True, text=True)
    cells = []
    for i, path in enumerate(sorted(strip_dir.glob("*.jpg"))):
        cells.append({
            "t": round(i * interval, 3),
            "file": f"frames/filmstrip/{path.name}",
            "interval": interval,
        })
    return cells


def run_visual_pipeline(asset, out_dir: Path, cfg: Config, diagnostic: bool = False) -> dict:
    """The visual branch. Takes no transcript and cannot consult one."""
    t0 = time.time()
    work = out_dir / "work"
    work.mkdir(parents=True, exist_ok=True)

    proxy = build_proxy(asset.local_path, work / "proxy.mp4",
                        cfg.proxy.width, cfg.proxy.fps, cfg.proxy.crf)
    log.info("proxy: %dx%d @%.0ffps (%d frames) in %.1fs",
             proxy.width, proxy.height, proxy.fps, proxy.frame_count, proxy.build_seconds)

    cuts, scene_trace = ([], [])
    scene_seconds = 0.0
    if cfg.scene_detection.enabled:
        ts = time.time()
        cuts, scene_trace = detect_scene_cuts(proxy, cfg, work / "scene_stats.csv")
        scene_seconds = round(time.time() - ts, 2)

    # An empty result rather than None, so scene cuts still flow through when
    # within-scene detection is switched off for an A/B comparison.
    detection = (detect_within_scene_changes(proxy, cfg) if cfg.within_scene.enabled
                 else DetectionResult())
    merge_window = cfg.within_scene.compare_stride / cfg.proxy.fps
    events = merge_events(cuts, detection, merge_window=merge_window)

    # ---- frame selection + dedup ----
    ts = time.time()
    dedup = Deduplicator(cfg)
    frames_dir = out_dir / "frames"
    kept, rejected_records = [], []
    for ev in detection.rejected:
        rejected_records.append({
            "timestamp": ev.timestamp, "reason": ev.reason,
            "metrics": ev.metrics, "origin": ev.origin,
        })

    index = 0
    for ev in events:
        direction = "before" if "pre_erasure" in ev.reasons else "after"
        selected = select_frame(asset.local_path, ev.timestamp, cfg, direction)
        if selected is None:
            rejected_records.append({
                "timestamp": ev.timestamp, "reason": "decode_failed_at_timestamp",
                "metrics": ev.metrics, "origin": ev.origin,
            })
            continue
        candidate_id = frame_id(index + 1)
        verdict = dedup.check(candidate_id, selected.small_gray)
        if verdict.duplicate:
            rejected_records.append({
                "timestamp": selected.timestamp, "reason": "near_duplicate",
                "origin": ev.origin,
                "metrics": {"duplicate_of": verdict.duplicate_of,
                            "phash_distance": verdict.phash_distance,
                            "changed_area": verdict.changed_area},
            })
            continue

        index += 1
        candidate_id = frame_id(index)
        image = selected.image
        max_h = int(cfg.output.max_frame_height)
        if image.shape[0] > max_h:
            scale = max_h / image.shape[0]
            image = cv2.resize(image, (int(image.shape[1] * scale), max_h),
                               interpolation=cv2.INTER_AREA)
        path, size = write_image(frames_dir, candidate_id, image, cfg)
        kept.append({
            "id": candidate_id,
            "timestamp": selected.timestamp,
            "detected_at": ev.timestamp,
            "file": f"frames/{path.name}",
            "reason": ev.reasons,
            "origin": ev.origin,
            "metrics": ev.metrics,
            "selection": selected.selection,
            "direction": direction,
            "dedup": {"nearest_phash_distance": verdict.phash_distance,
                      "nearest_kept": verdict.duplicate_of},
            "width": int(image.shape[1]),
            "height": int(image.shape[0]),
            "bytes": size,
        })
    select_seconds = round(time.time() - ts, 2)

    total = round(time.time() - t0, 2)
    source_frames = int(asset.duration * (asset.fps or 25))
    run_meta = {
        "video_id": asset.video_id,
        "duration_s": round(asset.duration, 2),
        "source_fps": round(asset.fps, 3),
        "source_frame_count": source_frames,
        "proxy": {"width": proxy.width, "height": proxy.height, "fps": proxy.fps,
                  "frames": proxy.frame_count, "build_seconds": proxy.build_seconds},
        "scene_cuts": len(cuts),
        "within_scene_events": len(detection.events),
        "samples_examined": detection.samples_examined,
        "candidates_before_dedup": len(events),
        "candidates_kept": len(kept),
        "duplicates_dropped": sum(1 for r in rejected_records if r["reason"] == "near_duplicate"),
        "rejected_total": len(rejected_records),
        "reduction_ratio": round(source_frames / len(kept), 1) if kept else 0,
        "seconds_per_candidate": round(asset.duration / len(kept), 1) if kept else 0,
        "timings": {
            "proxy_build": proxy.build_seconds,
            "scene_detection": scene_seconds,
            "within_scene_detection": detection.seconds,
            "frame_selection_and_dedup": select_seconds,
            "total_visual": total,
        },
        "frames_bytes": sum(f["bytes"] for f in kept),
        "config": cfg.as_dict(),
    }

    return {
        "frames": kept,
        "rejected": rejected_records,
        "run_meta": run_meta,
        "trace": detection.trace,
        "scene_trace": scene_trace,
        "proxy": proxy,
    }


def analyse(source, out_dir: Path, cfg: Config, diagnostic: bool = False,
            skip_transcript: bool = False) -> dict:
    """Acquire, run both branches, write every output."""
    out_dir.mkdir(parents=True, exist_ok=True)
    started = time.time()

    asset = source.acquire_for_analysis(out_dir / "work")
    log.info("video: %s (%.1fs, %dx%d, %s)", asset.title or asset.video_id,
             asset.duration, asset.width, asset.height, asset.format_note)

    # ---- transcript branch (independent; failure is not fatal) ----
    transcript, transcript_error = None, None
    if not skip_transcript and asset.source == "youtube":
        from .youtube.transcript_source import YoutubeTranscriptSource
        try:
            transcript = YoutubeTranscriptSource(asset.video_id, cfg).fetch()
            log.info("transcript: %d segments (%s, %s)", len(transcript.segments),
                     transcript.language_code, transcript.caption_type)
        except SpikeError as exc:
            transcript_error = exc
            log.warning("transcript unavailable: %s", exc.message)
    elif asset.source != "youtube":
        transcript_error = TranscriptUnavailable(
            "Local file source: no captions to retrieve.",
            remedy="Expected. The visual pipeline is unaffected.")

    # ---- visual branch ----
    try:
        visual = run_visual_pipeline(asset, out_dir, cfg, diagnostic)
    except KeyboardInterrupt as exc:
        raise ProcessingInterrupted("Interrupted during visual analysis.") from exc

    write_transcript(out_dir, transcript, asset, transcript_error)

    filmstrip = _build_filmstrip(asset.local_path, out_dir,
                                 cfg.output.filmstrip_interval_s,
                                 cfg.output.filmstrip_thumb_width)
    filmstrip = _score_coverage(filmstrip, visual["frames"], out_dir,
                                cfg.output.coverage_phash_threshold)
    uncovered = [c for c in filmstrip if not c["covered"]]
    visual["run_meta"]["coverage"] = {
        "filmstrip_cells": len(filmstrip),
        "cells_covered": len(filmstrip) - len(uncovered),
        "coverage_fraction": round(1 - len(uncovered) / len(filmstrip), 4) if filmstrip else 0.0,
        "uncovered_timestamps": [c["t"] for c in uncovered][:80],
        "phash_threshold": cfg.output.coverage_phash_threshold,
    }
    visual["run_meta"]["filmstrip_interval_s"] = cfg.output.filmstrip_interval_s
    visual["run_meta"]["transcript_available"] = transcript is not None
    visual["run_meta"]["total_seconds"] = round(time.time() - started, 2)

    write_frames_json(out_dir, visual["frames"], visual["run_meta"])
    write_rejected_json(out_dir, visual["rejected"])
    (out_dir / "work" / "signal_trace.json").write_text(
        json.dumps({"within_scene": visual["trace"], "scene_detector": visual["scene_trace"]}))

    build_contact_sheet(
        out_dir,
        asset=asset,
        frames=visual["frames"],
        rejected=visual["rejected"],
        filmstrip=filmstrip,
        transcript_segments=[asdict(s) for s in transcript.segments] if transcript else [],
        run_meta=visual["run_meta"],
        trace=visual["trace"],
        diagnostic=diagnostic,
    )
    return visual
