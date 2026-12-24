"""Analysis pass: scan incidents, then fast-forward the race and sample every car's position."""
import datetime
import time

from . import iracing as irc


def _car_list(ira):
    cars = []
    for d in ira.drivers():
        try:
            idx = int(d["CarIdx"])
        except (KeyError, TypeError, ValueError):
            continue
        cars.append({
            "idx": idx,
            "number": str(d.get("CarNumber", idx)),
            "name": str(d.get("UserName", "")).strip(),
            "team": str(d.get("TeamName", "")).strip(),
            "car": str(d.get("CarScreenNameShort") or d.get("CarScreenName") or ""),
            "class_id": int(d.get("CarClassID", 0) or 0),
            "class_name": str(d.get("CarClassShortName") or d.get("CarScreenNameShort") or ""),
            "class_color": int(d.get("CarClassColor", 0xFFFFFF) or 0xFFFFFF),
            "est_lap": float(d.get("CarClassEstLapTime", 0) or 0),
            "user_id": int(d.get("UserID", 0) or 0),
        })
    return cars


class DriverLog:
    """Who is driving each car over the race. In team races iRacing updates the listed driver as the
    replay plays, so we re-read the driver list while fast-forwarding and note every change."""

    def __init__(self, cars, by_idx):
        self.by_idx = by_idx
        self.stints = {k: [] for k in range(len(cars))}

    def read(self, ira, t, samples):
        changes = 0
        for d in ira.drivers():
            try:
                k = self.by_idx.get(int(d["CarIdx"]))
            except (KeyError, TypeError, ValueError):
                continue
            if k is None:
                continue
            name, uid = str(d.get("UserName", "")).strip(), int(d.get("UserID", 0) or 0)
            st = self.stints[k]
            if st and st[-1][1] == name and st[-1][2] == uid:
                continue
            when = self._pit_start(k, t, samples) if st else 0.0
            st.append([round(when, 2), name, uid])
            changes += 1 if len(st) > 1 else 0
        return changes

    @staticmethod
    def _pit_start(k, t, samples, look_back=180.0):
        """Driver swaps happen in the pits: date the change to when the car entered pit road."""
        i = len(samples) - 1
        while i >= 0 and samples[i]["t"] > t - look_back and not samples[i]["pit"][k]:
            i -= 1
        if i < 0 or samples[i]["t"] <= t - look_back:
            return t
        while i > 0 and samples[i - 1]["pit"][k] and samples[i - 1]["t"] > t - look_back:
            i -= 1
        return samples[i]["t"]

    def rewind(self):
        """Forget everything but the first driver of each car."""
        self.stints = {k: st[:1] for k, st in self.stints.items()}

    def data(self):
        return {str(k): st for k, st in self.stints.items() if st}


def missing_start(data):
    """True if the positions begin long after the green flag, so the analysis has to be done again."""
    green, samples = data.get("green_time"), data.get("samples") or []
    return bool(samples) and green is not None and samples[0]["t"] > green + 30


def _laps_total(race):
    try:
        return int(str(race.get("SessionLaps", "")).strip())
    except ValueError:
        return None


def scan_incidents(ira, session_num, log, cancel, max_incidents=400):
    """Use iRacing's own 'next incident' replay search to list incident times."""
    log("Scanning the replay for incidents…")
    ira.seek(session_num, 0)
    incidents = []
    prev_t = -1.0
    for _ in range(max_incidents):
        if cancel():
            break
        ira.next_incident()
        time.sleep(0.2)
        ira.wait_settle(timeout=4, quiet=0.35)
        snap = ira.snapshot(["SessionNum", "SessionTime", "CamCarIdx"])
        if snap["SessionNum"] != session_num:
            break
        t = snap["SessionTime"] or 0.0
        if t <= prev_t + 0.05:
            break
        prev_t = t
        incidents.append({"t": round(t, 2), "car_idx": int(snap["CamCarIdx"] if snap["CamCarIdx"] is not None else -1)})
    log(f"Found {len(incidents)} incident markers.")
    return incidents


