"""Through the MCP protocol, as Claude Desktop uses it."""

import asyncio
import os
import sys

from fake_youtube import song, vid
from mcp import Client, StdioServerParameters, stdio_client

from music_curator.server import build_server

SPECIFIED_TOOLS = set(
    """get_listening_history get_liked_songs get_playlists get_playlist_tracks get_library_artists get_top_artists
    search_music get_artist_tracks get_similar_tracks get_personal_recommendations initialise_music_profile
    get_music_profile refresh_music_profile save_preference record_track_feedback get_recently_played
    get_session_history create_playlist add_tracks replace_generated_playlist get_playlist_url
    create_listening_session""".split()
)


def talk(target, conversation):
    async def go():
        async with Client(target) as client:

            async def call(name, **arguments):
                result = await client.call_tool(name, arguments)
                assert not result.is_error, result.content
                return result.structured_content

            return await conversation(client, call)

    return asyncio.run(go())


def test_every_specified_tool_exists_and_is_described(curator):
    async def conversation(client, call):
        return (await client.list_tools()).tools

    tools = {t.name: t for t in talk(build_server(lambda: curator), conversation)}
    assert tools.keys() >= SPECIFIED_TOOLS
    assert all(t.description and t.annotations for t in tools.values())
    assert tools["get_music_profile"].annotations.read_only_hint
    assert tools["replace_generated_playlist"].annotations.destructive_hint


def test_every_reading_tool_answers(analysed):
    async def conversation(client, call):
        for name, arguments in {
            "get_status": {}, "get_listening_history": {}, "get_liked_songs": {}, "get_playlists": {},
            "get_playlist_tracks": {"playlist": "https://music.youtube.com/playlist?list=PLmine&si=x"},
            "get_library_artists": {}, "get_top_artists": {"days": 30}, "search_music": {"query": "frahm"},
            "get_artist_tracks": {"artist": "Nils Frahm"}, "get_album_tracks": {"album_id": "MPREb_x"},
            "get_similar_tracks": {"video_id": vid("frahm0"), "only_new_artists": True},
            "get_personal_recommendations": {}, "get_music_profile": {"context": "evening"},
            "get_recently_played": {}, "get_taste_over_time": {}, "list_preferences": {}, "get_session_history": {},
            "get_playlist_url": {"playlist": "PLmine"},
        }.items():
            assert (await call(name, **arguments))["ok"] is True, name
        similar = await call("get_similar_tracks", video_id=vid("frahm0"), only_new_artists=True)
        assert similar["tracks"] and all(t["familiarity"] == "new_artist" for t in similar["tracks"])

    talk(build_server(lambda: analysed), conversation)


def test_definition_of_done(curator, youtube):
    """'Analyse my account', then 'a 90-minute reflective evening with around 40% unfamiliar music'."""
    familiar = [song(f"fam{i}", f"Known {i}", f"Favourite {i}", 300) for i in range(11)]
    unfamiliar = [song(f"unf{i}", f"Fresh {i}", f"Stranger {i}", 300) for i in range(7)]
    youtube.add(*unfamiliar)
    youtube.liked += youtube.add(*familiar)
    order = [s["videoId"] for pair in zip(familiar, unfamiliar, strict=False) for s in pair]
    order += [s["videoId"] for s in familiar[7:]]

    async def conversation(client, call):
        profile = await call("initialise_music_profile")
        assert profile["progress"]["complete"]
        await call("save_preference", statement="unhurried piano", category="sound", polarity="prefer", source="user_stated", context="evening")
        created = await call(
            "create_listening_session", title="Reflective evening", target_minutes=90, unfamiliar_percent=40,
            tracks=[{"video_id": v} for v in order],
        )
        assert created["ok"], created
        assert created["report"]["mix_percent"]["familiar_track"] == 61
        assert created["report"]["issues"] == []
        return created["playlist"]

    playlist = talk(build_server(lambda: curator), conversation)
    assert youtube.ids(playlist["playlist_id"]) == order
    assert playlist["url"].startswith("https://music.youtube.com/playlist?list=PL")

    async def later(client, call):
        return await call("get_music_profile", context="evening")

    kept = talk(build_server(lambda: curator), later)["expressed_preferences"]["contexts"]["evening"]
    assert kept["prefer"][0]["statement"] == "unhurried piano"


def test_failures_are_structured_and_hide_internals(curator, youtube):
    youtube.fail["get_liked_songs"] = [RuntimeError("cookie: SID=topsecret")]

    async def conversation(client, call):
        broken = await call("get_liked_songs")
        assert broken["ok"] is False and "topsecret" not in str(broken)
        refused = await call("replace_generated_playlist", playlist="PLmine", video_ids=[vid("new1")])
        assert refused["error"]["code"] == "not_managed"

    talk(build_server(lambda: curator), conversation)


def test_real_process_over_stdio(tmp_path):
    server = stdio_client(
        StdioServerParameters(
            command=sys.executable, args=["-m", "music_curator"], env={**os.environ, "MUSIC_CURATOR_HOME": str(tmp_path)}
        )
    )

    async def first(client, call):
        assert client.server_info.name == "music-curator"
        status = await call("get_status")
        assert status["problem"]["code"] == "not_signed_in" and "setup_auth.py" in status["problem"]["hint"]
        await call("save_preference", statement="warm analogue synths", category="sound", polarity="prefer", source="user_stated")
        guide = await client.call_tool("get_curator_guide", {})
        assert "Curator instructions" in guide.content[0].text

    async def second(client, call):
        return await call("list_preferences")

    talk(server, first)
    restarted = stdio_client(
        StdioServerParameters(
            command=sys.executable, args=["-m", "music_curator"], env={**os.environ, "MUSIC_CURATOR_HOME": str(tmp_path)}
        )
    )
    assert talk(restarted, second)["preferences"][0]["statement"] == "warm analogue synths"


def test_many_songs_are_found_in_one_call(analysed, youtube):
    from ytmusicapi.exceptions import YTMusicServerError

    result = analysed.search_songs(["Nils Frahm", "nothing matches this"], 2)["results"]
    assert len(result[0]["tracks"]) == 2 and result[1]["tracks"] == []
    youtube.fail["search"] = [YTMusicServerError("Server returned HTTP 400: Bad Request.")]
    codes = [r.get("problem") for r in analysed.search_songs(["Nils Frahm", "Nils Frahm"], 1)["results"]]
    assert sorted(codes, key=str) == [None, "youtube_error"]
