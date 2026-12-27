"""Adapter around ytmusicapi. The only module that talks to YouTube Music.

Swapping the music service, or adding playback targets such as WiiM, should not need changes
outside a sibling of this module.
"""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Callable
from typing import Any, TypeVar

import requests
from ytmusicapi import YTMusic
from ytmusicapi.exceptions import YTMusicError, YTMusicServerError, YTMusicUserError

from .config import Paths, Settings
from .errors import CuratorError, redact
from .models import Track, track_from_raw, tracks_from_raw

log = logging.getLogger(__name__)
T = TypeVar("T")

_SIGN_IN_HINT = "Ask the user to run setup_auth.py again in the Music Curator folder, then retry."


def build_client(paths: Paths, settings: Settings) -> YTMusic:
    kwargs: dict[str, Any] = {"user": settings.brand_account_id or None}
    # Whichever sign-in was completed most recently wins; setup_auth.py removes the other.
    if paths.browser_auth.exists():
        kwargs["auth"] = str(paths.browser_auth)
    elif paths.oauth_token.exists() and paths.oauth_client.exists():
        from ytmusicapi.auth.oauth import OAuthCredentials

        client = json.loads(paths.oauth_client.read_text(encoding="utf-8"))
        kwargs["auth"] = str(paths.oauth_token)
        kwargs["oauth_credentials"] = OAuthCredentials(client["client_id"], client["client_secret"])
    else:
        raise CuratorError("not_signed_in", "YouTube Music has not been connected yet.", hint=_SIGN_IN_HINT)
    try:
        return YTMusic(**kwargs)
    except (YTMusicError, ValueError, KeyError) as exc:
        raise CuratorError("auth_invalid", "The saved sign-in could not be read.", hint=_SIGN_IN_HINT) from exc


def translate(exc: Exception) -> CuratorError:
    """Turn a library failure into something specific the assistant can act on."""
    if isinstance(exc, CuratorError):
        return exc
    if isinstance(exc, requests.RequestException):
        return CuratorError("network_error", "YouTube Music could not be reached.", retryable=True)
    text = redact(str(exc))
    if isinstance(exc, YTMusicServerError):
        status = re.search(r"HTTP (\d{3})", text)
        code = int(status.group(1)) if status else 0
        if code in (401, 403):
            return CuratorError("auth_expired", "YouTube Music rejected the saved sign-in.", hint=_SIGN_IN_HINT)
        if code == 404:
            return CuratorError("not_found", "YouTube Music could not find that item.")
        if code == 429:
            return CuratorError(
                "rate_limited", "YouTube Music is asking for fewer requests. Wait a few minutes.", retryable=True
            )
        return CuratorError("youtube_error", f"YouTube Music returned an error: {text[:300]}", retryable=code >= 500)
    if isinstance(exc, YTMusicUserError):
        if "authentication" in text.lower():
            return CuratorError("not_signed_in", "This needs a signed-in account.", hint=_SIGN_IN_HINT)
        return CuratorError("invalid_request", text[:300])
    # ytmusicapi raises KeyError/IndexError/TypeError when a page is laid out differently than it
    # expects. That happens after YouTube changes, and also when a session has been signed out.
    return CuratorError(
        "unexpected_response",
        "YouTube Music sent a page this version cannot read.",
        hint="Run test_connection.py. If sign-in is fine, update ytmusicapi (see docs/TROUBLESHOOTING.md).",
    )


