"""Tkinter front end for Replay Highlights."""
import ctypes
import datetime
import os
import queue
import threading
import traceback
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, simpledialog, ttk
from tkinter.scrolledtext import ScrolledText

from . import __version__, config, planner, render, tooltips, updater
from .iracing import IRacing
from .model import full_name
from .obs import OBS, close_obs, obs_exe, obs_running, open_obs
from .analyse import missing_start
from .pipeline import BROKEN, Project, analyse_replay, find_existing

LOG_FILE = config.APP_DIR / "replay_highlights.log"

MODE_LABELS = [
    ("short", "Short highlights  (~5 min)"),
    ("extended", "Extended highlights"),
    ("social", "Social clips"),
    ("full", "Full race + highlights"),
]
FULL_HL = [("short", "with ~5 min highlights"), ("extended", "with 10–15 min highlights"), ("none", "no highlights")]
TYPE_LABEL = {"start": "Start", "finish": "Finish", "overtake": "Overtake", "battle": "Battle", "incident": "Incident",
              "leader": "Leader", "field": "Field", "finisher": "Finishers"}
WEIGHT_LABELS = [("overtake", "Overtakes"), ("battle", "Battles"), ("incident", "Incidents"), ("leader", "Race leader"),
                 ("field", "Rest of field")]


class Cancelled(Exception):
    pass


def _mmss(sec):
    sec = max(0, int(round(sec)))
    return f"{sec // 60}:{sec % 60:02d}"


