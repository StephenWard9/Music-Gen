"""Delete everything Music Curator has stored on this computer. Playlists in YouTube Music are not touched."""

from __future__ import annotations

import sys

from music_curator.config import Paths


def main() -> int:
    paths = Paths()
    existing = [p for p in paths.personal_files() if p.exists()]
    if not existing:
        print(f"Nothing is stored in {paths.home}")
        return 0
    print("This permanently deletes your sign-in, listening history, preferences and session records:\n")
    for path in existing:
        print(f"  {path}")
    if "--yes" not in sys.argv[1:] and input("\nType DELETE to continue: ").strip() != "DELETE":
        print("Nothing was deleted.")
        return 1
    failed = False
    for path in existing:
        try:
            path.unlink(missing_ok=True)
        except OSError:
            failed = True
            print(f"Could not delete {path}. Quit Claude Desktop from the system tray, then run this again.")
    if failed:
        return 1
    try:
        paths.home.rmdir()
    except OSError:
        pass  # Something this application did not create is in there; leave it alone.
    print("\nDeleted. To revoke the sign-in completely, sign out of YouTube Music in the browser you copied it from.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
