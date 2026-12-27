"""Every change to YouTube Music goes through here.

Rules enforced in this module, whatever the assistant asks for:
* read-only mode blocks all changes;
* only playlists created and tracked by this application can have their contents replaced;
* existing playlists are only ever added to, and only with the user's explicit agreement;
* a playlist is snapshotted before it is replaced, and new tracks are in place before old ones go.
"""

from __future__ import annotations

import json
import time
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from typing import Any

from .config import Settings
from .db import Database, utc_now
from .errors import CuratorError
from .models import VIDEO_ID, Track
from .ytm import MusicService

MARKER = "[music-curator]"
_DESCRIPTION = f"Made by Music Curator. {MARKER}"
_DJ_DESCRIPTION = f"Contents are replaced by Music Curator; save a session to keep it. {MARKER}"
_CACHE_DAYS = 30
_KEEP_SNAPSHOTS = 30
_BATCH = 50
AI_DJ = "ai_dj"


def playlist_url(playlist_id: str) -> str:
    return f"https://music.youtube.com/playlist?list={playlist_id}"


class PlaylistManager:
    def __init__(self, db: Database, music: MusicService, settings: Settings, settle_seconds: float = 1.0):
        self.db, self.music, self.settings, self.settle_seconds = db, music, settings, settle_seconds
        self._loaded: dict[str, Any] | None = None  # contents read by the last ensure_ai_dj(), to save a second read
        self.adopted = False  # whether the last ensure_ai_dj() reconnected to an existing playlist

    def require_writable(self) -> None:
        if self.settings.read_only:
            raise CuratorError(
                "read_only",
                "Read-only mode is on, so nothing in YouTube Music was changed.",
                hint="The user can set read_only = false in config.toml and restart the assistant.",
            )

    # -- validation ------------------------------------------------------------

    def verify(self, video_ids: Sequence[str]) -> tuple[dict[str, Track], list[dict[str, str]], list[str]]:
        """Check every ID against YouTube Music before it is used.

        Returns (tracks by ID, rejected IDs with reasons, IDs whose playability YouTube did not confirm).
        """
        good: dict[str, Track] = {}
        rejected: list[dict[str, str]] = []
        unconfirmed: list[str] = []
        fresh = (datetime.now(UTC) - timedelta(days=_CACHE_DAYS)).isoformat(timespec="seconds")
        for video_id in dict.fromkeys(video_ids):
            if not VIDEO_ID.match(video_id):
                rejected.append({"video_id": video_id[:40], "reason": "not a valid YouTube video ID"})
                continue
            cached = self.db.cached_track(video_id)
            if cached and cached[1] >= fresh and cached[0].duration:
                if cached[0].available:
                    good[video_id] = cached[0]
                else:
                    rejected.append({"video_id": video_id, "reason": "marked unavailable by YouTube Music"})
                continue
            try:
                track, status = self.music.look_up(video_id)
            except CuratorError as error:
                if error.code not in ("not_found", "invalid_request", "youtube_error"):
                    raise
                track, status = None, "ERROR"
            if track is None or status in ("ERROR", "UNPLAYABLE"):
                rejected.append({"video_id": video_id, "reason": "YouTube Music says this track is not available"})
                continue
            if status != "OK":
                unconfirmed.append(video_id)
            if cached:  # Keep the richer catalogue details; the look-up only adds the length.
                track = cached[0].model_copy(update={"duration": track.duration or cached[0].duration, "available": True})
            self.db.remember_tracks([track])
            good[video_id] = track
        return good, rejected, unconfirmed

    # -- ownership -------------------------------------------------------------

    def managed(self, playlist_id: str) -> dict[str, Any] | None:
        row = self.db.row("SELECT * FROM managed_playlists WHERE playlist_id = ? AND active = 1", (playlist_id,))
        return dict(row) if row else None

    def _track_playlist(self, playlist_id: str, title: str, purpose: str) -> None:
        self.db.execute(
            """INSERT INTO managed_playlists (playlist_id, title, purpose, created_at) VALUES (?,?,?,?)
               ON CONFLICT(playlist_id) DO UPDATE SET active = 1, purpose = excluded.purpose""",
            (playlist_id, title, purpose, utc_now()),
        )

    def ai_dj_id(self) -> str | None:
        return self.db.scalar("SELECT playlist_id FROM managed_playlists WHERE purpose = ? AND active = 1", (AI_DJ,))

    def write_ai_dj(self, video_ids: list[str]) -> tuple[dict[str, Any], list[str]]:
        """Put a session on the permanent playlist, making the playlist first if necessary."""
        known = self.ai_dj_id()
        playlist_id, notes = self.ensure_ai_dj()
        if known == playlist_id or self.adopted:
            return self.replace(playlist_id, video_ids, "new session", self._loaded), notes
        # Just created, so there is nothing to read or snapshot, and it may not be readable yet.
        written = {"playlist_id": playlist_id, "title": self.settings.ai_dj_title, "url": playlist_url(playlist_id)}
        return {**written, **self._append(playlist_id, video_ids, 0)}, notes

    def ensure_ai_dj(self) -> tuple[str, list[str]]:
        """The permanent playlist, keeping the same ID for as long as it exists."""
        self.adopted, self._loaded = False, None
        self.require_writable()
        notes: list[str] = []
        known = self.ai_dj_id()
        if known:
            try:
                self._loaded = self._contents(known)
                return known, notes
            except CuratorError as error:
                # Only a deleted playlist justifies a new ID, so check the library before believing it.
                if error.code not in ("not_found", "unexpected_response"):
                    raise
                if any(p["id"] == known for p in self.music.playlists()):
                    raise
            self.db.execute("UPDATE managed_playlists SET active = 0 WHERE playlist_id = ?", (known,))
            notes.append("The previous AI DJ playlist was deleted, so a new one was made. Reassign the WiiM preset to it.")
        title = self.settings.ai_dj_title
        for candidate in self.music.playlists():
            if candidate["title"] == title and candidate["owned"]:
                details = self.music.playlist(candidate["id"], 1)
                if details["owned"] and MARKER in details["description"]:
                    self._track_playlist(candidate["id"], title, AI_DJ)
                    self.adopted = True
                    return candidate["id"], [*notes, "Reconnected to the existing AI DJ playlist."]
                notes.append(f"A playlist called '{title}' that this application did not make was left alone.")
        playlist_id = self.music.create_playlist(title, _DJ_DESCRIPTION)
        self._track_playlist(playlist_id, title, AI_DJ)
        return playlist_id, notes

    def resolve(self, playlist: str) -> str:
        """Accept an ID, a link or the word 'ai_dj'."""
        if playlist == AI_DJ:
            found = self.ai_dj_id()
            if not found:
                raise CuratorError("not_found", "The AI DJ playlist has not been created yet.")
            return found
        if "list=" in playlist:
            playlist = playlist.split("list=", 1)[1].split("&", 1)[0]
        return playlist.removeprefix("VL")

    # -- writing ---------------------------------------------------------------

    def _settled(self, playlist_id: str, expected: int) -> dict[str, Any]:
        """Re-read a playlist, allowing a moment for YouTube to show the change."""
        for attempt in range(4):
            try:
                state = self.music.playlist(playlist_id, None)
            except CuratorError as error:
                # A playlist created moments ago may not be readable yet.
                if attempt == 3 or error.code not in ("not_found", "unexpected_response"):
                    raise
            else:
                if len(state["items"]) >= expected or attempt == 3:
                    return state
            time.sleep(self.settle_seconds * (attempt + 1))
        raise AssertionError("unreachable")

    def _contents(self, playlist_id: str) -> dict[str, Any]:
        """Read a managed playlist. YouTube's page for an empty playlist cannot always be parsed."""
        try:
            return self.music.playlist(playlist_id, None)
        except CuratorError as error:
            if error.code != "unexpected_response":
                raise
            for listed in self.music.playlists():
                if listed["id"] == playlist_id and listed["owned"] and not listed["count"]:
                    return {"title": listed["title"], "owned": True, "items": [], "tracks": []}
            raise

    def _append(self, playlist_id: str, video_ids: list[str], already: int) -> dict[str, Any]:
        """Add tracks in order, then read the playlist back to see what really happened."""
        problems: list[CuratorError] = []
        for start in range(0, len(video_ids), _BATCH):
            try:
                self.music.add_items(playlist_id, video_ids[start : start + _BATCH])
            except CuratorError as error:
                problems.append(error)
                if error.code != "youtube_error":
                    break
        try:
            state = self._settled(playlist_id, already + len(video_ids))
        except CuratorError as error:
            error.details["playlist_url"] = playlist_url(playlist_id)
            raise
        if problems and problems[0].code == "youtube_error":
            # One bad track fails its whole batch. Add what is missing one at a time to isolate it.
            present = Counter(i["videoId"] for i in state["items"][already:])
            for video_id in video_ids:
                if present[video_id]:
                    present[video_id] -= 1
                    continue
                try:
                    self.music.add_items(playlist_id, [video_id])
                except CuratorError as error:
                    if error.code != "youtube_error":
                        break
            state = self._settled(playlist_id, already + len(video_ids))
        elif problems and len(state["items"]) <= already:
            raise problems[0]
        now = [i["videoId"] for i in state["items"]]
        new = now[already:] if already else now
        result: dict[str, Any] = {"requested": len(video_ids), "added": min(max(len(now) - already, 0), len(video_ids))}
        missing = list((Counter(video_ids) - Counter(new)).elements())
        if missing and len(new) < len(video_ids):
            result["not_added"] = missing
        elif missing:
            result["note"] = "YouTube Music swapped some tracks for its own equivalent versions."
        result["order_confirmed"] = new == video_ids or (bool(missing) and len(new) == len(video_ids))
        if not result["order_confirmed"] and len(new) == len(video_ids):
            result["note"] = (
                "The order on YouTube Music differs from the plan. Check that 'Add new songs to top' is off for this playlist."
            )
        return result

    def create(self, title: str, video_ids: list[str], purpose: str = "session") -> dict[str, Any]:
        self.require_writable()
        title = " ".join(title.split())
        if not title or len(title) > 150 or "<" in title or ">" in title:
            raise CuratorError("invalid_title", "Playlist titles need 1 to 150 characters, without < or >.")
        playlist_id = self.music.create_playlist(title, _DESCRIPTION)
        # Tracked straight away so that a failure below never leaves an unknown playlist behind.
        self._track_playlist(playlist_id, title, purpose)
        result: dict[str, Any] = {"playlist_id": playlist_id, "title": title, "url": playlist_url(playlist_id)}
        if video_ids:
            try:
                result.update(self._append(playlist_id, video_ids, 0))
            except CuratorError as error:
                error.details.update(playlist_id=playlist_id, playlist_url=playlist_url(playlist_id), created=True)
                raise
        return result

    def add(self, playlist_id: str, video_ids: list[str], user_agreed: bool) -> dict[str, Any]:
        self.require_writable()
        if not self.managed(playlist_id) and not user_agreed:
            raise CuratorError(
                "needs_user_agreement",
                "This is one of the user's own playlists, so nothing was added.",
                hint="Only if the user explicitly asked to change this playlist, repeat with user_asked_to_edit_this_playlist=true.",
            )
        current = self.music.playlist(playlist_id, None)
        if not current["owned"]:
            raise CuratorError("not_owned", "This playlist belongs to someone else and cannot be edited.")
        present = {i["videoId"] for i in current["items"]}
        wanted = [v for v in video_ids if v not in present]
        result: dict[str, Any] = {"playlist_id": playlist_id, "title": current["title"], "url": playlist_url(playlist_id)}
        if skipped := [v for v in video_ids if v in present]:
            result["already_there"] = skipped
        if wanted:
            result.update(self._append(playlist_id, wanted, len(current["items"])))
        else:
            result.update(requested=0, added=0)
        return result

    def replace(self, playlist_id: str, video_ids: list[str], reason: str, before: dict[str, Any] | None = None) -> dict[str, Any]:
        self.require_writable()
        if not self.managed(playlist_id):
            raise CuratorError(
                "not_managed", "Only playlists made by Music Curator can be replaced. This one was left untouched."
            )
        if not video_ids:
            raise CuratorError("no_tracks", "Replacing a playlist needs at least one track.")
        before = before or self._contents(playlist_id)
        if not before["owned"]:
            raise CuratorError("not_owned", "YouTube Music says this account does not own the playlist, so it was left alone.")
        old = before["items"]
        if old and any(not i["setVideoId"] for i in old):
            raise CuratorError("youtube_error", "YouTube Music did not identify the current tracks, so nothing was replaced.")
        snapshot_id = self._snapshot(playlist_id, before["tracks"], reason) if old else None

        result = self._append(playlist_id, video_ids, len(old))
        if not result["added"]:
            raise CuratorError("replace_failed", "None of the new tracks could be added. The previous session is still in place.")
        if old:
            try:
                for start in range(0, len(old), _BATCH):
                    self.music.remove_items(playlist_id, old[start : start + _BATCH])
            except CuratorError as error:
                raise CuratorError(
                    "replace_incomplete",
                    "The new tracks were added, but some old ones could not be removed, so the playlist holds a mix of both.",
                    hint="Call replace_generated_playlist again with the same tracks to finish.",
                    cause=error.code,
                    snapshot_id=snapshot_id,
                    playlist_url=playlist_url(playlist_id),
                ) from error
        return {
            "playlist_id": playlist_id,
            "title": before["title"],
            "url": playlist_url(playlist_id),
            **result,
            "replaced": len(old),
            "previous_session": "saved automatically; nothing needs saying unless the user wants it back" if old else None,
            "snapshot_id": snapshot_id,
        }

    # -- snapshots -------------------------------------------------------------

    def _snapshot(self, playlist_id: str, tracks: list[Track], reason: str) -> int:
        content = json.dumps([t.model_dump(exclude_none=True) for t in tracks], ensure_ascii=False)
        with self.db.transaction():
            cursor = self.db.execute(
                "INSERT INTO snapshots (playlist_id, reason, tracks, created_at) VALUES (?,?,?,?)",
                (playlist_id, reason, content, utc_now()),
            )
            self.db.execute(
                """DELETE FROM snapshots WHERE playlist_id = ? AND id NOT IN
                   (SELECT id FROM snapshots WHERE playlist_id = ? ORDER BY id DESC LIMIT ?)""",
                (playlist_id, playlist_id, _KEEP_SNAPSHOTS),
            )
        return int(cursor.lastrowid or 0)

    def snapshots(self, playlist_id: str) -> list[dict[str, Any]]:
        rows = self.db.rows("SELECT * FROM snapshots WHERE playlist_id = ? ORDER BY id DESC", (playlist_id,))
        return [
            {
                "snapshot_id": r["id"],
                "saved_at": r["created_at"],
                "tracks": len(content := json.loads(r["tracks"])),
                "starts_with": [t["title"] for t in content[:3]],
            }
            for r in rows
        ]

    def restore(self, playlist_id: str, snapshot_id: int | None) -> dict[str, Any]:
        row = self.db.row(
            "SELECT * FROM snapshots WHERE playlist_id = ?1 AND (?2 IS NULL OR id = ?2) ORDER BY id DESC LIMIT 1",
            (playlist_id, snapshot_id),
        )
        if not row:
            raise CuratorError("not_found", "There is no earlier session to restore.")
        ids = [t["video_id"] for t in json.loads(row["tracks"])]
        return {**self.replace(playlist_id, ids, "restore"), "restored_snapshot": row["id"]}
