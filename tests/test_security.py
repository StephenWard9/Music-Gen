import inspect
import json
import logging
import stat
import sys

import pytest
from fake_youtube import FakeYouTube
from ytmusicapi import YTMusic

from music_curator import claude_config
from music_curator.auth_setup import browser_sign_in, parse_copied_request
from music_curator.config import Paths, load_settings
from music_curator.errors import CuratorError, RedactingFormatter, redact

COOKIE = "SID=abc; __Secure-3PAPISID=SECRETVALUE/x; HSID=def"
RAW = f"POST /youtubei/v1/browse HTTP/2\nHost: music.youtube.com\nAuthorization: SAPISIDHASH 1_a\nX-Goog-AuthUser: 1\nCookie: {COOKIE}\n"
SPLIT = f"authority:\nmusic.youtube.com\ncookie:\n{COOKIE}\nx-goog-authuser:\n1\n"
FETCH = 'fetch("https://music.youtube.com/youtubei/v1/browse", {\n "headers": {\n "accept": "*/*",\n "x-goog-authuser": "1",\n "cookie": %s\n },\n "body": "{}"\n});' % json.dumps(COOKIE)
CURL = f"curl 'https://music.youtube.com/youtubei/v1/browse' \\\n  -H 'x-goog-authuser: 1' \\\n  -b '{COOKIE}'"
CURL_CMD = f'curl ^"https://music.youtube.com/youtubei/v1/browse^" ^\r\n  -H ^"x-goog-authuser: 1^" ^\r\n  -b ^"{COOKIE}^"'


@pytest.mark.parametrize("copied", [RAW, SPLIT, FETCH, CURL, CURL_CMD])
def test_sign_in_understands_every_browser_format(copied):
    headers = parse_copied_request(copied)
    assert headers["cookie"] == COOKIE and headers["x-goog-authuser"] == "1"
    YTMusic(json.dumps({**headers, "X-Goog-Visitor-Id": "x"}))  # accepted by the real library


@pytest.mark.parametrize(("text", "code"), [("hello", "copy_incomplete"), ("Cookie: SID=1", "copy_not_signed_in")])
def test_incomplete_copies_are_explained(text, code):
    with pytest.raises(CuratorError) as caught:
        parse_copied_request(text)
    assert caught.value.code == code


def test_sign_in_file_is_private_and_failure_keeps_the_old_one(tmp_path, monkeypatch, capsys):
    paths = Paths(tmp_path / "home")
    monkeypatch.setattr("music_curator.auth_setup._confirm_account", lambda p: "Steve")
    assert browser_sign_in(paths, ask=lambda _: "", clipboard=lambda: RAW) == "Steve"
    if sys.platform != "win32":
        assert stat.S_IMODE(paths.browser_auth.stat().st_mode) == 0o600
    before = paths.browser_auth.read_text()

    def refuse(_):
        raise CuratorError("auth_expired", "no")

    monkeypatch.setattr("music_curator.auth_setup._confirm_account", refuse)
    with pytest.raises(CuratorError):
        browser_sign_in(paths, ask=lambda _: "", clipboard=lambda: RAW.replace("AuthUser: 1", "AuthUser: 0"))
    assert paths.browser_auth.read_text() == before
    assert "SECRETVALUE" not in capsys.readouterr().out


def test_secrets_are_redacted_everywhere():
    text = f'Cookie: {COOKIE}\n"refresh_token": "1//secret" Bearer ya29.secret SAPISIDHASH 1_secret'
    assert "secret" not in redact(text).lower().replace("__secure", "")
    assert "SECRETVALUE" not in redact(f"failed with {COOKIE}")
    try:
        raise ValueError(COOKIE)
    except ValueError:
        record = logging.LogRecord("x", logging.ERROR, "", 0, "boom", (), sys.exc_info())
    assert "SECRETVALUE" not in RedactingFormatter("%(message)s").format(record)


def test_fake_matches_the_real_library():
    """The fixtures are only worth something if the real methods accept the same calls."""
    for name, method in inspect.getmembers(FakeYouTube, inspect.isfunction):
        if name.startswith("_") or name in ("add", "make_list", "ids"):
            continue
        assert list(inspect.signature(method).parameters) == list(inspect.signature(getattr(YTMusic, name)).parameters), name


def test_settings_file_and_environment(tmp_path, monkeypatch):
    paths = Paths(tmp_path)
    example = (__import__("pathlib").Path(__file__).parents[1] / "config.example.toml").read_text(encoding="utf-8")
    paths.config.write_text(example, encoding="utf-8")
    assert load_settings(paths).ai_dj_title == "Steve's AI DJ"
    monkeypatch.setenv("MUSIC_CURATOR_READ_ONLY", "true")
    assert load_settings(paths).read_only is True
    paths.config.write_text("read_onyl = true")
    with pytest.raises(CuratorError) as caught:
        load_settings(paths)
    assert "read_onyl" in caught.value.message


def test_claude_config_is_merged_not_overwritten(tmp_path):
    path = tmp_path / "Claude" / claude_config.FILE_NAME
    path.parent.mkdir()
    path.write_text('\ufeff{"theme": "dark", "mcpServers": {"other": {"command": "x"}}}', encoding="utf-8")
    entry = claude_config.server_entry(tmp_path / "python.exe")
    assert claude_config.register(path, entry) and not claude_config.register(path, entry)
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["theme"] == "dark" and set(data["mcpServers"]) == {"other", "music-curator"}
    assert len(list(path.parent.glob("*.backup-*"))) == 1
    claude_config.register(path, None)
    assert set(json.loads(path.read_text(encoding="utf-8"))["mcpServers"]) == {"other"}
    path.write_text("{broken")
    with pytest.raises(ValueError):
        claude_config.register(path, entry)
    assert path.read_text() == "{broken"


def claude_folders(tmp_path):
    private = tmp_path / "Local/Packages/Claude_pzs8sxrjxfjjc/LocalCache/Roaming/Claude" / claude_config.FILE_NAME
    ordinary = tmp_path / "Roaming/Claude" / claude_config.FILE_NAME
    private.parent.mkdir(parents=True)
    env = {"LOCALAPPDATA": str(tmp_path / "Local"), "APPDATA": str(tmp_path / "Roaming")}
    return private, ordinary, env


def test_private_claude_config_is_never_created(tmp_path):
    """Creating it would hide the ordinary file, and every other server in it."""
    private, ordinary, env = claude_folders(tmp_path)
    assert claude_config.config_locations(env) == [ordinary]
    ordinary.parent.mkdir(parents=True)
    ordinary.write_text('{"mcpServers": {"other": {"command": "x"}}}')
    assert claude_config.config_locations(env) == [ordinary]


def test_both_claude_configs_are_updated_when_both_exist(tmp_path):
    private, ordinary, env = claude_folders(tmp_path)
    private.write_text("{}")
    assert claude_config.config_locations(env) == [private]
    ordinary.parent.mkdir(parents=True)
    ordinary.write_text("{}")
    assert claude_config.config_locations(env) == [private, ordinary]


def test_missing_claude_is_reported(tmp_path):
    env = {"LOCALAPPDATA": str(tmp_path / "Local"), "APPDATA": str(tmp_path / "Roaming")}
    assert claude_config.config_locations(env) == []