class MusicService:
    def __init__(self, client_factory: Callable[[], Any], retry_delay: float = 1.0):
        self._factory = client_factory
        self._client: Any = None
        self._retry_delay = retry_delay

    @property
    def client(self) -> Any:
        if self._client is None:
            self._client = self._factory()
        return self._client

    def _read(self, call: Callable[[Any], T]) -> T:
        for attempt in range(3):
            try:
                return call(self.client)
            except Exception as exc:
                error = translate(exc)
                if not error.retryable or error.code == "rate_limited" or attempt == 2:
                    log.warning("YouTube Music read failed: %s", error.code, exc_info=error.code == "unexpected_response")
                    raise error from exc
                time.sleep(self._retry_delay * 2**attempt)
        raise AssertionError("unreachable")

    def _write(self, call: Callable[[Any], T]) -> T:
        # Never retried automatically: a timed-out write may still have been applied.
        try:
            return call(self.client)
        except Exception as exc:
            error = translate(exc)
            log.warning("YouTube Music write failed: %s", error.code)
            raise error from exc

    # -- reading ---------------------------------------------------------------

    def account_name(self) -> str:
        try:
            return self._read(lambda c: c.get_account_info())["accountName"]
        except CuratorError as error:
            if error.code != "unexpected_response":
                raise
            # A signed-out session gets a page without account details rather than an error.
            raise CuratorError(
                "auth_expired", "YouTube Music no longer recognises the saved sign-in.", hint=_SIGN_IN_HINT
            ) from error

    def history(self) -> list[tuple[Track, str]]:
        raw = self._read(lambda c: c.get_history())
        pairs = ((track_from_raw(item), str(item.get("played") or "")) for item in raw)
        return [(track, label) for track, label in pairs if track]

    def liked_songs(self, limit: int) -> list[Track]:
        return tracks_from_raw(self._read(lambda c: c.get_liked_songs(limit=limit))["tracks"])[:limit]

    def library_songs(self, limit: int) -> list[Track]:
        return tracks_from_raw(self._read(lambda c: c.get_library_songs(limit=limit)))[:limit]

    def library_artists(self, limit: int) -> list[dict[str, Any]]:
        """Artists with songs in the library, plus artists subscribed to."""
        songs = self._read(lambda c: c.get_library_artists(limit=limit))
        subscribed = self._read(lambda c: c.get_library_subscriptions(limit=limit))
        return [{"name": a["artist"], "id": a.get("browseId")} for a in [*songs, *subscribed] if a.get("artist")]

    def library_albums(self, limit: int) -> list[dict[str, Any]]:
        return self._read(lambda c: c.get_library_albums(limit=limit))

    def playlists(self) -> list[dict[str, Any]]:
        raw = self._read(lambda c: c.get_library_playlists(limit=None))
        found = []
        for p in raw:
            count = str(p.get("count") or "").replace(",", "")
            found.append(
                {
                    "id": p["playlistId"],
                    "title": p.get("title") or "(untitled)",
                    "owned": bool(p.get("owned")),
                    "count": int(count) if count.isdigit() else None,
                }
            )
        return found

    def playlist(self, playlist_id: str, limit: int | None) -> dict[str, Any]:
        raw = self._read(lambda c: c.get_playlist(playlist_id, limit=limit))
        items = [i for i in raw.get("tracks") or [] if i.get("videoId")]
        return {
            "id": playlist_id,
            "title": raw.get("title") or "(untitled)",
            "description": raw.get("description") or "",
            "owned": bool(raw.get("owned")),
            "privacy": raw.get("privacy"),
            "count": raw.get("trackCount"),
            "tracks": tracks_from_raw(items)[:limit],
            "items": [{"videoId": i["videoId"], "setVideoId": i.get("setVideoId")} for i in items],
        }

    def search(self, query: str, kind: str, limit: int) -> list[dict[str, Any]]:
        return self._read(lambda c: c.search(query, filter=kind, limit=limit))[:limit]

    def artist(self, artist_id: str) -> dict[str, Any]:
        return self._read(lambda c: c.get_artist(artist_id))

    def album(self, album_id: str) -> dict[str, Any]:
        return self._read(lambda c: c.get_album(album_id))

    def radio(self, video_id: str, limit: int) -> list[Track]:
        raw = self._read(lambda c: c.get_watch_playlist(videoId=video_id, radio=True, limit=limit))
        return tracks_from_raw(raw.get("tracks"))

    def home(self, rows: int) -> list[dict[str, Any]]:
        return self._read(lambda c: c.get_home(limit=rows))

    def look_up(self, video_id: str) -> tuple[Track | None, str]:
        """Confirm an ID exists. Returns (track, playability status as reported by YouTube)."""
        raw = self._read(lambda c: c.get_song(video_id))
        details = raw.get("videoDetails") or {}
        status = (raw.get("playabilityStatus") or {}).get("status") or "UNKNOWN"
        if details.get("videoId") != video_id or not details.get("title"):
            return None, status
        author = details.get("author")
        track = track_from_raw(
            {
                "videoId": video_id,
                "title": details["title"],
                "artists": [{"name": author, "id": details.get("channelId")}] if author else [],
                "duration_seconds": parse_seconds(details.get("lengthSeconds")),
                "videoType": details.get("musicVideoType"),
            }
        )
        return track, status

    # -- writing ---------------------------------------------------------------

    def create_playlist(self, title: str, description: str) -> str:
        result = self._write(lambda c: c.create_playlist(title, description, privacy_status="PRIVATE"))
        if not isinstance(result, str):
            raise CuratorError("youtube_error", "YouTube Music did not confirm that the playlist was created.")
        return result

    def add_items(self, playlist_id: str, video_ids: list[str]) -> None:
        # Duplicates are checked by the caller. YouTube's own check would refuse the whole batch.
        result = self._write(lambda c: c.add_playlist_items(playlist_id, video_ids, duplicates=True))
        _require_success(result, "add the tracks")

    def remove_items(self, playlist_id: str, items: list[dict[str, Any]]) -> None:
        _require_success(self._write(lambda c: c.remove_playlist_items(playlist_id, items)), "remove the old tracks")


def parse_seconds(value: Any) -> int | None:
    return int(value) if str(value or "").isdigit() else None


def _require_success(result: Any, action: str) -> None:
    status = result.get("status") if isinstance(result, dict) else result
    if "SUCCEEDED" not in str(status):
        raise CuratorError("youtube_error", f"YouTube Music did not confirm the request to {action}.")
