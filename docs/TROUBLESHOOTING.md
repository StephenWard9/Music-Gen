# Troubleshooting

Start with `.venv\Scripts\python.exe test_connection.py` in the Music Curator folder. It shows which part is failing.

## Claude opens the YouTube Music website instead

That chat probably started before the tools had loaded. Wait a minute after opening Claude, start a new chat, and say "use the music-curator tools".

## My other MCP servers disappeared after installing

The first version of the installer (27 December 2026) could create a second Claude settings file that hid the original. Copy the missing entries under `mcpServers` from `%APPDATA%\Claude\claude_desktop_config.json` into the file under `%LOCALAPPDATA%\Packages\Claude_...\LocalCache\Roaming\Claude\`, then quit and reopen Claude.

## Claude does not show the Music Curator tools

1. Quit Claude Desktop properly: right-click its icon by the clock and choose **Quit**. Closing the window is not enough.
2. Run `.venv\Scripts\python.exe -m music_curator.claude_config`. It prints each settings file it updated.
3. Newer Windows builds of Claude Desktop read `%LOCALAPPDATA%\Packages\Claude_...\LocalCache\Roaming\Claude\claude_desktop_config.json`, while **Edit Config** can open a different file in `%APPDATA%\Claude`. The command above updates each one that exists.
4. If you moved the Music Curator folder, run `install.cmd` again.
5. The server's log is `mcp-server-music-curator.log` in the `logs` folder next to that settings file.

## Sign-in problems

| Message | What to do |
|---|---|
| The copied text has no sign-in cookie | In Chrome or Edge choose **Copy > Copy as fetch (Node.js)**, not plain "Copy as fetch". In Firefox choose **Copy Value > Copy Request Headers**. |
| The copied request was not signed in | Sign in at music.youtube.com, reload, and copy a new `browse` request. |
| YouTube Music rejected / no longer recognises the saved sign-in | Run `setup_auth.py` again. Signing out of that browser, or changing your Google password, ends it. |
| No `browse` rows appear | Keep the Network tab open and click **Library** or **Explore**. |

A tip for a longer-lasting sign-in: copy the request from a browser profile you do not sign out of.

**Library looks empty or is the wrong account.** With several Google accounts, copy the request while the right account is showing. If your music is on a brand account, find its ID in the address at <https://myaccount.google.com/brandaccounts> and set `brand_account_id` in `config.toml`.

## Google OAuth instead of the browser sign-in

`setup_auth.py --oauth` is supported but not the default. It needs your own Google Cloud project with the YouTube Data API v3 enabled and an OAuth client of type *TVs and Limited Input devices*, and users of the underlying library have [reported OAuth sign-ins being refused](https://github.com/sigma67/ytmusicapi/discussions/682) when browser sign-ins worked.

## Specific error codes

- **`unexpected_response`**: usually an expired sign-in or a change at YouTube. If `test_connection.py` signs in but other checks fail, look for a newer ytmusicapi release, change its version in `pyproject.toml`, then run `uv lock` and `install.cmd`.
- **`rate_limited`**: wait a while. Creating many playlists quickly is the usual cause.
- **`suspicious_empty`**: YouTube returned an empty list where there used to be music, so the old copy was kept. Check the sign-in, then refresh again.
- **`needs_revision`**: not a fault. The playlist did not meet the quality rules and Claude should fix it. Loosen the rules under `[quality]` in `config.toml` if they do not suit you.
- **`read_only`**: read-only mode is on in `config.toml`.
- **`replace_incomplete`**: the AI DJ playlist may briefly hold old and new tracks. Ask Claude to try again.

## Tracks are in the wrong order

Open the playlist in YouTube Music, edit it, and make sure new songs are not set to be added at the top.

## Takeout import

- **"HTML format"**: export again with History set to **JSON**.
- **No watch history in the file**: large exports arrive as several zips. Try each one.
- **No music found**: check that the export is from the account you use for YouTube Music, and that the account language is English.
- **It starts later than expected**: Google only has what it kept. Paused or auto-deleted history cannot be recovered.

## uv could not be installed

Install it yourself from <https://docs.astral.sh/uv/getting-started/installation/>, open a new window, and run `install.cmd` again.
