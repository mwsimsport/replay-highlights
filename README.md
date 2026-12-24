# Replay Highlights

Turns an iRacing race replay into a finished video: it finds the action, directs the replay cameras, records with OBS, then edits the highlights with overlays.

It replaces the old iRacingReplayDirector, which broke because:
- it reads iRacing's data through an unmaintained library that gives up silently on newer session data, so it sits on "Waiting for iRacing to start"
- it starts and stops recording with simulated hotkeys, which other apps (for example the NVIDIA overlay) can intercept
- it edits video with an old Windows Media Foundation transcoder that fails on many modern OBS recordings

This version uses **pyirsdk** to read iRacing, **obs-websocket** to control OBS directly, and **ffmpeg** to edit.

## Download
Get the latest **Replay Highlights x.y.z.zip** from [Releases](https://github.com/mwsimsport/replay-highlights/releases/latest). Extract the whole zip (right-click → *Extract All*), open the folder and run **Replay Highlights.exe**. *READ ME FIRST.txt* inside walks through setup.

The app checks for updates when it starts, and the *Check for updates* button checks any time. Updating is one click, and your settings are kept.

## Start it (from the source files)
Double-click **Start Replay Highlights.bat** (needs Python 3.12 with `pip install pyirsdk obsws-python`).

## Releasing a new version
1. Raise `__version__` in `director/__init__.py`.
2. Run `python build_release.py`. It makes `release\Replay Highlights <version>.zip`.
3. Publish it: `gh release create v<version> "release\Replay Highlights <version>.zip" --title "Replay Highlights <version>" --notes "what changed"`.

## One-time setup
1. **OBS**: open *Tools → WebSocket Server Settings* and tick *Enable WebSocket server* (it's already on for you). Replay Highlights reads the port and password from OBS automatically.
2. **OBS scene**: use a *Game Capture* (or Window Capture) source for the iRacing sim, plus desktop audio if you want engine sound. Record at 60 fps, at the same size as *Output size* (1080p by default) or bigger. MKV or MP4 both work.
3. **iRacing**: run the sim in a window or borderless window, at 16:9 (e.g. 1920×1080 or 2560×1440), so OBS can capture it.

**Output size** (under *Output*): 1080p, 1440p or 4K. The overlays scale to match. 1440p or 4K uploads look sharper on YouTube, which gives them a higher bitrate even when viewers watch at 1080p, but the files are bigger and editing takes longer. Recording smaller than the output size just stretches it, and the log says so.

## Making a video
1. In iRacing, open the race replay (*Results → Watch replay*, or open a saved .rpy file). Wait until it's playing.
2. In Replay Highlights, pick **What to make**:
   - **Short highlights**: about 5 minutes
   - **Extended highlights**: 10 to 15 minutes (set the minutes)
   - **Social clips**: several 30 to 60 second clips of the best moments, vertical 9:16 and/or widescreen
   - **Full race + highlights**: the whole race with cameras directed, plus a highlights cut from the same recording
3. Click **1 Analyse replay**. It scans iRacing's incident markers, then fast-forwards the race at 16x to read every car's position. A 40-minute race takes about 3 minutes.
   Set **What to show** with the sliders: overtakes, battles, incidents, race leader and rest of field. Each is a share of screen time, and 0 means never. The start and finish are always included. The list updates as you move them.
4. Check the **moments list**. ★ = in the video. Double-click a moment to leave it out or put it back; the plan updates straight away.
5. Click **3 Record**. Leave iRacing in front and don't touch the mouse or keyboard. For highlights it records only the chosen moments. For a full race it plays the whole race at normal speed.
6. Click **4 Make video**. The finished files open in Explorer.

Or click **Do everything** to run all the steps in order.

Output goes to `Videos\Replay Highlights\<date> <track> <id>\`. Raw OBS recordings stay wherever OBS saves them.

## Tips
- **Drivers to feature more**: select drivers (you, your team) and set *How much* of the video they get (50% by default). Their battles, overtakes and incidents go in first, then shots of them on track, and the camera follows them in their own fights.
- **Classes**: in a multiclass race there's a slider per class for its share of the highlights. 0 means never. The start and the overall winner's finish are always shown.
- **Start crashes**: the start keeps its own camera shots. If a crash involving several cars happens while the start is on screen, it's shown again straight after as a REPLAY, with the camera on the cars involved (up to 2 replays; crashes close together share one). Not in *Full race* videos.
- **Whole crashes**: a crash with several cars stays on screen until the last car has been caught up in it (up to about 35 seconds), live and in the replay, and the camera moves on to the next cars as it unfolds.
- **Big crashes** (3 or more cars): filmed with a wide camera (Chopper, Far Chase or TV Static, whichever you've enabled; never the Blimp, which is too far away) and, mid-race, shown again straight after as a REPLAY (up to 3 per video). Replays use wide cameras first too.
- **Multi-car crashes**: crashes involving more than one car are put in first, worst first. The *Multi-car* slider under *What to show* sets how much of the video (or of the social clips) they may fill this way: 50% by default, "off" for no priority. Setting *Incidents* to 0 still leaves all crashes out.
- **Show my class finishing + full class results**: after the winner, the video shows each car in your class taking the flag, and the results card lists your whole class. *Each car for* sets how long each one is on screen (3–12 seconds; cars crossing close together share the screen). This is added on top of the video length you picked. Your car is found from your iRacing login (in team races too); if it's wrong, pick your car number under *My car*. That choice is saved with the race. Social clips don't include this.
- **Leaderboard**: shows 15 rows by default. The top 5 stay put and the other rows cycle through the rest of the field. Both numbers can be changed under *Overlays*.
- Remaking a video never overwrites the last one; new ones are named (v2), (v3) and so on.
- **Sound**: while recording, the app keeps one copy of iRacing's sound and mutes everything else in OBS (mic, Discord, Desktop Audio), then puts the mutes back. Recording iRacing twice is what makes videos sound robotic. Untick *Record iRacing's sound only* under *OBS connection* to use your own OBS mix.
- **Camera groups**: choose which iRacing cameras the director may use.
- Stopped halfway? Run **Record** again. Moments already recorded are skipped.
- A problem? See `replay_highlights.log` in this folder.

## Files
- `director/`: the app (analysis, planning, recording, overlays, rendering)
- `tests/run_offline_test.py`: renders test videos from a synthetic race without needing iRacing
