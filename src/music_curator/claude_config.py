"""Adds this server to Claude Desktop's configuration without disturbing anything else in it."""

from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

SERVER_NAME = "music-curator"
FILE_NAME = "claude_desktop_config.json"


def server_entry(python: Path) -> dict[str, Any]:
    return {"command": str(python), "args": ["-m", "music_curator"]}


def config_locations(environ: dict[str, str] | None = None) -> list[Path]:
    """The settings files Claude Desktop reads on Windows.

    The packaged (MSIX) build keeps a private copy under Packages, but only once it has written one.
    Until then it reads the ordinary file in AppData\\Roaming. A private copy must never be created
    here: it would hide the ordinary file, and with it the user's other servers and preferences.
    """
    env = dict(os.environ) if environ is None else environ
    found = []
    packaged = False
    if local := env.get("LOCALAPPDATA"):
        for package in sorted(Path(local, "Packages").glob("Claude_*")):
            packaged = True
            private = package / "LocalCache" / "Roaming" / "Claude" / FILE_NAME
            if private.exists():
                found.append(private)
    if roaming := env.get("APPDATA"):
        ordinary = Path(roaming, "Claude", FILE_NAME)
        if ordinary.exists() or not found:
            if packaged or ordinary.parent.is_dir():
                found.append(ordinary)
    return found


def register(path: Path, entry: dict[str, Any] | None) -> bool:
    """Add (or with entry=None, remove) the server. Returns whether the file changed."""
    data: dict[str, Any] = {}
    if path.exists():
        text = path.read_text(encoding="utf-8-sig")
        if text.strip():
            data = json.loads(text)
        if not isinstance(data, dict) or not isinstance(data.get("mcpServers", {}), dict):
            raise ValueError(f"{path} is not in the expected format")
    servers = dict(data.get("mcpServers", {}))
    if servers.get(SERVER_NAME) == entry:
        return False
    if entry is None:
        servers.pop(SERVER_NAME)
    else:
        servers[SERVER_NAME] = entry
    data["mcpServers"] = servers
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, path.with_name(f"{FILE_NAME}.backup-{datetime.now():%Y%m%d-%H%M%S}"))
    temporary = path.with_name(FILE_NAME + ".new")
    temporary.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    temporary.replace(path)
    return True


def main(argv: list[str] | None = None) -> int:
    arguments = sys.argv[1:] if argv is None else argv
    entry = None if "--remove" in arguments else server_entry(Path(sys.executable))
    locations = config_locations()
    if not locations:
        print("Claude Desktop's settings folder was not found. See README.md to add the server by hand.")
        return 1
    failed = False
    for path in locations:
        try:
            changed = register(path, entry)
        except (ValueError, OSError) as exc:
            failed = True
            print(f"Could not update {path}: {exc}. It was left as it was.")
        else:
            print(f"{'Updated' if changed else 'Already up to date'}: {path}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
