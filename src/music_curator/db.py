"""SQLite storage. Listening data and preferences only; never credentials or conversation text."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .errors import CuratorError
from .models import Artist, Track, artist_key

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE tracks (
    video_id TEXT PRIMARY KEY, title TEXT NOT NULL, artists TEXT NOT NULL, artist_key TEXT NOT NULL,
    song_key TEXT NOT NULL, album TEXT, duration INTEGER, video_type TEXT,
    available INTEGER NOT NULL DEFAULT 1, seen_at TEXT NOT NULL
);
CREATE INDEX tracks_song ON tracks(song_key);

-- source: 'live' (YouTube Music history page), 'takeout_music' (YouTube Music in Google Takeout),
-- 'takeout_topic' (official artist audio played in ordinary YouTube)
CREATE TABLE plays (
    id INTEGER PRIMARY KEY, video_id TEXT NOT NULL, title TEXT NOT NULL, artist TEXT NOT NULL,
    artist_key TEXT NOT NULL, song_key TEXT NOT NULL, played_at TEXT NOT NULL, played_on TEXT NOT NULL,
    approximate INTEGER NOT NULL DEFAULT 0, source TEXT NOT NULL,
    UNIQUE (source, video_id, played_at)
);
CREATE INDEX plays_day ON plays(played_on);
CREATE INDEX plays_artist ON plays(artist_key);
CREATE INDEX plays_song ON plays(song_key);

-- Takeout is the fuller record, so the live history page only counts for days after it ends.
CREATE VIEW listening AS SELECT * FROM plays WHERE source != 'live'
    OR played_on > COALESCE((SELECT MAX(played_on) FROM plays WHERE source != 'live'), '');

CREATE TABLE library_tracks (
    kind TEXT NOT NULL CHECK (kind IN ('liked', 'library')), video_id TEXT NOT NULL, position INTEGER NOT NULL,
    PRIMARY KEY (kind, video_id)
);
CREATE TABLE library_artists (artist_key TEXT PRIMARY KEY, name TEXT NOT NULL, browse_id TEXT);
CREATE TABLE library_albums (browse_id TEXT PRIMARY KEY, title TEXT NOT NULL, artist TEXT NOT NULL, artist_key TEXT NOT NULL, year TEXT);
CREATE TABLE playlists (
    playlist_id TEXT PRIMARY KEY, title TEXT NOT NULL, owned INTEGER NOT NULL, track_count INTEGER
);
CREATE TABLE playlist_tracks (
    playlist_id TEXT NOT NULL REFERENCES playlists(playlist_id) ON DELETE CASCADE,
    position INTEGER NOT NULL, video_id TEXT NOT NULL, PRIMARY KEY (playlist_id, position)
);

CREATE TABLE preferences (
    id INTEGER PRIMARY KEY, category TEXT NOT NULL, polarity TEXT NOT NULL, statement TEXT NOT NULL,
    context TEXT, source TEXT NOT NULL, confidence REAL NOT NULL, status TEXT NOT NULL,
    created_at TEXT NOT NULL, updated_at TEXT NOT NULL
);
CREATE TABLE preference_changes (
    id INTEGER PRIMARY KEY, preference_id INTEGER NOT NULL, action TEXT NOT NULL,
    before TEXT, after TEXT, changed_at TEXT NOT NULL
);
CREATE TABLE track_feedback (
    id INTEGER PRIMARY KEY, video_id TEXT NOT NULL, title TEXT NOT NULL, artist TEXT NOT NULL,
    artist_key TEXT NOT NULL, song_key TEXT NOT NULL, reaction TEXT NOT NULL, context TEXT, note TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE managed_playlists (
    playlist_id TEXT PRIMARY KEY, title TEXT NOT NULL, purpose TEXT NOT NULL, created_at TEXT NOT NULL,
    active INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE sessions (
    id INTEGER PRIMARY KEY, title TEXT NOT NULL, playlist_id TEXT NOT NULL, intention TEXT,
    discovery_mode TEXT, target_minutes REAL, report TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE TABLE session_tracks (
    session_id INTEGER NOT NULL REFERENCES sessions(id) ON DELETE CASCADE, position INTEGER NOT NULL,
    video_id TEXT NOT NULL, title TEXT NOT NULL, artist TEXT NOT NULL, stage TEXT, familiarity TEXT,
    duration INTEGER, PRIMARY KEY (session_id, position)
);
CREATE TABLE snapshots (
    id INTEGER PRIMARY KEY, playlist_id TEXT NOT NULL, reason TEXT NOT NULL, tracks TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE profile_history (id INTEGER PRIMARY KEY, created_at TEXT NOT NULL, summary TEXT NOT NULL);
"""


