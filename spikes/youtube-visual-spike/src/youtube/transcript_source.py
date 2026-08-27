"""Caption retrieval.

Two independent code paths into YouTube, because the two realistic failure
modes — IP/bot blocking and an undocumented-API change — are largely
uncorrelated between them:

  1. youtube-transcript-api (purpose-built, structured output)
  2. yt-dlp's own subtitle extraction in json3 format (a completely different
     request path, and a much larger maintainer base pushing fixes)

"No captions" is a normal outcome, not a failure: the visual pipeline runs
regardless. This spike deliberately does not fall back to local ASR.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass, field, asdict

from ..errors import TranscriptAccessChallenge, TranscriptUnavailable

log = logging.getLogger(__name__)


@dataclass
class TranscriptSegment:
    start: float
    duration: float
    text: str


@dataclass
class Transcript:
    video_id: str
    language: str
    language_code: str
    caption_type: str                 # "manual" | "generated" | "translated"
    retrieved_via: str                # which of the two paths answered
    segments: list = field(default_factory=list)
    available_tracks: list = field(default_factory=list)
    notes: list = field(default_factory=list)

    @property
    def duration(self) -> float:
        return round(max((s.start + s.duration for s in self.segments), default=0.0), 3)

    def to_dict(self) -> dict:
        return {
            "video_id": self.video_id,
            "language": self.language,
            "language_code": self.language_code,
            "caption_type": self.caption_type,
            "retrieved_via": self.retrieved_via,
            "segment_count": len(self.segments),
            "covered_duration": self.duration,
            "available_tracks": self.available_tracks,
            "notes": self.notes,
            "segments": [asdict(s) for s in self.segments],
        }


class YoutubeTranscriptSource:
    def __init__(self, video_id: str, config, logger: logging.Logger | None = None):
        self.video_id = video_id
        self.cfg = config
        self.log = logger or log

    # ------------------------------------------------------------------ api

    def fetch(self) -> Transcript:
        """Try each path in turn. Raises TranscriptUnavailable if none works."""
        notes: list = []
        try:
            return self._via_transcript_api(notes)
        except TranscriptAccessChallenge:
            raise
        except TranscriptUnavailable as exc:
            notes.append(f"youtube-transcript-api: {exc.message}")
            self.log.info("primary transcript path failed: %s", exc.message)

        if getattr(self.cfg.transcript, "enable_ytdlp_fallback", True):
            try:
                return self._via_ytdlp(notes)
            except TranscriptUnavailable as exc:
                notes.append(f"yt-dlp json3: {exc.message}")

        raise TranscriptUnavailable(
            f"No captions could be retrieved for {self.video_id}.",
            cause=" | ".join(notes))

    # ------------------------------------------------- path 1: purpose-built

    def _via_transcript_api(self, notes: list) -> Transcript:
        try:
            from youtube_transcript_api import (
                AgeRestricted, IpBlocked, NoTranscriptFound, PoTokenRequired,
                RequestBlocked, TranscriptsDisabled, VideoUnavailable,
                VideoUnplayable, YouTubeTranscriptApi,
            )
        except ImportError as exc:
            raise TranscriptUnavailable(
                "youtube-transcript-api is not installed.", cause=str(exc)) from exc

        api = YouTubeTranscriptApi()
        try:
            listing = api.list(self.video_id)
        except (RequestBlocked, IpBlocked) as exc:
            raise TranscriptAccessChallenge(
                f"YouTube blocked the caption request for {self.video_id}.",
                cause=str(exc)) from exc
        except PoTokenRequired as exc:
            raise TranscriptAccessChallenge(
                f"Captions for {self.video_id} require a PO token, which this "
                "library does not generate.", cause=str(exc)) from exc
        except TranscriptsDisabled as exc:
            raise TranscriptUnavailable(
                f"Captions are disabled for {self.video_id}.", cause=str(exc)) from exc
        except (VideoUnavailable, VideoUnplayable) as exc:
            raise TranscriptUnavailable(
                f"{self.video_id} is unavailable.", cause=str(exc)) from exc
        except AgeRestricted as exc:
            raise TranscriptUnavailable(
                f"{self.video_id} is age-restricted; caption cookie auth is "
                "currently unsupported upstream.", cause=str(exc)) from exc
        except Exception as exc:
            # Network/proxy/TLS failures surface as requests exceptions, which
            # must not escape this adapter: callers depend only on our own
            # error types.
            raise TranscriptUnavailable(
                f"Could not reach YouTube for {self.video_id} "
                f"({type(exc).__name__}).", cause=str(exc)[:400]) from exc

        tracks = []
        for tr in listing:
            tracks.append({
                "language": tr.language,
                "language_code": tr.language_code,
                "generated": bool(tr.is_generated),
                "translatable": bool(tr.is_translatable),
            })

        preferred = list(self.cfg.transcript.preferred_languages)
        chosen, caption_type = None, ""
        try:
            chosen = listing.find_manually_created_transcript(preferred)
            caption_type = "manual"
        except NoTranscriptFound:
            try:
                chosen = listing.find_generated_transcript(preferred)
                caption_type = "generated"
            except NoTranscriptFound:
                pass

        if chosen is None:
            others = list(listing)
            if not others:
                raise TranscriptUnavailable(f"No caption tracks listed for {self.video_id}.")
            others.sort(key=lambda t: t.is_generated)     # manual first
            chosen = others[0]
            caption_type = "generated" if chosen.is_generated else "manual"
            if (self.cfg.transcript.allow_translation and chosen.is_translatable
                    and preferred and chosen.language_code not in preferred):
                targets = {l.language_code for l in chosen.translation_languages}
                for want in preferred:
                    if want in targets:
                        chosen = chosen.translate(want)
                        caption_type = "translated"
                        notes.append(f"translated from {others[0].language_code} to {want}")
                        break
            else:
                notes.append(
                    f"no track in {preferred}; used {chosen.language_code}")

        try:
            fetched = chosen.fetch()
        except Exception as exc:
            raise TranscriptUnavailable(
                f"Caption track for {self.video_id} listed but could not be "
                f"downloaded ({type(exc).__name__}).", cause=str(exc)[:400]) from exc
        segments = [
            TranscriptSegment(start=round(float(s.start), 3),
                              duration=round(float(s.duration), 3),
                              text=s.text)
            for s in fetched.snippets
        ]
        return Transcript(
            video_id=self.video_id,
            language=fetched.language,
            language_code=fetched.language_code,
            caption_type=caption_type,
            retrieved_via="youtube-transcript-api",
            segments=segments,
            available_tracks=tracks,
            notes=notes,
        )

    # ------------------------------------------------ path 2: yt-dlp json3

    def _via_ytdlp(self, notes: list) -> Transcript:
        try:
            import yt_dlp
        except ImportError as exc:
            raise TranscriptUnavailable("yt-dlp is not installed.", cause=str(exc)) from exc

        from .url import watch_url

        opts = {
            "skip_download": True,
            "writesubtitles": True,
            "writeautomaticsub": True,
            "subtitlesformat": "json3",
            "subtitleslangs": list(self.cfg.transcript.preferred_languages) + ["en.*"],
            "quiet": True,
            "no_warnings": True,
            "extractor_args": {"youtube": {"player_client": list(self.cfg.video.player_clients)}},
        }
        try:
            with yt_dlp.YoutubeDL(opts) as ydl:
                info = ydl.extract_info(watch_url(self.video_id), download=False)
        except Exception as exc:
            raise TranscriptUnavailable(
                f"yt-dlp could not list captions for {self.video_id}.",
                cause=str(exc)[:400]) from exc

        manual = info.get("subtitles") or {}
        auto = info.get("automatic_captions") or {}
        pick, caption_type = None, ""
        for lang in list(self.cfg.transcript.preferred_languages):
            if lang in manual:
                pick, caption_type, code = manual[lang], "manual", lang
                break
        if pick is None:
            for lang in list(self.cfg.transcript.preferred_languages):
                if lang in auto:
                    pick, caption_type, code = auto[lang], "generated", lang
                    break
        if pick is None:
            raise TranscriptUnavailable(f"yt-dlp found no usable caption track for {self.video_id}.")

        url = next((f["url"] for f in pick if f.get("ext") == "json3"), None)
        if not url:
            raise TranscriptUnavailable("yt-dlp returned no json3 caption URL.")

        import urllib.request

        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                payload = json.loads(resp.read().decode("utf-8"))
        except Exception as exc:
            raise TranscriptUnavailable(
                "Could not download the json3 caption track.", cause=str(exc)[:300]) from exc

        segments = []
        for event in payload.get("events", []):
            segs = event.get("segs") or []
            text = "".join(s.get("utf8", "") for s in segs).strip()
            if not text:
                continue
            segments.append(TranscriptSegment(
                start=round(event.get("tStartMs", 0) / 1000.0, 3),
                duration=round(event.get("dDurationMs", 0) / 1000.0, 3),
                text=text,
            ))
        if not segments:
            raise TranscriptUnavailable("json3 caption track contained no text.")
        notes.append("served by the yt-dlp fallback path")
        return Transcript(
            video_id=self.video_id, language=code, language_code=code,
            caption_type=caption_type, retrieved_via="yt-dlp-json3",
            segments=segments,
            available_tracks=[{"language_code": k, "generated": False} for k in manual]
                             + [{"language_code": k, "generated": True} for k in auto],
            notes=notes,
        )
