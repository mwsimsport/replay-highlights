REPLAY HIGHLIGHTS
=================
Turns an iRacing race replay into a finished highlights video: it finds the action
(overtakes, battles, crashes, the finish), directs the replay cameras, records with OBS,
and edits it all together with a leaderboard, name tags and captions.

Hover over any setting in the app for a note on what it does.


WHAT YOU NEED
-------------
- Windows 10 or 11, and iRacing.
- OBS Studio 28 or newer (free, https://obsproject.com).
- FFmpeg (free). If it's missing, the app offers to install it the first time you start it.


SET UP (once)
-------------
1. Unzip this folder anywhere you like, e.g. Documents. Keep all the files together.
2. Start "Replay Highlights.exe". If Windows says "Windows protected your PC",
   click "More info" then "Run anyway" (the app isn't signed, that's all).
3. Type the name you want on your videos (your name, team or channel), or leave it blank.
4. Link OBS: Replay Highlights checks OBS when it starts. If they aren't linked yet it asks
   "Link OBS?" - click Yes. It switches on OBS's WebSocket server (if OBS is open, it closes
   and reopens it - stop any recording or stream first). Your scenes aren't changed.
   The top right then shows "OBS: ● <version>" in green. "Test OBS" checks again any time.
5. Have your usual iRacing scene selected in OBS. Replay Highlights records whatever OBS
   shows, so 1920x1080 at 60 fps works best. For sharper YouTube videos, pick 1440p or 4K
   under Output → Output size and set OBS to record at that size too.


MAKING A VIDEO
--------------
1. In iRacing, open the race replay (from the race results, "Watch replay"), and leave it on
   the replay screen.
2. Pick what to make on the left: short highlights, extended, social clips or full race.
3. Click the steps in order, or "Do everything":
     1 Analyse replay   scans the race (about 3 min for a 40 min race)
     2 Plan video       picks the moments - the list shows what's in
     3 Record           plays each moment while OBS records. Leave iRacing in front and
                        don't touch the mouse or keyboard until it finishes.
     4 Make video       edits it all together
4. Click "Open output folder" for the finished video (Videos\Replay Highlights by default).

UPDATES
-------
When there's a new version, the app asks when it starts: click Yes and it downloads,
installs and restarts by itself. Your settings are kept. "Check for updates" (top right)
checks any time. Downloads: https://github.com/mwsimsport/replay-highlights/releases

Tips
- "My car" (under Classes) picks your car, so your class's finish and results are shown.
- Double-click a moment in the list to leave it out or put it back, then Plan again.
- "Record iRacing's sound only" mutes your mic, Discord etc. in OBS while recording and puts
  them back afterwards.
- If anything goes wrong, the log is at %APPDATA%\Replay Highlights\replay_highlights.log
