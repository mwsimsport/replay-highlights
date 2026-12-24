"""Hover notes for the settings: a short explanation pops up after resting the mouse on a control."""
import tkinter as tk

# Notes found by the setting they control (the key in App.vars) ...
BY_SETTING = {
    "extended_minutes": "Length of the extended highlights video, in minutes (10–15).",
    "social_clips": "How many clips to make.",
    "social_clip_seconds": "How long each clip is, in seconds.",
    "social_vertical": "Make a vertical (phone) version of each clip, for TikTok, Reels and Shorts.",
    "social_widescreen": "Make a normal widescreen version of each clip.",
    "weight_overtake": "Share of screen time for one car passing another. 0 = never show overtakes.",
    "weight_battle": "Share of screen time for cars running nose to tail, fighting for position. 0 = never.",
    "weight_incident": "Share of screen time for crashes, spins and cars going off. "
                       "0 = no crashes at all, replays included.",
    "weight_leader": "Plain shots of the race leader (and in multiclass races, each class leader). 0 = never.",
    "weight_field": "Plain shots of other cars on track, so more of the field gets time on camera. 0 = never.",
    "multi_crash_share": "Crashes involving more than one car are picked first, worst first, up to this much of the "
                         "video (or of the social clips). 'off' = no head start: they're picked like any other "
                         "incident.\n\nBig crashes (3 or more cars) are also filmed with a wide camera and shown "
                         "again as a replay.",
    "show_finishers": "After the winner, show every car in your class crossing the line, and list your whole class "
                      "on the results card. This is added on top of the length you picked.",
    "focus_share": "How much of the video, apart from the start and finish, goes to the drivers you picked above. The app fills this with their battles, "
                   "overtakes and incidents first, then shots of them on track. Big crashes still go in. "
                   "No effect if nobody is picked.",
    "finisher_seconds": "How long each car in your class is on screen as it crosses the line. "
                        "Cars finishing close together share the screen.",
    "overlay_leaderboard": "The running order down the left side of the video.",
    "overlay_driver_tag": "Name, position and car at the bottom left whenever the camera moves to a new car.",
    "overlay_captions": "Text at the top saying what's happening: overtakes, battles, crashes, replays, finishers.",
    "overlay_cards": "A title screen at the start of the video and a results screen at the end.",
    "board_rows": "How many rows the leaderboard shows.",
    "board_pinned": "How many top places always stay on the leaderboard. The other rows cycle through the rest of "
                    "the field every few seconds.",
    "branding": "Your name, team or channel. Shown in the corner of every video and on the title and results "
                "cards. Leave blank for none.",
    "event_title": "Shown on the title card under the track name, e.g. your league or series. "
                   "Leave blank to show the track layout instead.",
    "output_dir": "Where the finished videos go. Each race gets its own folder.",
    "encoder": "auto: uses an NVIDIA graphics card if you have one (fast), otherwise the processor (x264, slower).",
    "output_size": "Size of the finished videos. 1080p suits most people. 1440p or 4K look sharper on YouTube, "
                   "which streams them at a higher quality even to 1080p viewers, but the files are bigger and "
                   "editing takes longer. Set OBS to record at the same size or bigger (OBS → Settings → Video → "
                   "Output Resolution). Vertical clips get the same quality.",
    "obs_auto_password": "Read the WebSocket port and password straight from OBS's own settings, "
                         "so you don't have to type them in.",
    "obs_solo_iracing": "While recording, keep only iRacing's sound in OBS and mute everything else (mic, Discord, "
                        "music), then put it all back. Stops the echoey, robotic sound you get when iRacing is "
                        "captured twice.",
    "obs_host": "Only needed if 'Use OBS's own WebSocket settings' is off. Usually localhost.",
    "obs_port": "Only needed if 'Use OBS's own WebSocket settings' is off. Usually 4455 "
                "(OBS → Tools → WebSocket Server Settings).",
    "obs_password": "Only needed if 'Use OBS's own WebSocket settings' is off. "
                    "From OBS → Tools → WebSocket Server Settings → Show Connect Info.",
}