class App(tk.Tk):
    def __init__(self):
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
        super().__init__()
        self.title(f"Replay Highlights {__version__}")
        self.geometry("1360x860")
        self.minsize(1100, 700)
        self.cfg = config.load()
        self.ira = IRacing()
        self.project = None
        self.worker = None
        self.cancel_evt = threading.Event()
        self.q = queue.Queue()
        self._loaded_for = None

        self._style()
        self._build()
        self._load_settings_into_ui()
        tooltips.attach_all(self, self.vars)
        for w, text in [(self.full_combo, tooltips.FULL_HIGHLIGHTS), (self.me_combo, tooltips.MY_CAR),
                        (self.drivers_list, tooltips.DRIVERS), (self.cams_list, tooltips.CAMERAS),
                        (self.accent_btn, tooltips.BY_TEXT["Accent colour"])]:
            tooltips.add(w, text)
        self._link_offered = False
        if not self.cfg.get("branding") and not self.cfg.get("branding_asked"):
            self.after(400, self._ask_branding)
        self.after(1500, self._test_obs)  # also offers to link OBS if its WebSocket server is off
        if updater.frozen() and self.cfg.get("check_updates", True):
            self.after(4000, lambda: self._check_updates(quiet=True))
        self.after(100, self._drain)
        self.after(600, self._poll_status)
        self.protocol("WM_DELETE_WINDOW", self._on_close)

    # ---- look ----------------------------------------------------------------------
    def _style(self):
        s = ttk.Style(self)
        try:
            s.theme_use("vista")
        except tk.TclError:
            pass
        s.configure("Title.TLabel", font=("Bahnschrift SemiBold", 18))
        s.configure("Step.TButton", font=("Segoe UI Semibold", 10), padding=(10, 6))
        s.configure("Go.TButton", font=("Segoe UI Semibold", 10), padding=(12, 6))
        s.configure("Status.TLabel", font=("Segoe UI", 10))
        s.configure("Treeview", rowheight=24, font=("Segoe UI", 10))
        s.configure("Treeview.Heading", font=("Segoe UI Semibold", 10))

    # ---- layout --------------------------------------------------------------------
    def _build(self):
        top = ttk.Frame(self, padding=(14, 10, 14, 4))
        top.pack(fill="x")
        ttk.Label(top, text="Replay Highlights", style="Title.TLabel").pack(side="left")
        self.obs_status = ttk.Label(top, text="OBS: not checked", style="Status.TLabel")
        self.obs_status.pack(side="right", padx=(10, 0))
        ttk.Button(top, text="Test OBS", command=self._test_obs).pack(side="right", padx=6)
        ttk.Button(top, text="Open OBS", command=self._open_obs).pack(side="right")
        self.update_btn = ttk.Button(top, text="Check for updates", command=self._check_updates)
        self.update_btn.pack(side="right", padx=6)
        self.ir_status = ttk.Label(top, text="iRacing: looking…", style="Status.TLabel")
        self.ir_status.pack(side="right", padx=16)

        body = ttk.Panedwindow(self, orient="horizontal")
        body.pack(fill="both", expand=True, padx=10, pady=6)
        left = ttk.Frame(body, padding=4)
        right = ttk.Frame(body, padding=4)
        body.add(left, weight=0)
        body.add(right, weight=1)

        self._build_left(left)
        self._build_right(right)

    def _build_left(self, parent):
        canvas = tk.Canvas(parent, width=400, highlightthickness=0)
        sb = ttk.Scrollbar(parent, orient="vertical", command=canvas.yview)
        inner = ttk.Frame(canvas)
        inner.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        canvas.create_window((0, 0), window=inner, anchor="nw")
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        # The wheel scrolls the settings panel, except over a list, which scrolls itself.
        canvas.bind_all("<MouseWheel>", lambda e: canvas.yview_scroll(int(-e.delta / 120), "units")
                        if str(e.widget).startswith(str(canvas)) and not isinstance(e.widget, tk.Listbox)
                        else None)

        v = self.vars = {}
        # What to make
        f = ttk.LabelFrame(inner, text="  What to make  ", padding=10)
        f.pack(fill="x", pady=(0, 8))
        v["mode"] = tk.StringVar()
        for key, label in MODE_LABELS:
            row = ttk.Frame(f)
            row.pack(fill="x", pady=2)
            ttk.Radiobutton(row, text=label, value=key, variable=v["mode"], command=self._mode_changed).pack(side="left")
            if key == "extended":
                v["extended_minutes"] = tk.IntVar()
                ttk.Spinbox(row, from_=10, to=15, width=4, textvariable=v["extended_minutes"]).pack(side="left", padx=6)
                ttk.Label(row, text="min").pack(side="left")
            if key == "social":
                sub = ttk.Frame(f)
                sub.pack(fill="x", padx=24)
                v["social_clips"] = tk.IntVar()
                v["social_clip_seconds"] = tk.IntVar()
                ttk.Spinbox(sub, from_=1, to=10, width=4, textvariable=v["social_clips"]).pack(side="left")
                ttk.Label(sub, text="clips of").pack(side="left", padx=4)
                ttk.Spinbox(sub, from_=30, to=60, increment=5, width=4, textvariable=v["social_clip_seconds"]).pack(side="left")
                ttk.Label(sub, text="sec").pack(side="left", padx=4)
                sub2 = ttk.Frame(f)
                sub2.pack(fill="x", padx=24)
                v["social_vertical"] = tk.BooleanVar()
                v["social_widescreen"] = tk.BooleanVar()
                ttk.Checkbutton(sub2, text="Vertical 9:16", variable=v["social_vertical"]).pack(side="left")
                ttk.Checkbutton(sub2, text="Widescreen 16:9", variable=v["social_widescreen"]).pack(side="left", padx=8)
            if key == "full":
                v["full_highlights"] = tk.StringVar()
                self.full_combo = ttk.Combobox(f, state="readonly", values=[l for _, l in FULL_HL], width=30)
                self.full_combo.pack(anchor="w", padx=24)

        # What to show
        f = ttk.LabelFrame(inner, text="  What to show  ", padding=10)
        f.pack(fill="x", pady=(0, 8))
        ttk.Label(f, text="Share of screen time. 0 = never.").grid(row=0, column=0, columnspan=3, sticky="w")
        self.share_labels = {}
        for r, (cat, label) in enumerate(WEIGHT_LABELS, 1):
            var = v["weight_" + cat] = tk.IntVar()
            ttk.Label(f, text=label).grid(row=r, column=0, sticky="w")
            sc = tk.Scale(f, from_=0, to=10, orient="horizontal", variable=var, length=150, showvalue=True,
                          highlightthickness=0, borderwidth=0)
            sc.grid(row=r, column=1, padx=6)
            sc.bind("<ButtonRelease-1>", lambda e: self.after_idle(self._weights_changed))
            sc.bind("<KeyRelease>", lambda e: self.after_idle(self._weights_changed))
            self.share_labels[cat] = ttk.Label(f, width=5, anchor="e")
            self.share_labels[cat].grid(row=r, column=2, sticky="e")
            var.trace_add("write", lambda *a: self._update_shares())
        r = len(WEIGHT_LABELS) + 1
        ttk.Label(f, text="Multi-car crashes first, up to this much of the video:").grid(
            row=r, column=0, columnspan=3, sticky="w", pady=(8, 0))
        var = v["multi_crash_share"] = tk.IntVar()
        ttk.Label(f, text="Multi-car").grid(row=r + 1, column=0, sticky="w")
        sc = tk.Scale(f, from_=0, to=100, resolution=10, orient="horizontal", variable=var, length=150,
                      showvalue=False, highlightthickness=0, borderwidth=0)
        sc.grid(row=r + 1, column=1, padx=6)
        sc.bind("<ButtonRelease-1>", lambda e: self.after_idle(self._weights_changed))
        sc.bind("<KeyRelease>", lambda e: self.after_idle(self._weights_changed))
        self.multi_label = ttk.Label(f, width=5, anchor="e")
        self.multi_label.grid(row=r + 1, column=2, sticky="e")
        var.trace_add("write", lambda *a: self.multi_label.configure(
            text=f"{var.get()}%" if var.get() else "off"))
        ttk.Button(f, text="Reset to defaults", command=self._reset_weights).grid(
            row=r + 2, column=0, columnspan=3, sticky="w", pady=(6, 0))

        # Classes (sliders appear once a multiclass race is loaded) and the user's own class
        f = ttk.LabelFrame(inner, text="  Classes  ", padding=10)
        f.pack(fill="x", pady=(0, 8))
        self.class_frame = ttk.Frame(f)
        self.class_frame.pack(fill="x")
        self.class_vars, self.class_share_labels = {}, {}
        row = ttk.Frame(f)
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, text="My car").pack(side="left")
        self.me_combo = ttk.Combobox(row, state="readonly", width=38)
        self.me_combo.pack(side="left", padx=6)
        self.me_combo.bind("<<ComboboxSelected>>", self._me_picked)
        v["show_finishers"] = tk.BooleanVar()
        ttk.Checkbutton(f, text="Show my class finishing + full class results", variable=v["show_finishers"],
                        command=self._weights_changed).pack(anchor="w", pady=(6, 0))
        row = ttk.Frame(f)
        row.pack(fill="x", padx=(20, 0))
        ttk.Label(row, text="Each car for").pack(side="left")
        var = v["finisher_seconds"] = tk.IntVar()
        sc = tk.Scale(row, from_=3, to=12, orient="horizontal", variable=var, length=130, showvalue=False,
                      highlightthickness=0, borderwidth=0)
        sc.pack(side="left", padx=6)
        sc.bind("<ButtonRelease-1>", lambda e: self.after_idle(self._weights_changed))
        sc.bind("<KeyRelease>", lambda e: self.after_idle(self._weights_changed))
        self.finisher_label = ttk.Label(row, width=6)
        self.finisher_label.pack(side="left")
        var.trace_add("write", lambda *a: self.finisher_label.configure(text=f"{var.get()} sec"))
        self._build_class_sliders()

        # Overlays
        f = ttk.LabelFrame(inner, text="  Overlays  ", padding=10)
        f.pack(fill="x", pady=(0, 8))
        for key, label in [("overlay_leaderboard", "Leaderboard"), ("overlay_driver_tag", "Driver name tags"),
                           ("overlay_captions", "Captions (overtakes, battles, incidents)"),
                           ("overlay_cards", "Title card + results card")]:
            v[key] = tk.BooleanVar()
            ttk.Checkbutton(f, text=label, variable=v[key]).pack(anchor="w")
        row = ttk.Frame(f)
        row.pack(fill="x", pady=(6, 0))
        for before, key, lo, hi, after in [("Leaderboard:", "board_rows", 5, 20, "rows, keep top"),
                                           ("", "board_pinned", 0, 10, "and cycle the rest")]:
            v[key] = tk.IntVar()
            if before:
                ttk.Label(row, text=before).pack(side="left")
            ttk.Spinbox(row, from_=lo, to=hi, width=3, textvariable=v[key]).pack(side="left", padx=4)
            ttk.Label(row, text=after).pack(side="left")
        grid = ttk.Frame(f)
        grid.pack(fill="x", pady=(6, 0))
        v["branding"] = tk.StringVar()
        v["event_title"] = tk.StringVar()
        ttk.Label(grid, text="Branding").grid(row=0, column=0, sticky="w")
        ttk.Entry(grid, textvariable=v["branding"], width=28).grid(row=0, column=1, sticky="we", padx=6, pady=2)
        ttk.Label(grid, text="Event title").grid(row=1, column=0, sticky="w")
        ttk.Entry(grid, textvariable=v["event_title"], width=28).grid(row=1, column=1, sticky="we", padx=6, pady=2)
        ttk.Label(grid, text="Accent colour").grid(row=2, column=0, sticky="w")
        self.accent_btn = tk.Button(grid, width=6, relief="flat", command=self._pick_accent)
        self.accent_btn.grid(row=2, column=1, sticky="w", padx=6, pady=2)

        # Drivers & cameras
        f = ttk.LabelFrame(inner, text="  Favour drivers / cameras  ", padding=10)
        f.pack(fill="x", pady=(0, 8))
        ttk.Label(f, text="Drivers to feature more (click to pick):").pack(anchor="w")
        self.drivers_list = self._scroll_list(f)
        self.drivers_list.bind("<<ListboxSelect>>", lambda e: self.after_idle(self._weights_changed))
        row = ttk.Frame(f)
        row.pack(fill="x", pady=(4, 0))
        ttk.Label(row, text="How much").pack(side="left")
        share = v["focus_share"] = tk.IntVar()
        sc = tk.Scale(row, from_=0, to=100, resolution=10, orient="horizontal", variable=share, length=150,
                      showvalue=False, highlightthickness=0, borderwidth=0)
        sc.pack(side="left", padx=6)
        sc.bind("<ButtonRelease-1>", lambda e: self.after_idle(self._weights_changed))
        sc.bind("<KeyRelease>", lambda e: self.after_idle(self._weights_changed))
        self.focus_label = ttk.Label(row, width=6)
        self.focus_label.pack(side="left")
        share.trace_add("write", lambda *a: self.focus_label.configure(text=f"{share.get()}%"))
        ttk.Label(f, text="Camera groups to use:").pack(anchor="w", pady=(6, 0))
        self.cams_list = self._scroll_list(f)
        ttk.Button(f, text="Load from replay", command=self._load_lists).pack(anchor="w", pady=(6, 0))

        # Output
        f = ttk.LabelFrame(inner, text="  Output  ", padding=10)
        f.pack(fill="x", pady=(0, 8))
        v["output_dir"] = tk.StringVar()
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Entry(row, textvariable=v["output_dir"]).pack(side="left", fill="x", expand=True)
        ttk.Button(row, text="…", width=3, command=self._browse).pack(side="left", padx=4)
        row = ttk.Frame(f)
        row.pack(fill="x", pady=(6, 0))
        ttk.Label(row, text="Encoder").pack(side="left")
        v["encoder"] = tk.StringVar()
        ttk.Combobox(row, textvariable=v["encoder"], values=["auto", "nvenc", "x264"], state="readonly",
                     width=8).pack(side="left", padx=6)
        ttk.Label(row, text="Output size").pack(side="left", padx=(12, 0))
        v["output_size"] = tk.StringVar()
        ttk.Combobox(row, textvariable=v["output_size"], values=list(render.SIZES), state="readonly",
                     width=7).pack(side="left", padx=6)

        # OBS
        f = ttk.LabelFrame(inner, text="  OBS connection  ", padding=10)
        f.pack(fill="x", pady=(0, 8))
        v["obs_auto_password"] = tk.BooleanVar()
        ttk.Checkbutton(f, text="Use OBS's own WebSocket settings automatically",
                        variable=v["obs_auto_password"]).pack(anchor="w")
        v["obs_solo_iracing"] = tk.BooleanVar()
        ttk.Checkbutton(f, text="Record iRacing's sound only (mutes mic, Discord etc.)",
                        variable=v["obs_solo_iracing"]).pack(anchor="w")
        grid = ttk.Frame(f)
        grid.pack(fill="x", pady=(4, 0))
        v["obs_host"] = tk.StringVar()
        v["obs_port"] = tk.IntVar()
        v["obs_password"] = tk.StringVar()
        for r, (label, key, kw) in enumerate([("Host", "obs_host", {}), ("Port", "obs_port", {}),
                                               ("Password", "obs_password", {"show": "•"})]):
            ttk.Label(grid, text=label).grid(row=r, column=0, sticky="w")
            ttk.Entry(grid, textvariable=v[key], width=22, **kw).grid(row=r, column=1, sticky="w", padx=6, pady=2)

    @staticmethod
    def _scroll_list(parent):
        """A multi-select list with its own scroll bar."""
        box = ttk.Frame(parent)
        box.pack(fill="x")
        lb = tk.Listbox(box, selectmode="multiple", height=6, exportselection=False)
        sb = ttk.Scrollbar(box, orient="vertical", command=lb.yview)
        lb.configure(yscrollcommand=sb.set)
        sb.pack(side="right", fill="y")
        lb.pack(side="left", fill="x", expand=True)
        return lb

    def _build_right(self, parent):
        steps = ttk.Frame(parent)
        steps.pack(fill="x")
        self.step_buttons = []
        for text, cmd, style in [("1  Analyse replay", self._analyse, "Step.TButton"),
                                 ("2  Plan video", self._plan, "Step.TButton"),
                                 ("3  Record", self._record, "Step.TButton"),
                                 ("4  Make video", self._render, "Step.TButton"),
                                 ("Do everything  ▶", self._everything, "Go.TButton")]:
            b = ttk.Button(steps, text=text, command=cmd, style=style)
            b.pack(side="left", padx=(0, 6))
            self.step_buttons.append(b)
        self.stop_btn = ttk.Button(steps, text="Stop", command=self._stop, state="disabled")
        self.stop_btn.pack(side="left", padx=(6, 0))
        ttk.Button(steps, text="Open output folder", command=self._open_folder).pack(side="right")

        self.summary = ttk.Label(parent, text="Open a race replay in iRacing, then click Analyse.", style="Status.TLabel")
        self.summary.pack(fill="x", pady=(8, 4))
        self.summary.bind("<Configure>", lambda e: self.summary.configure(wraplength=max(300, e.width - 8)))

        paned = ttk.Panedwindow(parent, orient="vertical")
        paned.pack(fill="both", expand=True)
        tf = ttk.Frame(paned)
        cols = ("use", "time", "lap", "type", "what", "score")
        self.tree = ttk.Treeview(tf, columns=cols, show="headings", selectmode="browse")
        for c, w, label in [("use", 60, "In video"), ("time", 70, "Time"), ("lap", 50, "Lap"), ("type", 90, "Type"),
                            ("what", 520, "Moment (double-click to include / leave out)"), ("score", 60, "Score")]:
            self.tree.heading(c, text=label)
            self.tree.column(c, width=w, anchor="w" if c == "what" else "center", stretch=c == "what")
        self.tree.tag_configure("off", foreground="#9AA0A6")
        self.tree.tag_configure("in", background="#FFF4E5")
        ysb = ttk.Scrollbar(tf, orient="vertical", command=self.tree.yview)
        self.tree.configure(yscrollcommand=ysb.set)
        self.tree.pack(side="left", fill="both", expand=True)
        ysb.pack(side="right", fill="y")
        self.tree.bind("<Double-1>", self._toggle_event)
        paned.add(tf, weight=3)

        lf = ttk.Frame(paned)
        self.log_box = ScrolledText(lf, height=10, font=("Consolas", 9), state="disabled", wrap="word")
        self.log_box.pack(fill="both", expand=True)
        paned.add(lf, weight=2)

    # ---- settings <-> UI ------------------------------------------------------------
    def _load_settings_into_ui(self):
        for key, var in self.vars.items():
            if key in self.cfg:
                var.set(self.cfg[key])
        idx = [k for k, _ in FULL_HL].index(self.cfg.get("full_highlights", "short"))
        self.full_combo.current(idx)
        self._set_accent(self.cfg.get("accent_color", "#E10600"))
        self._mode_changed()

    def _collect(self):
        for key, var in self.vars.items():
            try:
                self.cfg[key] = var.get()
            except tk.TclError:
                pass
        if self.class_vars:  # keep the settings for classes that aren't in this race
            self.cfg["class_weights"] = {**(self.cfg.get("class_weights") or {}),
                                         **{name: var.get() for name, var in self.class_vars.items()}}
        self.cfg["extended_minutes"] = min(15, max(10, int(self.cfg.get("extended_minutes", 12))))
        self.cfg["social_clip_seconds"] = min(60, max(30, int(self.cfg.get("social_clip_seconds", 40))))
        self.cfg["social_clips"] = min(10, max(1, int(self.cfg.get("social_clips", 5))))
        self.cfg["multi_crash_share"] = min(100, max(0, int(self.cfg.get("multi_crash_share", 50))))
        self.cfg["focus_share"] = min(100, max(0, int(self.cfg.get("focus_share", 50))))
        self.cfg["finisher_seconds"] = min(12, max(3, int(self.cfg.get("finisher_seconds", 6))))
        self.cfg["board_rows"] = min(20, max(5, int(self.cfg.get("board_rows", 15))))
        self.cfg["board_pinned"] = min(self.cfg["board_rows"] - 1, 10, max(0, int(self.cfg.get("board_pinned", 5))))
        self.cfg["full_highlights"] = FULL_HL[max(0, self.full_combo.current())][0]
        if self.drivers_list.size():
            self.cfg["focus_drivers"] = [self._driver_names[i] for i in self.drivers_list.curselection()]
        if self.cams_list.size():
            self.cfg["camera_groups"] = [self.cams_list.get(i) for i in self.cams_list.curselection()]
        config.save(self.cfg)
        if self.project:
            self.project.cfg = self.cfg
        return self.cfg

    def _mode_changed(self):
        pass

    def _update_shares(self):
        vals = {cat: self.vars["weight_" + cat].get() for cat, _ in WEIGHT_LABELS if "weight_" + cat in self.vars}
        total = sum(vals.values())
        for cat, lab in self.share_labels.items():
            lab.configure(text=f"{100 * vals.get(cat, 0) / total:.0f}%" if total else "–")

    # ---- updates ---------------------------------------------------------------------
    def _check_updates(self, quiet=False):
        """Ask GitHub for the newest release in the background. quiet: say nothing unless there is one."""
        def work():
            try:
                rel = updater.latest()
            except Exception as e:
                if not quiet:
                    self.q.put(("log", f"Couldn't check for updates: {e}"))
                return
            if updater.newer(rel):
                if not quiet or rel["version"] != self.cfg.get("skipped_version"):
                    self.q.put(("update", (rel, quiet)))
            elif not quiet:
                self.q.put(("log", f"Replay Highlights {__version__} is the newest version."))
        if not quiet:
            self._write_log("Checking for updates…")
        threading.Thread(target=work, daemon=True).start()

    def _offer_update(self, rel, quiet):
        notes = rel.get("notes") or ""
        if len(notes) > 900:
            notes = notes[:900].rsplit("\n", 1)[0] + "\n…"
        msg = f"Replay Highlights {rel['version']} is available. You have {__version__}.\n\n"
        if notes:
            msg += f"What's new:\n{notes}\n\n"
        if not updater.frozen():
            messagebox.showinfo("Replay Highlights", msg + "You're running from the source files, so get it from:\n"
                                + (rel.get("page") or ""), parent=self)
            return
        if self.worker and self.worker.is_alive():
            self._write_log(f"Update {rel['version']} is available. Click Check for updates when this step is done.")
            return
        if not messagebox.askyesno("Replay Highlights", msg + "Update now? It downloads (about 15 MB), then "
                                   "Replay Highlights restarts. Your settings are kept.", parent=self):
            if quiet:
                self.cfg["skipped_version"] = rel["version"]
                self._write_log(f"Skipped update {rel['version']}. Click Check for updates to get it later.")
            return
        if not updater.writable(updater.app_dir()):
            messagebox.showinfo("Replay Highlights", "Replay Highlights can't update itself in this folder:\n"
                                f"{updater.app_dir()}\n\nDownload the new zip from the page that opens and "
                                "extract it somewhere like Documents.", parent=self)
            if rel.get("page"):
                os.startfile(rel["page"])
            return
        self.update_btn.configure(state="disabled", text="Downloading update…")
        self._write_log(f"Downloading Replay Highlights {rel['version']}…")

        def work():
            try:
                self.q.put(("update_ready", updater.download(rel["zip"])))
            except Exception as e:
                self.q.put(("update_failed", str(e)))
        threading.Thread(target=work, daemon=True).start()

    def _finish_update(self, new_dir):
        if self.worker and self.worker.is_alive():
            self.cancel_evt.set()
        try:
            self._collect()
        except Exception:
            pass
        self._write_log("Installing the update. Replay Highlights restarts in a few seconds.")
        updater.install(new_dir)
        self.after(300, self.destroy)

    def _ask_branding(self):
        name = simpledialog.askstring(
            "Welcome to Replay Highlights",
            "What name should go on your videos?\n\nYour name, team or channel. It's shown in the corner of every "
            "video and on the title and results cards.\n\nLeave blank for none. You can change it any time under "
            "Overlays → Branding.", parent=self)
        self.cfg["branding_asked"] = True
        if name and name.strip():
            self.vars["branding"].set(name.strip())
        self._collect()

    def _build_class_sliders(self):
        """One slider per class in the loaded race, plus the 'You are' list."""
        m = self.project.model if self.project else None
        names = [m.class_names[c] for c in m.classes_by_pace()] if m and m.multiclass else []
        if m:
            def num(k):
                n = m.cars[k]["number"]
                return (int(n) if n.isdigit() else 10 ** 6, n)
            self._me_cars = sorted(range(m.n), key=num)
            labels = [self._car_label(m, k) for k in self._me_cars]
            self.me_combo.configure(values=labels)
            self.me_combo.set(labels[self._me_cars.index(m.me)] if m.me is not None else "(pick your car)")
        if names == list(self.class_vars) and self.class_frame.winfo_children():
            return
        for w in self.class_frame.winfo_children():
            w.destroy()
        self.class_vars, self.class_share_labels = {}, {}
        if not names:
            ttk.Label(self.class_frame, text="Only one class in this race." if m else
                      "Class sliders appear here for multiclass races.").pack(anchor="w")
            return
        saved = self.cfg.get("class_weights") or {}
        ttk.Label(self.class_frame, text="Share of highlights per class. 0 = never.").grid(
            row=0, column=0, columnspan=3, sticky="w")
        for r, name in enumerate(names, 1):
            var = self.class_vars[name] = tk.IntVar(value=int(saved.get(name, 5)))
            ttk.Label(self.class_frame, text=name, width=12).grid(row=r, column=0, sticky="w")
            sc = tk.Scale(self.class_frame, from_=0, to=10, orient="horizontal", variable=var, length=150,
                          showvalue=True, highlightthickness=0, borderwidth=0)
            sc.grid(row=r, column=1, padx=6)
            sc.bind("<ButtonRelease-1>", lambda e: self.after_idle(self._weights_changed))
            sc.bind("<KeyRelease>", lambda e: self.after_idle(self._weights_changed))
            self.class_share_labels[name] = ttk.Label(self.class_frame, width=5, anchor="e")
            self.class_share_labels[name].grid(row=r, column=2, sticky="e")
            var.trace_add("write", lambda *a: self._update_class_shares())
        self._update_class_shares()
        tooltips.attach_all(self.class_frame, {})
        for w in self.class_frame.winfo_children():
            if isinstance(w, tk.Scale):
                tooltips.add(w, tooltips.CLASS_SLIDER)

    def _update_class_shares(self):
        total = sum(v.get() for v in self.class_vars.values())
        for name, lab in self.class_share_labels.items():
            lab.configure(text=f"{100 * self.class_vars[name].get() / total:.0f}%" if total else "–")

    @staticmethod
    def _car_label(m, k):
        c = m.cars[k]
        who = full_name(c["name"])
        if c["team"] and full_name(c["team"]).lower() != who.lower():  # solo races: team = username
            who = f"{c['team']} ({who})"
        return f"#{c['number']}  {who}" + (f"  [{c['class_name']}]" if m.multiclass else "")

    def _me_picked(self, _evt=None):
        p = self.project
        if not p or not p.model or self.me_combo.current() < 0 or (self.worker and self.worker.is_alive()):
            return
        p.set_my_car(p.model.cars[self._me_cars[self.me_combo.current()]]["number"])
        self._weights_changed()

    def _find_me(self):
        """Use the iRacing login, unless the name already picked is in this race."""
        ids = {int(d.get("UserID", 0) or 0) for d in self.ira.drivers()}
        if self.cfg.get("my_user_id") not in ids:
            uid = self.ira.my_user_id()
            if uid:
                self.cfg["my_user_id"] = uid

    def _reset_weights(self):
        for cat, _ in WEIGHT_LABELS:
            self.vars["weight_" + cat].set(config.DEFAULTS["weight_" + cat])
        self.vars["multi_crash_share"].set(config.DEFAULTS["multi_crash_share"])
        self._weights_changed()

    def _weights_changed(self):
        """Show the effect straight away, unless that would drop recordings already made."""
        if self.worker and self.worker.is_alive():
            return
        self._collect()
        p = self.project
        if not p or not p.data or p.plan_is_current():
            return
        if p.has_recordings():
            self.summary.configure(text="Settings changed. Click Plan video to use them "
                                        "(the new moments will need recording).")
            return
        p.make_plan()
        self._refresh_tree()

    def _set_accent(self, color):
        self.cfg["accent_color"] = color
        self.accent_btn.configure(bg=color, activebackground=color)

    def _pick_accent(self):
        c = colorchooser.askcolor(self.cfg.get("accent_color", "#E10600"), parent=self)[1]
        if c:
            self._set_accent(c.upper())

    def _browse(self):
        d = filedialog.askdirectory(initialdir=self.vars["output_dir"].get() or None, parent=self)
        if d:
            self.vars["output_dir"].set(os.path.normpath(d))

    def _load_lists(self, from_project=True):
        drivers, groups = [], []
        if from_project and self.project and self.project.data:
            data = self.project.data
            drivers = [c["name"] for c in data["cars"]] + [s[1] for st in (data.get("drivers") or {}).values()
                                                           for s in st if s[1]]
            groups = [g[1] for g in self.project.data.get("camera_groups", [])]
        elif self.ira.connect():
            drivers = [str(d.get("UserName", "")) for d in self.ira.drivers()]
            groups = [g[1] for g in self.ira.camera_groups()]
        if not drivers and not groups:
            if from_project:
                return self._load_lists(from_project=False)
            messagebox.showinfo("Replay Highlights", "Open the replay in iRacing first.", parent=self)
            return
        self._driver_names = sorted(set(drivers), key=str.lower)
        self.drivers_list.delete(0, "end")
        chosen = {n.lower() for n in self.cfg.get("focus_drivers", [])}
        for i, n in enumerate(self._driver_names):
            self.drivers_list.insert("end", full_name(n))
            if n.lower() in chosen:
                self.drivers_list.selection_set(i)
        self.cams_list.delete(0, "end")
        enabled = {n.lower() for n in (self.cfg.get("camera_groups") or planner.DEFAULT_CAMERAS)}
        for i, g in enumerate(groups):
            self.cams_list.insert("end", g)
            if g.lower() in enabled:
                self.cams_list.selection_set(i)

    _driver_names = []

    # ---- logging / thread plumbing ---------------------------------------------------
    def log(self, msg):
        self.q.put(("log", msg))

    def _write_log(self, msg):
        stamp = datetime.datetime.now().strftime("%H:%M:%S")
        line = f"{stamp}  {msg}\n"
        self.log_box.configure(state="normal")
        self.log_box.insert("end", line)
        self.log_box.see("end")
        self.log_box.configure(state="disabled")
        try:
            with open(LOG_FILE, "a", encoding="utf-8") as f:
                f.write(line)
        except OSError:
            pass

    def _drain(self):
        try:
            while True:
                kind, payload = self.q.get_nowait()
                if kind == "log":
                    self._write_log(payload)
                elif kind == "refresh":
                    self._refresh_tree()
                elif kind == "lists":
                    self._load_lists()
                elif kind == "done":
                    self._busy(False)
                    if payload:
                        self._write_log(payload)
                elif kind == "error":
                    self._busy(False)
                    self._write_log("ERROR: " + payload)
                    messagebox.showerror("Replay Highlights", payload, parent=self)
                elif kind == "cancelled":
                    self._busy(False)
                    self._write_log("Stopped.")
                elif kind == "update":
                    self._offer_update(*payload)
                elif kind == "update_ready":
                    self._finish_update(payload)
                elif kind == "update_failed":
                    self.update_btn.configure(state="normal", text="Check for updates")
                    self._write_log("Update failed: " + payload)
                    messagebox.showerror("Replay Highlights", "The update didn't download:\n\n" + payload +
                                         "\n\nYou can get it from the download page instead.", parent=self)
        except queue.Empty:
            pass
        self.after(100, self._drain)

    def _busy(self, busy):
        for b in self.step_buttons:
            b.configure(state="disabled" if busy else "normal")
        self.stop_btn.configure(state="normal" if busy else "disabled")

    def _cancelled(self):
        return self.cancel_evt.is_set()

    def _run(self, name, fn):
        if self.worker and self.worker.is_alive():
            messagebox.showinfo("Replay Highlights", "Still working on the last step. Click Stop first.", parent=self)
            return
        self._collect()
        self.cancel_evt.clear()
        self._busy(True)

        def wrap():
            try:
                msg = fn()
                self.q.put(("done", msg or f"{name} finished."))
            except Exception as e:
                if self.cancel_evt.is_set():
                    self.q.put(("cancelled", None))
                    return
                with open(LOG_FILE, "a", encoding="utf-8") as f:
                    f.write(traceback.format_exc())
                self.q.put(("error", f"{name}: {e}"))
        self.worker = threading.Thread(target=wrap, daemon=True)
        self.worker.start()

    def _stop(self):
        self.cancel_evt.set()
        self.log("Stopping…")

    # ---- status ------------------------------------------------------------------------
    def _poll_status(self):
        if not (self.worker and self.worker.is_alive()):
            if self.ira.connect():
                desc = self.ira.describe() or "connected"
                self.ir_status.configure(text=f"iRacing: ● {desc}", foreground="#1E8E3E")
                key = (desc, (self.ira.weekend() or {}).get("SubSessionID"))
                if key != self._loaded_for:
                    self._loaded_for = key
                    self._find_me()
                    self._try_reopen()
            else:
                self.ir_status.configure(text="iRacing: ○ not running / no replay", foreground="#B3261E")
        self.after(2500, self._poll_status)

    def _try_reopen(self):
        self._collect()
        try:
            p = find_existing(self.cfg, self.ira)
        except Exception:
            p = None
        if p and p.data:
            self.project = p
            if not p.data.get("my_car_number"):  # analysed before car numbers were saved
                p.set_my_car(self.ira.my_car_number())
            self._write_log(f"Found an earlier analysis of this replay in {p.folder}. Click Analyse to redo it.")
            self._load_lists()
            self._refresh_tree()
        else:
            self._load_lists(from_project=False)

    def _open_obs(self):
        try:
            result = open_obs()
        except OSError as e:
            result = None
            self._write_log(f"Couldn't start OBS: {e}")
        if result == "running":
            self._write_log("OBS is already open.")
            self._test_obs()
        elif result == "started":
            self._write_log("Starting OBS…")
            self.after(8000, self._test_obs)  # give it time to start its WebSocket server
        elif result == "missing":
            messagebox.showinfo("Replay Highlights", "Couldn't find OBS. Install it from obsproject.com.", parent=self)

    def _test_obs(self):
        self._collect()

        def go():
            try:
                obs = OBS(*config.obs_connection(self.cfg))
                if not (self.worker and self.worker.is_alive()):
                    obs.restore_sound(config.OBS_MUTES_FILE)  # left over from a crash
                v, d = obs.version(), obs.record_dir()
                obs.close()
                self.after(0, lambda: self.obs_status.configure(text=f"OBS: ● {v}", foreground="#1E8E3E"))
                self.log(f"OBS {v} connected. Recordings go to {d}")
            except Exception as e:
                msg = str(e)
                self.after(0, lambda: self.obs_status.configure(text="OBS: ○ not connected", foreground="#B3261E"))
                ws = config.obs_websocket_config()
                if (ws is None or not ws["enabled"]) and obs_exe() and not self._link_offered:
                    self._link_offered = True
                    self.after(0, self._offer_link_obs)
                elif not obs_running():
                    self.log("OBS isn't open. Click Open OBS.")
                else:
                    self.log(msg)
        threading.Thread(target=go, daemon=True).start()

    def _offer_link_obs(self):
        """Turn on OBS's WebSocket server so Replay Highlights can drive it."""
        running = obs_running()
        if not messagebox.askyesno(
                "Link OBS",
                "Replay Highlights needs to link to OBS so it can start and stop recordings.\n\n"
                "Link it now? This switches on OBS's WebSocket server (Tools → WebSocket Server Settings), "
                "protected by a password that Replay Highlights reads by itself. Your scenes and settings "
                "aren't changed." + ("\n\nOBS is open, so it will be closed and reopened. Stop any recording "
                                     "or stream first." if running else ""), parent=self):
            self.log("OBS not linked. Click Test OBS to be asked again.")
            self._link_offered = False
            return
        self.vars["obs_auto_password"].set(True)
        self._collect()

        def go():
            if running:
                self.log("Closing OBS…")
                if not close_obs():
                    self.log("OBS didn't close (it may be asking a question). Close OBS, then click Test OBS.")
                    self._link_offered = False
                    return
            try:
                config.enable_obs_websocket()
            except OSError as e:
                self.log(f"Couldn't change OBS's settings: {e}")
                return
            self.log("OBS's WebSocket server is on. Starting OBS…")
            open_obs()
            self.after(9000, self._test_obs)
        threading.Thread(target=go, daemon=True).start()

    # ---- moments table ---------------------------------------------------------------
    def _refresh_tree(self):
        self.tree.delete(*self.tree.get_children())
        self._build_class_sliders()
        p = self.project
        if not p or not p.events:
            return
        planned = set()
        if p.plan:
            for seg in p.plan["segments"] + p.plan["clips"]:
                planned.update(seg["events"])
        for e in p.events:
            tags = []
            if e.get("excluded"):
                use = "✗"
                tags.append("off")
            elif e["id"] in planned:
                use = "★"
                tags.append("in")
            else:
                use = ""
            if e["type"] in planner.RUNNING + ("finisher",) and not use:
                continue  # only list plain car shots that are actually used
            lap = p.model.leader_lap(e["t"])
            self.tree.insert("", "end", iid=str(e["id"]), tags=tags,
                             values=(use, _mmss(e["t"] - p.model.green), lap, TYPE_LABEL.get(e["type"], e["type"]),
                                     e["label"], f"{e['score']:.1f}"))
        n_ev = sum(1 for e in p.events if e["type"] not in planner.RUNNING + ("finisher",))
        if p.plan:
            mode = p.plan["mode"]
            if mode == "social":
                text = f"{len(p.plan['clips'])} clips planned from {n_ev} moments."
            elif mode == "full":
                full = p.plan["full"]
                text = f"Full race {_mmss(full['end'] - full['start'])}"
                if p.plan["segments"]:
                    text += f" + highlights {_mmss(planner.plan_duration(p.plan))} ({len(p.plan['segments'])} segments)"
            else:
                text = (f"Highlights planned: {_mmss(planner.plan_duration(p.plan))} in "
                        f"{len(p.plan['segments'])} segments, from {n_ev} moments found.")
            if p.plan["segments"] and all(i in {e["id"] for e in p.events} for s in p.plan["segments"] for i in s["events"]):
                mix = planner.screen_time(p.plan, p.events)
                text += "  " + ", ".join(f"{TYPE_LABEL[c]} {_mmss(s)}" for c, s in mix.items()) + "."
                if p.model.multiclass:
                    text += "  By class: " + ", ".join(
                        f"{c} {_mmss(s)}" for c, s in planner.class_time(p.plan, p.events, p.model).items()) + "."
            rec = [x for x in p.record_items() if x.get("recording")]
            if rec:
                text += f"   Recorded {len(rec)}/{len(p.record_items())}."
            self.summary.configure(text=text + "   ★ = in the video")
        else:
            self.summary.configure(text=f"{n_ev} moments found. Click Plan video.")

    def _toggle_event(self, _evt):
        sel = self.tree.focus()
        if not sel or not self.project or (self.worker and self.worker.is_alive()):
            return
        e = next((x for x in self.project.events if str(x["id"]) == sel), None)
        if not e or e["type"] in ("start", "finish"):
            return
        e["excluded"] = not e.get("excluded")
        self.project.save_events()
        if self.project.plan:
            self._collect()
            had_recordings = any(x.get("recording") for x in self.project.record_items())
            self.project.make_plan()
            if had_recordings:
                self._write_log("Plan changed, so the moments will be recorded again.")
        self._refresh_tree()

    # ---- steps -----------------------------------------------------------------------
    def _need_project(self):
        if not self.project or not self.project.data:
            raise RuntimeError("Analyse the replay first.")
        if missing_start(self.project.data):
            raise RuntimeError(BROKEN)

    def _step_analyse(self):
        self.log("Analysing… keep iRacing open and don't touch the replay controls.")
        p = analyse_replay(self.cfg, self.ira, self.log, self._cancelled)
        self.project = p
        self.q.put(("lists", None))
        self.q.put(("refresh", None))
        return f"Analysis saved to {p.folder}"

    def _step_plan(self):
        self._need_project()
        self.project.cfg = self.cfg
        self.project.refresh_model()
        plan = self.project.make_plan()
        self.q.put(("refresh", None))
        if plan["mode"] in ("short", "extended") or (plan["mode"] == "full" and plan["segments"]):
            return f"Planned {len(plan['segments'])} highlight segments ({_mmss(planner.plan_duration(plan))})."
        if plan["mode"] == "social":
            return f"Planned {len(plan['clips'])} clips."
        return "Planned the full race."

    def _step_record(self):
        self._need_project()
        if not self.project.plan_is_current():
            self.log(self._step_plan())
        self.ira.require()
        obs = OBS(*config.obs_connection(self.cfg))
        try:
            if self.cfg.get("obs_solo_iracing", True):
                obs.solo_iracing(config.OBS_MUTES_FILE, self.log)
            self.log("Recording. Leave iRacing in front and don't touch the mouse or keyboard until it's done.")
            self.project.record(self.ira, obs, self.log, self._cancelled)
        finally:
            obs.restore_sound(config.OBS_MUTES_FILE)
            obs.close()
            self.q.put(("refresh", None))
        return "Recording finished."

    def _step_render(self):
        self._need_project()
        outs = self.project.render_all(self.log, self._cancelled)
        for o in outs:
            self.log(f"✔ {o}")
        if outs:
            try:
                os.startfile(self.project.folder)
            except OSError:
                pass
        return "Video ready!" if outs else "Nothing to make."

    def _analyse(self):
        self._run("Analyse", self._step_analyse)

    def _plan(self):
        self._run("Plan", self._step_plan)

    def _record(self):
        self._run("Record", self._step_record)

    def _render(self):
        self._run("Make video", self._step_render)

    def _everything(self):
        def go():
            if not self.project or not self.project.data or missing_start(self.project.data):
                self._step_analyse()
            if not self.project.plan_is_current():
                self.log(self._step_plan())
            self._step_record()
            return self._step_render()
        self._run("Do everything", go)

    def _open_folder(self):
        folder = self.project.folder if self.project else self.vars["output_dir"].get()
        os.makedirs(folder, exist_ok=True)
        os.startfile(folder)

    def _on_close(self):
        if self.worker and self.worker.is_alive():
            if not messagebox.askyesno("Replay Highlights", "A step is still running. Stop it and quit?", parent=self):
                return
            self.cancel_evt.set()
        try:
            self._collect()
        except Exception:
            pass
        self.destroy()


