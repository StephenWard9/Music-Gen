"""Recording plays: the live YouTube Music history page and Google Takeout exports."""

from __future__ import annotations

import json
import re
import zipfile
from collections import Counter
from collections.abc import Iterable
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from .db import Database
from .errors import CuratorError
from .models import VIDEO_ID, Track, artist_key, song_key

LIVE_HISTORY_NOTE = (
    "YouTube Music's history page only exposes a recent window, groups older plays under labels such as "
    "'Last week', and does not say which plays were autoplay. At most one play per track per day is counted from it."
)

_MONTHS = {
    m: i + 1
    for i, m in enumerate(
        "january february march april may june july august september october november december".split()
    )
}
_DAYS = "monday tuesday wednesday thursday friday saturday sunday".split()


def label_range(label: str, today: date) -> tuple[date, date] | None:
    """The days a history heading could refer to, or None when the heading is not recognised."""
    text = label.strip().casefold()
    monday = today - timedelta(days=today.weekday())
    if text == "today":
        return today, today
    if text == "yesterday":
        return today - timedelta(days=1), today - timedelta(days=1)
    if text in _DAYS:
        back = (today.weekday() - _DAYS.index(text)) % 7 or 7
        return today - timedelta(days=back), today - timedelta(days=back)
    if text == "this week":
        return monday, today
    if text == "last week":
        return monday - timedelta(days=7), monday - timedelta(days=1)
    if text == "this month":
        return today.replace(day=1), today
    if text == "last month":
        end = today.replace(day=1) - timedelta(days=1)
        return end.replace(day=1), end
    match = re.fullmatch(r"([a-z]+)(?:\s+(\d{4}))?", text)
    if match and match[1] in _MONTHS:
        month = _MONTHS[match[1]]
        year = int(match[2]) if match[2] else today.year - (month > today.month)
        start = date(year, month, 1)
        end = (start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        return start, min(end, today)
    return None


def record_live_history(db: Database, items: Iterable[tuple[Track, str]], today: date) -> dict[str, int]:
    """Store the history page. Reading the same page twice never counts a play twice."""
    items = list(items)
    db.remember_tracks(t for t, _ in items)
    added = undated = 0
    with db.transaction():
        for track, label in items:
            days = label_range(label, today)
            if days is None:
                undated += 1
                continue
            start, end = days
            already = db.scalar(
                "SELECT 1 FROM plays WHERE source = 'live' AND video_id = ? AND played_on BETWEEN ? AND ?",
                (track.video_id, start.isoformat(), end.isoformat()),
            )
            if already:
                continue
            _insert_play(db, track.video_id, track.title, track.artist, end.isoformat(), end, start != end, "live")
            added += 1
    return {"returned": len(items), "new": added, "undated": undated}


def _insert_play(
    db: Database, video_id: str, title: str, artist: str, at: str, on: date, approximate: bool, source: str
) -> bool:
    cursor = db.execute(
        """INSERT OR IGNORE INTO plays
           (video_id, title, artist, artist_key, song_key, played_at, played_on, approximate, source)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (
            video_id,
            title,
            artist,
            artist_key(artist) if artist else "",
            song_key(title, artist),
            at,
            on.isoformat(),
            int(approximate),
            source,
        ),
    )
    return cursor.rowcount > 0


# -- Google Takeout ----------------------------------------------------------------

_HISTORY_FILE = re.compile(r"(?:^|/)watch-history[^/]*\.(json|html)$", re.IGNORECASE)
_MAX_BYTES = 1_500_000_000
_JSON_HELP = (
    "At takeout.google.com select only 'YouTube and YouTube Music', open 'Multiple formats', change History "
    "from HTML to JSON, and export again."
)


def find_takeout(downloads: Path | None = None) -> Path:
    folder = downloads or Path.home() / "Downloads"
    found = []
    if folder.is_dir():
        zips = list(folder.glob("takeout-*.zip"))
        # Large exports are split, and only one part holds the history. If none does, the import explains.
        found = [*filter(_holds_history, zips), *folder.glob("watch-history*.json")] or zips
    if not found:
        raise CuratorError("takeout_not_found", f"No Google Takeout export was found in {folder}.", hint=_JSON_HELP)
    return max(found, key=lambda p: p.stat().st_mtime)


def _holds_history(path: Path) -> bool:
    try:
        with zipfile.ZipFile(path) as archive:
            return any(_HISTORY_FILE.search(name) for name in archive.namelist())
    except (zipfile.BadZipFile, OSError):
        return False


def _load_takeout(path: Path) -> list[Any]:
    if not path.is_file():
        raise CuratorError("takeout_not_found", f"There is no file at {path}.")
    if path.suffix.lower() == ".html":
        raise CuratorError("takeout_html", "This export is in HTML format, which has no reliable dates.", hint=_JSON_HELP)
    if path.suffix.lower() not in (".zip", ".json"):
        raise CuratorError("takeout_invalid", "Choose a Google Takeout .zip or a watch-history.json file.")
    documents: list[bytes] = []
    try:
        if path.suffix.lower() == ".zip":
            with zipfile.ZipFile(path) as archive:
                members = [m for m in archive.infolist() if _HISTORY_FILE.search(m.filename)]
                wanted = [m for m in members if m.filename.lower().endswith(".json")]
                if not wanted:
                    if members:
                        raise CuratorError("takeout_html", "This export is in HTML format.", hint=_JSON_HELP)
                    raise CuratorError(
                        "takeout_invalid",
                        "This Takeout file has no YouTube watch history in it.",
                        hint="Large exports are split into several files; try the others. " + _JSON_HELP,
                    )
                if sum(m.file_size for m in wanted) > _MAX_BYTES:
                    raise CuratorError("takeout_invalid", "The watch history file is unexpectedly large.")
                documents = [archive.read(m) for m in wanted]
        else:
            if path.stat().st_size > _MAX_BYTES:
                raise CuratorError("takeout_invalid", "The watch history file is unexpectedly large.")
            documents = [path.read_bytes()]
        records: list[Any] = []
        for document in documents:
            data = json.loads(document.decode("utf-8-sig"))
            if not isinstance(data, list):
                raise CuratorError("takeout_invalid", "This is not a watch-history.json file from Google Takeout.")
            records.extend(data)
        return records
    except (zipfile.BadZipFile, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise CuratorError("takeout_invalid", "The file is damaged or incomplete. Download it again.") from exc


def classify_takeout(record: Any) -> tuple[str, dict[str, Any] | None]:
    """Decide whether one Takeout record is music.

    Only two signals are trusted: Google filing the play under YouTube Music, and YouTube's
    auto-generated "Artist - Topic" channels, which hold official audio. Everything else is
    ordinary viewing and none of its details are kept.
    """
    if not isinstance(record, dict):
        return "unreadable", None
    if any(isinstance(d, dict) and "Google Ads" in str(d.get("name")) for d in record.get("details") or []):
        return "adverts", None
    subtitles = record.get("subtitles") or [{}]
    channel = str(subtitles[0].get("name") or "") if isinstance(subtitles[0], dict) else ""
    if record.get("header") == "YouTube Music":
        source = "takeout_music"
    elif channel.endswith(" - Topic"):
        source = "takeout_topic"
    else:
        return "ordinary_youtube", None
    match = re.search(r"[?&]v=([\w-]{11})(?:&|$)", str(record.get("titleUrl") or ""))
    title = re.sub(r"^(?:Watched|Listened to|Played)\s+", "", str(record.get("title") or ""))
    if not match or not VIDEO_ID.match(match[1]) or not title or title.startswith("http"):
        return "unavailable", None
    try:
        played = datetime.fromisoformat(str(record.get("time")))
    except ValueError:
        return "unreadable", None
    if played.tzinfo is None:
        return "unreadable", None
    return source, {"video_id": match[1], "title": title, "artist": channel.removesuffix(" - Topic"), "played": played}


def import_takeout(db: Database, path: Path, timezone: str) -> dict[str, Any]:
    zone = ZoneInfo(timezone)
    counts: Counter[str] = Counter()
    added = 0
    first: datetime | None = None
    last: datetime | None = None
    records = _load_takeout(path)
    with db.transaction():
        for record in records:
            kind, play = classify_takeout(record)
            counts[kind] += 1
            if not play:
                continue
            when = play["played"]
            first, last = min(first or when, when), max(last or when, when)
            added += _insert_play(
                db,
                play["video_id"],
                play["title"],
                play["artist"],
                when.isoformat(),
                when.astimezone(zone).date(),
                False,
                kind,
            )
    music = counts["takeout_music"] + counts["takeout_topic"]
    if not music:
        raise CuratorError(
            "takeout_no_music",
            f"The file has {len(records)} entries but none could be identified as music.",
            hint="Check that the export came from the Google account used for YouTube Music, with English as its language.",
        )
    return {
        "music_plays_found": music,
        "new_plays_added": added,
        "already_imported": music - added,
        "from": first.astimezone(zone).date().isoformat() if first else None,
        "to": last.astimezone(zone).date().isoformat() if last else None,
        "youtube_music_plays": counts["takeout_music"],
        "official_audio_played_in_ordinary_youtube": counts["takeout_topic"],
        "left_out": {
            "ordinary_youtube_viewing": counts["ordinary_youtube"],
            "adverts": counts["adverts"],
            "deleted_or_private_videos": counts["unavailable"],
            "unreadable": counts["unreadable"],
        },
        "notes": [
            "Ordinary YouTube viewing was only counted; no titles from it were stored.",
            "Music videos watched in the ordinary YouTube app are left out unless they are official artist audio.",
            "Takeout does not mark autoplay, and podcasts played in YouTube Music may be included.",
        ],
    }


def coverage(db: Database) -> dict[str, Any]:
    """What listening evidence exists, so that conclusions can be stated with the right caution."""
    result: dict[str, Any] = {}
    for label, clause in (("live_history", "source = 'live'"), ("google_takeout", "source != 'live'")):
        row = db.row(f"SELECT COUNT(*) n, MIN(played_on) a, MAX(played_on) b FROM plays WHERE {clause}")
        result[label] = {"plays": row["n"], "from": row["a"], "to": row["b"]} if row and row["n"] else None
    limitations = [LIVE_HISTORY_NOTE]
    if not result["google_takeout"]:
        limitations.append(
            "Long-term listening is unknown until a Google Takeout export is imported (import_takeout_history)."
        )
    result["limitations"] = limitations
    return result
