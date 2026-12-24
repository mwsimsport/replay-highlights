"""Choose which moments go into each video and plan camera shots for them."""
import random

# (seconds before, seconds after) the key moment, per video type
MODES = {
    "short": {
        "target": 300, "intro": 5, "outro": 10, "max_segment": 75,
        "overtake": (9, 5), "incident": (8, 7), "battle": 16, "start": (8, 40), "finish": (25, 10),
        "leader": (0, 12), "field": (0, 10),
    },
    "extended": {
        "target": 720, "intro": 6, "outro": 12, "max_segment": 110,
        "overtake": (12, 6), "incident": (9, 9), "battle": 24, "start": (10, 70), "finish": (35, 12),
        "leader": (0, 15), "field": (0, 12),
    },
}

# Categories the user can weight. Weights are shares of screen time (0 = never show).
CATEGORIES = ["overtake", "battle", "incident", "leader", "field"]
RUNNING = ("leader", "field")  # plain shots of a car, not detected moments
MULTI_SHARE = 0.5  # default: most of the video that crashes involving several cars may take before anything else
FINISHER = (3.5, 2.2)  # default seconds shown before and after a car in your class takes the flag


def finisher_timing(cfg):
    """(seconds before, seconds after) the line for each finisher, from the per-car setting."""
    total = min(12.0, max(3.0, float(cfg.get("finisher_seconds", sum(FINISHER)))))
    return round(total * 0.6, 2), round(total * 0.4, 2)

# Settings that change which moments are chosen; used to spot an out-of-date plan.
PLAN_SETTINGS = ["mode", "extended_minutes", "social_clips", "social_clip_seconds", "full_highlights",
                 "focus_drivers", "camera_groups", "battle_gap", "show_finishers",
                 "multi_crash_share", "finisher_seconds", "focus_share"] + ["weight_" + c for c in CATEGORIES]

DEFAULT_CAMERAS = ["TV1", "TV2", "TV3", "TV Static", "TV Mixed", "Chase", "Far Chase", "Cockpit",
                   "Roll Bar", "Gyro", "Blimp", "Chopper"]

ROLE_PATTERNS = {
    "tv": ["tv"],
    "chase": ["chase"],
    "onboard": ["cockpit", "roll bar", "gyro", "nose", "gearbox", "chassis", "susp", "wing"],
    "aerial": ["chopper"],  # the blimp is too far away to see much
    "wide": ["chopper", "far chase", "tv static"],  # sees the whole crash, not one car
}
BIG_CRASH = 3        # cars involved for a crash to count as big: wide camera, and a replay mid-race
PLANNER = 3          # raise when the planning itself changes, so saved plans are made again
AFTERMATH = 4.0      # seconds to stay on a crash after the last car is caught up in it
MID_REPLAYS = 3      # most replays of big crashes after the start


class CameraPicker:
    def __init__(self, groups, enabled_names=None, seed=7):
        enabled = [n.lower() for n in (enabled_names or DEFAULT_CAMERAS)]
        self.groups = [(num, name) for num, name in groups if name.lower() in enabled] or list(groups)
        self.roles = {}
        for role, pats in ROLE_PATTERNS.items():
            self.roles[role] = [num for num, name in self.groups if any(p in name.lower() for p in pats)]
        self.rng = random.Random(seed)
        self.last = {}

    def pick(self, role):
        for r in (role, "tv", "chase"):
            opts = self.roles.get(r) or []
            if opts:
                break
        else:
            opts = [num for num, _ in self.groups] or [1]
        prev = self.last.get(role)
        choices = [o for o in opts if o != prev] or opts
        choice = self.rng.choice(choices)
        self.last[role] = choice
        return choice


def event_window(ev, params, model):
    t = ev["t"]
    typ = ev["type"]
    if typ == "battle":
        length = params["battle"]
        end = min(ev["end_t"], ev["t"] + length * 0.4)
        start = max(ev["start_t"], end - length)
        end = start + length
        return start, end
    pre, post = params[typ]
    if typ == "start":
        return max(t - pre, model.times[0]), t + post
    if typ == "finish":
        return t - pre, min(t + post, model.times[-1])
    if typ == "incident" and len(ev["cars"]) > 1:  # stay until the last car has been caught up in it
        return t - pre, max(t + post, crash_end(ev) + AFTERMATH)
    return t - pre, t + post


