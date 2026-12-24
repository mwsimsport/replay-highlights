"""Ties analysis, planning, recording and rendering together for one replay."""
import datetime
import json
import os
import re

from . import analyse as analyse_mod
from . import overlays, planner, render
from .capture import record_all, record_segment
from .model import RaceModel


BROKEN = ("The saved analysis of this race is missing its start, so the video can't be made from it. "
          "Click Analyse replay again, then Plan, Record and Make video.")


def _safe(name):
    return re.sub(r'[<>:"/\\|?*]+', "", name).strip() or "Race"


def _unused(path):
    """Don't overwrite an earlier video: 'X.mp4' -> 'X (v2).mp4'."""
    base, ext = os.path.splitext(path)
    n = 2
    while os.path.exists(path):
        path = f"{base} (v{n}){ext}"
        n += 1
    return path


def _event_key(e):
    return (e["type"], round(e["t"], 1), e.get("focus"))


def _dump(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def _load(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


class Project:
    """One replay's working folder: analysis data, plan, recordings, outputs."""

    def __init__(self, cfg, folder):
        self.cfg = cfg
        self.folder = folder
        self.work = os.path.join(folder, "work")
        os.makedirs(self.work, exist_ok=True)
        self.data = None
        self.model = None
        self.events = []
        self.plan = None

    # ---- locations -------------------------------------------------------------
    @staticmethod
    def folder_for(cfg, track, date, subsession):
        name = _safe(f"{date} {track}" + (f" {subsession}" if subsession else ""))
        return os.path.join(cfg["output_dir"], name)

    @property
    def data_path(self):
        return os.path.join(self.work, "race_data.json")

    @property
    def plan_path(self):
        return os.path.join(self.work, "plan.json")

    @property
    def events_path(self):
        return os.path.join(self.work, "events.json")

    # ---- load/save ---------------------------------------------------------------
    @classmethod
    def open_existing(cls, cfg, folder):
        p = cls(cfg, folder)
        if os.path.exists(p.data_path):
            excluded = set()
            if os.path.exists(p.events_path):
                excluded = {_event_key(e) for e in _load(p.events_path) if e.get("excluded")}
            p.set_data(_load(p.data_path), excluded)
            if os.path.exists(p.plan_path):
                p.plan = _load(p.plan_path)
        return p

    def set_data(self, data, excluded=None):
        if excluded is None:
            excluded = {_event_key(e) for e in self.events if e.get("excluded")}
        self.data = data
        self.model = RaceModel(data, self.cfg.get("focus_drivers", []), float(self.cfg.get("battle_gap", 1.0)),
                               self.cfg.get("my_user_id", 0))
        self.events = self.model.all_events()
        for e in self.events:
            if _event_key(e) in excluded:
                e["excluded"] = True

    def set_my_car(self, number):
        """Remember which car is the user's in this race."""
        if number and number != self.data.get("my_car_number"):
            self.data["my_car_number"] = number
            self.save_data()
        self.model.set_me(self.cfg.get("my_user_id", 0))

    def refresh_model(self):
        """Rebuild moments after settings (focus drivers, battle gap) change."""
        self.set_data(self.data)

    def save_data(self):
        _dump(self.data_path, self.data)

    def save_events(self):
        _dump(self.events_path, self.events)

    def save_plan(self):
        _dump(self.plan_path, self.plan)

    def events_by_id(self):
        return {e["id"]: e for e in self.events}

    # ---- steps -------------------------------------------------------------------
    def make_plan(self):
        if analyse_mod.missing_start(self.data):
            raise RuntimeError(BROKEN)
        self.plan = planner.build_plan(self.model, self.events, self.cfg, self.data.get("camera_groups", []))
        self.save_plan()
        self.save_events()
        return self.plan

    def plan_is_current(self):
        """False if there's no plan, or settings that affect it have changed since."""
        return bool(self.plan) and self.plan.get("settings") == planner.plan_settings(self.cfg, self.model)

    def has_recordings(self):
        return bool(self.plan) and any(x.get("recording") for x in self.record_items())

    def record_items(self):
        if self.plan["mode"] == "full":
            return [self.plan["full"]]
        if self.plan["mode"] == "social":
            return self.plan["clips"]
        return self.plan["segments"]

    def record(self, ira, obs, log, cancel):
        items = self.record_items()
        if self.plan["mode"] == "full":
            full = self.plan["full"]
            if full.get("recording"):
                log("Full race already recorded.")
                return
            ira.require()
            ira.focus_window()
            log(f"Recording the full race ({(full['end'] - full['start']) / 60:.0f} min at normal speed)…")
            try:
                record_segment(ira, obs, self.model, full, self.data["session_num"], log, cancel, label="full race")
            finally:
                try:
                    ira.hide_ui(False)
                except Exception:
                    pass
            self.save_plan()
            log(f"  saved {full['recording']}")
            return
        record_all(ira, obs, self.model, items, self.data["session_num"], log, cancel, on_saved=self.save_plan)

    def reset_recordings(self):
        if not self.plan:
            return
        for item in self.plan["segments"] + self.plan["clips"] + ([self.plan["full"]] if self.plan.get("full") else []):
            item.pop("recording", None)
            item.pop("rec_t0", None)
        self.save_plan()

    # ---- rendering -----------------------------------------------------------------
    def _events_for(self, seg, only_listed=True):
        by_id = self.events_by_id()
        if only_listed:
            return [by_id[i] for i in seg["events"] if i in by_id and by_id[i]["type"] not in planner.RUNNING]
        return [e for e in self.events if seg["start"] - 5 <= e["t"] <= seg["end"] + 5]

    def _cards(self, heading, log):
        cfg = self.cfg
        params = self.plan.get("params") or planner.MODES["short"]
        files = {}
        if not cfg.get("overlay_cards", True):
            return files
        log("Making title and results cards…")
        overlays.build_intro_card(self.model, cfg, params["intro"], os.path.join(self.work, "intro.ass"), heading)
        files["intro"] = render.encode_card(cfg, "intro.ass", params["intro"], os.path.join(self.work, "intro.mp4"),
                                            self.work)
        outro = overlays.build_results_card(self.model, cfg, params["outro"], os.path.join(self.work, "results.ass"))
        files["outro"] = render.encode_card(cfg, "results.ass", outro,
                                            os.path.join(self.work, "results.mp4"), self.work)
        return files

    def _check_recording(self, item, what):
        path = item.get("recording")
        if not path or not os.path.exists(path):
            raise render.RenderError(f"The recording for {what} is missing ({path}). Record again first.")
        return path

    def render_highlights(self, log, cancel, from_full=False):
        segs = self.plan["segments"]
        if not segs:
            return None
        full = self.plan.get("full") if from_full else None
        parts = []
        clock = 0.0
        for n, seg in enumerate(segs, 1):
            if cancel():
                raise render.RenderError("Cancelled.")
            src_item = full or seg
            src = self._check_recording(src_item, f"segment {n}")
            ass_name = f"hl_{n:02d}.ass"
            shots = full["shots"] if full else seg["shots"]
            overlays.build_overlay(self.model, self.cfg, seg["start"], seg["end"], shots,
                                   self._events_for(seg), os.path.join(self.work, ass_name),
                                   board_clock=clock, replay=bool(seg.get("replay")))
            clock += seg["end"] - seg["start"]
            out = os.path.join(self.work, f"hl_{n:02d}.mp4")
            log(f"Editing highlight {n}/{len(segs)}…")
            render.encode_clip(self.cfg, src, seg["start"] - src_item["rec_t0"], seg["end"] - seg["start"],
                               ass_name, out, self.work, log=log, label=f"highlight {n}")
            parts.append(out)
        cards = self._cards("RACE HIGHLIGHTS", log)
        files = ([cards["intro"]] if "intro" in cards else []) + parts + ([cards["outro"]] if "outro" in cards else [])
        minutes = round(planner.plan_duration(self.plan) / 60)
        out = _unused(os.path.join(self.folder, f"Highlights ({minutes} min).mp4"))
        log("Joining highlights…")
        render.concat(files, out, self.work)
        return out

    def render_full(self, log, cancel):
        full = self.plan["full"]
        src = self._check_recording(full, "the full race")
        by_id = self.events_by_id()
        # Only caption moments the camera is actually showing.
        focus_at, _ = overlays.focus_timeline(full["shots"])
        events = [by_id[i] for i in full["events"] if i in by_id]
        events = [e for e in events if e["type"] in ("start", "finish") or focus_at(e["t"]) in e["cars"]]
        overlays.build_overlay(self.model, self.cfg, full["start"], full["end"], full["shots"], events,
                               os.path.join(self.work, "full.ass"))
        log("Editing the full race video (this takes a while)…")
        body = render.encode_clip(self.cfg, src, full["start"] - full["rec_t0"], full["end"] - full["start"],
                                  "full.ass", os.path.join(self.work, "full_body.mp4"), self.work, fade=0.5,
                                  log=log, label="full race")
        cards = self._cards("FULL RACE", log)
        files = ([cards["intro"]] if "intro" in cards else []) + [body] + ([cards["outro"]] if "outro" in cards else [])
        out = _unused(os.path.join(self.folder, "Full Race.mp4"))
        render.concat(files, out, self.work)
        return out

    def render_clips(self, log, cancel):
        outs = []
        clips = self.plan["clips"]
        for n, clip in enumerate(clips, 1):
            if cancel():
                raise render.RenderError("Cancelled.")
            src = self._check_recording(clip, f"clip {n}")
            events = self._events_for(clip)
            title = clip.get("title", "Clip")
            dur = clip["end"] - clip["start"]
            start = clip["start"] - clip["rec_t0"]
            if self.cfg.get("social_widescreen", True):
                ass_name = f"clip_{n:02d}.ass"
                overlays.build_overlay(self.model, self.cfg, clip["start"], clip["end"], clip["shots"], events,
                                       os.path.join(self.work, ass_name))
                out = _unused(os.path.join(self.folder, f"Clip {n} - {title}.mp4"))
                log(f"Editing clip {n}/{len(clips)} (widescreen)…")
                render.encode_clip(self.cfg, src, start, dur, ass_name, out, self.work)
                outs.append(out)
            if self.cfg.get("social_vertical", True):
                ass_name = f"clip_{n:02d}_v.ass"
                overlays.build_vertical_overlay(self.model, self.cfg, clip["start"], clip["end"], clip["shots"],
                                                events, os.path.join(self.work, ass_name))
                out = _unused(os.path.join(self.folder, f"Clip {n} - {title} (vertical).mp4"))
                log(f"Editing clip {n}/{len(clips)} (vertical)…")
                render.encode_clip(self.cfg, src, start, dur, ass_name, out, self.work, vertical=True)
                outs.append(out)
        return outs

    def _note_size(self, log):
        """Say when the recordings are smaller than the Output size, since they get stretched up."""
        items = self.plan["segments"] + self.plan["clips"] + ([self.plan["full"]] if self.plan.get("full") else [])
        rec = next((i["recording"] for i in items if i.get("recording") and os.path.exists(i["recording"])), None)
        w, h = render.frame(self.cfg)
        log(f"Output size: {w}x{h}.")
        if not rec:
            return
        try:
            info = render.probe(rec)
        except render.RenderError:
            return
        if info["height"] and info["height"] < h * 0.95:
            log(f"  Note: OBS recorded at {info['width']}x{info['height']}, so it's stretched up to {w}x{h} and "
                f"won't look sharper. Set OBS → Settings → Video → Output Resolution to {w}x{h} for the next race.")

    def render_all(self, log, cancel):
        if analyse_mod.missing_start(self.data):
            raise RuntimeError(BROKEN)
        mode = self.plan["mode"]
        self._note_size(log)
        outs = []
        if mode in ("short", "extended"):
            outs.append(self.render_highlights(log, cancel))
        elif mode == "social":
            outs += self.render_clips(log, cancel)
        elif mode == "full":
            outs.append(self.render_full(log, cancel))
            if self.plan["segments"]:
                outs.append(self.render_highlights(log, cancel, from_full=True))
        return [o for o in outs if o]


def analyse_replay(cfg, ira, log, cancel, progress=None):
    data = analyse_mod.analyse(ira, log, cancel, progress)
    folder = Project.folder_for(cfg, data["track"], data["date"], data["subsession_id"])
    p = Project(cfg, folder)
    p.set_data(data)
    p.save_data()
    p.save_events()
    return p


def find_existing(cfg, ira):
    """If this replay was analysed before, reopen that project."""
    w = ira.weekend()
    opts = w.get("WeekendOptions", {}) or {}
    date = str(opts.get("Date") or datetime.date.today().isoformat())
    folder = Project.folder_for(cfg, w.get("TrackDisplayName", "Unknown track"), date, int(w.get("SubSessionID", 0) or 0))
    if os.path.exists(os.path.join(folder, "work", "race_data.json")):
        return Project.open_existing(cfg, folder)
    return None
