"""Checks a proposed session against its brief. It reports; the assistant decides and re-orders."""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from .config import DiscoveryMode, QualitySettings
from .models import Track, artist_key, version_flags
from .profile import FAMILIAR, KNOWN_ARTIST, NEW_ARTIST, FamiliarityIndex

DISCOVERY_MIX: dict[str, dict[str, int]] = {
    "comfort": {FAMILIAR: 80, KNOWN_ARTIST: 15, NEW_ARTIST: 5},
    "balanced": {FAMILIAR: 40, KNOWN_ARTIST: 30, NEW_ARTIST: 30},
    "explore": {FAMILIAR: 15, KNOWN_ARTIST: 30, NEW_ARTIST: 55},
    "adventurous": {FAMILIAR: 5, KNOWN_ARTIST: 15, NEW_ARTIST: 80},
}

# Problems that stop a playlist being written unless the assistant accepts them by code.
BLOCKING = {
    "unverified_tracks",
    "duration_off_target",
    "consecutive_same_artist",
    "artist_repeated",
    "unwanted_version",
    "rejected_track",
    "avoided_artist",
}
_UNWANTED = {"live", "remix", "cover", "karaoke", "altered", "user_upload"}


class SessionTrack(BaseModel):
    """One track in the intended playing order."""

    model_config = ConfigDict(extra="forbid")
    video_id: str
    stage: str | None = Field(None, description="Name of the stage this track belongs to, if stages are used")


class Stage(BaseModel):
    """One part of an emotional progression, in playing order."""

    model_config = ConfigDict(extra="forbid")
    name: str = Field(max_length=60)
    minutes: float = Field(gt=0)
    intention: str | None = Field(None, max_length=200)


def target_mix(mode: DiscoveryMode, unfamiliar_percent: int | None) -> dict[str, int]:
    base = DISCOVERY_MIX[mode]
    if unfamiliar_percent is None:
        return dict(base)
    known = round(unfamiliar_percent * base[KNOWN_ARTIST] / (base[KNOWN_ARTIST] + base[NEW_ARTIST]))
    return {FAMILIAR: 100 - unfamiliar_percent, KNOWN_ARTIST: known, NEW_ARTIST: unfamiliar_percent - known}


def describe(track: Track, index: FamiliarityIndex) -> dict[str, Any]:
    """Compact form of a track for the assistant: facts, flags and history, with unknowns left out."""
    item: dict[str, Any] = {"video_id": track.video_id, "title": track.title, "artists": track.artist_names}
    if track.album:
        item["album"] = track.album
    if track.duration:
        item["duration"] = f"{track.duration // 60}:{track.duration % 60:02d}"
    item["familiarity"] = index.classify(track)
    if flags := version_flags(track):
        item["version_flags"] = flags
    if (days := index.days_since_played(track)) is not None:
        item["days_since_played"] = days
    if feedback := index.feedback.get(track.song_key):
        item["feedback"] = feedback["reaction"] + (f" ({feedback['context']})" if feedback["context"] else "")
    if index.avoided_artist(track):
        item["avoid_artist"] = True
    if not track.available:
        item["available"] = False
    return item


