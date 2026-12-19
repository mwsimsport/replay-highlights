"""Builds a fake analysed race (same shape as analyse.analyse output) for offline testing."""
import math
import random

NAMES = ["Max Hartley", "Luca Bianchi", "Sam O'Connor", "Jonas Weber", "Ethan Brooks", "Kenji Sato",
         "Mia Laurent", "Diego Ruiz", "Oliver Grant", "Noah Fischer", "Liam Novak", "Aiden Price2"]


def make_race(laps=8, lap_time=60.0, step=0.5, multiclass=False, seed=3):
    rng = random.Random(seed)
    n = len(NAMES)
    cars = []
    for k, name in enumerate(NAMES):
        cls = 1 if (not multiclass or k < 6) else 2
        cars.append({
            "idx": k + 1, "number": str([7, 12, 3, 44, 21, 9, 88, 5, 16, 27, 31, 63][k]), "name": name,
            "team": f"Team {name.split()[-1]}", "car": "Cadillac V-Series.R" if cls == 1 else "Porsche 911 GT3 R",
            "class_id": cls, "class_name": "GTP" if cls == 1 else "GT3",
            "class_color": 0xFFDA59 if cls == 1 else 0x33CEFF, "est_lap": lap_time if cls == 1 else lap_time * 1.1,
            "user_id": 1000 + k,
        })
    green = 30.0
    # Lap-time per car: car 2 (index 2) is fast and works through the field; car 1 slightly faster than car 0.
    pace = [lap_time * (1 + 0.004 * k) for k in range(n)]
    pace[2] = lap_time * 0.985
    pace[1] = lap_time * 0.998
    if multiclass:
        for k in range(6, n):
            pace[k] *= 1.1
    grid = [-0.012 * k for k in range(n)]
    pit_car, pit_lap, pit_loss = 4, 4, 25.0
    crash_car, crash_t, crash_loss = 6, green + lap_time * 5.3, 12.0

    def dist_at(k, t):
        if t < green:
            return grid[k] + (t - green) / (lap_time * 2.5)
        d = grid[k] + (t - green) / pace[k] + 0.0015 * math.sin(t / 7.0 + k)
        # pit stop: stop for pit_loss seconds when reaching pit_lap
        pit_t = green + (pit_lap - grid[pit_car]) * pace[pit_car]
        if k == pit_car and t > pit_t:
            d -= min(t - pit_t, pit_loss) / pace[k]
        if k == crash_car and t > crash_t:
            d -= min(t - crash_t, crash_loss) / pace[k]
        return d

    leader_finish = None
    samples = []
    t = 0.0
    finished = {}
    while True:
        row_lap, row_pct, row_pit, row_surf = [], [], [], []
        for k in range(n):
            d = dist_at(k, t)
            if k in finished:
                d = d  # keep driving cool-down lap
            lap = int(math.floor(d)) + 1 if t >= green else 0
            pct = d - math.floor(d)
            row_lap.append(lap)
            row_pct.append(round(pct, 5))
            pit_t = green + (pit_lap - grid[pit_car]) * pace[pit_car]
            on_pit = k == pit_car and pit_t - 6 < t < pit_t + pit_loss + 6
            row_pit.append(1 if on_pit else 0)
            surf = 3
            if on_pit:
                surf = 1
            if k == crash_car and crash_t <= t < crash_t + 4:
                surf = 0
            row_surf.append(surf)
        lead = max(dist_at(k, t) for k in range(n))
        state = 3 if t < green else 4
        if leader_finish is None and t >= green and lead >= laps:
            leader_finish = t
        if leader_finish is not None:
            state = 5
        samples.append({"t": round(t, 3), "state": state, "lap": row_lap, "pct": row_pct, "pit": row_pit,
                        "surf": row_surf})
        if leader_finish is not None and t > leader_finish + lap_time * 1.2:
            break
        t += step

    data = {
        "version": 1, "track": "Road Atlanta", "track_config": "Full Course", "subsession_id": 0,
        "date": "2026-12-12", "session_num": 2, "laps_total": laps, "green_time": green,
        "checkered_time": leader_finish, "cars": cars,
        "car_index": {str(k): c["idx"] for k, c in enumerate(cars)},
        "camera_groups": [[1, "Nose"], [2, "Gearbox"], [10, "TV1"], [11, "TV2"], [12, "TV3"], [13, "Chase"],
                          [14, "Far Chase"], [15, "Cockpit"], [16, "Blimp"], [17, "Chopper"], [18, "Scenic"]],
        "incidents": [{"t": round(crash_t + 0.5, 2), "car_idx": cars[crash_car]["idx"]}],
        "results": [],
        "samples": samples,
    }
    return data
