import json

import pytest
import requests

from music_curator.curation import SessionTrack
from music_curator.errors import CuratorError
from music_curator import wiim
from music_curator.wiim import WiiM, check_local
from fake_youtube import vid


class FakePlayer:
    def __init__(self, presets=("Radio", "Steve's AI DJ"), title="Piece 0", project="WiiM_Pro_with_gc4a"):
        self.presets, self.title, self.project, self.pressed = presets, title, project, []
        self.state, self.volume, self.sent = "play", 50, []

    def __call__(self, host, command):
        if host != "192.168.1.50":
            raise requests.ConnectTimeout()
        if command.startswith("MCUKeyShortClick:"):
            self.pressed.append(int(command.split(":")[1]))
            return "OK"
        if command.startswith("setPlayerCmd:"):
            self.sent.append(command.removeprefix("setPlayerCmd:"))
            if command.startswith("setPlayerCmd:vol:"):
                self.volume = int(command.split(":")[2])
            else:
                self.state = {"stop": "stop", "pause": "pause"}.get(self.sent[-1], "play")
            return "OK"
        return json.dumps(
            {
                "getStatusEx": {"DeviceName": "Lounge", "project": self.project},
                "getPresetInfo": {"preset_list": [{"number": n, "name": p} for n, p in enumerate(self.presets, 1)]},
                "getPlayerStatus": {"status": self.state, "vol": str(self.volume)},
                "getMetaInfo": {"metaData": {"title": self.title}},
            }[command]
        )


def attach(curator, player, search=lambda: ["192.168.1.9", "192.168.1.50"], host=None):
    curator.wiim = WiiM(curator.db, host, send=player, search=search, pause=lambda _: None)
    curator.create_session(
        "x", [SessionTrack(video_id=vid("frahm0")), SessionTrack(video_id=vid("new1"))], "ai_dj", None,
        stages=[], target_minutes=None, mode=None, unfamiliar_percent=None, accept_issues=[],
    )


def code(action):
    with pytest.raises(CuratorError) as caught:
        action()
    return caught.value.code


def test_finds_the_player_and_presses_the_right_preset(analysed):
    player = FakePlayer()
    attach(analysed, player)
    result = analysed.play_on_wiim()
    assert player.pressed == [2] and result["matches_current_session"] is True
    analysed.wiim._search = lambda: pytest.fail("the address should be remembered")
    analysed.play_on_wiim()


def test_session_and_playback_in_one_call(analysed):
    player = FakePlayer()
    attach(analysed, player)
    brief = dict(stages=[], target_minutes=None, mode=None, unfamiliar_percent=None, accept_issues=[])
    tracks = [SessionTrack(video_id=vid("frahm0")), SessionTrack(video_id=vid("new1"))]
    assert analysed.create_session("x", tracks, "ai_dj", None, True, **brief)["wiim"]["matches_current_session"] is True
    assert player.pressed == [2]
    player.presets = ("Radio",)
    result = analysed.create_session("x", tracks, "ai_dj", None, True, **brief)
    assert result["playlist"]["added"] == 2 and result["wiim"]["error"]["code"] == "wiim_preset_missing"
    assert code(lambda: analysed.create_session("x", tracks, "new_playlist", None, True, **brief)) == "invalid_request"


def test_old_copy_of_the_playlist_is_reported(analysed):
    attach(analysed, FakePlayer(title="Last week's song"))
    result = analysed.play_on_wiim()
    assert result["matches_current_session"] is False and "re-save" in result["note"]


def test_problems_are_explained(analysed):
    player = FakePlayer(presets=("Radio",))
    attach(analysed, player)
    assert code(analysed.play_on_wiim) == "wiim_preset_missing" and player.pressed == []
    attach(analysed, FakePlayer(project="SomeTV"))
    assert code(analysed.play_on_wiim) == "wiim_not_found"
    attach(analysed, FakePlayer(), search=list)
    analysed.db.execute("DELETE FROM meta WHERE key = 'wiim_host'")
    assert code(analysed.play_on_wiim) == "wiim_not_found"


def test_playback_controls(analysed):
    player = FakePlayer()
    attach(analysed, player)
    for action in ("pause", "resume", "next", "previous", "stop"):
        assert analysed.wiim.control(action)["done"] is True
    assert player.sent == ["pause", "resume", "next", "prev", "stop"] and player.pressed == []


@pytest.mark.parametrize(
    "start, level, change, expected",
    [(50, None, -25, 38), (50, 20, None, 20), (90, None, 50, 100), (2, None, -10, 1), (0, None, -25, 0)],
)
def test_volume(analysed, start, level, change, expected):
    player = FakePlayer()
    player.volume = start
    attach(analysed, player)
    result = analysed.wiim.set_volume(level, change)
    assert (result["volume_before"], result["volume"], result["done"]) == (start, expected, True)


def test_volume_needs_exactly_one_value(analysed):
    attach(analysed, FakePlayer())
    assert code(lambda: analysed.wiim.set_volume(None, None)) == "invalid_volume"
    assert code(lambda: analysed.wiim.set_volume(10, 10)) == "invalid_volume"


@pytest.mark.parametrize("host", ["8.8.8.8", "example.com", "127.0.0.1", "192.168.1.5/x"])
def test_only_home_network_addresses_are_allowed(host):
    assert code(lambda: check_local(host)) == "wiim_address_invalid"


def test_search_goes_out_on_every_connection(monkeypatch):
    """With a VPN as the default route, only the Wi-Fi connection can reach the player."""
    made = []

    class FakeSocket:
        def __init__(self, *_):
            self.address, self.replies = None, []
            made.append(self)

        def setsockopt(self, *_): ...

        def bind(self, address):
            if address[0] == "169.254.1.1":
                raise OSError("connection is down")
            self.address = address[0]

        def sendto(self, *_):
            if self.address == "192.168.0.10":
                self.replies.append((b"HTTP/1.1 200 OK", ("192.168.0.226", 1900)))

        def recvfrom(self, _):
            return self.replies.pop()

        def close(self): ...

    monkeypatch.setattr(wiim, "local_addresses", lambda: ["100.64.0.1", "169.254.1.1", "192.168.0.10"])
    monkeypatch.setattr(wiim.socket, "socket", FakeSocket)
    monkeypatch.setattr(wiim.select, "select", lambda socks, *_: ([s for s in socks if s.replies], [], []))
    assert wiim.discover(0.05) == ["192.168.0.226"]
    assert len(made) == 3
