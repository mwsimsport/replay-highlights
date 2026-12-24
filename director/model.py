"""Race model built from the analysis samples: running order, gaps and detected moments."""
import re
import statistics
from bisect import bisect_left, bisect_right


def display_name(user_name):
    """'John Smith2' -> 'J. SMITH'."""
    name = re.sub(r"\d+$", "", (user_name or "").strip())
    parts = name.split()
    if not parts:
        return "?"
    if len(parts) == 1:
        return parts[0].upper()
    return f"{parts[0][0]}. {parts[-1].upper()}"


def full_name(user_name):
    return re.sub(r"\d+$", "", (user_name or "").strip())


def pos_factor(pos):
    if pos <= 1:
        return 1.8
    if pos <= 3:
        return 1.6
    if pos <= 6:
        return 1.3
    if pos <= 10:
        return 1.1
    return 1.0


# iRacing often leaves the class name blank, so work it out from the cars in the class.
CLASS_PATTERNS = [
    ("GTP", r"GTP|963|ARX-06|V-Series\.R|M Hybrid|LMH|LMDh|499P"), ("LMP2", r"LMP2|P217"),
    ("LMP3", r"LMP3|P320"), ("GT4", r"GT4"), ("GT3", r"GT3"), ("GTE", r"GTE|RSR"), ("TCR", r"TCR"),
    ("GT Cup", r"Cup"),
]


def class_label(members):
    """Name for a car class from its members' iRacing class and car names."""
    names = {c["class_name"] for c in members if c["class_name"]}
    if len(names) == 1 and (len(members) == 1 or names != {members[0]["car"]}):
        return names.pop()
    votes = {}
    for c in members:
        for label, pat in CLASS_PATTERNS:
            if re.search(pat, f"{c['car']} {c['class_name']}", re.I):
                votes[label] = votes.get(label, 0) + 1
                break
    if votes:
        best = max(votes, key=votes.get)
        if votes[best] * 2 > len(members):
            return best
    return names.pop() if len(names) == 1 else ""


