"""Reading the library, and working out what the evidence says about musical taste."""

from __future__ import annotations

import json
import math
import time
from collections import defaultdict
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

from . import preferences
from .config import Settings
from .db import Database, utc_now
from .errors import CuratorError
from .history import coverage, record_live_history
from .models import Track, artist_key, tracks_from_raw
from .ytm import MusicService

FIXED_STEPS = ["history", "liked", "library_songs", "library_artists", "library_albums", "recommendations", "playlists"]
SYSTEM_PLAYLISTS = {"LM", "SE", "RDPN"}
_STOP_CODES = {"auth_expired", "auth_invalid", "not_signed_in", "network_error", "rate_limited"}

FAMILIAR = "familiar_track"
KNOWN_ARTIST = "new_track_by_known_artist"
NEW_ARTIST = "new_artist"


class LibrarySync:
    """Copies the library locally in small steps, so a long analysis can span several tool calls."""

    def __init__(self, db: Database, music: MusicService, settings: Settings, clock: Callable[[], float] = time.monotonic):
        self.db, self.music, self.settings, self.clock = db, music, settings, clock

    def run(self, budget_seconds: float, restart: bool = False) -> dict[str, Any]:
        state = self.db.get_meta("sync")
        if restart or not state or not state["pending"]:
            state = {"pending": list(FIXED_STEPS), "done": [], "problems": [], "limits_reached": []}
        deadline = self.clock() + budget_seconds
        stopped: CuratorError | None = None
        while state["pending"] and self.clock() < deadline:
            step = state["pending"][0]
            try:
                extra = self._step(step, state)
            except CuratorError as error:
                if error.code in _STOP_CODES:
                    stopped = error
                    break
                state["problems"].append({"step": self._describe(step), "code": error.code, "message": error.message})
                extra = []
            state["pending"] = state["pending"][1:] + extra
            state["done"].append(step)
            self.db.set_meta("sync", state)
        if stopped and not state["done"]:
            raise stopped
        if not state["pending"]:
            self.db.set_meta("last_sync", utc_now())
        result: dict[str, Any] = {
            "complete": not state["pending"],
            "steps_done": len(state["done"]),
            "steps_remaining": len(state["pending"]),
            "problems": state["problems"],
            "limits_reached": state["limits_reached"],
        }
        if stopped:
            result["stopped_by"] = stopped.to_dict()["error"]
        return result

    def _describe(self, step: str) -> str:
        if step.startswith("playlist:"):
            title = self.db.scalar("SELECT title FROM playlists WHERE playlist_id = ?", (step[9:],))
            return f"playlist '{title}'"
        return step.replace("_", " ")

    def _step(self, step: str, state: dict[str, Any]) -> list[str]:
        db, limits = self.db, self.settings.limits
        if step == "history":
            record_live_history(db, self.music.history(), self.settings.now().date())
        elif step == "liked":
            self._replace_tracks("liked", self.music.liked_songs(limits.liked_songs), limits.liked_songs, state)
        elif step == "library_songs":
            self._replace_tracks("library", self.music.library_songs(limits.library_items), limits.library_items, state)
        elif step == "library_artists":
            artists = self.music.library_artists(limits.library_items)
            self._guard_empty("library_artists", artists)
            with db.transaction():
                db.execute("DELETE FROM library_artists")
                for a in artists:
                    db.execute(
                        "INSERT OR IGNORE INTO library_artists VALUES (?,?,?)", (artist_key(a["name"]), a["name"], a["id"])
                    )
        elif step == "library_albums":
            albums = [a for a in self.music.library_albums(limits.library_items) if a.get("browseId") and a.get("title")]
            self._guard_empty("library_albums", albums)
            with db.transaction():
                db.execute("DELETE FROM library_albums")
                for a in albums:
                    name = (a.get("artists") or [{}])[0].get("name") or ""
                    db.execute(
                        "INSERT OR IGNORE INTO library_albums VALUES (?,?,?,?,?)",
                        (a["browseId"], a["title"], name, artist_key(name) if name else "", a.get("year")),
                    )
        elif step == "recommendations":
            rows = self.music.home(6)
            found = [t for row in rows for t in tracks_from_raw(row.get("contents"))]
            db.remember_tracks(found)
            db.set_meta("recommended_artists", list(dict.fromkeys(t.artist for t in found if t.artist))[:30])
        elif step == "playlists":
            return self._sync_playlist_list()
        elif step.startswith("playlist:"):
            self._sync_playlist(step[9:], state)
        return []

    def _guard_empty(self, table: str, items: list[Any], where: str = "1") -> None:
        """A signed-out session can look like an empty library. Keep what is known instead of wiping it."""
        if not items and (self.db.scalar(f"SELECT COUNT(*) FROM {table} WHERE {where}") or 0) > 10:
            raise CuratorError(
                "suspicious_empty", "YouTube Music returned nothing where there used to be items, so the old copy was kept."
            )

    def _replace_tracks(self, kind: str, tracks: list[Track], limit: int, state: dict[str, Any]) -> None:
        self._guard_empty("library_tracks", tracks, f"kind = '{kind}'")
        if len(tracks) >= limit:
            state["limits_reached"].append(f"Only the first {limit} {kind} songs were read.")
        self.db.remember_tracks(tracks)
        with self.db.transaction():
            self.db.execute("DELETE FROM library_tracks WHERE kind = ?", (kind,))
            for position, t in enumerate(tracks):
                self.db.execute("INSERT OR IGNORE INTO library_tracks VALUES (?,?,?)", (kind, t.video_id, position))

    def _sync_playlist_list(self) -> list[str]:
        managed = {r[0] for r in self.db.rows("SELECT playlist_id FROM managed_playlists")}
        # Playlists made by this application are its own output, not evidence of the user's taste.
        found = [p for p in self.music.playlists() if p["id"] not in managed | SYSTEM_PLAYLISTS]
        self._guard_empty("playlists", found)
        with self.db.transaction():
            keep = {p["id"] for p in found}
            for row in self.db.rows("SELECT playlist_id FROM playlists"):
                if row[0] not in keep:
                    self.db.execute("DELETE FROM playlists WHERE playlist_id = ?", (row[0],))
            for p in found:
                self.db.execute(
                    """INSERT INTO playlists VALUES (?,?,?,?) ON CONFLICT(playlist_id) DO UPDATE SET
                       title = excluded.title, owned = excluded.owned, track_count = excluded.track_count""",
                    (p["id"], p["title"], int(p["owned"]), p["count"]),
                )
        own = [p["id"] for p in found if p["owned"]]
        saved = [p["id"] for p in found if not p["owned"]][: self.settings.limits.saved_playlists]
        return [f"playlist:{i}" for i in [*own, *saved]]

    def _sync_playlist(self, playlist_id: str, state: dict[str, Any]) -> None:
        limit = self.settings.limits.playlist_tracks
        data = self.music.playlist(playlist_id, limit)
        if len(data["tracks"]) >= limit:
            state["limits_reached"].append(f"Only the first {limit} tracks of '{data['title']}' were read.")
        self.db.remember_tracks(data["tracks"])
        with self.db.transaction():
            self.db.execute("UPDATE playlists SET owned = ? WHERE playlist_id = ?", (int(data["owned"]), playlist_id))
            self.db.execute("DELETE FROM playlist_tracks WHERE playlist_id = ?", (playlist_id,))
            for position, t in enumerate(data["tracks"]):
                self.db.execute("INSERT INTO playlist_tracks VALUES (?,?,?)", (playlist_id, position, t.video_id))