# ... or by the text on the control or its label.
BY_TEXT = {
    "Short highlights  (~5 min)": "A highlights video of about 5 minutes: the start, the best moments and the finish.",
    "Extended highlights": "A longer highlights video. Set the length (10–15 minutes) in the box.",
    "Social clips": "Separate short clips of the best moments, for Instagram, TikTok, YouTube Shorts and so on.",
    "Full race + highlights": "The whole race with the cameras directed, plus a highlights video from the same "
                              "recording. Recording takes as long as the race.",
    "Share of screen time. 0 = never.": "How the highlights are shared out between kinds of moment. Only the "
                                        "balance between the sliders matters; the start and finish are always in.",
    "Overtakes": BY_SETTING["weight_overtake"],
    "Battles": BY_SETTING["weight_battle"],
    "Incidents": BY_SETTING["weight_incident"],
    "Race leader": BY_SETTING["weight_leader"],
    "Rest of field": BY_SETTING["weight_field"],
    "Multi-car": BY_SETTING["multi_crash_share"],
    "Multi-car crashes first, up to this much of the video:": BY_SETTING["multi_crash_share"],
    "Reset to defaults": "Put the What to show sliders back to their starting values.",
    "My car": "Which car is yours (your team's car in a team race). Decides which class's finish and results are "
              "shown, and is highlighted on the results card. Found from your iRacing login when it can be; "
              "your pick is saved with each race.",
    "How much": BY_SETTING["focus_share"],
    "Each car for": BY_SETTING["finisher_seconds"],
    "Leaderboard:": BY_SETTING["board_rows"],
    "rows, keep top": BY_SETTING["board_pinned"],
    "and cycle the rest": BY_SETTING["board_pinned"],
    "Branding": BY_SETTING["branding"],
    "Event title": BY_SETTING["event_title"],
    "Accent colour": "The colour used for highlights in the overlays: leaderboard, name tags, title card. "
                     "Click the swatch to change it.",
    "Drivers to feature more (click to pick):": "Pick drivers (you, your team, friends) and their moments get "
                                                "picked more often. Click a name again to unpick it.",
    "Camera groups to use:": "Which iRacing cameras the director may use. Keep at least one TV camera, and Chopper "
                             "or Far Chase for wide shots of big crashes.",
    "Load from replay": "Fill the driver and camera lists from the replay open in iRacing.",
    "…": "Choose the output folder.",
    "Encoder": BY_SETTING["encoder"],
    "Output size": BY_SETTING["output_size"],
    "Host": BY_SETTING["obs_host"],
    "Port": BY_SETTING["obs_port"],
    "Password": BY_SETTING["obs_password"],
    "Open OBS": "Start OBS if it isn't running, then check the connection.",
    "Check for updates": "See if there's a newer Replay Highlights. If there is, it downloads, installs and "
                         "restarts in one click, keeping your settings. It also checks by itself when it starts.",
    "Test OBS": "Check that Replay Highlights can talk to OBS. If OBS isn't linked yet (its WebSocket server is "
                "off), it offers to link it for you.",
    "1  Analyse replay": "Scan the replay open in iRacing: finds the incidents, then fast-forwards the race to read "
                         "every car's position. A 40-minute race takes about 3 minutes.",
    "2  Plan video": "Choose the moments and plan the camera shots from your settings. Quick: nothing is "
                     "recorded yet, and the list below shows what's in (★).",
    "3  Record": "Plays each chosen moment in iRacing while OBS records it. Leave iRacing in front and don't touch "
                 "the mouse or keyboard. Moments already recorded are skipped.",
    "4  Make video": "Cuts the recordings together with the overlays into the finished video.",
    "Do everything  ▶": "Run all four steps in order.",
    "Stop": "Stop the current step. Run it again later to carry on.",
    "Open output folder": "Open the folder where this race's videos are saved.",
}

CLASS_SLIDER = "Share of the highlights for this class. 0 = never show this class (the start and the overall " \
               "winner's finish are always shown)."
FULL_HIGHLIGHTS = "Which highlights video to cut from the full race recording, if any."
MY_CAR = BY_TEXT["My car"]
DRIVERS = BY_TEXT["Drivers to feature more (click to pick):"]
CAMERAS = BY_TEXT["Camera groups to use:"]


class Tooltip:
    DELAY_MS = 550

    def __init__(self, widget, text):
        self.widget, self.text = widget, text
        self.tip = self.job = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _e=None):
        self._hide()
        self.job = self.widget.after(self.DELAY_MS, self._show)

    def _show(self):
        self.job = None
        w = self.widget
        if not w.winfo_exists():
            return
        self.tip = tk.Toplevel(w)
        self.tip.wm_overrideredirect(True)
        self.tip.attributes("-topmost", True)
        tk.Label(self.tip, text=self.text, justify="left", wraplength=340, background="#FFFFF2", foreground="#202124",
                 relief="solid", borderwidth=1, font=("Segoe UI", 9), padx=8, pady=6).pack()
        self.tip.update_idletasks()
        x, y = w.winfo_pointerx() + 14, w.winfo_pointery() + 18
        sw, sh = w.winfo_screenwidth(), w.winfo_screenheight()
        x = min(x, sw - self.tip.winfo_width() - 8)
        if y + self.tip.winfo_height() > sh - 40:
            y = w.winfo_pointery() - self.tip.winfo_height() - 12
        self.tip.wm_geometry(f"+{x}+{y}")

    def _hide(self, _e=None):
        if self.job:
            self.widget.after_cancel(self.job)
            self.job = None
        if self.tip:
            self.tip.destroy()
            self.tip = None


def add(widget, text):
    """Give a widget a hover note (once)."""
    if text and not getattr(widget, "_has_tip", False):
        widget._has_tip = True
        Tooltip(widget, text)


def _option(widget, name):
    try:
        return str(widget.cget(name))
    except tk.TclError:
        return ""


def attach_all(root, variables):
    """Walk every widget under root and add the note for its setting or its text. Returns how many got one."""
    by_var = {str(var): key for key, var in variables.items()}
    count = 0
    stack = [root]
    while stack:
        w = stack.pop()
        stack.extend(w.winfo_children())
        key = by_var.get(_option(w, "variable")) or by_var.get(_option(w, "textvariable"))
        text = BY_SETTING.get(key) if key else None
        if text is None and not isinstance(w, (tk.Toplevel, tk.Tk)):
            text = BY_TEXT.get(_option(w, "text"))
        if text and not getattr(w, "_has_tip", False):
            add(w, text)
            count += 1
    return count
