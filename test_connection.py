"""Check the live YouTube Music connection.

    python test_connection.py            read-only checks
    python test_connection.py --write    also creates one private test playlist, then deletes it

This talks to the real account, so it is separate from the automated tests in tests/.
"""

from __future__ import annotations

import sys
from collections.abc import Callable
from typing import Any

from music_curator.errors import CuratorError
from music_curator.playlists import playlist_url
from music_curator.service import Curator


def main() -> int:
    failures = 0

    def check(name: str, action: Callable[[], Any]) -> Any:
        nonlocal failures
        try:
            result = action()
        except CuratorError as error:
            failures += 1
            print(f"  FAILED  {name}: {error.message}" + (f"\n          {error.hint}" if error.hint else ""))
            return None
        print(f"  ok      {name}: {result}")
        return result

    print("Live checks against your YouTube Music account\n")
    try:
        curator = Curator.open()
    except CuratorError as error:
        print(f"Could not start: {error.message}")
        return 1
    music = curator.music
    if not check("Signed in as", music.account_name):
        print("\nRun setup_auth.py, then try again.")
        return 1
    check("Recent history entries", lambda: len(music.history()))
    check("Liked songs (first page)", lambda: len(music.liked_songs(25)))
    check("Playlists", lambda: len(music.playlists()))
    check("Library artists (first page)", lambda: len(music.library_artists(25)))
    check("Home page sections", lambda: len(music.home(3)))
    found = curator.search("Brian Eno An Ending", "songs", 3)["tracks"] if not failures else []
    if found:
        check("Search", lambda: f"{found[0]['title']} by {found[0]['artists']}")
        check("Similar tracks", lambda: len(curator.similar_tracks(found[0]["video_id"], 10, False)["tracks"]))
        check("Track look-up", lambda: music.look_up(found[0]["video_id"])[1])

    if "--write" in sys.argv[1:] and found and not failures:
        failures += write_test(curator, [t["video_id"] for t in found])
    elif "--write" not in sys.argv[1:]:
        print("\nPlaylist creation was not tested. Add --write to test it with a temporary private playlist.")

    print("\nAll live checks passed." if not failures else f"\n{failures} live check(s) failed.")
    return int(bool(failures))


def write_test(curator: Curator, ids: list[str]) -> int:
    print("\nCreating a temporary private playlist...")
    playlist_id = None
    try:
        made = curator.playlists.create("Music Curator connection test (safe to delete)", ids[:2])
        playlist_id = made["playlist_id"]
        print(f"  ok      Created with {made['added']} of {made['requested']} tracks, order confirmed: {made['order_confirmed']}")
        replaced = curator.playlists.replace(playlist_id, ids[-1:], "connection test")
        after = curator.music.playlist(playlist_id, None)
        good = len(after["items"]) == 1 and after["privacy"] == "PRIVATE"
        print(f"  {'ok     ' if good else 'FAILED '} Replaced {replaced['replaced']} tracks, same playlist ID, {after['privacy']}")
        return int(not good)
    except CuratorError as error:
        playlist_id = playlist_id or error.details.get("playlist_id")
        print(f"  FAILED  {error.message}")
        return 1
    finally:
        if playlist_id:
            try:
                curator.music.client.delete_playlist(playlist_id)
                curator.db.execute("DELETE FROM managed_playlists WHERE playlist_id = ?", (playlist_id,))
                curator.db.execute("DELETE FROM snapshots WHERE playlist_id = ?", (playlist_id,))
                print("  ok      Test playlist deleted")
            except Exception:
                print(f"  Please delete the test playlist yourself: {playlist_url(playlist_id)}")


if __name__ == "__main__":
    raise SystemExit(main())
