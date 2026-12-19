"""Broadcast-style overlays written as ASS subtitle files, burned in by ffmpeg."""
from bisect import bisect_right

from .model import display_name, full_name

FINAL = float("inf")  # results cards: the driver who brought the car home

FONT = "Bahnschrift"
WHITE = "#FFFFFF"
GREY = "#A9AFBC"
DARK = "#0D0F14"
DARK2 = "#1B1F28"
AMBER = "#FFB000"


def _bgr(hex_color):
    h = hex_color.lstrip("#")
    r, g, b = h[0:2], h[2:4], h[4:6]
    return f"&H{b}{g}{r}&".upper()


def _alpha(a):
    return f"&H{a:02X}&"


def int_to_hex(color_int):
    return "#{:06X}".format(int(color_int) & 0xFFFFFF)


def esc(text):
    return str(text).replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ")


def ts(sec):
    sec = max(0.0, sec)
    cs = int(round(sec * 100))
    h, rem = divmod(cs, 360000)
    m, rem = divmod(rem, 6000)
    s, cs = divmod(rem, 100)
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def fmt_lap(sec):
    if not sec or sec <= 0:
        return ""
    m, s = divmod(sec, 60)
    return f"{int(m)}:{s:06.3f}"


class ASS:
    def __init__(self, width, height):
        self.w, self.h = width, height
        self.lines = []

    def header(self, accent):
        return "\n".join([
            "[Script Info]",
            "ScriptType: v4.00+",
            f"PlayResX: {self.w}",
            f"PlayResY: {self.h}",
            "WrapStyle: 2",
            "ScaledBorderAndShadow: yes",
            "",
            "[V4+ Styles]",
            "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, "
            "Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, "
            "MarginL, MarginR, MarginV, Encoding",
            f"Style: Base,{FONT},30,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1",
            f"Style: Box,{FONT},40,&H00FFFFFF,&H000000FF,&H1A140F0D,&H00000000,-1,0,0,0,100,100,0.5,0,3,16,0,8,40,40,40,1",
            "",
            "[Events]",
            "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
        ])

    def add(self, start, end, text, layer=0, style="Base", margin_v=0):
        if end - start < 0.04:
            return
        self.lines.append(f"Dialogue: {layer},{ts(start)},{ts(end)},{style},,0,0,{margin_v},,{text}")

    def rect(self, start, end, x, y, w, h, color, alpha=0, layer=0, extra=""):
        self.add(start, end, f"{{\\an7\\pos({x},{y})\\p1\\bord0\\shad0\\1c{_bgr(color)}\\1a{_alpha(alpha)}{extra}}}"
                             f"m 0 0 l {w} 0 {w} {h} 0 {h}{{\\p0}}", layer)

    def text(self, start, end, x, y, text, size=30, color=WHITE, an=4, bold=False, layer=2, extra="", alpha=0):
        b = "\\b1" if bold else "\\b0"
        self.add(start, end, f"{{\\an{an}\\pos({x},{y})\\fs{size}{b}\\bord0\\shad0\\1c{_bgr(color)}\\1a{_alpha(alpha)}"
                             f"{extra}}}{esc(text)}", layer)

    def write(self, path, accent):
        with open(path, "w", encoding="utf-8-sig") as f:
            f.write(self.header(accent) + "\n" + "\n".join(self.lines) + "\n")


# ---- helpers ---------------------------------------------------------------------
def focus_timeline(shots):
    shots = sorted(shots or [], key=lambda s: s["t"])
    times = [s["t"] for s in shots]

    def at(t):
        i = bisect_right(times, t) - 1
        return shots[i]["car"] if i >= 0 else (shots[0]["car"] if shots else None)
    return at, shots


def lap_text(model, t):
    if t >= model.checkered:
        return "FINISH"
    lap = model.leader_lap(t)
    if t < model.green:
        return "FORMATION"
    total = model.laps_total
    if total:
        lap = min(max(lap, 1), total)
        return "FINAL LAP" if lap == total else f"LAP {lap} / {total}"
    return f"LAP {max(lap, 1)}"


