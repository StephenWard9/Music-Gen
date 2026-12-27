# WiiM Pro and the AI DJ playlist

The AI DJ playlist keeps the same ID when its contents change. What is **not known** is whether a WiiM preset reads the playlist fresh each time or plays a stored copy of its tracks.

The nearest evidence is mixed. Users playing home media servers found that [presets kept the old track list](https://forum.wiimhome.com/threads/presets-to-play-the-latest-version-of-a-playlist.7194/), and WiiM called it a known issue in May 2025. That thread is not about YouTube Music, so it needs testing on your own device.

## Five-minute test

1. Ask Claude: *"Put a short 20-minute session on my AI DJ playlist."*
2. In the WiiM Home app, open YouTube Music, find **Steve's AI DJ**, and save it to a preset.
3. Press the preset. Note the first track.
4. Ask Claude: *"Replace my AI DJ playlist with something completely different."*
5. Check in the YouTube Music app that the new tracks are there.
6. Press the preset again. Is it the new first track?
7. If not, wait 15 minutes and try once more. Then restart the WiiM and try again.

| Result | What to do |
|---|---|
| New tracks play | The preset works as intended. |
| New tracks only after a wait or restart | Fine for daily use; allow for the delay. |
| Old tracks keep playing | Open the playlist from YouTube Music inside the WiiM Home app instead of using the preset, or cast it from your phone. Re-saving the preset also refreshes it. |

Tell Claude the result so it is remembered.

**Music may continue after the session ends.** WiiM users report that YouTube Music [keeps playing similar tracks](https://forum.wiimhome.com/threads/music-continues-after-playing-playlist-in-preset.8184) after a playlist finishes, with no setting in the WiiM app to stop it at the time of writing.