class Taste:
    """Questions about taste, answered from local data."""

    def __init__(self, db: Database, settings: Settings):
        self.db, self.settings = db, settings

    @property
    def today(self) -> date:
        return self.settings.now().date()

    def _since(self, days: int) -> str:
        return (self.today - timedelta(days=days)).isoformat()

    # -- artists ---------------------------------------------------------------

    def artists(self) -> list[dict[str, Any]]:
        """Every artist with evidence, scored so that deliberate choices outweigh passive plays."""
        facts: dict[str, dict[str, Any]] = defaultdict(
            lambda: {"artist": "", "liked": 0, "library": 0, "playlists": [], "followed": False, "plays": 0, "feedback": 0}
        )
        names: dict[str, str] = {}

        def note(key: str, name: str) -> dict[str, Any]:
            names.setdefault(key, name)
            return facts[key]

        for kind, field in (("liked", "liked"), ("library", "library")):
            for t in self.db.cached_tracks("library_tracks l JOIN tracks t USING (video_id) WHERE l.kind = ?", (kind,)):
                if t.artist:
                    note(artist_key(t.artist), t.artist)[field] += 1
        for r in self.db.rows(
            """SELECT DISTINCT t.artist_key k, t.artists a, p.title FROM playlist_tracks pt
               JOIN playlists p USING (playlist_id) JOIN tracks t USING (video_id) WHERE p.owned = 1"""
        ):
            artists = json.loads(r["a"])
            if artists:
                playlists = note(r["k"], artists[0]["name"])["playlists"]
                if r["title"] not in playlists:
                    playlists.append(r["title"])
        for r in self.db.rows("SELECT artist_key, name FROM library_artists"):
            note(r["artist_key"], r["name"])["followed"] = True
        for r in self.db.rows("SELECT artist_key k, MAX(artist) name, COUNT(*) n FROM listening WHERE artist_key != '' GROUP BY 1"):
            note(r["k"], r["name"])["plays"] = r["n"]
        points = {"love": 10, "like": 4, "dislike": -4, "never_again": -10}
        for r in self.db.rows("SELECT artist_key k, artist, reaction FROM track_feedback"):
            note(r["k"], r["artist"])["feedback"] += points.get(r["reaction"], 0)
        for r in self.db.rows("SELECT statement, polarity FROM preferences WHERE category='artist' AND status='active'"):
            note(artist_key(r["statement"]), r["statement"])["feedback"] += 12 if r["polarity"] == "prefer" else -12

        result = []
        for key, f in facts.items():
            deliberate = 4 * f["liked"] + 2 * f["library"] + 4 * len(f["playlists"]) + 3 * f["followed"]
            score = deliberate + f["feedback"] + 2 * math.log2(1 + f["plays"])
            basis = "deliberate_choices" if deliberate or f["feedback"] else "listening_only"
            result.append({**f, "artist": names[key], "key": key, "score": round(score, 1), "basis": basis})
        return sorted(result, key=lambda a: (-a["score"], a["artist"]))

    def top_artists(self, limit: int, days: int | None = None) -> list[dict[str, Any]]:
        if days is not None:
            rows = self.db.rows(
                """SELECT MAX(artist) artist, COUNT(*) plays, COUNT(DISTINCT song_key) different_tracks FROM listening
                   WHERE artist_key != '' AND played_on >= ? GROUP BY artist_key ORDER BY plays DESC, artist LIMIT ?""",
                (self._since(days), limit),
            )
            return [dict(r) for r in rows]
        return [_brief_artist(a) for a in self.artists()[:limit] if a["score"] > 0]

    # -- familiarity -----------------------------------------------------------

    def familiarity_index(self) -> FamiliarityIndex:
        f = self.settings.familiarity
        songs: set[str] = set()
        artists: set[str] = set()
        for r in self.db.rows(
            """SELECT song_key, artist_key FROM tracks WHERE video_id IN (SELECT video_id FROM library_tracks
               UNION SELECT video_id FROM playlist_tracks JOIN playlists USING (playlist_id) WHERE owned = 1)
               UNION SELECT song_key, artist_key FROM track_feedback WHERE reaction IN ('love', 'like', 'overplayed')"""
        ):
            songs.add(r[0])
            artists.add(r[1])
        songs |= {
            r[0]
            for r in self.db.rows(
                "SELECT song_key FROM listening GROUP BY 1 HAVING COUNT(*) >= ?", (f.familiar_track_min_plays,)
            )
        }
        artists |= {
            r[0]
            for r in self.db.rows(
                """SELECT artist_key FROM listening GROUP BY 1 HAVING COUNT(*) >= ?
                   UNION SELECT artist_key FROM library_artists UNION SELECT artist_key FROM library_albums""",
                (f.known_artist_min_plays,),
            )
        }
        artists |= {k for k, polarity in preferences.artist_opinions(self.db).items() if polarity == "prefer"}
        artists.discard("")
        last = {r[0]: r[1] for r in self.db.rows("SELECT song_key, MAX(played_on) FROM listening GROUP BY 1")}
        feedback = {
            r["song_key"]: dict(r) for r in self.db.rows("SELECT song_key, reaction, context, created_at FROM track_feedback ORDER BY id")
        }
        return FamiliarityIndex(songs, artists, last, feedback, preferences.artist_opinions(self.db), self.today)

    # -- summaries -------------------------------------------------------------

    def recently_played(self, days: int, limit: int) -> list[dict[str, Any]]:
        rows = self.db.rows(
            """SELECT video_id, title, artist, MAX(played_on) last_played, COUNT(*) plays FROM listening
               WHERE played_on >= ? GROUP BY song_key ORDER BY last_played DESC, plays DESC LIMIT ?""",
            (self._since(days), limit),
        )
        return [dict(r) for r in rows]

    def diversity(self) -> dict[str, Any] | None:
        counts = [r[0] for r in self.db.rows("SELECT COUNT(*) FROM listening WHERE artist_key != '' GROUP BY artist_key")]
        total = sum(counts)
        if total < 20:
            return None
        counts.sort(reverse=True)
        entropy = -sum(c / total * math.log(c / total) for c in counts)
        return {
            "plays": total,
            "different_artists": len(counts),
            "different_tracks": self.db.scalar("SELECT COUNT(DISTINCT song_key) FROM listening WHERE artist_key != ''"),
            "share_of_plays_from_top_10_artists": round(sum(counts[:10]) / total, 2),
            "evenness": round(entropy / math.log(len(counts)), 2) if len(counts) > 1 else 0.0,
            "how_to_read": "evenness runs from 0 (a few artists dominate) to 1 (plays spread evenly)",
        }

    def possibly_overplayed(self, limit: int = 10) -> list[dict[str, Any]]:
        rows = self.db.rows(
            """SELECT MAX(title) title, MAX(artist) artist, COUNT(*) plays_in_last_60_days FROM listening
               WHERE played_on >= ? GROUP BY song_key HAVING COUNT(*) >= 6 ORDER BY 3 DESC LIMIT ?""",
            (self._since(60), limit),
        )
        return [dict(r) for r in rows]

    def summary(self, context: str | None = None) -> dict[str, Any]:
        ranked = self.artists()
        count = self.db.scalar
        top_tracks = self.db.rows(
            """SELECT MAX(title) title, MAX(artist) artist, COUNT(*) plays FROM listening GROUP BY song_key
               HAVING COUNT(*) > 1 ORDER BY plays DESC LIMIT 15"""
        )
        own_playlists = []
        for p in self.db.rows("SELECT playlist_id, title FROM playlists WHERE owned = 1 ORDER BY track_count DESC LIMIT 25"):
            artists = self.db.rows(
                """SELECT t.artists a, COUNT(*) n FROM playlist_tracks JOIN tracks t USING (video_id)
                   WHERE playlist_id = ? AND t.artist_key != '' GROUP BY t.artist_key ORDER BY n DESC LIMIT 5""",
                (p["playlist_id"],),
            )
            own_playlists.append({"title": p["title"], "main_artists": [json.loads(r["a"])[0]["name"] for r in artists]})
        liked = self.db.cached_tracks(
            "library_tracks l JOIN tracks t USING (video_id) WHERE l.kind = 'liked' ORDER BY l.position LIMIT 20"
        )
        return {
            "observed": {
                "library": {
                    "liked_songs": count("SELECT COUNT(*) FROM library_tracks WHERE kind = 'liked'"),
                    "library_songs": count("SELECT COUNT(*) FROM library_tracks WHERE kind = 'library'"),
                    "library_artists": count("SELECT COUNT(*) FROM library_artists"),
                    "library_albums": count("SELECT COUNT(*) FROM library_albums"),
                    "own_playlists": count("SELECT COUNT(*) FROM playlists WHERE owned = 1"),
                    "saved_playlists": count("SELECT COUNT(*) FROM playlists WHERE owned = 0"),
                },
                "strongest_artists": [_brief_artist(a) for a in ranked[:25] if a["score"] > 0],
                "artists_across_several_playlists": [
                    {"artist": a["artist"], "playlists": len(a["playlists"])}
                    for a in sorted(ranked, key=lambda a: -len(a["playlists"]))[:12]
                    if len(a["playlists"]) > 1
                ],
                "most_played_tracks": [dict(r) for r in top_tracks],
                "most_recently_liked": [f"{t.title} by {t.artist_names}" for t in liked],
                "own_playlists": own_playlists,
                "diversity": self.diversity(),
                "possibly_overplayed": self.possibly_overplayed(),
            },
            "inferred_by_youtube": {
                "recommended_artists": self.db.get_meta("recommended_artists", []),
                "note": "YouTube's guesses, not evidence of preference.",
            },
            "expressed_preferences": preferences.summary(self.db, context),
            "coverage": coverage(self.db),
            "last_analysed": self.db.get_meta("last_sync"),
            "how_scores_work": (
                "Likes, own playlists, library and direct feedback count far more than plays, because plays may be "
                "autoplay. 'listening_only' artists have no deliberate choice behind them. Sound, mood and genre are "
                "not in this data: describe them from musical knowledge and present them as interpretation."
            ),
        }

    def record_summary(self) -> None:
        brief = [{"artist": a["artist"], "score": a["score"]} for a in self.artists()[:30]]
        self.db.execute("INSERT INTO profile_history (created_at, summary) VALUES (?,?)", (utc_now(), json.dumps(brief)))

    # -- change over time ------------------------------------------------------

    def evolution(self, top: int = 10) -> dict[str, Any]:
        years = [r[0] for r in self.db.rows("SELECT DISTINCT substr(played_on, 1, 4) FROM listening ORDER BY 1")]
        first_year = {r[0]: r[1] for r in self.db.rows("SELECT artist_key, MIN(substr(played_on,1,4)) FROM listening GROUP BY 1")}
        periods = []
        for year in years:
            rows = self.db.rows(
                """SELECT artist_key k, MAX(artist) artist, COUNT(*) plays FROM listening
                   WHERE artist_key != '' AND substr(played_on, 1, 4) = ? GROUP BY 1 ORDER BY plays DESC, artist""",
                (year,),
            )
            periods.append(
                {
                    "year": year,
                    "plays": sum(r["plays"] for r in rows),
                    "different_artists": len(rows),
                    "top_artists": [{"artist": r["artist"], "plays": r["plays"]} for r in rows[:top]],
                    # In the first year on record everything looks new, so nothing is claimed.
                    "new_that_year": [r["artist"] for r in rows if first_year[r["k"]] == year and r["plays"] >= 5][:top]
                    if year != years[0]
                    else None,
                }
            )
        return {"years": periods, "coverage": coverage(self.db)}

    def forgotten_artists(self, quiet_months: int, min_plays: int, limit: int) -> dict[str, Any]:
        cutoff = self._since(round(quiet_months * 30.44))
        earliest = self.db.scalar("SELECT MIN(played_on) FROM listening")
        if not earliest or earliest >= cutoff:
            raise CuratorError(
                "insufficient_history",
                f"There is no listening data from more than {quiet_months} months ago to compare with.",
                hint="Import a Google Takeout export with import_takeout_history to add past years.",
            )
        rows = self.db.rows(
            """SELECT artist_key k, MAX(artist) artist, SUM(played_on < ?1) before, SUM(played_on >= ?1) since,
                      MAX(played_on) last_played FROM listening WHERE artist_key != '' GROUP BY 1
               HAVING before >= ?2 AND since <= 0.05 * before ORDER BY before DESC LIMIT ?3""",
            (cutoff, min_plays, limit),
        )
        opinions = preferences.artist_opinions(self.db)
        found = []
        for r in rows:
            if opinions.get(r["k"]) == "avoid":
                continue
            peak = self.db.row(
                "SELECT substr(played_on,1,4) y, COUNT(*) n FROM listening WHERE artist_key = ? GROUP BY 1 ORDER BY 2 DESC LIMIT 1",
                (r["k"],),
            )
            tracks = self.db.rows(
                """SELECT MAX(video_id) video_id, MAX(title) title, COUNT(*) plays FROM listening
                   WHERE artist_key = ? GROUP BY song_key ORDER BY plays DESC LIMIT 3""",
                (r["k"],),
            )
            found.append(
                {
                    "artist": r["artist"],
                    "plays_before": r["before"],
                    "plays_since": r["since"],
                    "last_played": r["last_played"],
                    "peak_year": peak["y"] if peak else None,
                    "favourites": [dict(t) for t in tracks],
                }
            )
        recent = self.db.scalar("SELECT COUNT(*) FROM listening WHERE played_on >= ?", (cutoff,)) or 0
        notes = [] if recent >= 50 else ["Few recent plays are on record, so some of these may not really be forgotten."]
        return {"quiet_since": cutoff, "artists": found, "notes": notes, "coverage": coverage(self.db)}


