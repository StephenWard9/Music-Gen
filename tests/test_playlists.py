import pytest
from fake_youtube import song, vid
from ytmusicapi.exceptions import YTMusicServerError

from music_curator.curation import SessionTrack, Stage, target_mix
from music_curator.errors import CuratorError

FAILED = YTMusicServerError("Server returned HTTP 400: Bad Request.\nInvalid")


def picks(*keys, stage=None):
    return [SessionTrack(video_id=vid(k), stage=stage) for k in keys]


GOOD = ["frahm0", "new1", "arnalds3", "new2", "hopkins0", "new3"]  # 6 x 4 minutes


def create(curator, keys=GOOD, destination="new_playlist", tracks=None, **brief):
    options = {
        "stages": [], "target_minutes": None, "mode": None, "unfamiliar_percent": None, "accept_issues": [], **brief,
    }
    return curator.create_session("Evening", tracks or picks(*keys), destination, None, **options)


def error_from(action, *args, **kwargs):
    with pytest.raises(CuratorError) as caught:
        action(*args, **kwargs)
    return caught.value


def test_session_is_private_ordered_and_linked(analysed, youtube):
    result = create(analysed, target_minutes=24)
    playlist = result["playlist"]
    assert youtube.ids(playlist["playlist_id"]) == [vid(k) for k in GOOD]
    assert youtube.lists[playlist["playlist_id"]]["privacy"] == "PRIVATE"
    assert playlist["url"] == f"https://music.youtube.com/playlist?list={playlist['playlist_id']}"
    assert playlist["order_confirmed"] and playlist["added"] == 6
    saved = analysed.sessions(5, result["session_id"])["sessions"][0]
    assert [t["video_id"] for t in saved["tracks"]] == [vid(k) for k in GOOD]


@pytest.mark.parametrize(
    ("keys", "brief", "code"),
    [
        (["frahm0", "frahm1"], {}, "consecutive_same_artist"),
        (["frahm0", "new1", "frahm1", "new2", "frahm2"], {}, "artist_repeated"),
        (GOOD, {"target_minutes": 60}, "duration_off_target"),
        ([*GOOD, "does_not_exist"], {}, "unverified_tracks"),
    ],
)
def test_problems_stop_creation_unless_accepted(analysed, youtube, keys, brief, code):
    before = set(youtube.lists)
    error = error_from(create, analysed, keys, **brief)
    assert error.code == "needs_revision" and code in error.details["blocking"]
    assert set(youtube.lists) == before
    assert create(analysed, keys, accept_issues=[code], **brief)["playlist"]["added"]


def test_live_versions_and_disliked_tracks_are_caught(analysed, youtube):
    youtube.add(song("live", "Unheard 9 (Live)", "New Artist 9"))
    analysed.feedback(vid("new2"), "never_again", None, None)
    error = error_from(create, analysed, ["frahm0", "live", "new2"])
    assert set(error.details["blocking"]) == {"unwanted_version", "rejected_track"}


def test_duplicates_are_removed_across_versions(analysed, youtube):
    youtube.add(song("again", "Piece 0 (Remastered)", "Nils Frahm"))
    result = create(analysed, ["frahm0", "new1", "again"])
    assert result["playlist"]["added"] == 2
    assert result["report"]["duplicates_removed"] == ["Piece 0 (Remastered) by Nils Frahm"]


def test_mix_and_stages_are_reported(analysed):
    assert target_mix("balanced", 40) == {"familiar_track": 60, "new_track_by_known_artist": 20, "new_artist": 20}
    tracks = picks("frahm0", "new1", stage="Arrival") + picks("arnalds3", "new2", stage="Destination")
    stages = [Stage(name="Arrival", minutes=8), Stage(name="Destination", minutes=30)]
    report = create(analysed, tracks=tracks, stages=stages, unfamiliar_percent=75)["report"]
    assert report["mix_percent"] == {"familiar_track": 25, "new_track_by_known_artist": 25, "new_artist": 50}
    assert report["stages"][0] == {"stage": "Arrival", "planned_minutes": 8, "actual_minutes": 8.0}
    assert [i["code"] for i in report["issues"]] == ["recently_played", "stage_duration"]


def test_unplayable_and_malformed_ids_are_rejected(curator, youtube):
    youtube.unplayable.add(vid("new4"))
    good, rejected, _ = curator.playlists.verify([vid("new4"), "bad id", vid("new5")])
    assert list(good) == [vid("new5")] and len(rejected) == 2


def test_ai_dj_keeps_its_id_and_can_be_restored(analysed, youtube):
    first = create(analysed, destination="ai_dj")["playlist"]
    second = create(analysed, ["new7", "frahm3", "new8"], "ai_dj")["playlist"]
    assert first["playlist_id"] == second["playlist_id"]
    assert youtube.lists[first["playlist_id"]]["title"] == "Steve's AI DJ"
    assert youtube.ids(first["playlist_id"]) == [vid("new7"), vid("frahm3"), vid("new8")]
    analysed.playlists.restore(first["playlist_id"], None)
    assert youtube.ids(first["playlist_id"]) == [vid(k) for k in GOOD]
    analysed.playlists.restore(first["playlist_id"], None)  # restoring again swaps back
    assert youtube.ids(first["playlist_id"])[0] == vid("new7")
    kept = analysed.save_session(None, "Keeper")
    assert kept["playlist_id"] != first["playlist_id"] and kept["added"] == 3


