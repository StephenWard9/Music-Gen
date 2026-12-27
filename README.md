# Personal Music Curator

Describe how you feel or what you are doing, and Claude builds a playlist for it in your own YouTube Music account. It learns from your library, your listening and what you tell it, and remembers between conversations.

It runs on your PC as a local MCP server. There is no website, no extra AI subscription or API key, and nothing listens on the network.

> I'm feeling a little restless after a busy day. I'd like something that gradually brings me into a quieter, more spacious state. Around 75 minutes. Include some artists I've never heard before.

## Install (Windows 11)

You need Claude Desktop and a browser signed in to YouTube Music.

1. On this repository's page choose **Code > Download ZIP** and extract it somewhere permanent, such as `C:\Users\you\Music-Gen`. (Or use `git clone`.)
2. Double-click **`install.cmd`**. It installs Python and the pinned libraries for your account only, then walks you through connecting YouTube Music.
3. For the sign-in you copy one request from your browser. The installer reads it from the clipboard, so there is nothing to paste. **Never paste it into an AI chat**: it gives access to your account.
4. Quit Claude Desktop from its icon by the clock, open it again, wait a minute for the tools to load, then start a **new** chat and ask:

   > Use the music-curator tools to analyse my YouTube Music account and tell me what characterises my musical taste.

   Then:

   > Create a 90-minute playlist based on my preferences for a reflective evening, with around 40% unfamiliar music.

Claude Desktop asks permission the first time it uses each tool. Allowing the reading tools permanently makes things smoother.

To check the connection at any time, including creating and deleting a temporary private playlist:

```powershell
.venv\Scripts\python.exe test_connection.py --write
```

### Adding it to Claude Desktop by hand

The installer does this, with a backup. If it could not, merge [`claude_desktop_config.example.json`](claude_desktop_config.example.json) into Claude's settings file. Newer Windows builds read it from `%LOCALAPPDATA%\Packages\Claude_...\LocalCache\Roaming\Claude\`, which may not be the file that **Edit Config** opens. If no file exists there, use `%APPDATA%\Claude\` and do not create one: it would hide your existing settings.

For ChatGPT, see [docs/CHATGPT.md](docs/CHATGPT.md).

## Add years of listening history (recommended)

YouTube Music only shows an app its recent history. Google Takeout can supply the earlier years, as far as Google has kept them.

1. Go to [takeout.google.com](https://takeout.google.com), choose **Deselect all**, then tick **YouTube and YouTube Music**.
2. Under **All YouTube data included**, keep only **history**.
3. Under **Multiple formats**, change **History** from HTML to **JSON**. This matters.
4. Create the export and download it when Google emails you.
5. Tell Claude: *"Import my Google Takeout history from Downloads."* Or run `.venv\Scripts\python.exe import_takeout.py`.

Then ask things like *"Which artists did I love three years ago that I've forgotten? Make a playlist that brings them back alongside newer music I'd appreciate."*

**How music is told apart from ordinary YouTube:** a play is kept only if Google filed it under YouTube Music, or it came from one of YouTube's official "Artist - Topic" audio channels. Everything else is counted and discarded without storing its title. Music videos watched in the ordinary YouTube app are therefore left out, which is the safer mistake to make.

## The AI DJ playlist and WiiM

Ask for a session *"on my AI DJ playlist"* and it replaces the contents of one permanent playlist, **Steve's AI DJ**, keeping the same playlist ID. The previous contents are saved first, so *"put the last session back"* works, as does *"keep this one"*.

Save that playlist as a preset in the WiiM Home app once, and you can say *"play it on the WiiM"*. The preset picked up a new session by itself when tested, and Claude can also pause, skip, stop and change the volume; see [docs/WIIM.md](docs/WIIM.md).

## What it can and cannot know

- **Observed, stated and inferred are kept apart.** Anything Claude infers waits for your agreement before it counts. Ask *"what do you remember about my taste?"* to review, correct or delete.
- **Likes, your own playlists and what you say outweigh plays**, because YouTube does not mark which plays were autoplay.
- **"Unfamiliar" means absent from your available history**, not proven unheard.
- **Tempo, mood and instrumentation are the AI's estimates.** YouTube Music does not supply them.

## Safety and privacy

- Your sign-in, history and preferences live in `C:\Users\you\.music-curator`. They are never sent anywhere except to YouTube Music, apart from what the tools report to the assistant you are talking to.
- The sign-in file is as sensitive as a password. It is never included in tool results and is stripped from logs.
- Only playlists this application created can be replaced. Your own playlists can only be added to, and only when you name one.
- New playlists are always private.
- Set `read_only = true` in `config.toml` to block every change to YouTube Music.
- `.venv\Scripts\python.exe delete_data.py` erases everything stored locally.

This uses [ytmusicapi](https://github.com/sigma67/ytmusicapi), an unofficial library, because YouTube Music has no public API. Google may change things without notice, and automated access is outside what Google officially supports.

## Settings

Edit `C:\Users\you\.music-curator\config.toml` and restart Claude Desktop. [`config.example.toml`](config.example.toml) explains each option. The curation style itself is in [`CURATOR_INSTRUCTIONS.md`](CURATOR_INSTRUCTIONS.md), which you can edit freely.

## Testing

| | What it covers | How to run |
|---|---|---|
| Automated tests | All logic and tools, against a stand-in for YouTube Music. Also the real installer on Windows. No account needed. | `uv run pytest` |
| Live check | Your sign-in and real account reads. With `--write`, creating, replacing and deleting a playlist. | `python test_connection.py --write` |

Passing automated tests does **not** show that YouTube Music itself still behaves as expected. Only the live check does.

## More

- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [How it is built, and where future features fit](docs/ARCHITECTURE.md)
- Update: download the new version over the old folder and run `install.cmd` again. Your data is kept.
- Uninstall: `powershell -ExecutionPolicy Bypass -File install.ps1 -Uninstall`
