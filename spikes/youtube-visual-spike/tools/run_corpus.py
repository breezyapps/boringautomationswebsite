#!/usr/bin/env python3
"""Run one named configuration across the whole corpus, then score it.

Holding the corpus, the ground truth, the tolerance and the matching code
constant, and varying only the detector configuration, is what makes two
approaches comparable.

    python tools/run_corpus.py --approach B --out runs/B
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

APPROACHES = {
    # Roughly what a conventional tool does: shot-boundary detection, a frame
    # taken just after each cut, perceptual dedup.
    "A": {
        "label": "AdaptiveDetector + perceptual dedup",
        "overrides": [
            "within_scene.enabled=false",
            "drift.enabled=false",
            "erasure.enabled=false",
            "safety_sampling.enabled=false",
            "frame_selection.stability_enabled=false",
        ],
    },
    # Everything: scene cuts, tiled/connected-component within-scene detection,
    # accumulated drift, pre-erasure capture, safety sampling, settle-window
    # stability selection, perceptual dedup.
    "B": {
        "label": "scene cuts + within-scene + drift + erasure + safety + stability + dedup",
        "overrides": [],
    },
    # Isolates the contribution of the settle/stability search alone.
    "B-nostability": {
        "label": "as B, but the frame is taken at a fixed offset after the event",
        "overrides": ["frame_selection.stability_enabled=false"],
    },
    # Isolates the contribution of within-scene detection alone.
    "B-noswithin": {
        "label": "as B, but without within-scene / drift / erasure detection",
        "overrides": ["within_scene.enabled=false", "drift.enabled=false",
                      "erasure.enabled=false"],
    },
}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--approach", required=True, choices=sorted(APPROACHES))
    ap.add_argument("--corpus", default="corpus")
    ap.add_argument("--out", required=True)
    ap.add_argument("--videos", default="")
    args = ap.parse_args(argv)

    spec = APPROACHES[args.approach]
    corpus = Path(args.corpus)
    out_root = Path(args.out)
    out_root.mkdir(parents=True, exist_ok=True)

    videos = sorted(corpus.glob("*.mp4"))
    if args.videos:
        want = {v.strip() for v in args.videos.split(",")}
        videos = [v for v in videos if v.stem in want or v.stem[0] in want]

    print(f"approach {args.approach}: {spec['label']}")
    started = time.time()
    for video in videos:
        run_dir = out_root / video.stem
        cmd = [sys.executable, str(ROOT / "analyse.py"), "--local", str(video),
               "--out", str(run_dir), "--diagnostic"]
        for ov in spec["overrides"]:
            cmd += ["--set", ov]
        t0 = time.time()
        proc = subprocess.run(cmd, cwd=ROOT, capture_output=True, text=True)
        if proc.returncode != 0:
            print(f"  {video.stem}: FAILED\n{proc.stderr[-800:]}")
            continue
        print(f"  {video.stem:<26} {time.time() - t0:6.1f}s  "
              f"{proc.stdout.strip().splitlines()[0] if proc.stdout.strip() else ''}")

    (out_root / "approach.json").write_text(json.dumps(
        {"approach": args.approach, "label": spec["label"],
         "overrides": spec["overrides"], "seconds": round(time.time() - started, 1)}, indent=2))
    print(f"total {time.time() - started:.0f}s -> {out_root}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