def crash_end(ev):
    return ev.get("crash_end", ev["t"] + 3)


def crash_shots(ev, s, e, cams, role, min_shot=6.0):
    """Start on the first car, then move to the next ones as they get caught up in the crash."""
    shots = [(s, ev["focus"], cams.pick(role))]
    if len(ev["cars"]) < 2:
        return shots
    for t, k in ev.get("hits") or []:
        at = t - 2.0
        if k != shots[-1][1] and at - shots[-1][0] >= min_shot and e - at >= 3 \
                and at >= ev["hits"][0][0] + 1.5:  # never leave before the first contact
            shots.append((at, k, cams.pick(role)))
    return shots


def _overlaps(a, b, margin=3.0):
    return a["start"] < b["end"] + margin and b["start"] < a["end"] + margin


def focus_share(cfg):
    return min(100, max(0, float(cfg.get("focus_share", 50)))) / 100


def featured(ev, model):
    """True if a driver to feature more is in this moment."""
    return any(k in model.focus for k in ev["cars"])


def main_car(ev, model):
    """The car to film: one of the drivers to feature if they're in it, else the moment's own."""
    if ev["focus"] in model.focus:
        return ev["focus"]
    return next((k for k in ev["cars"] if k in model.focus), ev["focus"])


def get_weights(cfg):
    return {c: max(0.0, float(cfg.get("weight_" + c, 5))) for c in CATEGORIES}


def class_weights(cfg, model):
    """{class id: weight} for the classes in this race."""
    saved = cfg.get("class_weights") or {}
    return {cid: max(0.0, float(saved.get(name, 5))) if model.multiclass else 1.0
            for cid, name in model.class_names.items()}


def plan_settings(cfg, model):
    out = {k: cfg.get(k) for k in PLAN_SETTINGS}
    out["planner"] = PLANNER
    out["classes"] = {model.class_names[c]: w for c, w in class_weights(cfg, model).items()} if model.multiclass else {}
    out["my_class"] = model.class_names.get(model.my_class) if cfg.get("show_finishers", True) else None
    return out


class ClassShare:
    """Keeps each car class's screen time in line with its weight."""

    def __init__(self, model, weights=None, typical=10.0):
        self.model = model
        self.half = typical / 2  # half a typical pick, so shares round to the nearest pick
        self.weights = weights or {c: 1.0 for c in model.classes}
        self.spent = {c: 0.0 for c in model.classes}

    def of(self, ev):
        """The class a moment counts towards, or None if its classes are all turned off."""
        for k in [ev["focus"]] + list(ev["cars"]):
            cid = self.model.cars[k]["class_id"]
            if self.weights.get(cid, 0) > 0:
                return cid
        return None

    def next(self, classes):
        return min(classes, key=lambda c: ((self.spent[c] + self.half) / self.weights[c], -self.weights[c]))

    def allowed(self):
        return [c for c in self.weights if self.weights[c] > 0]


class Picker:
    """Hands out moments so each category's, and each class's, screen time follows its weight."""

    def __init__(self, events, weights, classes):
        self.weights = weights
        self.classes = classes
        self.pools = {c: [e for e in events if e["type"] == c and not e.get("excluded")
                          and classes.of(e) is not None]
                      for c in CATEGORIES if weights.get(c, 0) > 0}
        self.spent = {c: 0.0 for c in self.pools}
        self.picked = []

    def _value(self, ev, taken):
        if ev["type"] in RUNNING:  # fill the quietest stretch of the race
            return ev["score"] * min([abs(ev["t"] - t) for t in taken], default=1000.0)
        v = ev["score"]
        cars = set(ev["cars"])
        for p in self.picked:
            if abs(p["t"] - ev["t"]) < 45:
                v *= 0.6  # spread the picks out across the race
            if p["type"] == ev["type"] and set(p["cars"]) == cars:
                v *= 0.6  # don't keep showing the same fight
        return v

    def next(self, length, taken=(), only=None):
        """Best moment from the category furthest behind its share, or None. only: which moments may be used."""
        pools = {c: [e for e in p if only is None or only(e)] for c, p in self.pools.items()}
        live = [c for c in pools if pools[c]]
        if not live:
            return None
        cat = min(live, key=lambda c: ((self.spent[c] + length(c) / 2) / self.weights[c], -self.weights[c]))
        cls = self.classes.next({self.classes.of(e) for e in pools[cat]})
        best = max((e for e in pools[cat] if self.classes.of(e) == cls), key=lambda e: self._value(e, taken))
        self.pools[cat].remove(best)
        return best

    def take_multi_car(self):
        """Remove and return incidents involving more than one car, worst first."""
        pool = self.pools.get("incident", [])
        multi = sorted((e for e in pool if len(e["cars"]) > 1), key=lambda e: -e["score"])
        self.pools["incident"] = [e for e in pool if len(e["cars"]) <= 1] if pool else pool
        return multi

    def accept(self, ev, seconds):
        self.spent[ev["type"]] += seconds
        self.classes.spent[self.classes.of(ev)] += seconds
        self.picked.append(ev)


