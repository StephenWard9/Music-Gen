"""Expressed preferences and feedback on individual tracks."""

from __future__ import annotations

import json
import sqlite3
from typing import Any, Literal

from .db import Database, utc_now
from .errors import CuratorError
from .models import Track, artist_key, normalise

Category = Literal["artist", "genre", "sound", "vocals", "energy", "discovery", "era", "other"]
Polarity = Literal["prefer", "avoid"]
Source = Literal["user_stated", "ai_inferred"]
Reaction = Literal["love", "like", "dislike", "never_again", "overplayed", "wrong_for_context"]

_DEFAULT_CONFIDENCE = {"user_stated": 0.9, "ai_inferred": 0.5}
MAX_STATEMENT = 200


def _public(row: sqlite3.Row) -> dict[str, Any]:
    return {k: row[k] for k in row.keys() if row[k] is not None}


def _log(db: Database, preference_id: int, action: str, before: Any, after: Any) -> None:
    db.execute(
        "INSERT INTO preference_changes (preference_id, action, before, after, changed_at) VALUES (?,?,?,?,?)",
        (preference_id, action, json.dumps(before) if before else None, json.dumps(after) if after else None, utc_now()),
    )


def _clean(text: str | None, limit: int, what: str) -> str | None:
    text = " ".join((text or "").split())
    if len(text) > limit:
        raise CuratorError(
            "too_long", f"Keep the {what} under {limit} characters: the musical point only, not the conversation."
        )
    return text or None


def get(db: Database, preference_id: int) -> dict[str, Any]:
    row = db.row("SELECT * FROM preferences WHERE id = ?", (preference_id,))
    if not row:
        raise CuratorError("not_found", f"There is no preference {preference_id}.")
    return _public(row)


def save(
    db: Database,
    statement: str,
    category: Category,
    polarity: Polarity,
    context: str | None = None,
    source: Source = "user_stated",
    confidence: float | None = None,
) -> dict[str, Any]:
    text = _clean(statement, MAX_STATEMENT, "preference")
    if not text:
        raise CuratorError("empty", "A preference needs some text.")
    context = normalise(context) if context and context.strip() else None
    confidence = _DEFAULT_CONFIDENCE[source] if confidence is None else confidence
    status = "active" if source == "user_stated" else "awaiting_confirmation"
    same = [
        r
        for r in db.rows("SELECT * FROM preferences WHERE category = ? AND context IS ?", (category, context))
        if normalise(r["statement"]) == normalise(text)
    ]
    with db.transaction():
        if same:
            existing = _public(same[0])
            if source == "ai_inferred" and existing["source"] == "user_stated":
                return {**existing, "note": "The user has already stated a view on this, so it was left unchanged."}
            db.execute(
                "UPDATE preferences SET polarity=?, statement=?, source=?, confidence=?, status=?, updated_at=? WHERE id=?",
                (
                    polarity,
                    text,
                    source,
                    confidence,
                    "active" if existing["status"] == "active" and existing["polarity"] == polarity else status,
                    utc_now(),
                    existing["id"],
                ),
            )
            saved = get(db, existing["id"])
            _log(db, existing["id"], "updated", existing, saved)
            return saved
        now = utc_now()
        cursor = db.execute(
            """INSERT INTO preferences (category, polarity, statement, context, source, confidence, status, created_at, updated_at)
               VALUES (?,?,?,?,?,?,?,?,?)""",
            (category, polarity, text, context, source, confidence, status, now, now),
        )
        saved = get(db, int(cursor.lastrowid or 0))
        _log(db, saved["id"], "created", None, saved)
        return saved


