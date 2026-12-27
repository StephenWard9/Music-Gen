"""The application itself, independent of MCP so other front ends can reuse it later."""

from __future__ import annotations

import json
import threading
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from importlib import resources
from pathlib import Path
from typing import Any

from . import curation, history, preferences
from .config import DiscoveryMode, Paths, Settings, load_settings
from .db import Database, utc_now
from .errors import CuratorError
from .models import Track, artist_key, tracks_from_raw
from .playlists import AI_DJ, PlaylistManager, playlist_url
from .profile import FamiliarityIndex, LibrarySync, Taste
from .wiim import WiiM
from .ytm import MusicService, build_client


def curator_instructions() -> str:
    """Repository copy when installed from a checkout, otherwise the packaged copy."""
    local = Path(__file__).resolve().parents[2] / "CURATOR_INSTRUCTIONS.md"
    if local.exists():
        return local.read_text(encoding="utf-8")
    return (resources.files("music_curator") / "CURATOR_INSTRUCTIONS.md").read_text(encoding="utf-8")


class Curator:
    def __init__(self, db: Database, music: MusicService, settings: Settings, settle_seconds: float = 1.0):
        self.db, self.music, self.settings = db, music, settings
        self.lock = threading.RLock()
        self.taste = Taste(db, settings)
        self.sync = LibrarySync(db, music, settings)
        self.playlists = PlaylistManager(db, music, settings, settle_seconds)
        self.wiim = WiiM(db, settings.wiim_host)

    @classmethod
    def open(cls, paths: Paths | None = None, client_factory: Callable[[], Any] | None = None) -> Curator:
        paths = paths or Paths()
        paths.ensure()
        settings = load_settings(paths)
        music = MusicService(client_factory or (lambda: build_client(paths, settings)))
        return cls(Database(paths.database), music, settings)

    # -- helpers ---------------------------------------------------------------

    def _present(self, tracks: Sequence[Track], index: FamiliarityIndex | None = None) -> list[dict[str, Any]]:
        self.db.remember_tracks(tracks)
        index = index or self.taste.familiarity_index()
        return [curation.describe(t, index) for t in tracks]

    def _artist_id(self, artist: str) -> str:
        if artist.startswith("UC") and len(artist) == 24 and " " not in artist:
            return artist
        found = [a for a in self.music.search(artist, "artists", 5) if a.get("browseId")]
        if not found:
            raise CuratorError("not_found", f"No artist called '{artist}' was found.")
        exact = [a for a in found if artist_key(str(a.get("artist") or "")) == artist_key(artist)]
        return (exact or found)[0]["browseId"]

    # -- library and discovery -------------------------------------------------

    def listening_history(self, limit: int) -> dict[str, Any]:
        items = self.music.history()
        recorded = history.record_live_history(self.db, items, self.settings.now().date())
        shown = self._present([t for t, _ in items[:limit]])
        for entry, (_, label) in zip(shown, items, strict=False):
            entry["played"] = label
        return {"tracks": shown, "available": len(items), "newly_recorded": recorded["new"], "coverage": history.coverage(self.db)}

    def liked_songs(self, limit: int) -> dict[str, Any]:
        return {"tracks": self._present(self.music.liked_songs(limit))}

    def list_playlists(self) -> dict[str, Any]:
        found = self.music.playlists()
        for p in found:
            p["made_by_music_curator"] = self.playlists.managed(p["id"]) is not None
        return {"playlists": found}

    def playlist_tracks(self, playlist: str, limit: int) -> dict[str, Any]:
        data = self.music.playlist(self.playlists.resolve(playlist), limit)
        return {
            "playlist": {k: data[k] for k in ("id", "title", "owned", "privacy", "count")},
            "tracks": self._present(data["tracks"]),
        }

    def library_artists(self, limit: int) -> dict[str, Any]:
        unique = {artist_key(a["name"]): a for a in self.music.library_artists(limit)}
        return {"artists": list(unique.values())[:limit]}

    def search(self, query: str, kind: str, limit: int) -> dict[str, Any]:
        raw = self.music.search(query, kind, limit)
        if kind in ("songs", "videos"):
            return {"tracks": self._present(tracks_from_raw(raw))}
        index = self.taste.familiarity_index()
        results = []
        for r in raw:
            if kind == "artists":
                name = r.get("artist")
                item = {"artist": name, "artist_id": r.get("browseId"), "known_artist": index.knows_artist(name or "")}
            elif kind == "albums":
                names = r.get("artist") or ", ".join(a["name"] for a in r.get("artists") or [])
                item = {"album": r.get("title"), "artist": names, "year": r.get("year"), "album_id": r.get("browseId")}
            else:
                item = {
                    "playlist": r.get("title"),
                    "by": r.get("author"),
                    "count": r.get("itemCount"),
                    "playlist_id": str(r.get("browseId") or "").removeprefix("VL"),
                }
            results.append({k: v for k, v in item.items() if v is not None})
        return {kind: results}

    def search_songs(self, queries: Sequence[str], per_query: int) -> dict[str, Any]:
        """Several song searches at once. Only the network part runs in parallel; the database stays on one thread."""
        _ = self.music.client  # sign in once, before the threads start

        def look(query: str) -> list[dict[str, Any]] | CuratorError:
            try:
                return self.music.search(query, "songs", per_query)
            except CuratorError as error:
                return error

        with ThreadPoolExecutor(max_workers=6) as pool:
            found = list(pool.map(look, queries))
        failures = [f for f in found if isinstance(f, CuratorError)]
        if len(failures) == len(found):
            raise failures[0]
        index = self.taste.familiarity_index()
        return {
            "results": [
                {"query": q, "problem": f.code} if isinstance(f, CuratorError)
                else {"query": q, "tracks": self._present(tracks_from_raw(f), index)}
                for q, f in zip(queries, found, strict=True)
            ]
        }

    def artist_tracks(self, artist: str, limit: int) -> dict[str, Any]:
        page = self.music.artist(self._artist_id(artist))
        index = self.taste.familiarity_index()
        songs = page.get("songs") or {}
        tracks: list[Track] = []
        # The artist page omits track lengths; the full song list includes them.
        if songs.get("browseId"):
            tracks = self.music.playlist(songs["browseId"].removeprefix("VL"), limit)["tracks"]
        tracks = tracks or tracks_from_raw(songs.get("results"))[:limit]

        def releases(key: str) -> list[dict[str, Any]]:
            found = (page.get(key) or {}).get("results") or []
            return [{"title": r.get("title"), "year": r.get("year"), "album_id": r.get("browseId")} for r in found[:10]]

        related = (page.get("related") or {}).get("results") or []
        return {
            "artist": page.get("name"),
            "known_artist": index.knows_artist(page.get("name") or ""),
            "subscribers": page.get("subscribers"),
            "monthly_audience": page.get("monthlyListeners"),
            "about": (page.get("description") or "")[:400] or None,
            "popular_tracks": self._present(tracks, index),
            "albums": releases("albums"),
            "singles": releases("singles"),
            "related_artists": [
                {"artist": r.get("title"), "artist_id": r.get("browseId"), "known_artist": index.knows_artist(r.get("title") or "")}
                for r in related
            ],
        }

    def album_tracks(self, album_id: str) -> dict[str, Any]:
        album = self.music.album(album_id)
        return {
            "album": album.get("title"),
            "type": album.get("type"),
            "year": album.get("year"),
            "tracks": self._present(tracks_from_raw(album.get("tracks"))),
        }

    def similar_tracks(self, video_id: str, limit: int, only_new_artists: bool) -> dict[str, Any]:
        good, _, _ = self.playlists.verify([video_id])
        if video_id not in good:
            raise CuratorError("not_found", "That seed track is not available on YouTube Music.")
        tracks = [t for t in self.music.radio(video_id, max(limit * (2 if only_new_artists else 1), 25)) if t.video_id != video_id]
        shown = self._present(tracks)
        if only_new_artists:
            shown = [t for t in shown if t["familiarity"] == "new_artist"]
        return {"seed": f"{good[video_id].title} by {good[video_id].artist_names}", "tracks": shown[:limit]}

    def recommendations(self, rows: int) -> dict[str, Any]:
        index = self.taste.familiarity_index()
        sections = []
        for row in self.music.home(rows):
            contents = [c for c in row.get("contents") or [] if isinstance(c, dict)]
            section: dict[str, Any] = {"title": row.get("title"), "tracks": self._present(tracks_from_raw(contents), index)}
            section["playlists"] = [
                {"title": c.get("title"), "playlist_id": c["playlistId"]}
                for c in contents
                if c.get("playlistId") and not c.get("videoId") and not c.get("browseId")
            ]
            section["albums"] = [
                {"title": c.get("title"), "album_id": c["browseId"]}
                for c in contents
                if str(c.get("browseId") or "").startswith("MPRE")
            ]
            sections.append({k: v for k, v in section.items() if v})
        return {"sections": sections, "note": "YouTube's suggestions, not evidence of preference."}

    # -- profile ---------------------------------------------------------------

    def analyse(self, restart: bool, budget_seconds: float) -> dict[str, Any]:
        progress = self.sync.run(budget_seconds, restart)
        result: dict[str, Any] = {"progress": progress}
        if progress["complete"]:
            self.taste.record_summary()
            result["profile"] = self.taste.summary()
        elif "stopped_by" not in progress:
            result["next"] = "The library is large. Call this tool again now to continue where it left off."
        return result

    def profile(self, context: str | None) -> dict[str, Any]:
        summary = self.taste.summary(context)
        if not summary["last_analysed"]:
            summary["next"] = "The library has not been fully analysed yet. Call initialise_music_profile first."
        return summary

    def feedback(
        self, video_id: str, reaction: preferences.Reaction, context: str | None, note: str | None
    ) -> dict[str, Any]:
        good, _, _ = self.playlists.verify([video_id])
        if video_id in good:
            track = good[video_id]
        elif cached := self.db.cached_track(video_id):
            track = cached[0]
        else:
            raise CuratorError("not_found", "That track could not be found on YouTube Music.")
        return preferences.record_feedback(self.db, track, reaction, context, note)

    # -- sessions --------------------------------------------------------------

    def _prepare(
        self,
        tracks: Sequence[curation.SessionTrack],
        stages: Sequence[curation.Stage],
        target_minutes: float | None,
        mode: DiscoveryMode | None,
        unfamiliar_percent: int | None,
        accept_issues: Sequence[str],
    ) -> tuple[list[tuple[Track, str | None]], dict[str, Any], FamiliarityIndex]:
        if not tracks:
            raise CuratorError("no_tracks", "A session needs at least one track.")
        if unknown := set(accept_issues) - curation.BLOCKING:
            raise CuratorError(
                "invalid_request", f"Unknown issue codes: {', '.join(sorted(unknown))}.", valid_codes=sorted(curation.BLOCKING)
            )
        good, rejected, unconfirmed = self.playlists.verify([t.video_id for t in tracks])
        chosen: list[tuple[Track, str | None]] = []
        seen: set[str] = set()
        duplicates = []
        for item in tracks:
            track = good.get(item.video_id)
            if not track:
                continue
            if track.video_id in seen or (track.artist and track.song_key in seen):
                duplicates.append(f"{track.title} by {track.artist_names}")
                continue
            seen |= {track.video_id, track.song_key}
            chosen.append((track, item.stage))
        index = self.taste.familiarity_index()
        report = curation.evaluate(
            chosen,
            index,
            self.settings.quality,
            mode=mode or self.settings.default_discovery_mode,
            target_minutes=target_minutes,
            unfamiliar_percent=unfamiliar_percent,
            stages=stages,
            accepted=accept_issues,
        )
        if rejected:
            report["issues"].insert(
                0,
                {
                    "code": "unverified_tracks",
                    "message": "These could not be confirmed on YouTube Music and will not be used. Choose replacements.",
                    "blocking": "unverified_tracks" not in accept_issues,
                    "tracks": rejected,
                },
            )
        if duplicates:
            report["duplicates_removed"] = duplicates
        if unconfirmed:
            report["playability_not_confirmed"] = unconfirmed
        return chosen, report, index

    def check_session(self, tracks: Sequence[curation.SessionTrack], **brief: Any) -> dict[str, Any]:
        chosen, report, index = self._prepare(tracks, **brief)
        return {
            "ready": bool(chosen) and not curation.blocking(report),
            "report": report,
            "running_order": [{"position": i, **curation.describe(t, index)} for i, (t, _) in enumerate(chosen, 1)],
        }

    def create_session(
        self,
        title: str,
        tracks: Sequence[curation.SessionTrack],
        destination: str,
        intention: str | None,
        play_on_wiim: bool = False,
        **brief: Any,
    ) -> dict[str, Any]:
        self.playlists.require_writable()
        if play_on_wiim and destination != AI_DJ:
            raise CuratorError("invalid_request", "The WiiM can only play the AI DJ playlist. Use destination 'ai_dj'.")
        if intention and len(intention) > 200:
            raise CuratorError("too_long", "Keep the intention under 200 characters, describing the music only.")
        chosen, report, index = self._prepare(tracks, **brief)
        if not chosen:
            raise CuratorError("no_tracks", "None of the tracks could be confirmed on YouTube Music.", report=report)
        if problems := curation.blocking(report):
            raise CuratorError(
                "needs_revision",
                "Nothing was created yet. Fix the blocking issues and call again.",
                hint="If an issue is intentional, pass its code in accept_issues instead.",
                blocking=[p["code"] for p in problems],
                report=report,
            )
        ids = [t.video_id for t, _ in chosen]
        notes: list[str] = []
        if destination == AI_DJ:
            written, notes = self.playlists.write_ai_dj(ids)
        else:
            written = self.playlists.create(title, ids)
        dropped = set(written.get("not_added", []))
        session_id = self._record_session(
            title,
            written["playlist_id"],
            intention,
            brief.get("mode") or self.settings.default_discovery_mode,
            brief.get("target_minutes"),
            report,
            [(t, s, index.classify(t)) for t, s in chosen if t.video_id not in dropped],
        )
        result = {"session_id": session_id, "playlist": written, "report": report, "notes": notes}
        if play_on_wiim:
            titles = [t.title for t, _ in chosen]
            try:
                result["wiim"] = self.wiim.play_preset(self.settings.ai_dj_title, lambda: titles)
            except CuratorError as error:  # the session itself was still created
                result["wiim"] = error.to_dict()
        return result

    def _record_session(
        self,
        title: str,
        playlist_id: str,
        intention: str | None,
        mode: str | None,
        target: float | None,
        report: dict[str, Any],
        tracks: Sequence[tuple[Track, str | None, str]],
    ) -> int:
        with self.db.transaction():
            cursor = self.db.execute(
                """INSERT INTO sessions (title, playlist_id, intention, discovery_mode, target_minutes, report, created_at)
                   VALUES (?,?,?,?,?,?,?)""",
                (title, playlist_id, intention, mode, target, json.dumps(report), utc_now()),
            )
            session_id = int(cursor.lastrowid or 0)
            for position, (t, stage, familiarity) in enumerate(tracks, 1):
                self.db.execute(
                    "INSERT INTO session_tracks VALUES (?,?,?,?,?,?,?,?)",
                    (session_id, position, t.video_id, t.title, t.artist_names, stage, familiarity, t.duration),
                )
        return session_id

    def sessions(self, limit: int, session_id: int | None) -> dict[str, Any]:
        where, params = ("WHERE id = ?", (session_id, limit)) if session_id else ("", (limit,))
        found = []
        for s in self.db.rows(f"SELECT * FROM sessions {where} ORDER BY id DESC LIMIT ?", params):
            tracks = self.db.rows("SELECT * FROM session_tracks WHERE session_id = ? ORDER BY position", (s["id"],))
            entry: dict[str, Any] = {
                "session_id": s["id"],
                "title": s["title"],
                "created_at": s["created_at"],
                "intention": s["intention"],
                "discovery_mode": s["discovery_mode"],
                "minutes": round(sum(t["duration"] or 0 for t in tracks) / 60),
                "url": playlist_url(s["playlist_id"]),
            }
            if session_id:
                entry["tracks"] = [
                    {k: t[k] for k in ("position", "video_id", "title", "artist", "stage", "familiarity") if t[k] is not None}
                    for t in tracks
                ]
            else:
                entry["track_count"] = len(tracks)
                entry["artists"] = list(dict.fromkeys(t["artist"] for t in tracks))[:12]
            found.append(entry)
        if session_id and not found:
            raise CuratorError("not_found", f"There is no session {session_id}.")
        dj = self.playlists.ai_dj_id()
        return {"sessions": found, "ai_dj_snapshots": self.playlists.snapshots(dj)[:10] if dj else []}

    def write_tracks(self, video_ids: Sequence[str], write: Callable[[list[str]], dict[str, Any]]) -> dict[str, Any]:
        """Verify IDs, drop duplicates, then hand the good ones to a playlist operation."""
        self.playlists.require_writable()
        good, rejected, _ = self.playlists.verify(video_ids)
        if video_ids and not good:
            raise CuratorError("no_tracks", "None of the tracks could be confirmed on YouTube Music.", rejected=rejected)
        result = write(list(good))
        if rejected:
            result["rejected"] = rejected
        return result

    def save_session(self, session_id: int | None, title: str | None) -> dict[str, Any]:
        """Copy a session, or whatever the AI DJ playlist holds now, into a playlist of its own."""
        self.playlists.require_writable()
        if session_id:
            session = self.sessions(1, session_id)["sessions"][0]
            ids = [t["video_id"] for t in session["tracks"]]
            title = title or session["title"]
        else:
            current = self.music.playlist(self.playlists.resolve(AI_DJ), None)
            ids = [t.video_id for t in current["tracks"]]
            title = title or f"{current['title']} {self.settings.now():%d %B %Y}"
        if not ids:
            raise CuratorError("no_tracks", "That session is empty.")
        name = title
        return self.write_tracks(ids, lambda good: self.playlists.create(name, good, "saved"))

    def playlist_link(self, playlist: str) -> dict[str, Any]:
        data = self.music.playlist(self.playlists.resolve(playlist), 1)
        return {"title": data["title"], "url": playlist_url(data["id"]), "privacy": data["privacy"], "tracks": data["count"]}

    def play_on_wiim(self) -> dict[str, Any]:
        return self.wiim.play_preset(self.settings.ai_dj_title, self._ai_dj_titles)

    def _ai_dj_titles(self) -> list[str]:
        playlist = self.music.playlist(self.playlists.resolve(AI_DJ), None)
        if not playlist["tracks"]:
            raise CuratorError("no_tracks", "The AI DJ playlist is empty. Create a session on it first.")
        return [t.title for t in playlist["tracks"]]

    def status(self) -> dict[str, Any]:
        signed_in: dict[str, Any]
        try:
            self.music.account_name()
            signed_in = {"signed_in": True}
        except CuratorError as error:
            signed_in = {"signed_in": False, "problem": error.to_dict()["error"]}
        dj = self.playlists.ai_dj_id()
        return {
            **signed_in,
            "read_only": self.settings.read_only,
            "default_discovery_mode": self.settings.default_discovery_mode,
            "last_analysed": self.db.get_meta("last_sync"),
            "ai_dj_playlist": playlist_url(dj) if dj else None,
            "coverage": history.coverage(self.db),
        }

