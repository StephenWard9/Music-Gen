# Playing on the WiiM Pro

Ask Claude: *"Make me a mellow hour and play it on the WiiM."* It puts the session on **Steve's AI DJ**, then tells the WiiM to start that preset. Your PC must be on, with Claude Desktop open, and on the same home network as the WiiM.

You can also say *"pause"*, *"skip this one"*, *"stop the music"* or *"turn it down 25%"*.

## Set up once

1. In the WiiM Home app, open YouTube Music and find **Steve's AI DJ** in your library.
2. Save it as a preset, keeping that name. Any free preset number is fine.

The WiiM is found automatically. If it is not, add its address to `config.toml` as `wiim_host`.

## Does the preset pick up new sessions?

**Yes, when tested on 27 December 2026** with a WiiM Pro Plus: after the playlist was replaced, the preset played the new session straight away. It is worth watching, because the playlist keeps the same ID when its contents change, but WiiM may store a copy of the tracks when you save the preset. Users of [home media servers](https://forum.wiimhome.com/threads/presets-to-play-the-latest-version-of-a-playlist.7194/) saw old track lists, and it [varies between streaming services](https://forum.wiimhome.com/threads/playlists-as-presets.6418/). Neither thread covers YouTube Music.

Claude checks this for you: after starting the preset it compares what is playing with the current session, and says so if they differ. If they do, either save the preset again, or open the playlist in YouTube Music on your phone and cast it to the WiiM, which always uses the current version.

**Music may continue after the session ends.** WiiM users report that YouTube Music [keeps playing similar tracks](https://forum.wiimhome.com/threads/music-continues-after-playing-playlist-in-preset.8184) after a playlist finishes, with no setting in the WiiM app to stop it at the time of writing.
