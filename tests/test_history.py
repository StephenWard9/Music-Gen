import json
import zipfile
from datetime import date

import pytest
from conftest import NOW
from fake_youtube import vid

from music_curator.errors import CuratorError
from music_curator.history import find_takeout, import_takeout, label_range

TODAY = date(2026, 12, 27)  # a Sunday


@pytest.mark.parametrize(
    ("label", "expected"),
    [
        ("Today", (TODAY, TODAY)),
        ("Yesterday", (date(2026, 12, 26), date(2026, 12, 26))),
        ("Last week", (date(2026, 12, 14), date(2026, 12, 20))),
        ("November 2026", (date(2026, 11, 1), date(2026, 11, 30))),
        ("December", (date(2026, 12, 1), TODAY)),
        ("Something new", None),
    ],
)
def test_history_labels(label, expected):
    assert label_range(label, TODAY) == expected


def test_reading_history_twice_does_not_double_count(curator):
    curator.listening_history(10)
    first = curator.db.scalar("SELECT COUNT(*) FROM plays")
    assert first == 3
    assert curator.listening_history(10)["newly_recorded"] == 0
    assert curator.db.scalar("SELECT COUNT(*) FROM plays") == first


def play(key, title, channel, when, header="YouTube Music", **extra):
    return {
        "header": header,
        "title": f"Watched {title}",
        "titleUrl": f"https://music.youtube.com/watch?v={vid(key)}",
        "subtitles": [{"name": channel, "url": "https://www.youtube.com/channel/UCx"}],
        "time": when,
        "products": ["YouTube"],
        **extra,
    }


RECORDS = [
    play("a", "Says", "Nils Frahm - Topic", "2023-03-01T10:00:00.000Z"),
    play("b", "Ambre", "Nils Frahm - Topic", "2023-03-02T20:00:00Z", header="YouTube"),
    play("c", "How to fix a tap", "Plumbing Channel", "2023-03-02T10:00:00Z", header="YouTube"),
    play("d", "Buy now", "Advertiser", "2023-03-02T10:00:00Z", details=[{"name": "From Google Ads"}]),
    {"header": "YouTube Music", "title": "Watched a video that has been removed", "time": "2023-03-02T10:00:00Z"},
    play("e", "Bad date", "X", "yesterday"),
    "nonsense",
]


def test_takeout_separates_music_from_viewing(curator, tmp_path):
    path = tmp_path / "takeout-1.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("Takeout/YouTube and YouTube Music/history/watch-history.json", json.dumps(RECORDS))
    result = import_takeout(curator.db, path, "Australia/Melbourne")
    assert (result["youtube_music_plays"], result["official_audio_played_in_ordinary_youtube"]) == (1, 1)
    assert result["left_out"] == {
        "ordinary_youtube_viewing": 1, "adverts": 1, "deleted_or_private_videos": 1, "unreadable": 2,
    }
    # 20:00 UTC is already the next morning in Melbourne.
    assert result["to"] == "2023-03-03"
    dump = "\n".join(curator.db.conn.iterdump())
    assert "fix a tap" not in dump and "Plumbing" not in dump
    assert import_takeout(curator.db, path, "Australia/Melbourne")["new_plays_added"] == 0


def test_live_history_is_ignored_where_takeout_already_covers_it(curator, tmp_path):
    curator.listening_history(10)
    path = tmp_path / "watch-history.json"
    path.write_text(json.dumps([play("frahm0", "Piece 0", "Nils Frahm - Topic", "2026-12-26T01:00:00Z")]))
    import_takeout(curator.db, path, "Australia/Melbourne")
    days = [r[0] for r in curator.db.rows("SELECT played_on FROM listening ORDER BY 1")]
    assert days == ["2026-12-26", "2026-12-27"]


@pytest.mark.parametrize(
    ("name", "content", "code"),
    [
        ("watch-history.html", "<html>", "takeout_html"),
        ("notes.txt", "x", "takeout_invalid"),
        ("watch-history.json", "{", "takeout_invalid"),
        ("watch-history.json", "{}", "takeout_invalid"),
        ("watch-history.json", "[]", "takeout_no_music"),
        ("broken.zip", "not a zip", "takeout_invalid"),
    ],
)
def test_bad_takeout_files(curator, tmp_path, name, content, code):
    path = tmp_path / name
    path.write_text(content)
    with pytest.raises(CuratorError) as caught:
        import_takeout(curator.db, path, "Australia/Melbourne")
    assert caught.value.code == code


def load_years(curator, tmp_path):
    records = [play(f"old{i % 3}", f"Old {i % 3}", "Lost Band - Topic", f"2023-05-{i + 1:02d}T10:00:00Z") for i in range(20)]
    records += [play("cur", "Current", "Steady Band - Topic", f"2023-06-{i + 1:02d}T10:00:00Z") for i in range(20)]
    records += [play("cur", "Current", "Steady Band - Topic", f"2026-11-{i + 1:02d}T10:00:00Z") for i in range(20)]
    path = tmp_path / "watch-history.json"
    path.write_text(json.dumps(records))
    import_takeout(curator.db, path, "Australia/Melbourne")


def test_forgotten_artists_and_evolution(curator, tmp_path):
    with pytest.raises(CuratorError) as caught:
        curator.taste.forgotten_artists(12, 10, 10)
    assert caught.value.code == "insufficient_history"
    load_years(curator, tmp_path)
    result = curator.taste.forgotten_artists(12, 10, 10)
    assert [a["artist"] for a in result["artists"]] == ["Lost Band"]
    assert result["artists"][0]["peak_year"] == "2023"
    assert len(result["artists"][0]["favourites"]) == 3
    years = curator.taste.evolution()["years"]
    assert [y["year"] for y in years] == ["2023", "2026"]
    assert years[0]["new_that_year"] is None  # the first year on record cannot show what was new
    assert years[1]["new_that_year"] == []


def test_fixture_clock():
    assert NOW.date() == TODAY


def test_split_export_uses_the_part_with_the_history(tmp_path):
    for name, member in (("takeout-x-001.zip", "Takeout/history/watch-history.json"), ("takeout-x-002.zip", "Takeout/a.mp4")):
        with zipfile.ZipFile(tmp_path / name, "w") as archive:
            archive.writestr(member, "[]")
    assert find_takeout(tmp_path).name == "takeout-x-001.zip"
