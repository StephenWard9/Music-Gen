"""An in-memory stand-in for ytmusicapi.YTMusic that returns the same raw shapes and keeps playlist state."""

from __future__ import annotations

import itertools
from typing import Any

from ytmusicapi.exceptions import YTMusicServerError


def vid(name: str) -> str:
    """A stable, valid-looking 11 character video ID."""
    return (name.replace(" ", "_") + "___________")[:11]


def song(key: str, title: str, artist: str, seconds: int = 240, **extra: Any) -> dict[str, Any]:
    return {
        "videoId": vid(key),
        "title": title,
        "artists": [{"name": artist, "id": None}],
        "album": {"name": f"{title} LP", "id": "MPREb_x"},
        "duration": f"{seconds // 60}:{seconds % 60:02d}",
        "duration_seconds": seconds,
        "isAvailable": True,
        "videoType": "MUSIC_VIDEO_TYPE_ATV",
        **extra,
    }


class FakeYouTube:
    def __init__(self) -> None:
        self.catalogue: dict[str, dict[str, Any]] = {}
        self.liked: list[dict[str, Any]] = []
        self.library: list[dict[str, Any]] = []
        self.artists: list[str] = []
        self.albums: list[dict[str, Any]] = []
        self.history: list[dict[str, Any]] = []
        self.home: list[dict[str, Any]] = []
        self.lists: dict[str, dict[str, Any]] = {}
        self.unplayable: set[str] = set()
        self.fail: dict[str, list[Exception]] = {}  # method name -> errors to raise, in order
        self.calls: list[str] = []
        self._ids = itertools.count(1)

    # -- test helpers ----------------------------------------------------------

    def add(self, *songs: dict[str, Any]) -> list[dict[str, Any]]:
        for s in songs:
            self.catalogue[s["videoId"]] = s
        return list(songs)

    def make_list(self, playlist_id: str, title: str, songs: list[dict[str, Any]], owned: bool = True, description: str = "") -> None:
        self.add(*songs)
        self.lists[playlist_id] = {
            "title": title, "owned": owned, "description": description, "privacy": "PRIVATE",
            "items": [(s["videoId"], f"set{next(self._ids)}") for s in songs],
        }

    def ids(self, playlist_id: str) -> list[str]:
        return [v for v, _ in self.lists[playlist_id]["items"]]

    def _enter(self, name: str) -> None:
        self.calls.append(name)
        if self.fail.get(name):
            raise self.fail[name].pop(0)

    def _find(self, playlist_id: str) -> dict[str, Any]:
        if playlist_id not in self.lists:
            raise YTMusicServerError("Server returned HTTP 404: Not Found.\nRequested entity was not found.")
        return self.lists[playlist_id]

    # -- the parts of the ytmusicapi interface that are used ---------------------

    def get_account_info(self):
        self._enter("get_account_info")
        return {"accountName": "Test Listener", "channelHandle": None, "accountPhotoUrl": ""}

    def get_history(self):
        self._enter("get_history")
        return self.history

    def get_liked_songs(self, limit=100):
        self._enter("get_liked_songs")
        return {"title": "Liked Music", "tracks": self.liked[:limit]}

    def get_library_songs(self, limit=25, validate_responses=False, order=None):
        self._enter("get_library_songs")
        return self.library[:limit]

    def get_library_artists(self, limit=25, order=None):
        self._enter("get_library_artists")
        return [{"artist": a, "browseId": "UC" + "x" * 22} for a in self.artists]

    def get_library_subscriptions(self, limit=25, order=None):
        self._enter("get_library_subscriptions")
        return []

    def get_library_albums(self, limit=25, order=None):
        self._enter("get_library_albums")
        return self.albums

    def get_library_playlists(self, limit=25):
        self._enter("get_library_playlists")
        found = [{"playlistId": "LM", "title": "Liked Music", "owned": False}]
        return found + [
            {"playlistId": i, "title": p["title"], "owned": p["owned"], "count": f"{len(p['items']):,}"}
            for i, p in self.lists.items()
        ]

    def get_playlist(self, playlistId, limit=100, related=False, suggestions_limit=0):
        self._enter("get_playlist")
        p = self._find(playlistId)
        tracks = [{**self.catalogue[v], "setVideoId": s} for v, s in p["items"]]
        return {
            "id": playlistId, "title": p["title"], "description": p["description"], "owned": p["owned"],
            "privacy": p["privacy"], "trackCount": len(tracks), "tracks": tracks[:limit] if limit else tracks,
        }

    def search(self, query, filter=None, scope=None, limit=20, ignore_spelling=False):
        self._enter("search")
        words = query.casefold().split()
        hits = [s for s in self.catalogue.values() if all(w in f"{s['title']} {s['artists'][0]['name']}".casefold() for w in words)]
        if filter == "artists":
            return [{"artist": n, "browseId": "UC" + "a" * 22} for n in dict.fromkeys(s["artists"][0]["name"] for s in hits)]
        return hits

    def get_artist(self, channelId):
        self._enter("get_artist")
        return {
            "name": "Nils Frahm", "subscribers": "300K", "monthlyListeners": "2M", "description": None,
            "songs": {"browseId": None, "results": [s for s in self.catalogue.values() if s["artists"][0]["name"] == "Nils Frahm"]},
            "related": {"results": [{"title": "Hania Rani", "browseId": "UC" + "h" * 22, "subscribers": "1K"}]},
        }

    def get_album(self, browseId):
        self._enter("get_album")
        return {"title": "Album", "type": "Album", "year": "2020", "tracks": []}

    def get_watch_playlist(self, videoId=None, playlistId=None, limit=25, radio=False, shuffle=False):
        self._enter("get_watch_playlist")
        def as_watch(s):  # this page says "length" where others say "duration"
            return {k: v for k, v in s.items() if not k.startswith("duration")} | {"length": s["duration"]}
        return {"tracks": [as_watch(s) for s in self.catalogue.values()][:limit]}

    def get_home(self, limit=3):
        self._enter("get_home")
        return self.home

    def get_song(self, videoId, signatureTimestamp=None):
        self._enter("get_song")
        s = self.catalogue.get(videoId)
        if not s:
            return {"playabilityStatus": {"status": "ERROR"}}
        return {
            "playabilityStatus": {"status": "UNPLAYABLE" if videoId in self.unplayable else "OK"},
            "videoDetails": {
                "videoId": videoId, "title": s["title"], "author": s["artists"][0]["name"], "channelId": "UCx",
                "lengthSeconds": str(s["duration_seconds"]), "musicVideoType": s["videoType"],
            },
        }

    def create_playlist(self, title, description, privacy_status="PRIVATE", video_ids=None, source_playlist=None):
        self._enter("create_playlist")
        playlist_id = f"PLnew{next(self._ids)}"
        self.lists[playlist_id] = {"title": title, "owned": True, "description": description, "privacy": privacy_status, "items": []}
        return playlist_id

    def add_playlist_items(self, playlistId, videoIds=None, source_playlist=None, duplicates=False):
        self._enter("add_playlist_items")
        p = self._find(playlistId)
        if any(v not in self.catalogue for v in videoIds):
            return {"status": "STATUS_FAILED"}
        p["items"] += [(v, f"set{next(self._ids)}") for v in videoIds]
        return {"status": "STATUS_SUCCEEDED", "playlistEditResults": []}

    def remove_playlist_items(self, playlistId, videos):
        self._enter("remove_playlist_items")
        gone = {v["setVideoId"] for v in videos}
        p = self._find(playlistId)
        p["items"] = [i for i in p["items"] if i[1] not in gone]
        return "STATUS_SUCCEEDED"