def test_replacing_with_overlapping_tracks(analysed, youtube):
    playlist = create(analysed, ["frahm0", "new1", "new2"], "ai_dj")["playlist"]["playlist_id"]
    create(analysed, ["new2", "frahm0", "new6"], "ai_dj")
    assert youtube.ids(playlist) == [vid("new2"), vid("frahm0"), vid("new6")]


def test_deleted_ai_dj_is_remade_but_an_outage_is_not_mistaken_for_deletion(analysed, youtube):
    first = create(analysed, destination="ai_dj")["playlist"]["playlist_id"]
    youtube.fail["get_playlist"] = [KeyError("layout")]
    assert error_from(create, analysed, destination="ai_dj").code == "unexpected_response"
    assert analysed.playlists.ai_dj_id() == first
    del youtube.lists[first]
    result = create(analysed, destination="ai_dj")
    assert result["playlist"]["playlist_id"] != first
    assert "WiiM" in result["notes"][0]


def test_ai_dj_is_found_again_after_local_data_is_deleted(analysed, youtube):
    first = create(analysed, destination="ai_dj")["playlist"]["playlist_id"]
    analysed.db.execute("DELETE FROM managed_playlists")
    assert analysed.playlists.ensure_ai_dj()[0] == first


def test_same_named_playlist_made_by_the_user_is_left_alone(analysed, youtube):
    youtube.make_list("PLhand", "Steve's AI DJ", [youtube.catalogue[vid("new9")]])
    result = create(analysed, destination="ai_dj")
    assert result["playlist"]["playlist_id"] != "PLhand"
    assert youtube.ids("PLhand") == [vid("new9")]


def test_user_playlists_are_protected(analysed, youtube):
    manager, before = analysed.playlists, youtube.ids("PLmine")
    assert error_from(manager.replace, "PLmine", [vid("new1")], "x").code == "not_managed"
    assert error_from(manager.add, "PLmine", [vid("new1")], False).code == "needs_user_agreement"
    assert error_from(manager.add, "PLsaved", [vid("new1")], True).code == "not_owned"
    assert youtube.ids("PLmine") == before
    result = manager.add("PLmine", [vid("frahm0"), vid("new1")], True)
    assert result["already_there"] == [vid("frahm0")]
    assert youtube.ids("PLmine") == [*before, vid("new1")]


def test_read_only_mode_changes_nothing(make_curator, youtube):
    curator = make_curator(read_only=True)
    before = {k: list(v["items"]) for k, v in youtube.lists.items()}
    for action in (
        lambda: create(curator),
        lambda: create(curator, destination="ai_dj"),
        lambda: curator.playlists.add("PLmine", [vid("new1")], True),
        lambda: curator.save_session(None, "x"),
        lambda: curator.write_tracks([vid("new1")], lambda ids: curator.playlists.create("x", ids)),
    ):
        assert error_from(action).code == "read_only"
    assert {k: v["items"] for k, v in youtube.lists.items()} == before
    assert not {"create_playlist", "add_playlist_items", "remove_playlist_items"} & set(youtube.calls)


def test_failed_replacement_leaves_the_old_session(analysed, youtube):
    playlist = create(analysed, destination="ai_dj")["playlist"]["playlist_id"]
    youtube.fail["add_playlist_items"] = [FAILED] * 10
    assert error_from(create, analysed, ["new7", "frahm3"], "ai_dj").code == "replace_failed"
    assert youtube.ids(playlist) == [vid(k) for k in GOOD]


def test_one_bad_track_does_not_lose_the_others(analysed, youtube):
    analysed.search("new artist", "songs", 50)  # cached as verified, then withdrawn
    analysed.search("frahm", "songs", 50)
    playlist = analysed.playlists.create("x", [])["playlist_id"]
    withdrawn = youtube.catalogue.pop(vid("new1"))
    result = analysed.playlists.add(playlist, [vid("frahm0"), withdrawn["videoId"], vid("new2")], False)
    assert result["added"] == 2 and result["not_added"] == [vid("new1")]
    assert youtube.ids(playlist) == [vid("frahm0"), vid("new2")]


def test_failed_clean_up_is_reported_honestly(analysed, youtube):
    create(analysed, destination="ai_dj")
    youtube.fail["remove_playlist_items"] = [FAILED]
    error = error_from(create, analysed, ["new7", "frahm3"], "ai_dj")
    assert error.code == "replace_incomplete" and error.details["snapshot_id"]


def test_writes_are_never_repeated_blindly(curator, youtube):
    import requests

    youtube.fail["create_playlist"] = [requests.ReadTimeout()]
    assert error_from(curator.playlists.create, "x", [vid("new1")]).code == "network_error"
    assert youtube.calls.count("create_playlist") == 1


def test_first_ai_dj_session_copes_with_an_unreadable_new_playlist(analysed, youtube):
    """YouTube may not show a playlist for a moment after creating it."""
    youtube.fail["get_playlist"] = [YTMusicServerError("Server returned HTTP 404: Not Found.\nx"), KeyError("contents")]
    assert create(analysed, destination="ai_dj")["playlist"]["added"] == 6


def test_ai_dj_emptied_by_hand_can_be_filled_again(analysed, youtube):
    playlist = create(analysed, destination="ai_dj")["playlist"]["playlist_id"]
    youtube.lists[playlist]["items"] = []
    youtube.fail["get_playlist"] = [KeyError("contents")] * 2
    create(analysed, ["new7", "frahm3"], "ai_dj")
    assert youtube.ids(playlist) == [vid("new7"), vid("frahm3")]
