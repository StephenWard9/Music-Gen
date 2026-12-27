from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

sys.path.insert(0, str(Path(__file__).parent))

from fake_youtube import FakeYouTube, song  # noqa: E402

from music_curator.config import Settings  # noqa: E402
from music_curator.db import Database  # noqa: E402
from music_curator.service import Curator  # noqa: E402
from music_curator.ytm import MusicService  # noqa: E402

NOW = datetime(2026, 12, 27, 20, 0, tzinfo=ZoneInfo("Australia/Melbourne"))


class FixedSettings(Settings):
    def now(self) -> datetime:
        return NOW


@pytest.fixture
def youtube() -> FakeYouTube:
    yt = FakeYouTube()
    frahm = [song(f"frahm{i}", f"Piece {i}", "Nils Frahm") for i in range(4)]
    arnalds = [song(f"arnalds{i}", f"Island {i}", "Ólafur Arnalds") for i in range(4)]
    hopkins = [song(f"hopkins{i}", f"Signal {i}", "Jon Hopkins") for i in range(4)]
    new = [song(f"new{i}", f"Unheard {i}", f"New Artist {i}") for i in range(20)]
    yt.add(*frahm, *arnalds, *hopkins, *new)
    yt.liked = frahm[:3] + arnalds[:2]
    yt.library = [hopkins[0]]
    yt.artists = ["Jon Hopkins"]
    yt.make_list("PLmine", "Quiet evenings", [frahm[0], arnalds[0], hopkins[0]])
    yt.make_list("PLwork", "Working", [frahm[1], hopkins[1]])
    yt.make_list("PLsaved", "Someone else's list", [new[0]], owned=False)
    yt.history = [
        {**frahm[0], "played": "Today"},
        {**frahm[0], "played": "Yesterday"},
        {**new[1], "played": "Last week"},
    ]
    yt.home = [{"title": "Quick picks", "contents": [new[2], {"title": "Mix", "playlistId": "RDx"}]}]
    return yt


@pytest.fixture
def make_curator(youtube, tmp_path):
    opened = []

    def make(**settings) -> Curator:
        music = MusicService(lambda: youtube, retry_delay=0)
        curator = Curator(Database(tmp_path / "curator.db"), music, FixedSettings(**settings), settle_seconds=0)
        opened.append(curator)
        return curator

    yield make
    for curator in opened:
        curator.db.close()


@pytest.fixture
def curator(make_curator) -> Curator:
    return make_curator()


@pytest.fixture
def analysed(curator) -> Curator:
    assert curator.analyse(True, 60)["progress"]["complete"]
    return curator