def caption_window(ev):
    t = ev["t"]
    if ev["type"] == "battle":
        return ev.get("start_t", t) + 1.0, ev.get("start_t", t) + 6.0
    if ev["type"] == "start":
        return t - 0.5, t + 4.0
    if ev["type"] == "finish":
        return t - 0.5, t + 6.5
    if ev["type"] == "finisher":
        return t - 1.0, ev["end_t"] + 2.2
    return t - 2.5, t + 3.5


def caption_times(events):
    """[(event, start, end)], with finish captions handing over to the next instead of piling up."""
    out = []
    for ev in sorted(events, key=lambda e: e["t"]):
        a, b = caption_window(ev)
        if ev["type"] == "finisher" and out and out[-1][0]["type"] in ("finish", "finisher"):
            prev, pa, pb = out[-1]
            a = max(a, prev.get("end_t", prev["t"]) + 0.7)
            out[-1] = (prev, pa, min(pb, a))
        out.append((ev, a, b))
    return out


def board_rows(order, rows, pinned, page):
    """[(position, car)] to show: the top `pinned`, then one page of everyone else."""
    ranked = list(enumerate(order, 1))
    rows = max(1, rows)
    if len(ranked) <= rows:
        return ranked
    pinned = min(max(0, pinned), rows - 1)
    size = rows - pinned
    rest = ranked[pinned:]
    pages = -(-len(rest) // size)
    start = min((page % pages) * size, len(rest) - size)  # keep the last page full
    return ranked[:pinned] + rest[start:start + size]


# ---- widescreen overlay for a stretch of race time -------------------------------------
def build_overlay(model, cfg, t0, t1, shots, events, path, width=1920, height=1080, board_clock=0.0, replay=False):
    """Overlay for race time t0..t1; output times are relative to t0.

    board_clock: seconds of video before this stretch, so the leaderboard keeps cycling across cuts.
    """
    ass = ASS(width, height)
    accent = cfg.get("accent_color", "#E10600")
    focus_at, shots = focus_timeline(shots)
    dur = t1 - t0
    sx = width / 1920.0

    def S(v):
        return int(round(v * sx))

    # Leaderboard tower
    if cfg.get("overlay_leaderboard", True):
        rows_n, pinned = int(cfg.get("board_rows", 15)), int(cfg.get("board_pinned", 5))
        page_s = max(2.0, float(cfg.get("board_page_seconds", 6)))
        split = S(6)  # small gap between the pinned places and the cycling ones
        x0, y0, w, hh, rh = S(36), S(110), S(330), S(42), S(34)
        blocks = []
        step = 0.5
        t = t0
        while t < t1 + 1e-6:
            i = model.idx_at(t)
            f = focus_at(t)
            cls = model.cars[f]["class_id"] if (model.multiclass and f is not None) else None
            full_order = model.order(i, cls)
            order = board_rows(full_order, rows_n, pinned, int((board_clock + t - t0) // page_s))
            cycling = len(full_order) > rows_n
            s = model.samples[i]
            key = (tuple(order), f, lap_text(model, t), tuple(s["pit"][k] for _, k in order), cls, cycling)
            if blocks and blocks[-1]["key"] == key:
                blocks[-1]["end"] = t + step
            else:
                blocks.append({"key": key, "start": t, "end": t + step})
            t += step
        for b in blocks:
            order, f, lt, pits, cls, cycling = b["key"]
            a, e = b["start"] - t0, min(b["end"], t1) - t0
            ass.rect(a, e, x0, y0, w, hh, DARK, 0x10, layer=0)
            ass.rect(a, e, x0, y0 + hh - S(4), w, S(4), accent, 0, layer=1)
            ass.text(a, e, x0 + S(14), y0 + hh // 2 - S(1), lt, S(24), WHITE, an=4, bold=True)
            if cls is not None and order:
                c = model.cars[order[0][1]]
                ass.text(a, e, x0 + w - S(12), y0 + hh // 2 - S(1), c["class_name"], S(20),
                         int_to_hex(c["class_color"]), an=6, bold=True)
            for r, (pos, k) in enumerate(order):
                y = y0 + hh + r * rh + (split if cycling and r >= pinned else 0)
                is_focus = k == f
                ass.rect(a, e, x0, y, w, rh, accent if is_focus else DARK, 0x00 if is_focus else (0x30 if r % 2 else 0x22), layer=0)
                ass.rect(a, e, x0, y, S(44), rh, DARK2 if not is_focus else DARK, 0x10, layer=1)
                ass.text(a, e, x0 + S(22), y + rh // 2, str(pos), S(22), WHITE, an=5, bold=True)
                if model.multiclass:
                    ass.rect(a, e, x0 + S(44), y, S(5), rh, int_to_hex(model.cars[k]["class_color"]), 0, layer=1)
                ass.text(a, e, x0 + S(60), y + rh // 2, display_name(model.driver(k, b["start"])), S(22), WHITE, an=4,
                         bold=is_focus)
                if pits[r]:
                    ass.text(a, e, x0 + w - S(12), y + rh // 2, "PIT", S(20), AMBER, an=6, bold=True)
                else:
                    ass.text(a, e, x0 + w - S(12), y + rh // 2, "#" + model.cars[k]["number"], S(20),
                             WHITE if is_focus else GREY, an=6)

    # Driver tag (lower third) whenever the camera moves to a new car
    if cfg.get("overlay_driver_tag", True) and shots:
        changes = []
        prev = None
        for sh in shots:
            if sh["t"] > t1:
                break
            if sh["car"] != prev:
                changes.append((max(sh["t"], t0), sh["car"]))
                prev = sh["car"]
        for n, (st, k) in enumerate(changes):
            nxt = changes[n + 1][0] if n + 1 < len(changes) else t1
            a = st - t0 + 0.4
            e = min(a + 5.0, nxt - t0, dur)
            if e - a < 2.0:
                continue
            c = model.cars[k]
            pos = model.shown_pos(st + 0.4, k)
            x, y, w, h = S(36), S(930), S(660), S(96)
            fad = "\\fad(200,250)"
            ass.rect(a, e, x, y, w, h, DARK, 0x10, layer=3, extra=fad)
            ass.rect(a, e, x, y, S(110), h, accent, 0, layer=4, extra=fad)
            ass.text(a, e, x + S(55), y + h // 2, f"P{pos}" if pos < 99 else "–", S(44), WHITE, an=5, bold=True,
                     layer=5, extra=fad)
            ass.text(a, e, x + S(130), y + S(32), f"#{c['number']}  {full_name(model.driver(k, st + 0.4)).upper()}", S(34), WHITE,
                     an=4, bold=True, layer=5, extra=fad)
            sub = " · ".join(v for v in ([c["class_name"]] if model.multiclass else []) + [c["team"] or c["car"]] if v)
            if sub:
                ass.text(a, e, x + S(130), y + S(70), sub, S(24), GREY, an=4, layer=5, extra=fad)
            if model.multiclass:
                ass.rect(a, e, x, y + h, w, S(5), int_to_hex(c["class_color"]), 0, layer=4, extra=fad)

    # Captions
    if cfg.get("overlay_captions", True):
        for ev, cs, ce in caption_times(events):
            if ce < t0 or cs > t1:
                continue
            a, e = max(cs, t0) - t0, min(ce, t1) - t0
            fad = "\\fad(80,80)" if ev["type"] == "finisher" else "\\fad(250,300)"
            label = ("REPLAY  ·  " if replay else "") + ev["label"]
            ass.add(a, e, f"{{{fad}\\fs{S(36)}}}{esc(label)}", layer=6, style="Box", margin_v=S(36))

    if replay:  # badge so it's clear this is a look back, not live
        bw, bh, bx, by = S(190), S(52), width - S(36) - S(190), S(36)
        ass.rect(0, dur, bx, by, bw, bh, accent, 0, layer=7, extra="\\fad(200,200)")
        ass.text(0, dur, bx + bw // 2, by + bh // 2, "REPLAY", S(30), WHITE, an=5, bold=True, layer=8,
                 extra="\\fad(200,200)")

    if cfg.get("branding"):
        ass.text(0, dur, width - S(36), height - S(30), cfg["branding"], S(26), WHITE, an=3, bold=True, layer=6,
                 alpha=0x40)
    ass.write(path, accent)


# ---- vertical (9:16) overlay ---------------------------------------------------------
def build_vertical_overlay(model, cfg, t0, t1, shots, events, path, width=1080, height=1920):
    ass = ASS(width, height)
    accent = cfg.get("accent_color", "#E10600")
    dur = t1 - t0
    video_top = (height - width * 9 // 16) // 2
    video_bottom = video_top + width * 9 // 16

    title = cfg.get("event_title") or model.data.get("track", "")
    outline = "\\bord3\\3c&H000000&\\3a&H40&"
    if cfg.get("branding"):
        ass.text(0, dur, width // 2, video_top - 330, cfg["branding"].upper(), 54, WHITE, an=5, bold=True,
                 extra=outline)
    if title:
        ass.text(0, dur, width // 2, video_top - 260, title, 34, WHITE, an=5, extra=outline)
    ass.rect(0, dur, width // 2 - 60, video_top - 225, 120, 6, accent, 0, layer=1)

    if cfg.get("overlay_captions", True):
        for ev in events:
            cs, ce = caption_window(ev)
            if ce < t0 or cs > t1:
                continue
            a, e = max(cs, t0) - t0, min(ce, t1) - t0
            ass.add(a, e, f"{{\\an5\\pos({width // 2},{video_top - 110})\\fad(250,300)\\fs40}}{esc(ev['label'])}",
                    layer=6, style="Box")

    if cfg.get("overlay_driver_tag", True) and shots:
        focus_at, shots = focus_timeline(shots)
        prev, changes = None, []
        for sh in shots:
            if sh["car"] != prev and sh["t"] <= t1:
                changes.append((max(sh["t"], t0), sh["car"]))
                prev = sh["car"]
        for n, (st, k) in enumerate(changes):
            nxt = changes[n + 1][0] if n + 1 < len(changes) else t1
            a, e = st - t0, nxt - t0
            c = model.cars[k]
            pos = model.shown_pos(st + 0.4, k)
            y = video_bottom + 90
            ass.rect(a, e, 90, y - 50, width - 180, 100, DARK, 0x10, layer=3)
            ass.rect(a, e, 90, y - 50, 130, 100, accent, 0, layer=4)
            ass.text(a, e, 155, y, f"P{pos}" if pos < 99 else "–", 46, WHITE, an=5, bold=True, layer=5)
            ass.text(a, e, 245, y - 12, full_name(model.driver(k, FINAL)).upper(), 38, WHITE, an=4, bold=True, layer=5)
            ass.text(a, e, 245, y + 28, f"#{c['number']}  {c['team'] or c['car']}", 24, GREY, an=4, layer=5)
        ass.text(0, dur, width // 2, video_bottom + 230, lap_text(model, t0), 30, WHITE, an=5, bold=True,
                 extra=outline)
    ass.write(path, accent)


# ---- title + results cards ---------------------------------------------------------
def build_intro_card(model, cfg, dur, path, heading="RACE HIGHLIGHTS"):
    ass = ASS(1920, 1080)
    accent = cfg.get("accent_color", "#E10600")
    d = model.data
    track = d.get("track", "")
    classes = []
    for c in model.cars:
        if c["class_name"] and c["class_name"] not in classes:
            classes.append(c["class_name"])
    fad = "\\fad(400,400)"
    ass.rect(0, dur, 160, 400, 14, 280, accent, 0, layer=1, extra=fad)
    ass.text(0, dur, 210, 430, heading, 40, accent, an=7, bold=True, extra=fad)
    ass.text(0, dur, 206, 480, track.upper(), 92, WHITE, an=7, bold=True, extra=fad)
    sub = cfg.get("event_title") or d.get("track_config") or ""
    if sub:
        ass.text(0, dur, 210, 595, sub, 40, WHITE, an=7, extra=fad)
    info = " · ".join(x for x in [d.get("date", ""), " / ".join(classes[:4]),
                                   f"{model.laps_total} LAPS" if model.laps_total else ""] if x)
    ass.text(0, dur, 210, 650, info, 30, GREY, an=7, extra=fad)
    if cfg.get("branding"):
        ass.text(0, dur, 1760, 1010, cfg["branding"].upper(), 34, WHITE, an=3, bold=True, extra=fad)
    ass.write(path, accent)


def build_results_card(model, cfg, dur, path, max_rows=15):
    """Results: the top of the field, plus everyone in the user's class. Returns the card's length in seconds."""
    ass = ASS(1920, 1080)
    accent = cfg.get("accent_color", "#E10600")
    everyone = model.my_class if cfg.get("show_finishers", True) else None
    pages = []
    if model.multiclass or everyone is None:
        pages.append(("RACE RESULTS", model.classification()[:max_rows], model.multiclass))
    if everyone is not None:
        heading = f"{model.class_names[everyone]} RESULTS" if model.multiclass else "RACE RESULTS"
        pages.append((heading, model.classification(everyone), False))
    dur = max(dur, 7.0 * len(pages))
    each = dur / len(pages)
    for n, (heading, rows, show_class) in enumerate(pages):
        _results_page(ass, model, accent, n * each, (n + 1) * each, heading, rows, show_class, max_rows)
    if cfg.get("branding"):
        ass.text(0, dur, 1760, 1030, cfg["branding"].upper(), 30, WHITE, an=3, bold=True, extra="\\fad(400,400)")
    ass.write(path, accent)
    return dur


def _results_page(ass, model, accent, a, b, heading, rows, show_class, max_rows):
    fad = "\\fad(400,400)"
    ass.rect(a, b, 160, 80, 12, 74, accent, 0, layer=1, extra=fad)
    ass.text(a, b, 196, 82, heading.upper(), 58, WHITE, an=7, bold=True, extra=fad)
    ass.text(a, b, 1760, 100, model.data.get("track", "").upper(), 30, GREY, an=9, extra=fad)
    has_best = any(r["best"] for r in rows)
    y = 200
    if len(rows) <= max_rows:
        per_col, width, rh, size = len(rows), 1600, 54 if len(rows) <= 12 else 50, 28
        cols = {"pos": 40, "num": 130, "name": 240, "cls": 900, "gap": 1280, "best": 1585}
        lefts = [160]
    else:  # a big field goes in two columns so everyone fits
        per_col, width = -(-len(rows) // 2), 790
        rh = min(50, 790 // per_col)
        size = min(25, rh - 12)
        cols = {"pos": 32, "num": 100, "name": 145, "gap": 625, "best": 780}
        lefts = [160, 970]
    for x0 in lefts:
        for label, key, an in [("POS", "pos", 5), ("#", "num", 5), ("DRIVER", "name", 4),
                               ("CLASS" if show_class else "", "cls", 4), ("GAP", "gap", 6),
                               ("BEST LAP" if has_best else "", "best", 6)]:
            if label:
                ass.text(a, b, x0 + cols[key], y - 26, label, 22 if len(lefts) == 1 else 18, GREY, an=an, bold=True,
                         extra=fad)
    for n, r in enumerate(rows):
        k = r["k"]
        c = model.cars[k]
        x0, line = lefts[n // per_col], n % per_col
        yy = y + line * rh
        h = rh - (6 if rh > 40 else 3)
        cy = yy + h // 2
        mine = k == model.me
        ass.rect(a, b, x0, yy, width, h, DARK if line % 2 == 0 else DARK2, 0x18, layer=0, extra=fad)
        ass.rect(a, b, x0, yy, 2 * cols["pos"], h, accent if n == 0 or mine else DARK2, 0, layer=1, extra=fad)
        ass.text(a, b, x0 + cols["pos"], cy, str(n + 1), size, WHITE, an=5, bold=True, extra=fad)
        ass.text(a, b, x0 + cols["num"], cy, c["number"], size - 2, GREY, an=5, extra=fad)
        ass.text(a, b, x0 + cols["name"], cy, full_name(model.driver(k, FINAL)).upper(), size, WHITE, an=4, bold=n == 0 or mine,
                 extra=fad)
        if show_class:
            ass.rect(a, b, x0 + cols["cls"] - 16, yy + 8, 6, h - 16, int_to_hex(c["class_color"]), 0, layer=1, extra=fad)
            ass.text(a, b, x0 + cols["cls"], cy, c["class_name"], size - 4, WHITE, an=4, extra=fad)
        ass.text(a, b, x0 + cols["gap"], cy, r["gap"], size - 2, WHITE, an=6, extra=fad)
        ass.text(a, b, x0 + cols["best"], cy, fmt_lap(r["best"]), size - 2, GREY, an=6, extra=fad)


def build_blank(dur, path, cfg):
    ass = ASS(1920, 1080)
    ass.write(path, cfg.get("accent_color", "#E10600"))
