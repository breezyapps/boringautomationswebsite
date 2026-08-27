"""YouTube URL/ID parsing.

Isolated from retrieval so that URL validation can be tested and reused without
touching the network.
"""

from __future__ import annotations

import re
from urllib.parse import parse_qs, urlparse

from ..errors import InvalidYouTubeUrl

_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
_HOSTS = {
    "youtube.com", "www.youtube.com", "m.youtube.com", "music.youtube.com",
    "youtu.be", "www.youtu.be", "youtube-nocookie.com", "www.youtube-nocookie.com",
}
_PATH_PREFIXES = ("/embed/", "/shorts/", "/v/", "/live/")


def extract_video_id(url_or_id: str) -> str:
    """Return the 11-character video id, or raise InvalidYouTubeUrl."""
    raw = (url_or_id or "").strip()
    if not raw:
        raise InvalidYouTubeUrl("No URL or video ID supplied.")

    if _ID_RE.match(raw):
        return raw

    candidate = raw if "://" in raw else f"https://{raw}"
    try:
        parsed = urlparse(candidate)
    except ValueError as exc:
        raise InvalidYouTubeUrl(f"Could not parse {raw!r} as a URL.", cause=str(exc)) from exc

    host = (parsed.hostname or "").lower()
    if host not in _HOSTS:
        raise InvalidYouTubeUrl(
            f"{raw!r} is not a YouTube URL (host {host or 'missing'!r}).")

    if host.endswith("youtu.be"):
        vid = parsed.path.lstrip("/").split("/")[0]
    elif parsed.path == "/watch":
        vid = (parse_qs(parsed.query).get("v") or [""])[0]
    elif parsed.path.startswith(_PATH_PREFIXES):
        vid = parsed.path.split("/")[2] if len(parsed.path.split("/")) > 2 else ""
    else:
        vid = ""

    if not _ID_RE.match(vid):
        raise InvalidYouTubeUrl(
            f"No 11-character video ID found in {raw!r}. "
            "Playlist and channel URLs are not supported.")
    return vid


def watch_url(video_id: str) -> str:
    return f"https://www.youtube.com/watch?v={video_id}"


def timestamped_url(video_id: str, seconds: float) -> str:
    return f"https://www.youtube.com/watch?v={video_id}&t={int(seconds)}s"
