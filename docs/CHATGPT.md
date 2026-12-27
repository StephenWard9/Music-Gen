# Using it with ChatGPT

*Checked against OpenAI's documentation in December 2026.*

## ChatGPT desktop app (recommended)

The Windows app can start local servers itself. It reads the same settings file as Codex, `%USERPROFILE%\.codex\config.toml` ([OpenAI's page](https://learn.chatgpt.com/docs/extend/mcp)).

From the Music Curator folder:

```powershell
.venv\Scripts\python.exe -m music_curator.chatgpt_config
```

This adds one entry, keeps everything else in the file, and saves a backup first. Then quit and reopen ChatGPT. Type `/mcp` to check that `music-curator` is listed.

Claude and ChatGPT share the same preferences and history, because those live on your computer. OpenAI's page does not say which of the app's modes can use local servers, so if ordinary chat does not show the tools, try a Work or Codex thread.

By hand, the entry is:

```toml
[mcp_servers.music-curator]
command = 'C:\Users\YOU\Music-Gen\.venv\Scripts\python.exe'
args = ['-m', 'music_curator']
startup_timeout_sec = 90
tool_timeout_sec = 120
```

## ChatGPT in a browser or on a phone

These cannot start a program on your PC. OpenAI's [Secure MCP Tunnel](https://developers.openai.com/api/docs/guides/secure-mcp-tunnels.md) can bridge the gap. It needs an OpenAI Platform account, a runtime API key, and a tunnel program running on the PC whenever you use it, and your listening data passes through OpenAI's tunnel service. This project has not been tested that way.

**Do not** put this server behind a general-purpose tunnel such as ngrok. It has no login of its own, so anyone who found the address could control your account.