def my_finishers(model, events):
    return sorted((e for e in events if e["type"] == "finisher" and e["cls"] == model.my_class
                   and not e.get("excluded")), key=lambda e: e["t"])


def finish_segments(model, events, params, finishers, timing=FINISHER):
    """The winner taking the flag, then every car in the user's class doing the same."""
    lead, tail = timing
    fin = next(e for e in events if e["type"] == "finish")
    s, e = event_window(fin, params, model)
    if finishers and finishers[0]["t"] - lead < e:
        e = min(e, fin["t"] + 4)  # the next finishers take over from here
    segs = [{"start": s, "end": e, "events": [fin["id"]]}]
    for g in finishers:
        segs.append({"start": max(s, g["t"] - lead), "end": max(e, g["end_t"] + tail),
                     "events": [g["id"]]})
    _merge_overlaps(segs)
    return segs


def start_replays(model, events, start_seg, weights, share, limit=2):
    """Look-backs at crashes involving several cars that happened while the start was on screen.

    The start's cameras follow the leaders, so a pile-up further back is usually missed live.
    Crashes close together count as one pile-up and get one replay.
    """
    if not start_seg or weights.get("incident", 0) <= 0:
        return []
    crashes = sorted((e for e in events if e["type"] == "incident" and len(e["cars"]) > 1 and not e.get("excluded")
                      and share.of(e) is not None and start_seg["start"] <= e["t"] <= start_seg["end"]),
                     key=lambda e: e["t"])
    piles = []
    for e in crashes:
        if piles and e["t"] - max(piles[-1][-1]["t"] + 8, crash_end(piles[-1][-1]) + 2) <= 0:
            piles[-1].append(e)
        else:
            piles.append([e])
    piles = sorted(sorted(piles, key=lambda p: -max(e["score"] for e in p))[:limit], key=lambda p: p[0]["t"])
    return [replay_segment(pile) for pile in piles]


def replay_segment(pile):
    """Replay covering a whole pile-up (crashes a few seconds apart), at most about 45 seconds."""
    pile = sorted(pile, key=lambda e: e["t"])
    worst = max(pile, key=lambda e: e["score"])
    s = max(pile[0]["t"] - 4, worst["t"] - 12)
    last = max(crash_end(x) for x in pile) + AFTERMATH
    e = max(min(last, s + 40), crash_end(worst) + AFTERMATH)
    pile = [x for x in pile if s <= x["t"] < e]
    s = max(s, pile[0]["t"] - 4)
    return {"start": s, "end": e, "events": [x["id"] for x in pile], "replay": True}


def replay_shots(seg, events_by_id, cams, min_shot=3.0):
    """Camera on the cars involved, cutting to each crash in the pile-up as it happens."""
    evs = sorted((events_by_id[i] for i in seg["events"]), key=lambda e: e["t"])
    worst = max(evs, key=lambda e: e["score"])
    shots = []
    for n, ev in enumerate(evs):
        t = round(max(seg["start"], ev["t"] - 3), 2)
        role = "wide" if ev is worst or len(ev["cars"]) >= BIG_CRASH or n % 2 == 0 else "tv"
        shot = {"t": t, "car": ev["focus"], "group": cams.pick(role)}
        if shots and t - shots[-1]["t"] < min_shot:
            if ev is worst:  # never lose the big one
                shots[-1] = dict(shot, t=shots[-1]["t"])
            continue
        shots.append(shot)
        until = evs[n + 1]["t"] - 3 if n + 1 < len(evs) else seg["end"]
        shots += [{"t": round(at, 2), "car": k, "group": g}
                  for at, k, g in crash_shots(ev, t, until, cams, role)[1:]]
    shots[0]["t"] = round(seg["start"], 2)
    return shots


