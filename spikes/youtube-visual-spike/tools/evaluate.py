#!/usr/bin/env python3
"""Score a pipeline run against a ground-truth file.

Metrics, recall-weighted by design (missing a diagram is far worse than keeping
two similar screenshots, so precision is reported but never optimised toward):

  recall_all        distinct ground-truth states with >=1 candidate inside their
                    on-screen window (+/- tolerance)
  recall_high       the same, restricted to information-bearing states
  missed_high       the headline number: how many important visual states the
                    downstream model would never see, and which ones
  redundancy        matched candidates per covered state (1.0 = no redundancy)
  unmatched         candidates matching no annotated state (reported, not penalised)
  compression       source frames per retained candidate

A state may occur several times (a talking-head shot returns after each B-roll
insert); occurrences share a state_id, so recall counts distinct *information*
rather than screen time.

    python tools/evaluate.py output/ corpus/B_slide_deck.groundtruth.json
    python tools/evaluate.py --runs runs/*/ --json report.json
"""

from __future__ import annotations

import argparse
import glob
import json
from pathlib import Path

# Tolerance is deliberately tight. The ground truth here is exact by
# construction (the corpus generator knows precisely when each state is on
# screen) and every saved frame carries its true presentation timestamp, so a
# candidate should be credited to the state that is ACTUALLY ON SCREEN at that
# moment. A wide window would let one frame near a boundary be credited to both
# the state before it and the state after it, inflating recall in the one
# direction this evaluation must not be generous about.
#
# Use a wider value (~2s) only for human-annotated ground truth, where the
# annotated boundaries are themselves imprecise.
TOLERANCE = 0.25


def _match(t: float, occurrences, tol: float) -> bool:
    """True when the candidate falls inside a window the state is on screen."""
    return any(start - tol <= t <= end + tol for start, end in occurrences)


def evaluate(run_dir: Path, gt_path: Path, tol: float = TOLERANCE) -> dict:
    frames_doc = json.loads((run_dir / "frames.json").read_text())
    gt = json.loads(gt_path.read_text())
    run = frames_doc.get("run", {})
    candidates = [f["timestamp"] for f in frames_doc["frames"]]

    states = gt["states"]
    high = [s for s in states if s["importance"] == "high"]

    covered, missed_high = set(), []
    for s in states:
        if any(_match(t, s["occurrences"], tol) for t in candidates):
            covered.add(s["state_id"])
        elif s["importance"] == "high":
            missed_high.append({"state_id": s["state_id"], "label": s["label"],
                                "at": s["occurrences"][0][0]})

    matched = [t for t in candidates
               if any(_match(t, s["occurrences"], tol) for s in states)]
    covered_high = sum(1 for s in high if s["state_id"] in covered)
    source_frames = run.get("source_frame_count") or int(gt["duration"] * gt.get("fps", 25))

    return {
        "video_id": gt["video_id"],
        "category": gt["category"],
        "duration_s": gt["duration"],
        "source_frame_count": source_frames,
        "gt_states_total": len(states),
        "gt_states_high": len(high),
        "candidates_kept": len(candidates),
        "candidates_before_dedup": run.get("candidates_before_dedup", 0),
        "duplicates_dropped": run.get("duplicates_dropped", 0),
        "scene_cuts": run.get("scene_cuts", 0),
        "within_scene_events": run.get("within_scene_events", 0),
        "recall_all": round(len(covered) / len(states), 4) if states else 0.0,
        "recall_high": round(covered_high / len(high), 4) if high else 0.0,
        "missed_high_count": len(missed_high),
        "missed_high": missed_high,
        "redundancy": round(len(matched) / len(covered), 2) if covered else 0.0,
        "unmatched_candidates": len(candidates) - len(matched),
        "compression_ratio": round(source_frames / len(candidates), 1) if candidates else 0.0,
        "seconds_per_candidate": round(gt["duration"] / len(candidates), 1) if candidates else 0.0,
        "processing_seconds": run.get("total_seconds", run.get("timings", {}).get("total_visual", 0)),
        "realtime_factor": round(gt["duration"] / run["total_seconds"], 1)
                           if run.get("total_seconds") else 0.0,
        "frames_bytes": run.get("frames_bytes", 0),
        "tolerance_s": tol,
    }


def format_table(rows: list) -> str:
    head = (f"{'video':<24}{'type':<21}{'dur':>6}{'cand':>6}{'states':>8}"
            f"{'rec_all':>9}{'rec_hi':>8}{'missed':>8}{'redund':>8}{'1:N':>8}{'x rt':>7}")
    lines = [head, "-" * len(head)]
    for r in rows:
        lines.append(
            f"{r['video_id']:<24}{r['category']:<21}{r['duration_s']:>6.0f}"
            f"{r['candidates_kept']:>6}{r['gt_states_high']:>8}"
            f"{r['recall_all']:>9.2f}{r['recall_high']:>8.2f}"
            f"{r['missed_high_count']:>8}{r['redundancy']:>8.2f}"
            f"{r['compression_ratio']:>8.0f}{r['realtime_factor']:>7.1f}")
    if rows:
        n = len(rows)
        lines.append("-" * len(head))
        lines.append(
            f"{'TOTAL / mean':<24}{'':<21}{sum(r['duration_s'] for r in rows):>6.0f}"
            f"{sum(r['candidates_kept'] for r in rows):>6}"
            f"{sum(r['gt_states_high'] for r in rows):>8}"
            f"{sum(r['recall_all'] for r in rows) / n:>9.2f}"
            f"{sum(r['recall_high'] for r in rows) / n:>8.2f}"
            f"{sum(r['missed_high_count'] for r in rows):>8}"
            f"{sum(r['redundancy'] for r in rows) / n:>8.2f}"
            f"{sum(r['compression_ratio'] for r in rows) / n:>8.0f}"
            f"{sum(r['realtime_factor'] for r in rows) / n:>7.1f}")
    return "\n".join(lines)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dir", nargs="?", help="a single run directory")
    ap.add_argument("groundtruth", nargs="?", help="its ground-truth json")
    ap.add_argument("--runs", nargs="*", default=[],
                    help="run directories; ground truth is matched by video id")
    ap.add_argument("--corpus", default="corpus", help="where the ground-truth files live")
    ap.add_argument("--tolerance", type=float, default=TOLERANCE)
    ap.add_argument("--json", help="also write the full report here")
    args = ap.parse_args(argv)

    pairs = []
    if args.run_dir and args.groundtruth:
        pairs.append((Path(args.run_dir), Path(args.groundtruth)))
    for pattern in args.runs:
        for d in sorted(glob.glob(pattern)):
            run = Path(d)
            if not (run / "frames.json").exists():
                continue
            vid = json.loads((run / "frames.json").read_text())["run"]["video_id"]
            gt = Path(args.corpus) / f"{vid}.groundtruth.json"
            if gt.exists():
                pairs.append((run, gt))
    if not pairs:
        ap.error("no run/ground-truth pairs found")

    rows = [evaluate(run, gt, args.tolerance) for run, gt in pairs]
    print(format_table(rows))
    misses = [(r["video_id"], m) for r in rows for m in r["missed_high"]]
    if misses:
        print(f"\nMissed important visual states ({len(misses)}):")
        for vid, m in misses:
            print(f"  {vid:<24} t={m['at']:>7.1f}  {m['state_id']:<18} {m['label']}")
    else:
        print("\nNo important visual states were missed.")
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=2))
        print(f"\nwrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
