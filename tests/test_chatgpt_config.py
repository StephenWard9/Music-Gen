import tomllib

import pytest

from music_curator.chatgpt_config import config_path, register

ENTRY = {"command": r"C:\\Users\\Steve\\Music Gen\\python.exe", "args": ["-m", "music_curator"], "startup_timeout_sec": 90, "tool_timeout_sec": 120}


def test_adds_the_server_and_keeps_everything_else(tmp_path):
    path = tmp_path / ".codex" / "config.toml"
    assert register(path, ENTRY) and tomllib.loads(path.read_text())["mcp_servers"]["music-curator"] == ENTRY
    original = '# mine\nmodel = "x"\n\n[mcp_servers.other]\ncommand = "npx"\n'
    path.write_text(original)
    assert register(path, ENTRY) and path.read_text().startswith(original.rstrip())
    assert tomllib.loads(path.read_text())["mcp_servers"]["other"] == {"command": "npx"}
    assert next(path.parent.glob("*.backup-*")).read_text() == original
    assert register(path, ENTRY) is False


@pytest.mark.parametrize("text", ["not = = toml", '[mcp_servers.music-curator]\ncommand = "else"\n', "mcp_servers = {}\n"])
def test_leaves_a_file_it_cannot_safely_edit(tmp_path, text):
    path = tmp_path / "config.toml"
    path.write_text(text)
    with pytest.raises(ValueError):
        register(path, ENTRY)
    assert path.read_text() == text


def test_location(tmp_path):
    assert config_path({"CODEX_HOME": str(tmp_path)}) == tmp_path / "config.toml"
    assert config_path({}).parts[-2:] == (".codex", "config.toml")
