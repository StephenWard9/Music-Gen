"""Adds this server to the ChatGPT desktop app, which shares its settings file with Codex.

Documented at https://learn.chatgpt.com/docs/extend/mcp. ChatGPT in a browser does not read this file.
"""

from __future__ import annotations

import os
import shutil
import sys
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Any

from .claude_config import SERVER_NAME


def config_path(environ: dict[str, str] | None = None) -> Path:
    env = dict(os.environ) if environ is None else environ
    return Path(env["CODEX_HOME"] if env.get("CODEX_HOME") else Path.home() / ".codex") / "config.toml"


def server_entry(python: Path) -> dict[str, Any]:
    # The first start after an update can take around half a minute; the default limit is 10 seconds.
    return {"command": str(python), "args": ["-m", "music_curator"], "startup_timeout_sec": 90, "tool_timeout_sec": 120}


def register(path: Path, entry: dict[str, Any]) -> bool:
    """Append the server, leaving every existing line as it is. Returns whether the file changed."""
    text = path.read_text(encoding="utf-8-sig") if path.exists() else ""
    servers = tomllib.loads(text).get("mcp_servers", {})
    if SERVER_NAME in servers:
        if servers[SERVER_NAME].get("command") == entry["command"]:
            return False
        raise ValueError(f"it already has a different '{SERVER_NAME}' server")
    if "'" in entry["command"]:
        raise ValueError("this folder's path contains an apostrophe")
    block = (
        f"[mcp_servers.{SERVER_NAME}]\n"
        f"command = '{entry['command']}'\n"
        f"args = [{', '.join(repr(a) for a in entry['args'])}]\n"
        f"startup_timeout_sec = {entry['startup_timeout_sec']}\n"
        f"tool_timeout_sec = {entry['tool_timeout_sec']}\n"
    )
    updated = f"{text.rstrip()}\n\n{block}" if text.strip() else block
    expected = {**servers, SERVER_NAME: entry}
    if tomllib.loads(updated).get("mcp_servers") != expected:
        raise ValueError("adding the server would have changed something else")
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        shutil.copy2(path, path.with_name(f"{path.name}.backup-{datetime.now():%Y%m%d-%H%M%S}"))
    temporary = path.with_name(path.name + ".new")
    temporary.write_text(updated, encoding="utf-8")
    temporary.replace(path)
    return True


def main() -> int:
    path = config_path()
    try:
        changed = register(path, server_entry(Path(sys.executable)))
    except (ValueError, OSError) as exc:  # tomllib's error is a ValueError
        print(f"Could not update {path}: {exc}. It was left as it was.")
        return 1
    print(f"{'Updated' if changed else 'Already up to date'}: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