def choose_highlights(model, events, mode, minutes=None, weights=None, classes=None, finishers=(),
                      multi_share=MULTI_SHARE, timing=FINISHER, replays=True, feature=0.5):
    params = dict(MODES[mode])
    if mode == "extended" and minutes:
        params["target"] = int(minutes) * 60
    budget = params["target"] - params["intro"] - params["outro"]
    by_id = {e["id"]: e for e in events}
    segments = []

    def add(ev, mandatory=False):
        """Returns seconds added to the video, or None if the moment doesn't fit."""
        nonlocal budget
        s, e = event_window(ev, params, model)
        seg = {"start": s, "end": e, "events": [ev["id"]]}
        hits = [o for o in segments if _overlaps(seg, o)]
        if hits and not mandatory:
            # Only join a chosen stretch if it's the same cars' story, or a crash worth cutting to.
            if len(hits) > 1 or ev["type"] in RUNNING:
                return None
            shown = {k for i in hits[0]["events"] for k in by_id[i]["cars"]}
            if ev["type"] != "incident" and not shown & set(ev["cars"]):
                return None
        if hits:
            other = hits[0]
            ns, ne = min(s, other["start"]), max(e, other["end"])
            added = (ne - ns) - (other["end"] - other["start"])
            if not mandatory and (added > budget or (added > 0 and ne - ns > params["max_segment"])):
                return None
            other["start"], other["end"] = ns, ne
            other["events"].append(ev["id"])
            budget -= added
            return added
        if not mandatory and e - s > budget:
            return None
        segments.append(seg)
        budget -= e - s
        return e - s

    by_type = {e["type"]: e for e in events if e["type"] in ("start", "finish")}
    for typ in ("start", "finish"):
        if typ in by_type:
            add(by_type[typ], mandatory=True)

    def length(cat):
        return params["battle"] if cat == "battle" else sum(params[cat])

    pool = events
    if finishers and "finish" in by_type:  # once the flag is out, the finishers are the story
        pool = [e for e in events if e["type"] != "incident" or e["t"] < by_type["finish"]["t"] - 2]
    start_seg = next((s for s in segments if "start" in by_type and by_type["start"]["id"] in s["events"]), None)
    looks = []
    if start_seg and replays:
        # Keep the start's own cameras; big crashes during it are shown again straight after.
        pool = [e for e in pool if e["type"] != "incident" or not start_seg["start"] <= e["t"] <= start_seg["end"]]
        looks = start_replays(model, events, start_seg, weights or {}, ClassShare(model, classes))
    picker = Picker(pool, weights or {c: 5 for c in CATEGORIES}, ClassShare(model, classes))
    covered = {i for seg in looks for i in seg["events"]}
    mid_left = MID_REPLAYS

    def replay_big(ev):
        """A big crash shown live is shown again straight after, from another (wide) camera."""
        nonlocal budget, mid_left
        if not replays or mid_left <= 0 or ev["type"] != "incident" or len(ev["cars"]) < BIG_CRASH \
                or ev["id"] in covered:
            return
        pile = [e for e in events if e["type"] == "incident" and len(e["cars"]) > 1 and not e.get("excluded")
                and picker.classes.of(e) is not None
                and ev["t"] - 8 <= e["t"] <= max(ev["t"] + 8, crash_end(ev) + 2)]
        seg = replay_segment(pile)
        looks.append(seg)
        covered.update(seg["events"])
        budget -= seg["end"] - seg["start"]
        mid_left -= 1

    for seg in looks:
        worst = max((by_id[i] for i in seg["events"]), key=lambda e: e["score"])
        budget -= seg["end"] - seg["start"]
        picker.accept(worst, seg["end"] - seg["start"])
    want = budget * feature if model.focus else 0  # seconds for the drivers to feature
    # Crashes involving several cars go in first (worst first), using up to half of the time.
    room = budget * multi_share
    for ev in picker.take_multi_car():
        if room < sum(params["incident"]):
            break
        added = add(ev)
        if added is not None:
            picker.accept(ev, added)
            room -= added
            want -= added if featured(ev, model) else 0
            replay_big(ev)
    for only in ((lambda e: featured(e, model)), None):  # the drivers to feature first, then everyone
        while budget > 6 and (only is None or want > 0):
            taken = [(s["start"] + s["end"]) / 2 for s in segments]
            ev = picker.next(length, taken, only)
            if ev is None:
                break
            added = add(ev)
            if added is not None:
                picker.accept(ev, added)
                want -= added
                replay_big(ev)
    if finishers and "finish" in by_type:
        # Extra to the target length, so the finishers don't push race action out of the video.
        extra = finish_segments(model, events, params, finishers, timing)
        flag = by_type["finish"]["id"]
        for seg in segments:
            if flag in seg["events"]:
                seg["end"] = min(seg["end"], max(extra[0]["end"], by_type["finish"]["t"] + 4))
        segments += extra
    _merge_overlaps(segments)
    segments += looks  # replays repeat race time, so they're never merged; each follows the start
    segments.sort(key=lambda s: (s["start"], bool(s.get("replay"))))
    return segments, params