def _brief_artist(a: dict[str, Any]) -> dict[str, Any]:
    brief = {"artist": a["artist"], "score": a["score"], "basis": a["basis"]}
    for field in ("liked", "library", "plays", "followed"):
        if a[field]:
            brief[field] = a[field]
    if a["playlists"]:
        brief["in_own_playlists"] = a["playlists"][:5]
    return brief


class FamiliarityIndex:
    def __init__(
        self,
        songs: set[str],
        artists: set[str],
        last_played: dict[str, str],
        feedback: dict[str, dict[str, Any]],
        artist_opinions: dict[str, str],
        today: date,
    ):
        self.songs, self.artists, self.last_played = songs, artists, last_played
        self.feedback, self.artist_opinions, self.today = feedback, artist_opinions, today

    def classify(self, track: Track) -> str:
        if track.song_key in self.songs:
            return FAMILIAR
        if any(artist_key(a.name) in self.artists for a in track.artists):
            return KNOWN_ARTIST
        return NEW_ARTIST

    def knows_artist(self, name: str) -> bool:
        return artist_key(name) in self.artists

    def days_since_played(self, track: Track) -> int | None:
        last = self.last_played.get(track.song_key)
        return (self.today - date.fromisoformat(last)).days if last else None

    def avoided_artist(self, track: Track) -> str | None:
        return next((a.name for a in track.artists if self.artist_opinions.get(artist_key(a.name)) == "avoid"), None)

