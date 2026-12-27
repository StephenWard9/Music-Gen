from fake_youtube import song, vid

from music_curator import preferences
from music_curator.models import track_from_raw
from ytmusicapi.exceptions import YTMusicServerError

EXPIRED = YTMusicServerError("Server returned HTTP 401: Unauthorized.\nLogin Required")


def test_analysis_reports_evidence_and_limits(analysed):
    profile = analysed.taste.summary()
    library = profile["observed"]["library"]
    assert (library["liked_songs"], library["own_playlists"], library["saved_playlists"]) == (5, 2, 1)
    top = profile["observed"]["strongest_artists"][0]
    assert top["artist"] == "Nils Frahm" and top["basis"] == "deliberate_choices"
    assert {a["artist"] for a in profile["observed"]["artists_across_several_playlists"]} == {"Nils Frahm", "Jon Hopkins"}
    assert profile["coverage"]["google_takeout"] is None
    assert any("Takeout" in text for text in profile["coverage"]["limitations"])
    assert profile["inferred_by_youtube"]["recommended_artists"] == ["New Artist 2"]


def test_deliberate_choices_outweigh_heavy_passive_play(analysed):
    db = analysed.db
    for day in range(1, 29):
        for n in range(10):
            db.execute(
                "INSERT INTO plays (video_id,title,artist,artist_key,song_key,played_at,played_on,source) VALUES (?,?,?,?,?,?,?,?)",
                (vid("auto"), "Auto", "Autoplay Act", "autoplay act", "auto|autoplay act", f"2026-10-{day:02d}T{n:02d}", f"2026-10-{day:02d}", "takeout_music"),
            )
    artists = {a["artist"]: a for a in analysed.taste.artists()}
    assert artists["Autoplay Act"]["plays"] == 280
    assert artists["Autoplay Act"]["basis"] == "listening_only"
    assert artists["Autoplay Act"]["score"] < artists["Nils Frahm"]["score"]


def test_familiarity_levels(analysed):
    index = analysed.taste.familiarity_index()
    kind = lambda *a: index.classify(track_from_raw(song(*a)))  # noqa: E731
    assert kind("x", "Piece 0 (Remastered)", "Nils Frahm") == "familiar_track"  # other video, same recording
    assert kind("x", "Never played", "Nils Frahm") == "new_track_by_known_artist"
    assert kind("x", "Unheard 1", "New Artist 1") == "new_artist"  # one stray play is not familiarity
    assert kind("x", "Unheard 0", "New Artist 0") == "new_artist"  # only in someone else's playlist


def test_own_output_is_not_treated_as_taste(analysed):
    made = analysed.playlists.create("Generated", [vid("new5")])
    analysed.analyse(True, 60)
    assert not analysed.db.row("SELECT 1 FROM playlists WHERE playlist_id = ?", (made["playlist_id"],))
    assert analysed.taste.familiarity_index().knows_artist("New Artist 5") is False


def test_analysis_can_span_several_calls(curator):
    ticks = iter(range(0, 1000, 10))
    curator.sync.clock = lambda: next(ticks)
    first = curator.analyse(False, 25)
    assert not first["progress"]["complete"] and "next" in first and "profile" not in first
    calls = 1
    while not curator.analyse(False, 25)["progress"]["complete"]:
        calls += 1
        assert calls < 20
    assert curator.taste.summary()["observed"]["library"]["liked_songs"] == 5


def test_one_unreadable_page_does_not_stop_the_rest(curator, youtube):
    youtube.fail["get_library_albums"] = [KeyError("contents")]
    progress = curator.analyse(True, 60)["progress"]
    assert progress["complete"]
    assert [(p["step"], p["code"]) for p in progress["problems"]] == [("library albums", "unexpected_response")]


def test_expired_sign_in_keeps_existing_data_and_can_resume(analysed, youtube):
    youtube.fail["get_library_songs"] = [EXPIRED]
    progress = analysed.analyse(True, 60)["progress"]
    assert progress["stopped_by"]["code"] == "auth_expired"
    assert analysed.db.scalar("SELECT COUNT(*) FROM library_tracks WHERE kind='library'") == 1
    assert analysed.analyse(False, 60)["progress"]["complete"]


def test_suddenly_empty_library_is_not_believed(curator, youtube):
    youtube.liked = youtube.add(*[song(f"liked{i}", f"L{i}", "A") for i in range(12)])
    curator.analyse(True, 60)
    youtube.liked = []
    problems = curator.analyse(True, 60)["progress"]["problems"]
    assert problems[0]["code"] == "suspicious_empty"
    assert curator.db.scalar("SELECT COUNT(*) FROM library_tracks WHERE kind='liked'") == 12


def test_avoided_artist_drops_and_loved_track_lifts(analysed):
    preferences.save(analysed.db, "Nils Frahm", "artist", "avoid")
    analysed.feedback(vid("new3"), "love", None, None)
    names = [a["artist"] for a in analysed.taste.artists()]
    assert names.index("New Artist 3") < names.index("New Artist 1")
    index = analysed.taste.familiarity_index()
    assert index.avoided_artist(track_from_raw(song("q", "Anything", "Nils Frahm"))) == "Nils Frahm"


def test_signed_out_account_page_is_reported_as_expired(curator, youtube):
    youtube.fail["get_account_info"] = [KeyError("activeAccountHeaderRenderer")]
    assert curator.status()["problem"]["code"] == "auth_expired"