def _merge_overlaps(segments):
    segments.sort(key=lambda s: s["start"])
    i = 0
    while i < len(segments) - 1:
        a, b = segments[i], segments[i + 1]
        if b["start"] <= a["end"] + 1.0:
            a["end"] = max(a["end"], b["end"])
            a["events"] += [x for x in b["events"] if x not in a["events"]]
            segments.pop(i + 1)
        else:
            i += 1


def choose_clips(model, events, count, seconds, weights=None, classes=None, multi_share=MULTI_SHARE, feature=0.5):
    """Pick the best standalone moments for social clips."""
    weights = weights or {c: 5 for c in CATEGORIES}
    clips = []

    def add(ev):
        if ev["type"] == "battle":
            end = min(ev["end_t"], ev["t"] + seconds * 0.3)
            start = max(ev["start_t"] - 4, end - seconds)
        elif ev["type"] == "start":
            start = ev["t"] - 6
        elif ev["type"] == "finish":
            start = ev["t"] - seconds + 8
        elif ev["type"] in RUNNING:
            start = ev["t"]
        else:
            start = ev["t"] - seconds * 0.65
            if ev["type"] == "incident" and len(ev["cars"]) > 1:  # fit the whole crash in
                start = min(ev["t"] - 4, max(start, crash_end(ev) + AFTERMATH - seconds))
        start = max(start, model.times[0])
        end = min(start + seconds, model.times[-1])
        clip = {"start": start, "end": end, "events": [ev["id"]], "title": ev["type"].title(), "cars": ev["cars"]}
        if any(_overlaps(clip, c, 0) for c in clips):
            return False
        clips.append(clip)
        return True

    by_type = {e["type"]: e for e in events if e["type"] in ("start", "finish")}
    if count >= 3 and "finish" in by_type:
        add(by_type["finish"])
    picker = Picker(events, weights, ClassShare(model, classes, typical=1.0))
    room = min(count - len(clips), max(1, int(count * multi_share))) if multi_share > 0 else 0
    mine = [e for e in events if featured(e, model) and e["type"] in ("overtake", "battle", "incident")
            and not e.get("excluded")]
    want = min(len(mine), round((count - len(clips)) * feature)) if mine else 0
    room = min(room, count - len(clips) - want)
    for ev in picker.take_multi_car():  # the biggest crashes first; skip ones already inside a clip
        if room <= 0:
            break
        if add(ev):
            picker.accept(ev, 1.0)
            room -= 1
            want -= 1 if featured(ev, model) else 0
    for only in ((lambda e: featured(e, model) and e["type"] not in RUNNING), None):
        while len(clips) < count and (only is None or want > 0):
            ev = picker.next(lambda cat: 1.0, [(c["start"] + c["end"]) / 2 for c in clips], only)
            if ev is None:
                break
            if add(ev):
                picker.accept(ev, 1.0)
                want -= 1
    if len(clips) < count and "start" in by_type:
        add(by_type["start"])
    clips.sort(key=lambda s: s["start"])
    for c in clips:  # caption whatever else happens to the cars on screen
        cars = set(c.pop("cars"))
        for e in events:
            if e["id"] in c["events"] or e.get("excluded") or e["type"] in RUNNING + ("finisher",):
                continue
            if weights.get(e["type"], 1) > 0 and c["start"] <= e["t"] <= c["end"] and cars & set(e["cars"]):
                c["events"].append(e["id"])
    return clips


