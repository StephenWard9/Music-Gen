import pytest
from fake_youtube import song

from music_curator.models import artist_key, normalise, parse_duration, song_key, track_from_raw, version_flags


def flags(title, artist="Someone", **extra):
    return version_flags(track_from_raw(song("a", title, artist, **{"album": None, **extra})))


@pytest.mark.parametrize(
    ("title", "expected"),
    [
        ("Live Forever", []),
        ("Cover Me", []),
        ("Remix to Ignition", []),
        ("Says (Live at Funkhaus)", ["live"]),
        ("Says - Live", ["live"]),
        ("Open Eye Signal (Rework)", ["remix"]),
        ("Creep (Karaoke Version)", ["karaoke"]),
        ("Creep (Acoustic Cover)", ["cover"]),
        ("Creep (slowed + reverb)", ["altered"]),
        ("Creep (Remastered 2009)", []),
    ],
)
def test_version_flags(title, expected):
    assert flags(title) == expected


def test_flags_from_artist_album_and_upload_type():
    assert flags("Creep", "Karaoke Stars") == ["karaoke"]
    assert flags("Creep", album={"name": "Live at Glastonbury"}) == ["live"]
    assert flags("Creep", videoType="MUSIC_VIDEO_TYPE_UGC") == ["user_upload"]
    assert flags("Creep", videoType="MUSIC_VIDEO_TYPE_OMV") == ["music_video"]


def test_same_recording_matches_across_labels():
    base = song_key("Says", "Nils Frahm")
    assert song_key("Says (Remastered 2020)", "Nils Frahm - Topic") == base
    assert song_key("Says - 2020 Remaster", "NILS FRAHM") == base
    assert song_key("Says (Official Audio)", "Nils Frahm") == base
    assert song_key("Says (Live)", "Nils Frahm") != base


def test_normalise_keeps_non_latin_names_apart():
    assert artist_key("Ólafur Arnalds") == artist_key("Olafur Arnalds")
    assert artist_key("The National") == artist_key("National")
    assert artist_key("坂本龍一") != artist_key("久石譲")
    assert normalise("!!!") == "!!!"


def test_durations_and_missing_facts():
    assert parse_duration("1:02:03") == 3723
    assert parse_duration("4:19") == 259
    assert parse_duration("n/a") is None
    track = track_from_raw({"videoId": "abcdefghijk", "title": "Only a title"})
    assert track.duration is None and track.artists == [] and track.album is None
    assert track_from_raw({"videoId": None, "title": "Removed"}) is None
