#!/usr/bin/env python3
"""Compare approaches under the decision rule in docs/EVALUATION.md.

Lexicographic, recall first:
  1. fewer missed important states, summed across the corpus, wins outright
  2. if tied, higher overall recall wins (a one-state swing counts as a tie)
  3. only if recall is genuinely tied, fewer candidates wins
  4. a regression on ANY single video is a blocker regardless of the average

    python tools/compare.py runs/A runs/B
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))

from evaluate import evaluate  # noqa: E402


def load(root: Path, corpus: Path) -> tuple[dict, dict]:
    meta = {}
    approach_file = root / "approach.json"
    if approach_file.exists():
        meta = json.loads(approach_file.read_text())
    rows = {}
    for run in sorted(p for p in root.iterdir() if (p / "frames.json").exists()):
        vid = json.loads((run / "frames.json").read_text())["run"]["video_id"]
        gt = corpus / f"{vid}.groundtruth.json"
        if gt.exists():
            rows[vid] = evaluate(run, gt)
    return meta, rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("roots", nargs="+")
    ap.add_argument("--corpus", default="corpus")
    ap.add_argument("--json", help="write the full comparison here")
    args = ap.parse_args(argv)

    corpus = Path(args.corpus)
    loaded = [(Path(r).name, *load(Path(r), corpus)) for r in args.roots]
    videos = sorted({v for _n, _m, rows in loaded for v in rows})

    print("Missed important visual states (lower is better)\n")
    head = f"{'approach':<16}" + "".join(f"{v.split('_')[0]:>6}" for v in videos) + \
           f"{'TOTAL':>8}{'recall':>9}{'cands':>7}"
    print(head); print("-" * len(head))
    summary = []
    for name, _meta, rows in loaded:
        missed = [rows[v]["missed_high_count"] if v in rows else -1 for v in videos]
        total = sum(m for m in missed if m >= 0)
        rec = sum(rows[v]["recall_all"] for v in rows) / max(len(rows), 1)
        cands = sum(rows[v]["candidates_kept"] for v in rows)
        print(f"{name:<16}" + "".join(f"{m:>6}" for m in missed) +
              f"{total:>8}{rec:>9.3f}{cands:>7}")
        summary.append({"approach": name, "missed_total": total, "recall": rec,
                        "candidates": cands, "per_video": rows})

    print("\nCandidates kept per video\n")
    head2 = f"{'approach':<16}" + "".join(f"{v.split('_')[0]:>6}" for v in videos) + f"{'TOTAL':>8}"
    print(head2); print("-" * len(head2))
    for name, _meta, rows in loaded:
        counts = [rows[v]["candidates_kept"] if v in rows else 0 for v in videos]
        print(f"{name:<16}" + "".join(f"{c:>6}" for c in counts) + f"{sum(counts):>8}")

    best = min(summary, key=lambda s: (s["missed_total"], -s["recall"], s["candidates"]))
    print(f"\nWinner under the decision rule: {best['approach']} "
          f"({best['missed_total']} missed, recall {best['recall']:.3f}, "
          f"{best['candidates']} candidates)")

    baseline = summary[0]
    for s in summary[1:]:
        regressions = [v for v in videos
                       if v in s["per_video"] and v in baseline["per_video"]
                       and s["per_video"][v]["missed_high_count"]
                       > baseline["per_video"][v]["missed_high_count"]]
        if regressions:
            print(f"  blocker: {s['approach']} regresses on {', '.join(regressions)}")

    if args.json:
        Path(args.json).write_text(json.dumps(
            [{k: v for k, v in s.items()} for s in summary], indent=2))
        print(f"\nwrote {args.json}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
