"""Starts the AI DJ preset on a WiiM player over the home network, and controls playback.

WiiM has no way to be handed a YouTube Music playlist directly, but its local HTTP API can press a
preset. So the user saves the permanent AI DJ playlist to a preset once, and this presses it.
API: https://www.wiimhome.com/pdf/HTTP%20API%20for%20WiiM%20Products.pdf
"""

from __future__ import annotations

import ipaddress
import json
import re
import select
import socket
import time
import warnings
from collections.abc import Callable, Collection
from typing import Any

import requests
from urllib3.exceptions import InsecureRequestWarning

from .db import Database
from .errors import CuratorError
from .models import normalise

_SEARCH = (
    "M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\nMX: 2\r\n"
    "ST: urn:schemas-upnp-org:device:MediaRenderer:1\r\n\r\n"
)

# What to send for each action, and the player states that show it worked.
_ACTIONS: dict[str, tuple[str, set[str]]] = {
    "pause": ("pause", {"pause", "stop"}),
    "resume": ("resume", {"play"}),
    "stop": ("stop", {"stop", "pause"}),
    "next": ("next", {"play"}),
    "previous": ("prev", {"play"}),
}


def check_local(host: str) -> str:
    """Only ever talk to a device on the home network."""
    try:
        address = ipaddress.ip_address(host.strip())
    except ValueError as exc:
        raise CuratorError("wiim_address_invalid", "wiim_host must be an IP address such as 192.168.1.50.") from exc
    if address.version != 4 or not address.is_private or address.is_loopback or address.is_unspecified:
        raise CuratorError("wiim_address_invalid", "wiim_host must be an address on the home network.")
    return str(address)


def send_command(host: str, command: str) -> str:
    """One API call. WiiM uses a self-signed certificate, so it cannot be verified; nothing private is sent."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", InsecureRequestWarning)
        session = requests.Session()
        session.trust_env = False  # a proxy cannot reach a device at home
        try:
            response = session.get(
                f"https://{host}/httpapi.asp?command={command}", timeout=5, verify=False, allow_redirects=False
            )
            response.raise_for_status()
        finally:
            session.close()
    response.encoding = "utf-8"
    return response.text


def local_addresses() -> list[str]:
    """This PC's address on each network it is connected to."""
    try:
        found = socket.gethostbyname_ex(socket.gethostname())[2]
    except OSError:
        found = []
    # An empty address means "let Windows choose", which is the fallback when none are listed.
    return [a for a in dict.fromkeys(found) if not a.startswith("127.")] or [""]


def discover(seconds: float = 3.0) -> list[str]:
    """Addresses of media players that answer a standard network search.

    Every connection is searched, because a VPN is often the default one and leads nowhere useful.
    """
    found: list[str] = []
    sockets: list[socket.socket] = []
    try:
        for address in local_addresses():
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sockets.append(sock)
            try:
                if address:
                    sock.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(address))
                sock.bind((address, 0))
                for _ in range(2):
                    sock.sendto(_SEARCH.encode(), ("239.255.255.250", 1900))
            except OSError:
                sockets.remove(sock)
                sock.close()
        deadline = time.monotonic() + seconds
        while sockets and (remaining := deadline - time.monotonic()) > 0:
            for sock in select.select(sockets, [], [], remaining)[0]:
                try:
                    _, (sender, _) = sock.recvfrom(4096)
                except OSError:
                    continue
                if sender not in found:
                    found.append(sender)
    finally:
        for sock in sockets:
            sock.close()
    return found


