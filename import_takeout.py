"""Import years of listening history.  Usage: python import_takeout.py [path to Takeout .zip or watch-history.json]"""

from __future__ import annotations

import sys
from pathlib import Path

from music_curator.errors import CuratorError
from music_curator.history import find_takeout, import_takeout
from music_curator.service import Curator


def main() -> int:
    try:
        path = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else find_takeout()
        print(f"Reading {path}")
        curator = Curator.open()
        result = import_takeout(curator.db, path, curator.settings.timezone)
    except CuratorError as error:
        print(f"{error.message}\n{error.hint or ''}")
        return 1
    print(f"Music plays: {result['music_plays_found']:,} from {result['from']} to {result['to']}")
    print(f"Newly added: {result['new_plays_added']:,}")
    print(f"Left out as ordinary YouTube viewing: {result['left_out']['ordinary_youtube_viewing']:,} (no titles stored)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