def analyse(ira, log, cancel, progress=None, speed=16, sample_step=0.5):
    ira.require()
    race = ira.race_session()
    if not race:
        raise irc.IRacingError("This replay has no race session.")
    session_num = int(race["SessionNum"])
    cars = _car_list(ira)
    if not cars:
        raise irc.IRacingError("No drivers found in the replay.")
    by_idx = {c["idx"]: k for k, c in enumerate(cars)}
    weekend = ira.weekend()
    laps_total = _laps_total(race)
    log(f"Race session {session_num}: {len(cars)} cars, {laps_total or 'timed'} laps.")

    incidents = scan_incidents(ira, session_num, log, cancel)
    if cancel():
        raise irc.IRacingError("Cancelled.")

    log(f"Fast-forwarding the race at {speed}x to read positions…")
    ira.seek(session_num, 0)
    drivers = DriverLog(cars, by_idx)
    drivers.read(ira, 0.0, [])
    last_drivers = time.time()
    swaps = 0
    ira.play(speed)

    samples = []
    green = checkered = None
    last_t = -10.0
    est_lap = max([c["est_lap"] for c in cars] + [90.0])
    finished = set()
    prev_laps = None
    started = time.time()
    stall_t, stall_wall = None, time.time()

    try:
        while not cancel():
            snap = ira.snapshot()
            if snap["SessionNum"] is None:
                time.sleep(0.05)
                continue
            if snap["SessionNum"] != session_num:
                log("Reached the end of the race session.")
                break
            t = float(snap["SessionTime"] or 0.0)
            state = int(snap["SessionState"] or 0)

            if t < last_t - 2:
                # The clock was still showing the time from before the jump to the start. Without this reset,
                # nothing would be read until the race got back to that time.
                samples.clear()
                finished.clear()
                drivers.rewind()
                green = checkered = prev_laps = None
                last_t, swaps = -10.0, 0

            if stall_t is None or abs(t - stall_t) > 0.01:
                stall_t, stall_wall = t, time.time()
            elif time.time() - stall_wall > 8:
                log("Replay stopped advancing; assuming end of replay.")
                break

            if green is None and state >= irc.STATE_RACING:
                green = t
                log(f"Green flag at {t:.0f}s.")
            if checkered is None and state >= irc.STATE_CHECKERED:
                checkered = t
                log(f"Chequered flag at {t:.0f}s.")

            laps_all = snap["CarIdxLap"] or []
            if t - last_t >= sample_step:
                last_t = t
                pct_all = snap["CarIdxLapDistPct"] or []
                pit_all = snap["CarIdxOnPitRoad"] or []
                surf_all = snap["CarIdxTrackSurface"] or []
                samples.append({
                    "t": round(t, 3),
                    "state": state,
                    "lap": [int(laps_all[c["idx"]]) if c["idx"] < len(laps_all) else -1 for c in cars],
                    "pct": [round(float(pct_all[c["idx"]]), 5) if c["idx"] < len(pct_all) else -1.0 for c in cars],
                    "pit": [1 if c["idx"] < len(pit_all) and pit_all[c["idx"]] else 0 for c in cars],
                    "surf": [int(surf_all[c["idx"]]) if c["idx"] < len(surf_all) else -1 for c in cars],
                })
                if progress and race.get("SessionTime") and len(samples) % 40 == 0:
                    progress(t)

            if time.time() - last_drivers >= 1.0:
                last_drivers = time.time()
                swaps += drivers.read(ira, t, samples)

            # Track who has taken the flag so we can stop once the field is home.
            if checkered is not None and prev_laps is not None:
                for k, c in enumerate(cars):
                    i = c["idx"]
                    if i < len(laps_all) and prev_laps[k] >= 0 and laps_all[i] > prev_laps[k]:
                        finished.add(k)
            prev_laps = [int(laps_all[c["idx"]]) if c["idx"] < len(laps_all) else -1 for c in cars]

            if checkered is not None:
                running = {k for k in range(len(cars)) if samples and samples[-1]["surf"][k] >= 0}
                if t - checkered > est_lap * 1.25 + 20 or (running and running <= finished and t - checkered > 15):
                    log("Field has finished.")
                    break
            end_frames = snap["ReplayFrameNumEnd"]
            if end_frames is not None and end_frames <= 1:
                log("Reached the end of the replay.")
                break
            time.sleep(1 / 60)
    finally:
        ira.pause()

    if cancel():
        raise irc.IRacingError("Cancelled.")
    if len(samples) < 20:
        raise irc.IRacingError("Didn't get enough data from the replay. Is the replay loaded and playable?")
    if missing_start({"green_time": green, "samples": samples}):
        raise irc.IRacingError("The start of the race wasn't read properly. Click Analyse replay again.")

    # Results are only complete once the replay has reached the end.
    race_now = ira.race_session() or race
    results = []
    for r in race_now.get("ResultsPositions") or []:
        try:
            results.append({
                "pos": int(r.get("Position", 0)),
                "class_pos": int(r.get("ClassPosition", 0)) + 1,
                "car_idx": int(r.get("CarIdx", -1)),
                "laps": int(r.get("LapsComplete", 0) or 0),
                "fastest": float(r.get("FastestTime", -1) or -1),
                "reason_out": str(r.get("ReasonOutStr", "Running")),
            })
        except (TypeError, ValueError):
            continue

    opts = weekend.get("WeekendOptions", {}) or {}
    date = str(opts.get("Date") or datetime.date.today().isoformat())

    data = {
        "version": 1,
        "track": weekend.get("TrackDisplayName", "Unknown track"),
        "track_config": weekend.get("TrackConfigName", ""),
        "subsession_id": int(weekend.get("SubSessionID", 0) or 0),
        "date": date,
        "session_num": session_num,
        "laps_total": laps_total,
        "green_time": green,
        "checkered_time": checkered,
        "cars": cars,
        "drivers": drivers.data(),
        "my_user_id": ira.my_user_id(),
        "my_car_number": ira.my_car_number(),
        "car_index": {str(k): v for k, v in by_idx.items()},
        "camera_groups": ira.camera_groups(),
        "incidents": incidents,
        "results": results,
        "samples": samples,
        "analysed_in": round(time.time() - started, 1),
    }
    if swaps:
        log(f"Driver changes: {swaps}. Overlays show whoever was driving at the time.")
    log(f"Analysis done: {len(samples)} samples, {len(incidents)} incidents.")
    return data
