"""Record planned segments from the iRacing replay with OBS."""
import time

from . import render
from .iracing import IRacingError


def _apply_shot(ira, model, shot):
    car = model.cars[shot["car"]]
    ira.camera(car["number"], shot["group"])


def record_segment(ira, obs, model, seg, session_num, log, cancel, preroll=3.0, label=""):
    """Plays seg['start']..seg['end'] at 1x while OBS records. Fills seg['recording'] and seg['rec_t0']."""
    shots = sorted(seg.get("shots") or [], key=lambda s: s["t"])
    ira.pause()
    ira.seek(session_num, seg["start"] - preroll)
    if shots:
        _apply_shot(ira, model, shots[0])
    ira.hide_ui(True)
    time.sleep(0.3)
    ira.play(1)

    # Let the replay run up to just before the segment so iRacing has streamed the scene.
    deadline = time.time() + preroll + 15
    while ira.session_time() < seg["start"] - 0.6:
        if cancel():
            ira.pause()
            raise IRacingError("Cancelled.")
        if time.time() > deadline:
            log("  replay was slow to reach the start point; recording anyway")
            break
        time.sleep(0.02)

    obs.start()
    rec_t0 = ira.session_time()
    applied = 1 if shots else 0
    duration = seg["end"] - seg["start"]
    stall_t, stall_wall = rec_t0, time.time()
    last_note = time.time()
    try:
        while True:
            if cancel():
                raise IRacingError("Cancelled.")
            t = ira.session_time()
            while applied < len(shots) and shots[applied]["t"] <= t:
                _apply_shot(ira, model, shots[applied])
                applied += 1
            if t >= seg["end"] + 0.5:
                break
            if abs(t - stall_t) > 0.01:
                stall_t, stall_wall = t, time.time()
            elif time.time() - stall_wall > 6:
                log("  replay stopped advancing; ending this recording early")
                break
            if duration > 120 and time.time() - last_note > 60:
                done = max(0.0, t - seg["start"])
                log(f"  {label} recording… {done / 60:.0f} of {duration / 60:.0f} min")
                last_note = time.time()
            time.sleep(0.02)
    finally:
        path = obs.stop()
        ira.pause()
    seg["recording"] = path
    seg["rec_t0"] = rec_t0
    peak = render.peak_volume(path) if path else None
    if peak is None or peak < -60:
        log("  WARNING: this recording has no sound. Check iRacing's audio source in OBS.")
    return path


def record_all(ira, obs, model, items, session_num, log, cancel, on_saved=None):
    ira.require()
    ira.focus_window()
    time.sleep(0.5)
    try:
        for n, seg in enumerate(items, 1):
            if seg.get("recording") and seg.get("rec_t0") is not None:
                log(f"Segment {n}/{len(items)} already recorded, skipping.")
                continue
            length = seg["end"] - seg["start"]
            log(f"Recording segment {n}/{len(items)} ({length:.0f}s at {seg['start'] / 60:.1f} min)…")
            path = record_segment(ira, obs, model, seg, session_num, log, cancel, label=f"segment {n}")
            log(f"  saved {path}")
            if on_saved:
                on_saved()
    finally:
        try:
            ira.hide_ui(False)
        except Exception:
            pass
