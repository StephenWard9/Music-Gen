"""Settings and file locations.

Everything personal lives in ``~/.music-curator``. AppData is avoided on purpose: the Microsoft
Store build of Claude Desktop redirects AppData writes made by the programs it starts, which would
leave the setup scripts and the server looking at two different databases.
"""

from __future__ import annotations

import os
import subprocess
import tomllib
from datetime import datetime
from pathlib import Path
from typing import Any, Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .errors import CuratorError

DiscoveryMode = Literal["comfort", "balanced", "explore", "adventurous"]


class _Section(BaseModel):
    model_config = ConfigDict(extra="forbid")


class QualitySettings(_Section):
    duration_tolerance: float = Field(0.10, gt=0, le=1)
    max_tracks_per_artist: int = Field(2, ge=1)
    min_artist_gap: int = Field(1, ge=0)
    avoid_played_within_days: int = Field(14, ge=0)
    mix_tolerance_points: int = Field(15, ge=0, le=100)


class FamiliaritySettings(_Section):
    familiar_track_min_plays: int = Field(2, ge=1)
    known_artist_min_plays: int = Field(3, ge=1)


class LimitSettings(_Section):
    liked_songs: int = Field(5000, ge=1)
    library_items: int = Field(2000, ge=1)
    playlist_tracks: int = Field(1000, ge=1)
    saved_playlists: int = Field(40, ge=0)


class Settings(_Section):
    timezone: str = "Australia/Melbourne"
    read_only: bool = False
    ai_dj_title: str = Field("Steve's AI DJ", min_length=1, max_length=150)
    default_discovery_mode: DiscoveryMode = "balanced"
    brand_account_id: str | None = None
    wiim_host: str | None = None
    quality: QualitySettings = QualitySettings()
    familiarity: FamiliaritySettings = FamiliaritySettings()
    limits: LimitSettings = LimitSettings()

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except Exception as exc:
            raise ValueError(f"unknown timezone {value!r}") from exc
        return value

    def now(self) -> datetime:
        return datetime.now(ZoneInfo(self.timezone))


class Paths:
    def __init__(self, home: Path | None = None):
        self.home = Path(home or os.environ.get("MUSIC_CURATOR_HOME") or Path.home() / ".music-curator")
        self.config = self.home / "config.toml"
        self.database = self.home / "curator.db"
        self.browser_auth = self.home / "auth.json"
        self.oauth_token = self.home / "oauth.json"
        self.oauth_client = self.home / "oauth_client.json"

    def ensure(self) -> None:
        self.home.mkdir(parents=True, exist_ok=True)
        if os.name != "nt":
            self.home.chmod(0o700)

    def personal_files(self) -> list[Path]:
        """Every file this application may have written, for the delete-my-data script."""
        db = self.database
        return [
            self.browser_auth,
            self.browser_auth.with_suffix(".previous"),
            self.oauth_token,
            self.oauth_client,
            db,
            db.with_name(db.name + "-wal"),
            db.with_name(db.name + "-shm"),
            db.with_name(db.name + "-journal"),
            self.config,
        ]


def write_private(path: Path, text: str) -> None:
    """Write a credentials file that only the current user can read."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    if os.name == "nt":
        user = os.environ.get("USERNAME")
        if user:
            # Best effort: the user profile folder is already private to this Windows account.
            subprocess.run(
                ["icacls", str(path), "/inheritance:r", "/grant:r", f"{user}:F"],
                capture_output=True,
                check=False,
            )
    else:
        path.chmod(0o600)


def load_settings(paths: Paths) -> Settings:
    data: dict[str, Any] = {}
    if paths.config.exists():
        try:
            data = tomllib.loads(paths.config.read_text(encoding="utf-8-sig"))
        except (tomllib.TOMLDecodeError, UnicodeDecodeError) as exc:
            raise CuratorError("config_invalid", f"{paths.config} is not valid TOML: {exc}") from exc
    for name in ("timezone", "read_only", "ai_dj_title", "default_discovery_mode", "brand_account_id", "wiim_host"):
        value = os.environ.get(f"MUSIC_CURATOR_{name.upper()}")
        if value:
            data[name] = value
    try:
        return Settings.model_validate(data)
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
        raise CuratorError("config_invalid", f"Problem in {paths.config}: {problems}") from exc
