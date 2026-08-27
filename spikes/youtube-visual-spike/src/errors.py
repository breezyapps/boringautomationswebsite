"""Explicit failure modes for the spike.

Everything that can go wrong maps onto exactly one of these, and each carries a
short, human-readable `remedy` so a failure report says what to do next rather
than just what broke. The YouTube adapters translate library-specific
exceptions into these at their boundary; no `yt_dlp` or
`youtube_transcript_api` exception type is allowed to escape into the rest of
the pipeline.
"""

from __future__ import annotations


class SpikeError(Exception):
    """Base class. `remedy` is shown to the operator alongside the message."""

    remedy = ""

    def __init__(self, message: str, remedy: str = "", cause: str = ""):
        super().__init__(message)
        self.message = message
        self.remedy = remedy or self.__class__.remedy
        self.cause_detail = cause

    def as_dict(self) -> dict:
        return {
            "error": self.__class__.__name__,
            "message": self.message,
            "remedy": self.remedy,
            "cause": self.cause_detail,
        }


# ------------------------------------------------------------------ input

class InvalidYouTubeUrl(SpikeError):
    remedy = "Pass a watch/youtu.be/shorts/embed URL or a bare 11-character video ID."


# -------------------------------------------------- video retrieval (permanent)

class VideoUnavailable(SpikeError):
    """Permanent: removed, private, members-only, region-blocked, not yet live."""

    remedy = "Nothing to retry. Use a different video."


class UnsupportedFormat(SpikeError):
    """The video exists but no usable format could be selected."""

    remedy = (
        "Relax the format selector (raise video.max_height, or drop to 360p) and "
        "check `yt-dlp -F <url>` to see what the current player client actually offers."
    )


# ------------------------------------------------- video retrieval (transient)

class VideoRetrievalFailed(SpikeError):
    """Transient: network error, fragment failure, throttling."""

    remedy = "Retry with backoff. If it persists, update yt-dlp (nightly channel)."


class YouTubeAccessChallenge(SpikeError):
    """Bot check, 429, PO-token gate, or SABR-only formats.

    Split out from VideoRetrievalFailed because the remedy is completely
    different: this is YouTube's anti-automation surface, not a flaky network.
    """

    remedy = (
        "Do not hammer it — backoff makes blocks worse. Update yt-dlp to nightly, try "
        "`player_client: [tv, mweb]`, and if it persists deploy a PO token provider "
        "(bgutil-ytdlp-pot-provider). Datacentre IPs are blocked far more aggressively "
        "than residential ones."
    )


# --------------------------------------------------------------- transcript

class TranscriptUnavailable(SpikeError):
    """No captions exist, or captions are disabled. Not fatal to the run."""

    remedy = (
        "Expected for some videos. The visual pipeline runs regardless — this spike "
        "does not fall back to local ASR."
    )


class TranscriptAccessChallenge(SpikeError):
    """IP block / bot check / PO token gate hit while fetching captions."""

    remedy = (
        "Same anti-automation surface as video retrieval. Retry later from a "
        "residential IP, or configure a proxy on the transcript client."
    )


# ------------------------------------------------------------------- decode

class VideoDecodeFailed(SpikeError):
    remedy = "Check the file with `ffprobe`. A truncated download is the usual cause."


class ProcessingInterrupted(SpikeError):
    remedy = "Partial output was written to the run directory; re-run to regenerate."


class DependencyMissing(SpikeError):
    remedy = "Install the missing binary and re-run (see README requirements)."
