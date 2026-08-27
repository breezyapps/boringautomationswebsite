"""Frame decoding.

Everything reads frames through ffmpeg's `fps`/`scale` filters piped as raw
video. Two reasons:

* the resolution reduction happens before the pixels cross into Python, so we
  never pay to construct arrays for pixels we are about to throw away;
* the `fps` filter emits a constant frame rate, so frame *n* is at exactly
  ``n / fps`` seconds. Timestamps are derived, not guessed.

For the settle-window decode we additionally pass ``-copyts`` and the
``showinfo`` filter and parse the real presentation timestamp of every frame,
so a saved screenshot's recorded timestamp is the frame's actual position in
the source rather than the value we asked for.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator

import numpy as np

from ..errors import DependencyMissing, VideoDecodeFailed

_SHOWINFO_RE = re.compile(r"pts_time:([0-9]+\.?[0-9]*)")


def require_ffmpeg() -> None:
    for binary in ("ffmpeg", "ffprobe"):
        if not shutil.which(binary):
            raise DependencyMissing(f"`{binary}` is not on PATH.")


@dataclass
class ProxyVideo:
    """The downscaled constant-frame-rate copy every detector reads."""

    path: Path
    width: int
    height: int
    fps: float
    frame_count: int
    source_duration: float
    build_seconds: float

    def timestamp(self, index: int) -> float:
        return index / self.fps


def build_proxy(src: Path, dest: Path, width: int, fps: float, crf: int = 18) -> ProxyVideo:
    """Render one downscaled CFR proxy, shared by all detectors.

    Sharing a single proxy (rather than each detector decoding the source with
    its own settings) is what makes two detector configurations comparable:
    they are guaranteed to have seen identical pixels.
    """
    import time

    require_ffmpeg()
    dest.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.time()
    cmd = [
        "ffmpeg", "-y", "-loglevel", "error", "-i", str(src),
        "-vf", f"fps={fps},scale={width}:-2:flags=area",
        "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", str(crf),
        "-pix_fmt", "yuv420p", str(dest),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0 or not dest.exists():
        raise VideoDecodeFailed(
            f"Could not build an analysis proxy from {src.name}.",
            cause=proc.stderr.strip()[:800])

    from ..youtube.video_source import probe

    meta = probe(dest)
    src_meta = probe(src)
    return ProxyVideo(
        path=dest,
        width=meta["width"],
        height=meta["height"],
        fps=fps,
        frame_count=meta["nb_frames"] or int(src_meta["duration"] * fps),
        source_duration=src_meta["duration"],
        build_seconds=round(time.time() - t0, 2),
    )


def iter_frames(path: Path, width: int | None = None, fps: float | None = None
                ) -> Iterator[tuple[int, float, np.ndarray]]:
    """Yield ``(index, timestamp_seconds, bgr_frame)`` for the whole file.

    If `fps` is None the file's own rate is used; the proxy is already CFR so
    the common case needs no resampling filter at all.
    """
    require_ffmpeg()
    from ..youtube.video_source import probe

    meta = probe(path)
    out_fps = fps or meta["fps"]
    filters = []
    if fps:
        filters.append(f"fps={fps}")
    if width and width != meta["width"]:
        filters.append(f"scale={width}:-2:flags=area")
        out_w = width
        out_h = int(round(meta["height"] * width / meta["width"] / 2)) * 2
    else:
        out_w, out_h = meta["width"], meta["height"]

    cmd = ["ffmpeg", "-loglevel", "error", "-i", str(path)]
    if filters:
        cmd += ["-vf", ",".join(filters)]
    cmd += ["-f", "rawvideo", "-pix_fmt", "bgr24", "-"]

    frame_bytes = out_w * out_h * 3
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    index = 0
    try:
        while True:
            buf = proc.stdout.read(frame_bytes)
            if not buf or len(buf) < frame_bytes:
                break
            frame = np.frombuffer(buf, dtype=np.uint8).reshape(out_h, out_w, 3)
            yield index, index / out_fps, frame
            index += 1
    finally:
        if proc.stdout:
            proc.stdout.close()
        stderr = proc.stderr.read().decode("utf-8", "replace") if proc.stderr else ""
        proc.wait()
        if proc.returncode not in (0, None) and index == 0:
            raise VideoDecodeFailed(
                f"ffmpeg produced no frames from {path.name}.", cause=stderr[:800])


def decode_window(src: Path, start: float, end: float, fps: float,
                  max_height: int | None = None) -> list[tuple[float, np.ndarray]]:
    """Decode a short window at full quality, with true per-frame timestamps.

    Returns ``[(actual_pts_seconds, bgr_frame), ...]``. The timestamps come from
    ffmpeg's own `showinfo` output under ``-copyts``, so they are the frames'
    real positions in the source — not ``start + n/fps``.
    """
    require_ffmpeg()
    from ..youtube.video_source import probe

    meta = probe(src)
    out_w, out_h = meta["width"], meta["height"]
    filters = [f"fps={fps}"]
    if max_height and out_h > max_height:
        out_h = max_height if max_height % 2 == 0 else max_height - 1
        out_w = int(round(meta["width"] * out_h / meta["height"] / 2)) * 2
        filters.append(f"scale={out_w}:{out_h}:flags=lanczos")
    filters.append("showinfo")

    duration = max(0.05, end - start)
    # `-t` must be an INPUT option here: under `-copyts` an output-side `-t` is
    # measured against the original (already-advanced) timestamps and yields
    # zero frames.
    cmd = [
        "ffmpeg", "-loglevel", "info", "-copyts",
        "-ss", f"{max(0.0, start):.4f}", "-t", f"{duration:.4f}", "-i", str(src),
        "-vf", ",".join(filters), "-f", "rawvideo", "-pix_fmt", "bgr24", "-",
    ]
    frame_bytes = out_w * out_h * 3
    frames: list[tuple[float, np.ndarray]] = []
    with tempfile.TemporaryFile() as err:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err)
        raw: list[np.ndarray] = []
        while True:
            buf = proc.stdout.read(frame_bytes)
            if not buf or len(buf) < frame_bytes:
                break
            raw.append(np.frombuffer(buf, dtype=np.uint8).reshape(out_h, out_w, 3))
        proc.stdout.close()
        proc.wait()
        err.seek(0)
        log = err.read().decode("utf-8", "replace")

    stamps = [float(m) for m in _SHOWINFO_RE.findall(log)]
    for i, frame in enumerate(raw):
        ts = stamps[i] if i < len(stamps) else start + i / fps
        frames.append((ts, frame))
    return frames
