"""Writes the candidate frames and frames.json."""

from __future__ import annotations

import json
from pathlib import Path

import cv2


def frame_id(index: int) -> str:
    return f"frame_{index:04d}"


def write_image(out_dir: Path, name: str, image, cfg) -> tuple[Path, int]:
    out_dir.mkdir(parents=True, exist_ok=True)
    ext = cfg.output.frame_format.lower()
    path = out_dir / f"{name}.{ext}"
    if ext in ("jpg", "jpeg"):
        params = [cv2.IMWRITE_JPEG_QUALITY, int(cfg.output.jpeg_quality)]
    elif ext == "png":
        params = [cv2.IMWRITE_PNG_COMPRESSION, 6]
    else:
        params = []
    cv2.imwrite(str(path), image, params)
    return path, path.stat().st_size


def write_frames_json(out_dir: Path, records: list, run_meta: dict) -> Path:
    path = out_dir / "frames.json"
    path.write_text(json.dumps({"run": run_meta, "frames": records}, indent=2))
    return path


def write_rejected_json(out_dir: Path, records: list) -> Path:
    path = out_dir / "rejected.json"
    path.write_text(json.dumps({"rejected": records}, indent=2))
    return path
