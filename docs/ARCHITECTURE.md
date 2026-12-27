# How it is built

```
Claude Desktop --stdio--> server.py      tool definitions only
                             |
                          service.py     the application, independent of MCP
          +------------------+------------------+
     profile.py         curation.py        playlists.py
     history.py         quality rules      every write, snapshots, ownership
     preferences.py          |                  |
          +---- db.py (SQLite) ----+---- ytm.py (YouTube Music) ----+
```

The assistant does the musical thinking. The server supplies facts, checks a proposed session against its brief, and carries it out. It never re-orders tracks: it says what is wrong and lets the assistant decide.

## Decisions worth knowing

- **MCP SDK 2.x.** The specification asked for FastMCP. In version 2 of the official SDK, FastMCP was renamed `MCPServer`; it is the same framework.
- **Browser sign-in by default.** The specification preferred OAuth where feasible. OAuth needs a personal Google Cloud project and has a record of being refused by YouTube Music, so it is offered as an option instead.
- **Data in the user folder, not AppData.** The packaged Windows build of Claude Desktop redirects AppData writes, which could split the database in two.
- **Blocking and advisory checks.** Wrong length, repeated artists, unwanted versions and disliked tracks stop a session from being created until fixed or knowingly accepted. Recent plays and mix drift are only reported.
- **Replacing is add, then remove.** If adding fails, the old session is still there. A snapshot is taken first.
- **Generated playlists are not evidence of taste**, otherwise the system would learn from its own choices.
- **Takeout wins over live history** for the days it covers, so plays are not counted twice.
- **Writes are never retried automatically**, because a request that timed out may still have worked. The playlist is read back instead.

- **WiiM playback presses a preset.** WiiM's local API cannot be handed a YouTube Music playlist, but it can start a preset, so `wiim.py` presses the one holding the AI DJ playlist and then checks what is playing.

## Where future features fit

| Feature | Approach |
|---|---|
| Home Assistant | A module beside `wiim.py`, and one new tool |
| Android and remote access | A new entry point that serves `build_server` over HTTP. It must add OAuth first |
| Continuous radio | `playlists.add` on the AI DJ playlist, driven by a scheduled task |
| Automatic profile updates | `LibrarySync.run` from Windows Task Scheduler; it already works in resumable steps |
| Shared profiles for couples | One data folder per person through `MUSIC_CURATOR_HOME`, plus a tool that compares two |
| Visualising taste | `Taste.evolution` and the `profile_history` table already hold the data |

## Dependencies and other projects

| Library | Licence | Purpose |
|---|---|---|
| mcp | MIT | Official MCP SDK |
| ytmusicapi | MIT | YouTube Music access |
| pydantic | MIT | Validation |
| requests | Apache 2.0 | Network errors (already required by ytmusicapi) |
| tzdata | Apache 2.0 | Time zones on Windows |

Exact versions of these and everything beneath them are in `uv.lock`.

[theohoug/ytmusic-mcp](https://github.com/theohoug/ytmusic-mcp) (MIT) was reviewed for ideas. [ismael6499/ytmusic-mcp](https://github.com/ismael6499/ytmusic-mcp) could not be opened at the time, so neither its design nor its licence was reviewed. No code was taken from either.
