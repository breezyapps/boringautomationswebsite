"""Video acquisition.

This module is the ONLY place in the codebase that imports ``yt_dlp`` or knows
anything about player clients, PO tokens, SABR or format selector strings. The
rest of the pipeline talks to :class:`VideoSource` and receives a
:class:`VideoAsset` — a plain local file. When YouTube changes how access
works, this file changes and nothing else does.

Failure classification is deliberate: YouTube's anti-automation surface
(bot checks, 429, PO-token gates, SABR-only formats) is reported as a distinct
error from "the network flaked", because the remedies have nothing in common.
"""

from __future__ import annotations

import json
import logging
import re
import shutil
import subprocess
from dataclasses import dataclass, asdict
from pathlib import Path
from typing import Protocol

from ..errors import (
    DependencyMissing,
    UnsupportedFormat,
    VideoDecodeFailed,
    VideoRetrievalFailed,
    VideoUnavailable,
    YouTubeAccessChallenge,
)
from .url import extract_video_id, watch_url

log = logging.getLogger(__name__)


@dataclass
class VideoAsset:
    """A locally readable video file plus the metadata the pipeline needs."""

    local_path: Path
    video_id: str
    title: str
    duration: float
    width: int
    height: int
    fps: float
    source: str                  # "youtube" | "local"
    format_note: str = ""
    webpage_url: str = ""
    uploader: str = ""
    acquisition_seconds: float = 0.0
    size_bytes: int = 0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["local_path"] = str(self.local_path)
        return d


class VideoSource(Protocol):
    """The contract the visual pipeline depends on. Nothing more."""

    def acquire_for_analysis(self, dest_dir: Path) -> VideoAsset:
        """Return a locally seekable copy suitable for frame analysis."""


# ------------------------------------------------------------------ ffprobe

def _require(binary: str) -> str:
    path = shutil.which(binary)
    if not path:
        raise DependencyMissing(f"`{binary}` is not on PATH.")
    return path


