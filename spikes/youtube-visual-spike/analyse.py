#!/usr/bin/env python3
"""Technical spike: YouTube transcript + visual candidate frame extraction.

    python analyse.py "https://www.youtube.com/watch?v=..."
    python analyse.py --local corpus/B_slide_deck.mp4 --diagnostic

Produces, under the output directory:

    transcript.json     timestamped segments plus caption metadata
    frames.json         candidate frames with the reasons and scores behind each
    rejected.json       what was considered and dropped, and why
    frames/             the candidate images, plus a uniform filmstrip
    contact_sheet.html  the manual evaluation surface
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from src.config import Config                     # noqa: E402
from src.errors import SpikeError                 # noqa: E402
from src.pipeline import analyse                  # noqa: E402
from src.youtube.video_source import (            # noqa: E402
    LocalFileVideoSource, YoutubeVideoSource,
)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("url", nargs="?", help="YouTube URL or bare 11-character video ID")
    ap.add_argument("--local", help="analyse a local video file instead (no network)")
    ap.add_argument("--out", default="output", help="output directory (default: output)")
    ap.add_argument("--config", help="path to a config file (default: ./config.yaml)")
    ap.add_argument("--set", action="append", default=[], metavar="KEY=VALUE",
                    help="override a config value, e.g. --set within_scene.tile_hot_delta=30")
    ap.add_argument("--diagnostic", action="store_true",
                    help="include rejected candidates in the contact sheet")
    ap.add_argument("--skip-transcript", action="store_true",
                    help="visual pipeline only (proves it needs no transcript)")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args(argv)

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(levelname)-7s %(name)s: %(message)s", stream=sys.stderr)
    logging.getLogger("PIL").setLevel(logging.WARNING)

    if not args.url and not args.local:
        ap.error("give a YouTube URL, or --local PATH")

    try:
        cfg = Config.load(args.config, args.set)
    except (ValueError, OSError) as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        return 2

    out_dir = Path(args.out)
    try:
        source = (LocalFileVideoSource(args.local, cfg) if args.local
                  else YoutubeVideoSource(args.url, cfg))
        result = analyse(source, out_dir, cfg,
                         diagnostic=args.diagnostic,
                         skip_transcript=args.skip_transcript)
    except SpikeError as exc:
        print(f"\n{type(exc).__name__}: {exc.message}", file=sys.stderr)
        if exc.remedy:
            print(f"  what to do: {exc.remedy}", file=sys.stderr)
        if exc.cause_detail:
            print(f"  underlying: {exc.cause_detail[:400]}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("\nInterrupted. Partial output is in "
              f"{out_dir}; re-run to regenerate.", file=sys.stderr)
        return 130

    meta = result["run_meta"]
    print(f"\n{meta['candidates_kept']} candidate frames from "
          f"{meta['source_frame_count']:,} source frames "
          f"(1 per {meta['seconds_per_candidate']}s, reduction 1:{meta['reduction_ratio']:,.0f})")
    print(f"  {meta['scene_cuts']} scene cuts · {meta['within_scene_events']} within-scene events "
          f"· {meta['duplicates_dropped']} dropped as duplicates")
    print(f"  processed in {meta['total_seconds']:.1f}s "
          f"({meta['duration_s'] / max(meta['total_seconds'], 0.01):.1f}x realtime)")
    print(f"  open {out_dir / 'contact_sheet.html'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