# ---- camera shots --------------------------------------------------------------
def _shots_for_event(ev, s, e, model, cams):
    t, typ = ev["t"], ev["type"]
    k = main_car(ev, model) if typ in ("overtake", "battle") else ev["focus"]
    if typ == "start":
        o = model.order(model.idx_at(t))
        mid = o[min(4, len(o) - 1)] if o else k
        return [(s, k, cams.pick("aerial")), (t + 6, k, cams.pick("tv")),
                (t + 20, mid, cams.pick("tv")), (t + 34, k, cams.pick("chase")),
                (t + 50, mid, cams.pick("tv"))]
    if typ == "finish":
        o = model.order(model.idx_at(t + 2))
        second = o[1] if len(o) > 1 else k
        return [(s, k, cams.pick("chase")), (t - 12, k, cams.pick("tv")), (t + 4, second, cams.pick("tv"))]
    if typ == "overtake":
        if e - s > 13:
            return [(s, k, cams.pick("chase")), (t - 6, k, cams.pick("tv"))]
        return [(s, k, cams.pick("tv"))]
    if typ == "battle":
        shots = [(s, k, cams.pick("tv"))]
        if e - s > 14:
            shots.append((s + (e - s) * 0.45, k, cams.pick("onboard")))
            shots.append((s + (e - s) * 0.75, k, cams.pick("tv")))
        return shots
    if typ == "leader":
        return [(s, k, cams.pick("tv"))]
    if typ == "field":
        return [(s, k, cams.pick("onboard"))]
    return crash_shots(ev, s, e, cams, "wide" if len(ev["cars"]) >= BIG_CRASH else "tv")  # incident


def shots_for_segment(seg, events_by_id, model, cams, min_shot=3.0, lead=FINISHER[0]):
    s, e = seg["start"], seg["end"]
    evs = sorted((events_by_id[i] for i in seg["events"]), key=lambda x: x["t"])
    flags = [ev for ev in evs if ev["type"] == "finisher"]
    evs = [ev for ev in evs if ev["type"] != "finisher"]
    first = events_by_id[seg["events"][0]]
    if featured(first, model) and first["type"] in ("overtake", "battle", "incident"):
        # Chosen for one of the drivers to feature: stay with them, unless several cars crash.
        evs = [ev for ev in evs if featured(ev, model) or ev["type"] in ("start", "finish")
               or (ev["type"] == "incident" and len(ev["cars"]) > 1)]
    raw = []
    for n, ev in enumerate(evs):
        es = s if n == 0 else max(s, ev["t"] - 6)
        new = _shots_for_event(ev, es, e, model, cams)
        if ev["type"] == "finish" and flags and flags[0]["t"] < ev["t"] + 8:
            new = [x for x in new if x[0] <= ev["t"]]  # the finishers' own shots follow
        raw += [(ev, *x) for x in new]
    # Nothing else may take the camera away while several cars are crashing.
    crashes = [ev for ev in evs if ev["type"] == "incident" and len(ev["cars"]) > 1]
    raw = [x for x in raw if x[0] in crashes
           or not any(c["t"] - 6 <= x[1] <= crash_end(c) + 1 for c in crashes)]
    raw = [(max(s, t), k, g, min_shot) for _, t, k, g in raw if t < e - 1.0]
    prev = next((ev["t"] for ev in evs if ev["type"] == "finish"), None)
    if flags:  # while the finishers come to the line, their cuts win over other moments' cameras
        first = max(s, flags[0]["t"] - lead, prev + 0.8 if prev is not None else s)
        raw = [x for x in raw if not first - 0.5 <= x[0] <= flags[-1]["end_t"] + 1.0]
    for ev in flags:  # cut to each car as it comes to the line
        at = max(s, ev["t"] - lead, prev + 0.8 if prev is not None else s)
        raw.append((at, ev["focus"], cams.pick("tv"), 0.7))
        if ev["end_t"] - ev["t"] > 1.5:
            raw.append(((ev["t"] + ev["end_t"]) / 2, ev["cars"][-1], cams.pick("tv"), 0.7))
        prev = ev["end_t"]
    raw.sort()
    shots = []
    for t, k, g, shortest in raw:
        if shots and t - shots[-1]["t"] < shortest:
            shots[-1] = {"t": shots[-1]["t"], "car": k, "group": g}
            continue
        shots.append({"t": round(t, 2), "car": k, "group": g})
    if shots:
        shots[0]["t"] = round(s, 2)
    return shots