def evaluate(
    tracks: Sequence[tuple[Track, str | None]],
    index: FamiliarityIndex,
    quality: QualitySettings,
    *,
    mode: DiscoveryMode,
    target_minutes: float | None = None,
    unfamiliar_percent: int | None = None,
    stages: Sequence[Stage] = (),
    accepted: Collection[str] = (),
) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []

    def issue(code: str, message: str, positions: Sequence[int] = ()) -> None:
        entry: dict[str, Any] = {"code": code, "message": message}
        entry["blocking"] = code in BLOCKING and code not in accepted
        if positions:
            entry["positions"] = list(positions)
        issues.append(entry)

    total = sum(t.duration or 0 for t, _ in tracks)
    unknown = [i for i, (t, _) in enumerate(tracks, 1) if not t.duration]
    if unknown:
        issue("duration_unknown", "YouTube Music gave no length for these tracks, so the total is a minimum.", unknown)
    minutes = total / 60
    if target_minutes and abs(minutes - target_minutes) > quality.duration_tolerance * target_minutes:
        direction = "short of" if minutes < target_minutes else "over"
        issue(
            "duration_off_target",
            f"The session is {minutes:.0f} minutes, {abs(minutes - target_minutes):.0f} {direction} the "
            f"{target_minutes:.0f} requested.",
        )

    recent_positions: dict[str, int] = {}
    close: list[int] = []
    for position, (track, _) in enumerate(tracks, 1):
        key = artist_key(track.artist) if track.artist else ""
        if key and position - recent_positions.get(key, -(10**6)) <= quality.min_artist_gap:
            close.append(position)
        recent_positions[key] = position
    if close:
        issue("consecutive_same_artist", "These tracks follow the same artist too closely.", close)

    per_artist = Counter(artist_key(t.artist) for t, _ in tracks if t.artist)
    over = {k for k, n in per_artist.items() if n > quality.max_tracks_per_artist}
    if over:
        names = sorted({t.artist for t, _ in tracks if artist_key(t.artist) in over})
        issue("artist_repeated", f"More than {quality.max_tracks_per_artist} tracks each by: {', '.join(names)}.")

    versions, videos, rejected, avoided, recent, rest = [], [], [], [], [], []
    for position, (track, _) in enumerate(tracks, 1):
        flags = set(version_flags(track))
        if flags & _UNWANTED:
            versions.append(position)
        if "music_video" in flags:
            videos.append(position)
        reaction = (index.feedback.get(track.song_key) or {}).get("reaction")
        if reaction in ("dislike", "never_again"):
            rejected.append(position)
        if reaction == "overplayed":
            rest.append(position)
        if index.avoided_artist(track):
            avoided.append(position)
        days = index.days_since_played(track)
        if days is not None and days < quality.avoid_played_within_days:
            recent.append(position)
    if versions:
        issue("unwanted_version", "Live, remix, cover, karaoke, altered or user-uploaded versions. Prefer the album recording.", versions)
    if videos:
        issue("music_video", "Music videos can have different audio from the album recording.", videos)
    if rejected:
        issue("rejected_track", "The user has said they dislike these tracks.", rejected)
    if rest:
        issue("needs_rest", "The user has said these are overplayed.", rest)
    if avoided:
        issue("avoided_artist", "The user prefers to avoid these artists.", avoided)
    if recent:
        issue("recently_played", f"Played within the last {quality.avoid_played_within_days} days.", recent)

    kinds = Counter(index.classify(t) for t, _ in tracks)
    count = len(tracks) or 1
    actual = {k: round(100 * kinds[k] / count) for k in (FAMILIAR, KNOWN_ARTIST, NEW_ARTIST)}
    target = target_mix(mode, unfamiliar_percent)
    # With an explicit percentage only the familiar share was asked for.
    checked = (FAMILIAR,) if unfamiliar_percent is not None else (FAMILIAR, KNOWN_ARTIST, NEW_ARTIST)
    if any(abs(actual[k] - target[k]) > quality.mix_tolerance_points for k in checked):
        issue("mix_off_target", "The balance of familiar and unfamiliar music is some way from the target.")

    stage_report = []
    if stages:
        names = [s.name for s in stages]
        positions = [names.index(s) if s in names else -1 for _, s in tracks]
        if -1 in positions:
            issue(
                "stage_unknown",
                "These tracks do not name one of the stages.",
                [i for i, p in enumerate(positions, 1) if p == -1],
            )
        ordered = [p for p in positions if p >= 0]
        if ordered != sorted(ordered):
            issue("stage_order", "Tracks are not grouped in the order of the stages.")
        for stage in stages:
            actual_minutes = sum(t.duration or 0 for t, s in tracks if s == stage.name) / 60
            stage_report.append({"stage": stage.name, "planned_minutes": stage.minutes, "actual_minutes": round(actual_minutes, 1)})
            if abs(actual_minutes - stage.minutes) > max(5, 0.4 * stage.minutes):
                issue("stage_duration", f"'{stage.name}' runs {actual_minutes:.0f} minutes against {stage.minutes:.0f} planned.")

    report: dict[str, Any] = {
        "tracks": len(tracks),
        "minutes": round(minutes, 1),
        "mix_percent": actual,
        "mix_target": target,
        "mix_note": "Familiarity is judged only from the listening data on record, which is incomplete.",
        "issues": issues,
    }
    if stage_report:
        report["stages"] = stage_report
    return report


def blocking(report: dict[str, Any]) -> list[dict[str, Any]]:
    return [i for i in report["issues"] if i["blocking"]]
