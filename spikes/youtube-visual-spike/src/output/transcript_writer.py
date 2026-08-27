"""Writes transcript.json."""

from __future__ import annotations

import json
from pathlib import Path


def write_transcript(out_dir: Path, transcript, asset, error=None) -> Path:
    """Always writes the file, even when no captions exist.

    A missing transcript is a recorded outcome with a reason, not an absent
    file — so a downstream consumer can tell "no captions" apart from "the run
    did not get that far".
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "transcript.json"

    payload = {
        "video_id": asset.video_id,
        "title": asset.title,
        "uploader": asset.uploader,
        "webpage_url": asset.webpage_url,
        "duration": round(asset.duration, 3),
        "available": transcript is not None,
    }
    if transcript is not None:
        payload.update(transcript.to_dict())
    else:
        payload.update({
            "language": None,
            "language_code": None,
            "caption_type": None,
            "retrieved_via": None,
            "segment_count": 0,
            "segments": [],
            "failure": error.as_dict() if error else {"error": "unknown"},
        })

    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False))
    return path