class WiiM:
    def __init__(
        self,
        db: Database,
        configured_host: str | None,
        send: Callable[[str, str], str] = send_command,
        search: Callable[[], list[str]] = discover,
        pause: Callable[[float], None] = time.sleep,
    ):
        self.db, self.configured_host, self._send, self._search, self._pause = db, configured_host, send, search, pause

    def _json(self, host: str, command: str) -> dict[str, Any]:
        data = json.loads(self._send(host, command))
        if not isinstance(data, dict):
            raise ValueError("unexpected reply")
        return data

    def _identify(self, host: str) -> str | None:
        """The player's name if a WiiM is at this address."""
        try:
            info = self._json(host, "getStatusEx")
        except (requests.RequestException, ValueError):
            return None
        if not re.search(r"wiim", f"{info.get('project')} {info.get('DeviceName')} {info.get('ssid')}", re.IGNORECASE):
            return None
        return str(info.get("DeviceName") or "WiiM")

    def find(self) -> tuple[str, str]:
        if self.configured_host:
            candidates = [check_local(self.configured_host)]
        else:
            known = self.db.get_meta("wiim_host")
            if known and (name := self._identify(known)):
                return known, name
            candidates = [a for a in self._search() if ipaddress.ip_address(a).is_private]
        players = [(host, name) for host in candidates if (name := self._identify(host))]
        if not players:
            raise CuratorError(
                "wiim_not_found",
                "No WiiM player answered on the home network.",
                hint=(
                    "Check that it is on and on the same network as this PC. If it still is not found, put its address "
                    "(WiiM Home app > device settings) in config.toml as wiim_host."
                ),
            )
        if len(players) > 1:
            raise CuratorError(
                "wiim_several_found",
                "More than one WiiM player was found.",
                hint="Put the right address in config.toml as wiim_host.",
                players=[f"{name} at {host}" for host, name in players],
            )
        self.db.set_meta("wiim_host", players[0][0])
        return players[0]

    def play_preset(self, preset_name: str, expected_titles: Callable[[], Collection[str]]) -> dict[str, Any]:
        """Press the preset with this name, then look at what actually started.

        The titles are fetched after pressing, so that music starts sooner.
        """
        host, player = self.find()
        try:
            listed = self._json(host, "getPresetInfo").get("preset_list") or []
            wanted = normalise(preset_name)
            number = next((int(p["number"]) for p in listed if normalise(str(p.get("name") or "")) == wanted), None)
            if number is None:
                raise CuratorError(
                    "wiim_preset_missing",
                    f"{player} has no preset called '{preset_name}' yet.",
                    hint=(
                        f"Once only: in the WiiM Home app open YouTube Music, find '{preset_name}' in the library, and save it "
                        "as a preset. Then try again."
                    ),
                )
            self._send(host, f"MCUKeyShortClick:{number}")
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            raise CuratorError("wiim_error", f"{player} did not accept the request.", retryable=True) from exc
        return {"player": player, "preset": number, **self._confirm(host, expected_titles())}

    def control(self, action: str) -> dict[str, Any]:
        """Pause, resume, stop or skip, then report the state the player is really in."""
        command, wanted = _ACTIONS[action]
        host, player = self.find()
        try:
            self._send(host, f"setPlayerCmd:{command}")
            for _ in range(12):
                self._pause(0.3)
                state = self._json(host, "getPlayerStatus").get("status")
                if state in wanted:
                    break
        except (requests.RequestException, ValueError) as exc:
            raise CuratorError("wiim_error", f"{player} did not accept the request.", retryable=True) from exc
        result = {"player": player, "action": action, "done": state in wanted, "state": state}
        if action == "resume" and state not in wanted:
            result["note"] = "Nothing was left to resume. Use play_on_wiim to start the playlist again."
        return result

    def set_volume(self, level: int | None, change_percent: int | None) -> dict[str, Any]:
        """Set the volume, or change it by a percentage of what it is now."""
        if (level is None) == (change_percent is None):
            raise CuratorError("invalid_volume", "Give either a level or a change_percent, not both.")
        host, player = self.find()
        try:
            before = int(self._json(host, "getPlayerStatus")["vol"])
            if level is None:
                level = round(before * (1 + change_percent / 100))
                if level == before and change_percent:
                    level += 1 if change_percent > 0 else -1  # small levels would otherwise round to no change
            level = max(0, min(100, level))
            self._send(host, f"setPlayerCmd:vol:{level}")
            self._pause(0.5)
            after = int(self._json(host, "getPlayerStatus")["vol"])
        except (requests.RequestException, ValueError, KeyError, TypeError) as exc:
            raise CuratorError("wiim_error", f"{player} did not accept the request.", retryable=True) from exc
        return {"player": player, "volume_before": before, "volume": after, "done": after == level}

    def _confirm(self, host: str, expected_titles: Collection[str]) -> dict[str, Any]:
        expected = {normalise(t) for t in expected_titles}
        playing = False
        title = ""
        for _ in range(24):
            self._pause(0.5)
            try:
                playing = self._json(host, "getPlayerStatus").get("status") == "play"
                title = str((self._json(host, "getMetaInfo").get("metaData") or {}).get("title") or "")
            except (requests.RequestException, ValueError, AttributeError):
                continue
            # Until the change happens the player still reports whatever was on before.
            if playing and normalise(title) in expected:
                return {"playing": True, "now_playing": title, "matches_current_session": True}
        if playing and title:
            return {
                "playing": True,
                "now_playing": title,
                "matches_current_session": False,
                "note": (
                    "The WiiM is playing something that is not in the current session. It may be using an old copy of the "
                    "playlist: re-save the preset in the WiiM Home app, or cast the playlist from the phone."
                ),
            }
        return {"playing": playing, "matches_current_session": None, "note": "The preset was pressed, but playback could not be confirmed."}