def update(
    db: Database,
    preference_id: int,
    *,
    confirm: bool = False,
    statement: str | None = None,
    polarity: Polarity | None = None,
    context: str | None = None,
    confidence: float | None = None,
) -> dict[str, Any]:
    before = get(db, preference_id)
    changes: dict[str, Any] = {}
    if statement is not None:
        changes["statement"] = _clean(statement, MAX_STATEMENT, "preference")
        if not changes["statement"]:
            raise CuratorError("empty", "A preference needs some text.")
    if polarity is not None:
        changes["polarity"] = polarity
    if context is not None:
        changes["context"] = normalise(context) if context.strip() else None
    if confidence is not None:
        changes["confidence"] = confidence
    if confirm:
        changes["status"] = "active"
        if confidence is None:
            changes["confidence"] = max(before["confidence"], 0.9)
    if not changes:
        raise CuratorError("nothing_to_change", "Give at least one thing to change, or confirm=true.")
    with db.transaction():
        assignments = ", ".join(f"{name} = ?" for name in changes)
        db.execute(
            f"UPDATE preferences SET {assignments}, updated_at = ? WHERE id = ?",
            (*changes.values(), utc_now(), preference_id),
        )
        after = get(db, preference_id)
        _log(db, preference_id, "confirmed" if confirm else "updated", before, after)
    return after


def delete(db: Database, preference_id: int) -> dict[str, Any]:
    before = get(db, preference_id)
    with db.transaction():
        db.execute("DELETE FROM preferences WHERE id = ?", (preference_id,))
        # Deleting means forgetting: the wording goes from the change log too.
        db.execute("DELETE FROM preference_changes WHERE preference_id = ?", (preference_id,))
    return before


def listing(db: Database, include_changes: bool = False) -> list[dict[str, Any]]:
    found = [_public(r) for r in db.rows("SELECT * FROM preferences ORDER BY status, category, updated_at DESC")]
    if include_changes:
        for item in found:
            item["changes"] = [
                {
                    "action": r["action"],
                    "at": r["changed_at"],
                    "before": json.loads(r["before"]) if r["before"] else None,
                }
                for r in db.rows("SELECT * FROM preference_changes WHERE preference_id = ? ORDER BY id", (item["id"],))
            ]
    return found


def summary(db: Database, context: str | None = None) -> dict[str, Any]:
    """Confirmed preferences grouped for use, with unconfirmed inferences kept apart."""
    wanted = normalise(context) if context and context.strip() else None
    result: dict[str, Any] = {"prefer": [], "avoid": [], "contexts": {}, "awaiting_confirmation": []}
    for item in listing(db):
        brief = {k: item[k] for k in ("id", "category", "statement", "confidence", "source")}
        if item["status"] != "active":
            result["awaiting_confirmation"].append({**brief, "polarity": item["polarity"], "context": item.get("context")})
        elif item.get("context"):
            if wanted is None or item["context"] == wanted:
                group = result["contexts"].setdefault(item["context"], {"prefer": [], "avoid": []})
                group[item["polarity"]].append(brief)
        else:
            result[item["polarity"]].append(brief)
    return result


def artist_opinions(db: Database) -> dict[str, str]:
    """Artist-level preferences that apply everywhere, keyed by normalised artist name."""
    rows = db.rows(
        "SELECT statement, polarity FROM preferences WHERE category = 'artist' AND status = 'active' AND context IS NULL"
    )
    return {artist_key(r["statement"]): r["polarity"] for r in rows}


def record_feedback(
    db: Database, track: Track, reaction: Reaction, context: str | None = None, note: str | None = None
) -> dict[str, Any]:
    note = _clean(note, MAX_STATEMENT, "note")
    context = normalise(context) if context and context.strip() else None
    if reaction == "wrong_for_context" and not context:
        raise CuratorError("context_needed", "Say which context the track does not suit, such as 'working'.")
    db.execute(
        """INSERT INTO track_feedback
           (video_id, title, artist, artist_key, song_key, reaction, context, note, created_at)
           VALUES (?,?,?,?,?,?,?,?,?)""",
        (track.video_id, track.title, track.artist, artist_key(track.artist), track.song_key, reaction, context, note, utc_now()),
    )
    return {"track": f"{track.title} by {track.artist_names or 'unknown artist'}", "reaction": reaction, "context": context}
