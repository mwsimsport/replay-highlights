"""The replay clock can still show the old time just after jumping to the start. The analysis must recover."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from director import analyse  # noqa: E402


class FakeReplay:
    """A 1300 s race whose first reading has a stale clock (seen live: 1091.9 s with a pre-race state)."""

    def __init__(self, stale):
        self.t, self.stale, self.first = 0.0, stale, True

    def require(self): pass
    def race_session(self): return {"SessionNum": 2, "SessionLaps": "unlimited"}
    def drivers(self): return [{"CarIdx": 0, "CarNumber": "87", "UserName": "A Driver", "UserID": 1}]
    def weekend(self): return {}
    def seek(self, *a): pass
    def play(self, *a): pass
    def pause(self): pass
    def my_user_id(self): return 0
    def my_car_number(self): return ""
    def camera_groups(self): return []

    def snapshot(self, names=None):
        t = self.t
        self.t += 1.0
        if self.first and self.stale:
            self.first = False
            t = self.stale
        state = 5 if 1200 < t and not t == self.stale else 4 if self.t > 160 else 1
        return {"SessionNum": 2, "SessionTime": t, "SessionState": state, "ReplayFrameNumEnd": 1300 - self.t,
                "CarIdxLap": [int(t // 100)], "CarIdxLapDistPct": [t % 100 / 100], "CarIdxOnPitRoad": [False],
                "CarIdxTrackSurface": [3]}


analyse.scan_incidents = lambda *a: []
analyse.time.sleep = lambda s: None
for stale in (None, 1091.943):
    d = analyse.analyse(FakeReplay(stale), lambda m: None, lambda: False)
    times = [s["t"] for s in d["samples"]]
    print("stale", stale, "first", times[:2], "green", d["green_time"], "flag", d["checkered_time"], "n", len(times))
    assert times[0] < 5 and times == sorted(times) and 155 < d["green_time"] < 165 and not analyse.missing_start(d)
print("OK")