def full_race_shots(model, events, cams, highlight_segments=(), weights=None, seed=11, classes=None, feature=0.5):
    """Camera direction for recording the whole race at 1x, sharing screen time by weight."""
    weights = weights or {c: 5 for c in CATEGORIES}
    rng = random.Random(seed)
    share = ClassShare(model, classes)
    start, end = model.green - 10, model.checkered + 15
    end = max([end] + [x["end"] for x in highlight_segments])
    shots = []
    usable = [e for e in events if not e.get("excluded") and share.of(e) is not None]
    incidents = [e for e in usable if e["type"] == "incident"]
    overtakes = [e for e in usable if e["type"] == "overtake"]
    battles = [e for e in usable if e["type"] == "battle"]
    roles = ["tv", "tv", "chase", "tv", "onboard", "tv", "aerial"]
    durations = {"incident": 9, "overtake": 11, "battle": 12, "leader": 11, "field": 11}
    spent = {c: 0.0 for c in CATEGORIES}
    on_featured = 0.0
    r = 0
    t = start
    segs = sorted(highlight_segments, key=lambda x: x["start"])

    def best(pool, cls):
        if owed:
            pool = [e for e in pool if featured(e, model)] or pool
        if not (owed and pool and featured(pool[0], model)):
            pool = [e for e in pool if share.of(e) == cls]
        if not pool:
            return None
        top = max(pool, key=lambda e: e["score"])
        return top["focus"] if top["type"] == "incident" else main_car(top, model)

    while t < end:
        seg = next((x for x in segs if x["start"] <= t < x["end"]), None)
        if seg:  # inside a highlight: use its planned shots
            shots += [dict(sh) for sh in seg["shots"]]
            t = seg["end"]
            continue
        nxt = next((x["start"] for x in segs if x["start"] > t), end)
        if shots and nxt - t < 3:  # too short for a shot of its own: stay on the last one
            t = nxt
            continue
        due = share.next(share.allowed()) if share.allowed() else None
        order = model.order(model.idx_at(t), due if model.multiclass else None) or model.order(model.idx_at(t))
        front = order[1: max(4, len(order) // 2)] or order
        # Are the drivers to feature behind on their share of the screen time?
        owed = any(k in order or not model.multiclass for k in model.focus) and on_featured < feature * (t - start)
        favourites = sorted(k for k in model.focus if owed or due is None or model.cars[k]["class_id"] == due)
        favourites = [k for k in favourites if not model.on_pit_road(k, t) and not model.finished_by(k, t)
                      and model.samples[model.idx_at(t)]["surf"][k] == 3]
        options = {
            "incident": best([e for e in incidents if t - 1 <= e["t"] <= t + 6], due),
            "overtake": best([e for e in overtakes if t <= e["t"] <= t + 8], due),
            "battle": best([e for e in battles if e["start_t"] <= t <= e["end_t"]], due),
            "leader": order[0] if order else None,
            "field": (rng.choice(favourites) if favourites and owed
                      else rng.choice(front) if front else None),
        }
        live = [c for c in CATEGORIES if weights.get(c, 0) > 0 and options[c] is not None]
        if owed:
            live = [c for c in live if options[c] in model.focus] or live
        if live:
            cat = min(live, key=lambda c: ((spent[c] + durations[c] / 2) / weights[c], -weights[c]))
        else:  # nothing allowed is happening right now; the camera still has to be somewhere
            cat = "leader" if weights.get("leader", 0) > 0 or weights.get("field", 0) <= 0 else "field"
        k = options[cat] if options[cat] is not None else 0
        big = next((e for e in incidents if cat == "incident" and t - 1 <= e["t"] <= t + 6 and e["focus"] == k
                    and len(e["cars"]) >= BIG_CRASH), None)
        if big:
            role = "wide"
        elif cat in ("incident", "overtake") or model.on_pit_road(k, t):
            role = "tv"
        else:
            role = roles[r % len(roles)]
            r += 1
        dur = max(durations[cat], crash_end(big) + AFTERMATH - t) if big else durations[cat]
        dur = min(dur, max(nxt - t, 0.01))
        spent[cat] += dur
        on_featured += dur if k in model.focus else 0
        share.spent[model.cars[k]["class_id"]] += dur
        if big:
            shots += [{"t": round(at, 2), "car": c, "group": g} for at, c, g in crash_shots(big, t, t + dur, cams, role)]
        else:
            shots.append({"t": round(t, 2), "car": k, "group": cams.pick(role)})
        t += dur
    return shots, start, end


def build_plan(model, events, cfg, camera_groups):
    cams = CameraPicker(camera_groups, cfg.get("camera_groups") or None)
    by_id = {e["id"]: e for e in events}
    mode = cfg["mode"]
    weights = get_weights(cfg)
    plan = {"mode": mode, "segments": [], "clips": [], "full": None, "settings": plan_settings(cfg, model)}
    classes = class_weights(cfg, model)
    multi = min(100, max(0, float(cfg.get("multi_crash_share", MULTI_SHARE * 100)))) / 100
    finishers = my_finishers(model, events) if cfg.get("show_finishers", True) else []
    timing = finisher_timing(cfg)
    feature = focus_share(cfg)
    if mode in ("short", "extended"):
        segs, params = choose_highlights(model, events, mode, cfg.get("extended_minutes"), weights, classes, finishers,
                                         multi, timing, feature=feature)
        plan["params"] = params
        plan["segments"] = segs
    elif mode == "social":
        plan["clips"] = choose_clips(model, events, int(cfg["social_clips"]),
                                     int(cfg["social_clip_seconds"]), weights, classes, multi, feature)
    elif mode == "full":
        hl = cfg.get("full_highlights", "short")
        if hl in ("short", "extended"):
            # One continuous recording can't show the same moment twice from another camera.
            segs, params = choose_highlights(model, events, hl, cfg.get("extended_minutes"), weights, classes,
                                             finishers, multi, timing, replays=False, feature=feature)
            plan["params"] = params
            plan["segments"] = segs
    for seg in plan["segments"] + plan["clips"]:
        if seg.get("replay"):
            seg["shots"] = replay_shots(seg, by_id, cams)
        else:
            seg["shots"] = shots_for_segment(seg, by_id, model, cams, lead=timing[0])
    if mode == "full":
        directed = plan["segments"]
        if not directed and finishers:  # no highlights cut, but still direct the finish
            directed = finish_segments(model, events, MODES["short"], finishers, timing)
            for seg in directed:
                seg["shots"] = shots_for_segment(seg, by_id, model, cams, lead=timing[0])
        shots, s, e = full_race_shots(model, events, cams, directed, weights, classes=classes, feature=feature)
        flagged = {g["id"] for g in finishers}
        plan["full"] = {"start": s, "end": e, "shots": shots, 
                        "events": [ev["id"] for ev in events
                                   if ev["type"] not in RUNNING and not ev.get("excluded")
                                   and (ev["type"] != "finisher" or ev["id"] in flagged)]}
    return plan


def plan_duration(plan):
    segs = plan["segments"]
    total = sum(s["end"] - s["start"] for s in segs)
    if segs and plan.get("params"):
        total += plan["params"]["intro"] + plan["params"]["outro"]
    return total


def screen_time(plan, events):
    """Rough seconds per category in the planned highlights (by each stretch's first moment)."""
    by_id = {e["id"]: e for e in events}
    out = {}
    for s in plan["segments"] + plan["clips"]:
        typ = by_id[s["events"][0]]["type"]
        typ = "finish" if typ == "finisher" else typ
        out[typ] = out.get(typ, 0) + s["end"] - s["start"]
    return out


def class_time(plan, events, model):
    """Rough seconds per class in the planned video, leaving out the start and finish."""
    by_id = {e["id"]: e for e in events}
    out = {c: 0.0 for c in model.classes_by_pace()}
    for s in plan["segments"] + plan["clips"]:
        ev = by_id[s["events"][0]]
        if ev["type"] in CATEGORIES:
            out[model.cars[ev["focus"]]["class_id"]] += s["end"] - s["start"]
    return {model.class_names[c]: v for c, v in out.items()}