def probe(path: Path) -> dict:
    """Return duration/width/height/fps for a local video file."""
    _require("ffprobe")
    cmd = [
        "ffprobe", "-v", "error", "-select_streams", "v:0",
        "-show_entries", "stream=width,height,avg_frame_rate,nb_frames:format=duration",
        "-of", "json", str(path),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise VideoDecodeFailed(
            f"ffprobe could not read {path.name}.", cause=proc.stderr.strip()[:500])
    try:
        data = json.loads(proc.stdout)
        stream = data["streams"][0]
        num, _, den = stream["avg_frame_rate"].partition("/")
        fps = float(num) / float(den or 1) if float(den or 1) else 0.0
        return {
            "width": int(stream["width"]),
            "height": int(stream["height"]),
            "fps": fps,
            "duration": float(data["format"]["duration"]),
            "nb_frames": int(stream.get("nb_frames") or 0),
        }
    except (KeyError, IndexError, ValueError, ZeroDivisionError) as exc:
        raise VideoDecodeFailed(
            f"{path.name} has no readable video stream.", cause=str(exc)) from exc


# --------------------------------------------------------- error translation

# Matched against the yt-dlp message, lowercased. Order matters, and network
# failures are tested FIRST: a broken proxy or DNS failure also produces
# "403 Forbidden" text, and mistaking that for YouTube's anti-automation gate
# would send the operator down a completely wrong path — a network error should
# be retried, an access challenge must NOT be.
_NETWORK_PATTERNS = [
    "unable to connect to proxy",
    "tunnel connection failed",
    "connection refused",
    "connection reset",
    "temporary failure in name resolution",
    "name or service not known",
    "network is unreachable",
    "certificate verify failed",
    "timed out",
]
_CHALLENGE_PATTERNS = [
    "sign in to confirm you're not a bot",
    "sign in to confirm your age",
    "confirm you're not a bot",
    "http error 429",
    "too many requests",
    "po token",
    "po_token",
    "missing a url",
    "forcing sabr",
    "http error 403",
    "failed to extract any player response",
]
_UNAVAILABLE_PATTERNS = [
    "video unavailable",
    "private video",
    "this video is private",
    "removed by the uploader",
    "account associated with this video has been terminated",
    "members-only",
    "join this channel",
    "not available in your country",
    "not made this video available",
    "video has been removed",
    "is not available",
    "this live event will begin",
    "premieres in",
    "requested format is not available",
]
_FORMAT_PATTERNS = [
    "requested format is not available",
    "no video formats found",
    "only images are available",
]


def _classify(message: str, video_id: str):
    """Translate a yt-dlp message into one of our domain errors."""
    low = message.lower()
    for pat in _NETWORK_PATTERNS:
        if pat in low:
            return VideoRetrievalFailed(
                f"Network failure while retrieving {video_id}: {message.strip()[:200]}",
                cause=message.strip()[:1000])
    for pat in _CHALLENGE_PATTERNS:
        if pat in low:
            return YouTubeAccessChallenge(
                f"YouTube refused automated access to {video_id}: {message.strip()[:300]}",
                cause=message.strip()[:1000])
    for pat in _FORMAT_PATTERNS:
        if pat in low:
            return UnsupportedFormat(
                f"No usable format for {video_id}: {message.strip()[:300]}",
                cause=message.strip()[:1000])
    for pat in _UNAVAILABLE_PATTERNS:
        if pat in low:
            return VideoUnavailable(
                f"{video_id} is unavailable: {message.strip()[:300]}",
                cause=message.strip()[:1000])
    return VideoRetrievalFailed(
        f"Could not retrieve {video_id}: {message.strip()[:300]}",
        cause=message.strip()[:1000])


# ------------------------------------------------------------ youtube source

class YoutubeVideoSource:
    """yt-dlp adapter.

    Design notes, from the current yt-dlp PO Token guide and 2026 breakage
    history (see docs/FINDINGS.md):

    * A resolution-capped selector is used rather than ``worst``: yt-dlp's own
      docs warn ``worst`` picks worst-in-all-respects, and — more usefully here
      — when a PO token is missing YouTube tends to strip URLs from the
      *high* quality entries first, so capping height makes retrieval more
      likely to succeed, not less.
    * ``player_client`` defaults to ``tv,mweb``: per the PO Token guide the
      ``tv`` client currently needs no PO token, and both have continued to
      serve classic HTTPS formats rather than SABR-only ones.
    * ``formats=missing_pot`` keeps PO-token-gated formats in the list instead
      of erroring outright, so a low-res format that still carries a URL can be
      selected.

    All three of those are configuration, not architecture — they are expected
    to need revision, which is exactly why they live in one file.
    """

    def __init__(self, url: str, config, logger: logging.Logger | None = None):
        self.raw_url = url
        self.video_id = extract_video_id(url)
        self.url = watch_url(self.video_id)
        self.cfg = config
        self.log = logger or log

    def _ydl_opts(self, dest_dir: Path) -> dict:
        v = self.cfg.video
        selector = "/".join(
            f"bv*[height<={h}]+ba/b[height<={h}]" for h in v.height_ladder
        ) + "/bv*+ba/b"
        return {
            "format": selector,
            "merge_output_format": "mp4",
            "outtmpl": str(dest_dir / "source.%(ext)s"),
            "noplaylist": True,
            "quiet": True,
            "no_warnings": False,
            "retries": v.retries,
            "fragment_retries": v.retries,
            "ratelimit": v.rate_limit_bytes_per_s or None,
            "sleep_interval_requests": v.sleep_requests_s,
            "concurrent_fragment_downloads": 1,
            "extractor_args": {
                "youtube": {
                    "player_client": list(v.player_clients),
                    "formats": ["missing_pot"],
                }
            },
            "logger": _QuietLogger(self.log),
        }

    def acquire_for_analysis(self, dest_dir: Path) -> VideoAsset:
        import time

        try:
            import yt_dlp
            from yt_dlp.utils import DownloadError, ExtractorError
        except ImportError as exc:  # pragma: no cover
            raise DependencyMissing("yt-dlp is not installed.", cause=str(exc)) from exc

        dest_dir.mkdir(parents=True, exist_ok=True)
        t0 = time.time()
        try:
            with yt_dlp.YoutubeDL(self._ydl_opts(dest_dir)) as ydl:
                info = ydl.extract_info(self.url, download=True)
        except (DownloadError, ExtractorError) as exc:
            raise _classify(str(exc), self.video_id) from exc
        except OSError as exc:
            raise VideoRetrievalFailed(
                f"I/O error while retrieving {self.video_id}.", cause=str(exc)) from exc
        except Exception as exc:
            # Nothing foreign crosses this boundary: proxy/TLS/network errors
            # raised by yt-dlp's HTTP stack land here rather than propagating.
            raise VideoRetrievalFailed(
                f"Unexpected failure retrieving {self.video_id} "
                f"({type(exc).__name__}).", cause=str(exc)[:600]) from exc

        candidates = sorted(dest_dir.glob("source.*"))
        if not candidates:
            raise VideoRetrievalFailed(
                f"yt-dlp reported success for {self.video_id} but wrote no file.")
        path = candidates[0]
        meta = probe(path)
        return VideoAsset(
            local_path=path,
            video_id=self.video_id,
            title=info.get("title") or "",
            duration=float(info.get("duration") or meta["duration"]),
            width=meta["width"],
            height=meta["height"],
            fps=meta["fps"],
            source="youtube",
            format_note=f"{info.get('format_id', '?')} {info.get('format_note', '')}".strip(),
            webpage_url=info.get("webpage_url") or self.url,
            uploader=info.get("uploader") or "",
            acquisition_seconds=round(time.time() - t0, 2),
            size_bytes=path.stat().st_size,
        )


class _QuietLogger:
    """Routes yt-dlp chatter into our logger without polluting stdout."""

    def __init__(self, target: logging.Logger):
        self.target = target

    def debug(self, msg):
        if not msg.startswith("[debug] "):
            self.target.debug(msg)

    def info(self, msg):
        self.target.debug(msg)

    def warning(self, msg):
        self.target.warning("yt-dlp: %s", msg)

    def error(self, msg):
        self.target.error("yt-dlp: %s", msg)


# -------------------------------------------------------------- local source

_LOCAL_ID_RE = re.compile(r"[^A-Za-z0-9_-]+")


class LocalFileVideoSource:
    """A video already on disk.

    This exists so the visual pipeline can be developed, tested and regression-
    checked without any network access at all — which is also what proves the
    visual pipeline is genuinely independent of YouTube (and of the transcript).
    """

    def __init__(self, path: str | Path, config=None, logger: logging.Logger | None = None):
        self.path = Path(path)
        self.cfg = config
        self.log = logger or log
        if not self.path.exists():
            raise VideoUnavailable(
                f"{self.path} does not exist.",
                remedy="Check the path passed to --local.")

    def acquire_for_analysis(self, dest_dir: Path) -> VideoAsset:
        meta = probe(self.path)
        return VideoAsset(
            local_path=self.path,
            video_id=_LOCAL_ID_RE.sub("_", self.path.stem)[:64],
            title=self.path.stem,
            duration=meta["duration"],
            width=meta["width"],
            height=meta["height"],
            fps=meta["fps"],
            source="local",
            format_note="local file",
            size_bytes=self.path.stat().st_size,
        )
