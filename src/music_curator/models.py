"""Track model, name matching and version detection."""

from __future__ import annotations

import re
import unicodedata
from typing import Any

from pydantic import BaseModel, Field

VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")


class Artist(BaseModel):
    name: str
    id: str | None = None


class Track(BaseModel):
    video_id: str
    title: str
    artists: list[Artist] = Field(default_factory=list)
    album: str | None = None
    duration: int | None = None
    video_type: str | None = None
    available: bool = True

    @property
    def artist(self) -> str:
        return self.artists[0].name if self.artists else ""

    @property
    def artist_names(self) -> str:
        return ", ".join(a.name for a in self.artists)

    @property
    def song_key(self) -> str:
        """Identifies a recording across its different video IDs."""
        return song_key(self.title, self.artist)


def normalise(text: str) -> str:
    """Case, accent and punctuation insensitive form. Non-Latin scripts are preserved."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    stripped = "".join(c for c in decomposed if not unicodedata.combining(c))
    stripped = stripped.replace("&", " and ")
    result = " ".join(re.sub(r"[^\w]+|_", " ", stripped).split())
    return result or text.strip().casefold()


def artist_key(name: str) -> str:
    key = normalise(re.sub(r"\s+-\s+Topic$", "", name.strip()))
    return key.removeprefix("the ") if key != "the the" else key


_NOISE = re.compile(
    r"""\s*[\(\[]\s*(?:feat|ft|featuring)\b[^\)\]]*[\)\]]
      | \s*[\(\[][^\)\]]*\b(?:remaster(?:ed)?|official|audio|video|lyrics?|visuali[sz]er|explicit)\b[^\)\]]*[\)\]]
      | \s+-\s+(?:\d{4}\s+)?(?:digital\s+)?remaster(?:ed)?\b.*$
      | \s+(?:feat|ft)\.\s.*$""",
    re.IGNORECASE | re.VERBOSE,
)


def song_key(title: str, artist: str) -> str:
    return f"{normalise(_NOISE.sub('', title))}|{artist_key(artist)}"


# Words count only inside brackets or after a dash, so "Live Forever" and "Cover Me" are left alone.
_QUALIFIERS = re.compile(r"[\(\[]([^\)\]]+)[\)\]]|\s[-–—]\s(.+)$")
_VERSION_WORDS = {
    "live": re.compile(r"\blive\b|\bin concert\b|\bunplugged\b|\btiny desk\b", re.I),
    "remix": re.compile(r"\b(?:re-?mix(?:ed)?|rework(?:ed)?|bootleg|mashup|vip mix|club mix)\b", re.I),
    "cover": re.compile(r"\bcover(?:ed)?\b|\btribute\b|\bin the style of\b|\bmade famous by\b", re.I),
    "karaoke": re.compile(r"\bkaraoke\b|\bbacking track\b|\binstrumental version\b", re.I),
    "altered": re.compile(r"\b(?:sped[ -]?up|slowed|nightcore|8d audio)\b", re.I),
}
_ARTIST_WORDS = {
    "karaoke": re.compile(r"\bkaraoke\b", re.I),
    "cover": re.compile(r"\btribute\b|\bcover (?:band|version)", re.I),
}
_LIVE_ALBUM = re.compile(r"\blive (?:at|in|from|on)\b|[\(\[]live\b", re.I)


def version_flags(track: Track) -> list[str]:
    """Versions YouTube labels as something other than the original album recording."""
    qualifiers = " | ".join(a or b for a, b in _QUALIFIERS.findall(track.title))
    flags = [name for name, pattern in _VERSION_WORDS.items() if pattern.search(qualifiers)]
    flags += [n for n, p in _ARTIST_WORDS.items() if n not in flags and p.search(track.artist_names)]
    if "live" not in flags and track.album and _LIVE_ALBUM.search(track.album):
        flags.append("live")
    if track.video_type == "MUSIC_VIDEO_TYPE_UGC":
        flags.append("user_upload")
    elif track.video_type in ("MUSIC_VIDEO_TYPE_OMV", "MUSIC_VIDEO_TYPE_OFFICIAL_SOURCE_MUSIC"):
        flags.append("music_video")
    return flags


def parse_duration(value: Any) -> int | None:
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return int(value) or None
    parts = str(value).strip().split(":")
    if not all(p.isdigit() for p in parts) or len(parts) > 3:
        return None
    seconds = 0
    for part in parts:
        seconds = seconds * 60 + int(part)
    return seconds or None


def _artists(raw: Any) -> list[Artist]:
    if isinstance(raw, str):
        raw = [raw]
    found = []
    for item in raw or []:
        name, ident = (item.get("name"), item.get("id")) if isinstance(item, dict) else (item, None)
        if name:
            found.append(Artist(name=re.sub(r"\s+-\s+Topic$", "", str(name)), id=ident))
    return found


def track_from_raw(raw: dict[str, Any]) -> Track | None:
    """Convert any ytmusicapi track shape. Missing facts stay missing; nothing is guessed."""
    video_id = raw.get("videoId")
    title = raw.get("title")
    if not video_id or not title or not VIDEO_ID.match(str(video_id)):
        return None
    album = raw.get("album")
    return Track(
        video_id=video_id,
        title=title,
        artists=_artists(raw.get("artists") or raw.get("artist")),
        album=album.get("name") if isinstance(album, dict) else album,
        duration=parse_duration(raw.get("duration_seconds") or raw.get("duration") or raw.get("length")),
        video_type=raw.get("videoType"),
        available=raw.get("isAvailable") is not False,
    )


def tracks_from_raw(items: Any) -> list[Track]:
    return [t for t in (track_from_raw(i) for i in items or [] if isinstance(i, dict)) if t]