class RaceModel:
    def __init__(self, data, focus_drivers=(), battle_gap=1.0, my_user_id=0):
        self.data = data
        self.cars = [dict(c) for c in data["cars"]]
        self.samples = data["samples"]
        self.times = [s["t"] for s in self.samples]
        self.n = len(self.cars)
        self.k_of_idx = {c["idx"]: k for k, c in enumerate(self.cars)}
        # Team races: who drove each car when, [(from_t, user_name, user_id), ...]; missing = the one listed driver.
        self.stints = {int(k): [tuple(s) for s in st] for k, st in (data.get("drivers") or {}).items()
                       if st and int(k) < len(self.cars)}
        self.laps_total = data.get("laps_total")
        self.battle_gap = battle_gap
        focus = {f.strip().lower() for f in focus_drivers if f and f.strip()}
        self.focus = {k for k, c in enumerate(self.cars)
                      if c["number"] in focus or any(n.lower() in focus or full_name(n).lower() in focus
                                                     for n in self.driver_names(k))}

        self.green = data.get("green_time")
        if self.green is None:
            self.green = next((s["t"] for s in self.samples if s["state"] >= 4), self.times[0])
        self.checkered = data.get("checkered_time") or self.times[-1]

        self.classes = {}
        for k, c in enumerate(self.cars):
            self.classes.setdefault(c["class_id"], []).append(k)
        self.multiclass = len(self.classes) > 1
        self.class_names = {}
        for n, (cid, ks) in enumerate(self.classes.items(), 1):
            label = class_label([self.cars[k] for k in ks]) or f"Class {n}"
            if label in self.class_names.values():
                label = f"{label} ({n})"
            self.class_names[cid] = label
            for k in ks:
                self.cars[k]["class_name"] = label
        self.set_me(my_user_id)

        self.finish = {}          # k -> (cross_time, laps)
        self.dist = self._build_distances()
        self.lap_time = self._class_lap_times()
        self._order_cache = {}

    def set_me(self, user_id=0):
        """Work out which car, and so which class, is the user's: the car picked for this race, else by login."""
        number = self.data.get("my_car_number")
        self.me = next((k for k, c in enumerate(self.cars) if number and c["number"] == number), None)
        for uid in (user_id, self.data.get("my_user_id")):
            if uid and self.me is None:
                self.me = next((k for k, c in enumerate(self.cars)
                                if c["user_id"] == uid or any(s[2] == uid for s in self.stints.get(k, ()))), None)
        if self.me is not None:
            self.my_class = self.cars[self.me]["class_id"]
        else:
            self.my_class = None if self.multiclass else next(iter(self.classes))

    def classes_by_pace(self):
        return sorted(self.classes, key=lambda c: self.lap_time[c])

    # ---- basics --------------------------------------------------------------
    def idx_at(self, t):
        i = bisect_right(self.times, t) - 1
        return min(max(i, 0), len(self.times) - 1)

    def _build_distances(self):
        last = [None] * self.n
        dist = []
        prev_lap = [None] * self.n
        for s in self.samples:
            row = [None] * self.n
            t = s["t"]
            for k in range(self.n):
                if k in self.finish:
                    row[k] = last[k]
                    continue
                lap, pct, surf = s["lap"][k], s["pct"][k], s["surf"][k]
                if lap >= 0 and pct >= 0 and surf >= 0:
                    # Crossing the line after the chequered flag = finished; freeze, earlier crossings rank higher.
                    if prev_lap[k] is not None and lap > prev_lap[k] and t >= self.checkered - 0.6:
                        self.finish[k] = (t, lap)
                        last[k] = lap - (t - self.checkered) * 1e-5
                        row[k] = last[k]
                        continue
                    prev_lap[k] = lap
                    last[k] = lap + pct
                row[k] = last[k]
            dist.append(row)
        return dist

    def _class_lap_times(self):
        out = {}
        for cls, members in self.classes.items():
            laps = []
            for k in members:
                prev_lap, prev_t = None, None
                for s in self.samples:
                    if s["t"] < self.green or s["t"] > self.checkered:
                        continue
                    lap = s["lap"][k]
                    if prev_lap is not None and lap == prev_lap + 1:
                        if prev_t is not None:
                            laps.append(s["t"] - prev_t)
                        prev_t = s["t"]
                    elif prev_lap is None or lap != prev_lap:
                        prev_t = None
                    prev_lap = lap
            est = max((self.cars[k]["est_lap"] for k in members), default=0) or 90.0
            if laps:
                med = statistics.median(laps)
                clean = [x for x in laps if 0.7 * med < x < 1.3 * med]
                out[cls] = statistics.median(clean) if clean else med
            else:
                out[cls] = est
        return out

    def order(self, i, cls=None):
        key = (i, cls)
        cached = self._order_cache.get(key)
        if cached is not None:
            return cached
        row = self.dist[i]
        members = self.classes[cls] if cls is not None else range(self.n)
        res = sorted((k for k in members if row[k] is not None), key=lambda k: -row[k])
        if len(self._order_cache) > 20000:
            self._order_cache.clear()
        self._order_cache[key] = res
        return res

    def class_pos(self, i, k):
        o = self.order(i, self.cars[k]["class_id"])
        return o.index(k) + 1 if k in o else 99

    def official_class_pos(self, k):
        """Final position in class from iRacing's results, or from the finishing order."""
        for r in self.data.get("results") or []:
            if self.k_of_idx.get(r["car_idx"]) == k and r.get("class_pos", 0) > 0:
                return r["class_pos"]
        return self.class_pos(len(self.samples) - 1, k)

    def shown_pos(self, t, k):
        """Position to print next to a driver's name."""
        f = self.finish.get(k)
        if f is not None and t >= f[0] - 6:
            return self.official_class_pos(k)
        return self.class_pos(self.idx_at(t), k)

    def overall_pos(self, i, k):
        o = self.order(i)
        return o.index(k) + 1 if k in o else 99

    def leader_lap(self, t):
        i = self.idx_at(t)
        o = self.order(i)
        if not o:
            return 0
        return max(self.samples[i]["lap"][o[0]], 0)

    def in_pits(self, k, t0, t1):
        a, b = self.idx_at(t0), self.idx_at(t1)
        for i in range(a, b + 1):
            s = self.samples[i]
            if s["pit"][k] or s["surf"][k] in (1, 2):
                return True
        return False

    def went_off(self, k, t0, t1):
        a, b = self.idx_at(t0), self.idx_at(t1)
        return any(self.samples[i]["surf"][k] == 0 for i in range(a, b + 1))

    def on_pit_road(self, k, t):
        s = self.samples[self.idx_at(t)]
        return bool(s["pit"][k] or s["surf"][k] in (1, 2))

    def finished_by(self, k, t):
        f = self.finish.get(k)
        return f is not None and f[0] <= t

    def gap_seconds(self, i, ahead, behind):
        da, db = self.dist[i][ahead], self.dist[i][behind]
        if da is None or db is None:
            return None
        return (da - db) * self.lap_time[self.cars[behind]["class_id"]]

    def driver(self, k, t=None):
        """User name of whoever was driving car k at time t (t=None: the car's listed driver)."""
        st = self.stints.get(k)
        if not st or t is None:
            return self.cars[k]["name"]
        i = bisect_right([s[0] for s in st], t) - 1
        return st[max(i, 0)][1] or self.cars[k]["name"]

    def driver_names(self, k):
        names = [s[1] for s in self.stints.get(k, ()) if s[1]]
        return list(dict.fromkeys(names + [self.cars[k]["name"]]))

    def name(self, k, t=None):
        return display_name(self.driver(k, t))

    def tag(self, k, t=None):
        return f"#{self.cars[k]['number']} {self.name(k, t)}"

    def pos_text(self, pos, k):
        if self.multiclass:
            return f"P{pos} in {self.cars[k]['class_name']}"
        return f"P{pos}"

    def _bonus(self, cars, t):
        f = 1.0
        if any(k in self.focus for k in cars):
            f *= 2.5
        span = max(self.checkered - self.green, 1)
        if t > self.green + 0.8 * span:
            f *= 1.25
        return f

    # ---- moments ---------------------------------------------------------------
    def detect_overtakes(self):
        start_i = self.idx_at(self.green + 8)
        end_i = self.idx_at(self.checkered + 0.1)
        found = []
        last_by_pair = {}
        for i in range(max(start_i, 1), end_i + 1):
            d0, d1 = self.dist[i - 1], self.dist[i]
            t = self.times[i]
            for cls in self.classes:
                order = self.order(i, cls)
                for a, b in zip(order, order[1:]):
                    if d0[a] is None or d0[b] is None:
                        continue
                    if not (d0[b] > d0[a] and d1[a] - d1[b] < 0.05):
                        continue
                    if self.finished_by(a, t) or self.finished_by(b, t):
                        continue
                    if self.in_pits(a, t - 12, t + 4) or self.in_pits(b, t - 12, t + 4):
                        continue
                    if self.went_off(b, t - 15, t + 1):  # passing a car that just crashed isn't an overtake
                        continue
                    j = self.idx_at(t + 3)
                    if self.dist[j][a] is None or self.dist[j][b] is None or self.dist[j][a] <= self.dist[j][b]:
                        continue
                    pair = frozenset((a, b))
                    swaps = 1
                    prev = last_by_pair.get(pair)
                    if prev is not None and t - prev["t"] < 20:
                        swaps = prev["swaps"] + 1
                        found.remove(prev)
                    pos = self.class_pos(j, a)
                    ev = {
                        "type": "overtake", "t": t, "cars": [a, b], "focus": a, "pos": pos, "swaps": swaps,
                        "label": f"{self.tag(a, t)} passes {self.tag(b, t)} for {self.pos_text(pos, a)}",
                    }
                    ev["score"] = (7.0 + 0.8 * (swaps - 1)) * pos_factor(pos) * self._bonus(ev["cars"], t)
                    found.append(ev)
                    last_by_pair[pair] = ev
        return found

    def detect_battles(self, min_duration=12.0):
        start_i = self.idx_at(self.green + 8)
        end_i = self.idx_at(self.checkered)
        runs, done = {}, []
        for i in range(start_i, end_i + 1):
            t = self.times[i]
            s = self.samples[i]
            for cls in self.classes:
                order = self.order(i, cls)
                for rank, (a, b) in enumerate(zip(order, order[1:])):
                    if s["pit"][a] or s["pit"][b] or s["surf"][a] < 3 or s["surf"][b] < 3:
                        continue
                    gap = self.gap_seconds(i, a, b)
                    if gap is None or gap > self.battle_gap:
                        continue
                    key = frozenset((a, b))
                    run = runs.get(key)
                    if run and t - run["last"] > 5:
                        done.append(run)
                        run = None
                    if run is None:
                        run = runs[key] = {"start": t, "last": t, "min_gap": gap, "min_gap_t": t,
                                           "pos": rank + 1, "ahead": a, "behind": b}
                    run["last"] = t
                    run["pos"] = min(run["pos"], rank + 1)
                    if gap < run["min_gap"]:
                        run["min_gap"], run["min_gap_t"] = gap, t
                        run["ahead"], run["behind"] = a, b
        done.extend(runs.values())
        battles = []
        for r in done:
            dur = r["last"] - r["start"]
            if dur < min_duration:
                continue
            a, b = r["ahead"], r["behind"]
            ev = {
                "type": "battle", "t": r["min_gap_t"], "start_t": r["start"], "end_t": r["last"],
                "cars": [b, a], "focus": b, "pos": r["pos"], "duration": dur, "min_gap": r["min_gap"],
                "label": f"Battle for {self.pos_text(r['pos'], a)}: {self.name(a, r['min_gap_t'])} vs {self.name(b, r['min_gap_t'])}",
            }
            ev["score"] = (3.0 + min(dur / 20.0, 3.0) + max(0.0, 1.0 - r["min_gap"]) * 2.0) \
                * pos_factor(r["pos"]) * self._bonus(ev["cars"], r["min_gap_t"])
            battles.append(ev)
        return battles

    def build_incidents(self):
        raw = sorted(self.data.get("incidents", []), key=lambda x: x["t"])
        clusters = []
        for inc in raw:
            k = self.k_of_idx.get(inc["car_idx"])
            if k is None or inc["t"] < self.green - 30 or inc["t"] > self.checkered + 30:
                continue
            if clusters and inc["t"] - clusters[-1]["t_last"] <= 4:
                c = clusters[-1]
                c["t_last"] = inc["t"]
                c["marks"].append((inc["t"], k))
                if k not in c["cars"]:
                    c["cars"].append(k)
            else:
                clusters.append({"t": inc["t"], "t_last": inc["t"], "cars": [k], "marks": [(inc["t"], k)]})
        events = []
        for c in clusters:
            t, focus = c["t"], c["cars"][0]
            i0 = self.idx_at(t)
            # Other cars off track right next to the focus car are probably involved too.
            df = self.dist[i0][focus]
            for i in range(self.idx_at(t - 2), self.idx_at(t + 3) + 1):
                s = self.samples[i]
                for k in range(self.n):
                    if k in c["cars"] or s["surf"][k] != 0 or df is None or self.dist[i][k] is None:
                        continue
                    if abs(self.dist[i][k] - df) < 0.01:
                        c["cars"].append(k)
            before = self.class_pos(self.idx_at(t - 5), focus)
            after = self.class_pos(self.idx_at(t + 12), focus)
            lost = max(0, after - before) if after < 99 else 0
            names = " & ".join(self.name(k, t) for k in c["cars"][:3])
            ev = {"type": "incident", "t": t, "cars": c["cars"], "focus": focus, "pos": before,
                  "label": f"Incident: {names}"}
            ev["hits"], ev["crash_end"] = self._crash_span(c["marks"], len(c["cars"]) > 1)
            ev["score"] = (4.0 + 3.0 * (len(c["cars"]) - 1) + 0.3 * min(lost, 10)) \
                * min(pos_factor(before), 1.6) * self._bonus(c["cars"], t)
            events.append(ev)
        return events

    def _off_time(self, k, a, b):
        """When car k first leaves the track between a and b, or None."""
        for i in range(max(1, self.idx_at(a)), self.idx_at(b) + 1):
            if self.samples[i]["surf"][k] == 0 and self.samples[i - 1]["surf"][k] == 3:
                return self.times[i]
        return None

    def _crash_span(self, marks, several, longest=35.0):
        """([(time, car)] as each car gets caught up in it, time the last one does).

        iRacing's markers come a few seconds before the contact, and a pile-up has a chain of them. Cars that
        go off at the same place without a marker of their own (avoiding it, or late arrivals) keep it going.
        """
        first = marks[0][0]
        hits, seen = [], set()
        for t, k in marks:
            if k not in seen:
                seen.add(k)
                hits.append((self._off_time(k, t - 1, t + 9) or t + 3, k))
        hits.sort()
        end = max([h[0] for h in hits] + [marks[-1][0] + 3])
        if several:
            spots = [self.samples[self.idx_at(t)]["pct"][k] for t, k in hits]
            spots = [p for p in spots if p >= 0]
            for i in range(max(1, self.idx_at(hits[0][0])), len(self.samples)):
                t, now, before = self.times[i], self.samples[i], self.samples[i - 1]
                if t > end + 4 or t > first + longest:
                    break
                for k in range(self.n):
                    if now["surf"][k] != 0 or before["surf"][k] != 3:
                        continue
                    if any(abs((now["pct"][k] - p + 0.5) % 1.0 - 0.5) < 0.03 for p in spots):
                        end = max(end, t)
        return [(round(t, 2), k) for t, k in hits], round(min(end, first + longest), 2)

    def start_event(self):
        i = self.idx_at(self.green)
        o = self.order(i)
        leader = o[0] if o else 0
        return {"type": "start", "t": self.green, "cars": [leader], "focus": leader, "pos": 1,
                "label": "GREEN FLAG", "score": 100.0}

    def finish_event(self):
        winner = None
        for r in self.data.get("results") or []:
            if r["pos"] == 1 and self.k_of_idx.get(r["car_idx"]) in self.finish:
                winner = self.k_of_idx[r["car_idx"]]
        if winner is None and self.finish:
            winner = min(self.finish, key=lambda k: self.finish[k][0])
        # iRacing raises the flag several seconds before the winner gets to the line.
        t = self.finish[winner][0] if winner is not None else self.checkered
        if winner is None:
            o = self.order(self.idx_at(self.checkered - 0.5))
            winner = o[0] if o else 0
        name = full_name(self.driver(winner, t)).upper()
        return {"type": "finish", "t": t, "cars": [winner], "focus": winner, "pos": 1,
                "label": f"CHEQUERED FLAG – {name} WINS", "score": 100.0}

    def finisher_events(self):
        """Each class's cars taking the flag; cars crossing together share one moment."""
        winner = self.finish_event()["focus"]
        out = []
        for cid, ks in self.classes.items():
            groups = []
            for k in sorted((k for k in ks if k in self.finish and k != winner), key=lambda k: self.finish[k][0]):
                t = self.finish[k][0]
                if groups and (t - groups[-1]["t"] <= 2.0 or t - groups[-1]["end_t"] <= 0.8):
                    groups[-1]["cars"].append(k)
                    groups[-1]["end_t"] = t
                else:
                    groups.append({"type": "finisher", "t": t, "end_t": t, "cars": [k], "focus": k, "cls": cid})
            for g in groups:
                g["pos"] = self.official_class_pos(g["focus"])
                names = [f"P{self.official_class_pos(k)} {self.name(k, self.finish[k][0])}" for k in g["cars"]]
                g["label"] = (f"{self.class_names[cid]}  " if self.multiclass else "") + "  ·  ".join(names)
                g["score"] = 1.0
            out += groups
        return out

    def running_shots(self):
        """Plain 'car on track' shots: the race leader, and a rotation through everyone else.

        These don't depend on user settings, so saved plans keep pointing at the right ones.
        """
        out = []
        t, n = self.green + 60, 0
        while t < self.checkered - 45:
            order = self.order(self.idx_at(t))
            picks = [("leader", order[0])] if order else []
            if len(order) > 1:
                picks.append(("field", order[1 + (n * 7) % (len(order) - 1)]))
            for typ, k in picks:
                surf = self.samples[self.idx_at(t)]["surf"][k]
                if surf != 3 or self.in_pits(k, t - 2, t + 16) or self.went_off(k, t, t + 16):
                    continue
                label = f"Race leader: {self.tag(k, t)}" if typ == "leader" else f"On track: {self.tag(k, t)}"
                out.append({"type": typ, "t": t, "cars": [k], "focus": k,
                            "pos": self.class_pos(self.idx_at(t), k), "label": label,
                            "score": 2.0 * (2.5 if k in self.focus else 1.0)})
            t += 20
            n += 1
        return out

    def featured_shots(self):
        """Extra 'car on track' shots of the drivers to feature, so there's always something to show of them."""
        out = []
        for n, k in enumerate(sorted(self.focus)):
            t = self.green + 70 + 7 * n
            while t < self.checkered - 45:
                if self.samples[self.idx_at(t)]["surf"][k] == 3 and not self.in_pits(k, t - 2, t + 16) \
                        and not self.went_off(k, t, t + 16):
                    out.append({"type": "field", "t": t, "cars": [k], "focus": k,
                                "pos": self.class_pos(self.idx_at(t), k), "label": f"On track: {self.tag(k, t)}",
                                "score": 2.0})
                t += 40
        return out

    def class_leader_shots(self):
        """Shots of each class's leader, for classes that aren't leading overall."""
        out = []
        if not self.multiclass:
            return out
        t = self.green + 60
        while t < self.checkered - 45:
            i = self.idx_at(t)
            overall = self.order(i)
            for cid in self.classes:
                order = self.order(i, cid)
                if not order or order[0] == overall[0]:
                    continue
                k = order[0]
                if self.samples[i]["surf"][k] != 3 or self.in_pits(k, t - 2, t + 16) or self.went_off(k, t, t + 16):
                    continue
                out.append({"type": "leader", "t": t, "cars": [k], "focus": k, "pos": 1,
                            "label": f"{self.class_names[cid]} leader: {self.tag(k, t)}",
                            "score": 2.0 * (2.5 if k in self.focus else 1.0)})
            t += 20
        return out

    def all_events(self):
        events = [self.start_event(), self.finish_event()]
        events += self.detect_overtakes()
        events += self.detect_battles()
        events += self.build_incidents()
        # (The finish is numbered by the flag, as it always was, so ids in saved plans stay valid.)
        events.sort(key=lambda e: self.checkered if e["type"] == "finish" else e["t"])
        for n, e in enumerate(events):
            e["id"] = n
        # Numbered after the detected moments so ids in existing saved plans stay valid.
        for e in self.running_shots() + self.class_leader_shots() + self.finisher_events() \
                + self.featured_shots():
            e["id"] = len(events)
            events.append(e)
        events.sort(key=lambda e: e["t"])
        return events

    # ---- final classification --------------------------------------------------
    def classification(self, cls=None):
        """List of dicts in finishing order with gap text and best lap; cls limits it to one class."""
        rows = []
        results = self.data.get("results") or []
        order = []
        if results:
            for r in sorted(results, key=lambda r: r["pos"]):
                k = self.k_of_idx.get(r["car_idx"])
                if k is not None:
                    order.append((k, r))
        else:
            order = [(k, None) for k in self.order(len(self.samples) - 1)]
        if cls is not None:
            order = [(k, r) for k, r in order if self.cars[k]["class_id"] == cls]
        winner = None
        top_laps = order[0][1]["laps"] if order and order[0][1] else 0
        for k, r in order:
            fin = self.finish.get(k)
            if r and r.get("reason_out", "Running") not in ("Running", ""):
                gap = "DNF"
            elif fin is None and r and r["laps"] > 0:  # classified, but never seen taking the flag
                n = top_laps - r["laps"]
                gap = f"+{n} LAP" + ("S" if n > 1 else "") if n > 0 else "–"
            elif fin is None:
                gap = "DNF" if winner is not None else ""
            elif winner is None:
                winner = fin
                gap = "WINNER"
            elif fin[1] < winner[1]:
                n = winner[1] - fin[1]
                gap = f"+{n} LAP" + ("S" if n > 1 else "")
            else:
                gap = f"+{fin[0] - winner[0]:.1f}s"
            best = r["fastest"] if r and r.get("fastest", -1) > 0 else None
            rows.append({"k": k, "gap": gap, "best": best})
        return rows