def _install_ffmpeg():
    """FFmpeg does the video editing. Offer to install it with Windows' own installer (winget)."""
    import shutil
    import subprocess
    root = tk.Tk()
    root.withdraw()
    if not shutil.which("winget"):
        messagebox.showerror("Replay Highlights", "Replay Highlights needs FFmpeg to edit the videos.\n\n"
                             "Install it from https://www.gyan.dev/ffmpeg/builds/ (release essentials), "
                             "then start Replay Highlights again.", parent=root)
        root.destroy()
        return False
    if not messagebox.askyesno("Replay Highlights", "Replay Highlights needs FFmpeg (free) to edit the videos, and it "
                               "isn't installed yet.\n\nInstall it now? A window opens while Windows' installer "
                               "(winget) downloads it, about 1 minute.", parent=root):
        root.destroy()
        return False
    subprocess.run(["winget", "install", "-e", "--id", "Gyan.FFmpeg", "--accept-source-agreements",
                    "--accept-package-agreements"], creationflags=subprocess.CREATE_NEW_CONSOLE)
    try:
        render.ffmpeg()
        ok = True
    except render.RenderError:
        messagebox.showerror("Replay Highlights", "FFmpeg still can't be found. Restart your PC and start Replay "
                             "Highlights again, or install it from https://www.gyan.dev/ffmpeg/builds/.", parent=root)
        ok = False
    root.destroy()
    return ok


def main():
    try:
        render.ffmpeg()
    except render.RenderError:
        if not _install_ffmpeg():
            return
    App().mainloop()