def utc_now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


class Database:
    def __init__(self, path: Path | str):
        self.path = str(path)
        # The service layer serialises access with a lock, so sharing across worker threads is safe.
        self.conn = sqlite3.connect(self.path, check_same_thread=False, isolation_level=None, timeout=15)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        # Claude Desktop and ChatGPT may each start a copy of the server.
        self.conn.execute("PRAGMA journal_mode = WAL")
        self._migrate()

    def _migrate(self) -> None:
        with self.transaction():
            version = self.conn.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise CuratorError("database_newer", "The database was created by a newer version of Music Curator.")
            if version < 1:
                for statement in _SCHEMA.split(";"):
                    if statement.strip():
                        self.conn.execute(statement)
                self.conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    @contextmanager
    def transaction(self) -> Iterator[None]:
        if self.conn.in_transaction:
            yield
            return
        self.conn.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.conn.execute("ROLLBACK")
            raise
        self.conn.execute("COMMIT")

    def close(self) -> None:
        self.conn.close()

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        return self.conn.execute(sql, tuple(params))

    def rows(self, sql: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        return self.conn.execute(sql, tuple(params)).fetchall()

    def row(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
        return self.conn.execute(sql, tuple(params)).fetchone()

    def scalar(self, sql: str, params: Iterable[Any] = ()) -> Any:
        row = self.row(sql, params)
        return row[0] if row else None

    # -- small key/value state -------------------------------------------------

    def get_meta(self, key: str, default: Any = None) -> Any:
        value = self.scalar("SELECT value FROM meta WHERE key = ?", (key,))
        return default if value is None else json.loads(value)

    def set_meta(self, key: str, value: Any) -> None:
        self.execute(
            "INSERT INTO meta VALUES (?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, json.dumps(value)),
        )

    # -- track metadata cache --------------------------------------------------

    def remember_tracks(self, tracks: Iterable[Track]) -> None:
        """Cache metadata exactly as YouTube Music returned it. Later gaps never erase known facts."""
        now = utc_now()
        with self.transaction():
            for t in tracks:
                self.execute(
                    """INSERT INTO tracks VALUES (?,?,?,?,?,?,?,?,?,?)
                       ON CONFLICT(video_id) DO UPDATE SET
                         title = excluded.title,
                         artists = CASE WHEN excluded.artists = '[]' THEN artists ELSE excluded.artists END,
                         artist_key = CASE WHEN excluded.artists = '[]' THEN artist_key ELSE excluded.artist_key END,
                         song_key = CASE WHEN excluded.artists = '[]' THEN song_key ELSE excluded.song_key END,
                         album = COALESCE(excluded.album, album),
                         duration = COALESCE(excluded.duration, duration),
                         video_type = COALESCE(excluded.video_type, video_type),
                         available = excluded.available, seen_at = excluded.seen_at""",
                    (
                        t.video_id,
                        t.title,
                        json.dumps([a.model_dump() for a in t.artists], ensure_ascii=False),
                        artist_key(t.artist),
                        t.song_key,
                        t.album,
                        t.duration,
                        t.video_type,
                        int(t.available),
                        now,
                    ),
                )

    def cached_track(self, video_id: str) -> tuple[Track, str] | None:
        row = self.row("SELECT * FROM tracks WHERE video_id = ?", (video_id,))
        return (self._track(row), row["seen_at"]) if row else None

    def cached_tracks(self, sql_from: str, params: Iterable[Any] = ()) -> list[Track]:
        return [self._track(r) for r in self.rows(f"SELECT t.* FROM {sql_from}", params)]

    @staticmethod
    def _track(row: sqlite3.Row) -> Track:
        return Track(
            video_id=row["video_id"],
            title=row["title"],
            artists=[Artist(**a) for a in json.loads(row["artists"])],
            album=row["album"],
            duration=row["duration"],
            video_type=row["video_type"],
            available=bool(row["available"]),
        )
