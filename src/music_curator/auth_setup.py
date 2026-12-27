"""Guided sign-in. Credentials go from the user's browser to a local file and nowhere else."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Callable
from getpass import getpass

from .config import Paths, load_settings, write_private
from .errors import CuratorError
from .ytm import MusicService, build_client

_ORIGIN = "https://music.youtube.com"
_WANTED = ("cookie", "x-goog-authuser", "authorization")

STEPS = """
Connect YouTube Music
---------------------
This copies the sign-in from your own browser into a file on this computer.
Do not paste any of it into Claude, ChatGPT or an email: it gives access to your account.

  1. In Firefox, Chrome or Edge, open  https://music.youtube.com  and check you are signed in.
  2. Press F12 and choose the Network tab.
  3. Type   browse   in the filter box, then click Library on the YouTube Music page.
  4. Right-click a row whose name starts with 'browse' and choose:
        Firefox:       Copy Value  >  Copy Request Headers
        Chrome, Edge:  Copy  >  Copy as fetch (Node.js)
  5. Come back here and press Enter. Nothing needs to be pasted: it is read from the clipboard.
"""


def parse_copied_request(text: str) -> dict[str, str]:
    """Pull the three needed headers out of any format a browser offers.

    Handles raw headers, Chrome's name-and-value-on-separate-lines layout, 'Copy as fetch' and
    'Copy as cURL' (both variants).
    """
    found: dict[str, str] = {}
    stripped = text.strip()
    if "fetch(" in stripped:
        for name, value in re.findall(r'"([\w-]+)"\s*:\s*("(?:[^"\\]|\\.)*")', stripped):
            found.setdefault(name.lower(), json.loads(value))
    elif stripped.lower().startswith("curl"):
        if "^" in stripped:  # Windows cmd variant: ^ escapes the next character
            stripped = re.sub(r"\^\r?\n", " ", stripped)
            stripped = re.sub(r"\^(.)", r"\1", stripped).replace('\\"', "\0")
        for quote in ("'", '"'):
            for flag, value in re.findall(rf"(-H|--header|-b|--cookie)\s+\$?{quote}([^{quote}]*){quote}", stripped):
                value = value.replace("\0", '"')
                if flag in ("-b", "--cookie"):
                    found.setdefault("cookie", value)
                elif ":" in value:
                    name, _, content = value.partition(":")
                    found.setdefault(name.strip().lower(), content.strip())
    else:
        lines = [line.strip() for line in stripped.splitlines()]
        for i, line in enumerate(lines):
            name, separator, value = line.partition(":")
            key = name.strip().lower()
            if key not in _WANTED:
                continue
            if separator and value.strip():
                found.setdefault(key, value.strip())
            elif i + 1 < len(lines):
                found.setdefault(key, lines[i + 1])

    cookie = found.get("cookie", "")
    if not cookie:
        raise CuratorError(
            "copy_incomplete",
            "The copied text has no sign-in cookie in it.",
            hint="Make sure you chose the exact Copy option listed, on a row whose name starts with 'browse'.",
        )
    if "__Secure-3PAPISID=" not in cookie:
        raise CuratorError(
            "copy_not_signed_in",
            "The copied request was not signed in.",
            hint="Sign in at music.youtube.com, reload the page, and copy a new 'browse' request.",
        )
    return {
        "accept": "*/*",
        "content-type": "application/json",
        "cookie": cookie,
        "origin": _ORIGIN,
        "x-origin": _ORIGIN,
        "x-goog-authuser": found.get("x-goog-authuser", "0"),
        # ytmusicapi recalculates this for each request; the prefix tells it which sign-in type to use.
        "authorization": "SAPISIDHASH placeholder",
    }


def read_clipboard() -> str:
    if os.name != "nt":
        raise CuratorError("no_clipboard", "Reading the clipboard only works on Windows.")
    command = "[Console]::OutputEncoding = [Text.Encoding]::UTF8; Get-Clipboard -Raw"
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", command], capture_output=True, encoding="utf-8", errors="replace", check=False
    )
    return result.stdout or ""


def clear_clipboard() -> None:
    if os.name == "nt":
        subprocess.run(["powershell", "-NoProfile", "-Command", "Set-Clipboard -Value ' '"], capture_output=True, check=False)


def _confirm_account(paths: Paths) -> str:
    settings = load_settings(paths)
    return MusicService(lambda: build_client(paths, settings)).account_name()


def browser_sign_in(paths: Paths, ask: Callable[[str], str] = input, clipboard: Callable[[], str] = read_clipboard) -> str:
    print(STEPS)
    while True:
        ask("Press Enter once you have copied the request... ")
        try:
            headers = parse_copied_request(clipboard())
            break
        except CuratorError as error:
            print(f"\n{error.message}\n{error.hint or ''}\n")
            if error.code == "no_clipboard":
                raise
    previous = paths.browser_auth.read_text(encoding="utf-8") if paths.browser_auth.exists() else None
    write_private(paths.browser_auth, json.dumps(headers))
    try:
        name = _confirm_account(paths)
    except CuratorError:
        # Do not leave a sign-in that does not work, or lose one that did.
        if previous is None:
            paths.browser_auth.unlink(missing_ok=True)
        else:
            write_private(paths.browser_auth, previous)
        raise
    clear_clipboard()
    return name


def oauth_sign_in(paths: Paths) -> str:
    from ytmusicapi import setup_oauth

    print(
        "\nThis option needs your own Google Cloud OAuth client of type 'TVs and Limited Input devices',\n"
        "with the YouTube Data API v3 enabled. See docs/TROUBLESHOOTING.md. Most people should use the\n"
        "standard sign-in instead.\n"
    )
    client = {"client_id": input("Client ID: ").strip(), "client_secret": getpass("Client secret (hidden): ").strip()}
    paths.ensure()
    write_private(paths.oauth_token, "")
    setup_oauth(client["client_id"], client["client_secret"], filepath=str(paths.oauth_token), open_browser=True)
    write_private(paths.oauth_client, json.dumps(client))
    set_aside = paths.browser_auth.with_suffix(".previous")
    if paths.browser_auth.exists():
        paths.browser_auth.replace(set_aside)
    try:
        name = _confirm_account(paths)
    except CuratorError:
        paths.oauth_token.unlink(missing_ok=True)
        paths.oauth_client.unlink(missing_ok=True)
        if set_aside.exists():
            set_aside.replace(paths.browser_auth)
        raise
    set_aside.unlink(missing_ok=True)
    return name


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    paths = Paths()
    paths.ensure()
    try:
        name = oauth_sign_in(paths) if "--oauth" in arguments else browser_sign_in(paths)
    except CuratorError as error:
        print(f"\nSign-in did not work: {error.message}\n{error.hint or ''}")
        return 1
    except KeyboardInterrupt:
        print("\nCancelled. Nothing was changed.")
        return 1
    print(f"\nConnected to YouTube Music as {name}. The sign-in is stored only in {paths.home}")
    return 0
