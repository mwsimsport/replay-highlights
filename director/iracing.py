"""Thin, thread-safe wrapper around pyirsdk for reading replay data and driving the replay."""
import ctypes
import threading
import time

import irsdk

STATE_RACING = 4
STATE_CHECKERED = 5
STATE_COOLDOWN = 6

SURF_NOT_IN_WORLD = -1
SURF_OFF_TRACK = 0
SURF_PIT_STALL = 1
SURF_APPROACHING_PITS = 2
SURF_ON_TRACK = 3

SAMPLE_VARS = [
    "SessionTime", "SessionNum", "SessionState", "ReplayFrameNum", "ReplayFrameNumEnd",
    "CarIdxLap", "CarIdxLapDistPct", "CarIdxOnPitRoad", "CarIdxTrackSurface",
]


class IRacingError(RuntimeError):
    pass


class IRacing:
    def __init__(self):
        self.ir = irsdk.IRSDK()
        self.lock = threading.RLock()

    # ---- connection -------------------------------------------------------------
    def connect(self):
        with self.lock:
            if self.ir.is_initialized and self.ir.is_connected:
                return True
            if self.ir.is_initialized:
                self.ir.shutdown()
            try:
                ok = self.ir.startup()
            except Exception:
                ok = False
            return bool(ok and self.ir.is_connected)

    def is_connected(self):
        with self.lock:
            return bool(self.ir.is_initialized and self.ir.is_connected)

    def require(self):
        if not self.connect():
            raise IRacingError("iRacing isn't running, or no replay is loaded. Open the race replay in iRacing first.")

    def get(self, name, default=None):
        with self.lock:
            try:
                value = self.ir[name]
            except Exception:
                return default
            return default if value is None else value

    def snapshot(self, names=SAMPLE_VARS):
        with self.lock:
            self.ir.freeze_var_buffer_latest()
            try:
                out = {}
                for n in names:
                    try:
                        out[n] = self.ir[n]
                    except Exception:
                        out[n] = None
                return out
            finally:
                self.ir.unfreeze_var_buffer_latest()

    def session_time(self):
        return self.get("SessionTime", 0.0)

    # ---- session info -----------------------------------------------------------
    def weekend(self):
        return self.get("WeekendInfo", {}) or {}

    def sessions(self):
        return (self.get("SessionInfo", {}) or {}).get("Sessions", []) or []

    def race_session(self):
        races = [s for s in self.sessions() if "race" in str(s.get("SessionType", "")).lower()]
        return races[-1] if races else None

    def drivers(self):
        out = []
        for d in (self.get("DriverInfo", {}) or {}).get("Drivers", []) or []:
            if d.get("CarIsPaceCar") or d.get("IsSpectator"):
                continue
            if not str(d.get("UserName", "")).strip() or str(d.get("UserName")).lower() == "pace car":
                continue
            out.append(d)
        return out

    def my_user_id(self):
        """iRacing customer id of whoever is logged in, if they (or their team car) are in this race; else 0."""
        info = self.get("DriverInfo", {}) or {}
        drivers = self.drivers()
        uid = int(info.get("DriverUserID", 0) or 0)
        if uid and any(int(d.get("UserID", 0) or 0) == uid for d in drivers):
            return uid
        return 0

    def my_car_number(self):
        """Number of the logged-in user's car in this race (also when a teammate is listed as its driver), or ''."""
        info = self.get("DriverInfo", {}) or {}
        if not (self.my_user_id() or self.weekend().get("TeamRacing")):
            return ""
        for d in self.drivers():
            if d.get("CarIdx") == info.get("DriverCarIdx"):
                return str(d.get("CarNumber", ""))
        return ""

    def camera_groups(self):
        groups = (self.get("CameraInfo", {}) or {}).get("Groups", []) or []
        return [(int(g["GroupNum"]), str(g.get("GroupName", ""))) for g in groups if "GroupNum" in g]

    def describe(self):
        """Short text describing the loaded replay, or None."""
        if not self.is_connected():
            return None
        w = self.weekend()
        track = w.get("TrackDisplayName", "Unknown track")
        cfg = w.get("TrackConfigName")
        if cfg:
            track = f"{track} – {cfg}"
        race = self.race_session()
        return f"{track}" + ("" if race else " (no race session found)")

    def is_replay(self):
        return bool(self.get("IsReplayPlaying", False)) or self.weekend().get("SimMode") == "replay"

    # ---- replay control ---------------------------------------------------------
    def pause(self):
        with self.lock:
            self.ir.replay_set_play_speed(0, False)

    def play(self, speed=1):
        with self.lock:
            self.ir.replay_set_play_speed(int(speed), False)

    def wait_settle(self, timeout=6.0, quiet=0.4):
        """Wait until the replay frame stops changing (after a search/jump while paused)."""
        end = time.time() + timeout
        last = self.get("ReplayFrameNum")
        stable_since = time.time()
        while time.time() < end:
            time.sleep(0.05)
            cur = self.get("ReplayFrameNum")
            if cur != last:
                last, stable_since = cur, time.time()
            elif time.time() - stable_since >= quiet:
                return True
        return False

    def seek(self, session_num, t, timeout=20.0):
        """Jump the replay to a session time (seconds). Leaves it paused."""
        with self.lock:
            self.ir.replay_set_play_speed(0, False)
            self.ir.replay_search_session_time(int(session_num), int(max(0.0, t) * 1000))
        end = time.time() + timeout
        while time.time() < end:
            time.sleep(0.1)
            snap = self.snapshot(["SessionNum", "SessionTime"])
            if snap["SessionNum"] == session_num and snap["SessionTime"] is not None and abs(snap["SessionTime"] - t) < 1.5:
                self.wait_settle(timeout=3)
                return True
        self.wait_settle(timeout=3)
        return False

    def search(self, mode):
        with self.lock:
            self.ir.replay_search(mode)

    def next_incident(self):
        self.search(irsdk.RpySrchMode.next_incident)

    def camera(self, car_number, group_num):
        with self.lock:
            self.ir.cam_switch_num(str(car_number), int(group_num), 0)

    def hide_ui(self, hide=True):
        with self.lock:
            state = int(self.get("CamCameraState", 0) or 0)
            state &= ~(irsdk.CameraState.is_session_screen | irsdk.CameraState.is_scenic_active)
            if hide:
                state |= irsdk.CameraState.ui_hidden
            else:
                state &= ~irsdk.CameraState.ui_hidden
            self.ir.cam_set_state(state)

    def focus_window(self):
        """Bring the iRacing sim window to the front (best effort)."""
        try:
            user32 = ctypes.windll.user32
            hwnd = user32.FindWindowW("SimWinClass", None)
            if hwnd:
                user32.ShowWindow(hwnd, 9)  # SW_RESTORE
                user32.SetForegroundWindow(hwnd)
                return True
        except Exception:
            pass
        return False
