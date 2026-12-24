"""User settings, stored as settings.json next to the app (or, for the packaged .exe, in the user's AppData)."""
import json
import os
import pathlib
import sys

if getattr(sys, "frozen", False):  # packaged with PyInstaller: the exe's folder may not be writable
    APP_DIR = pathlib.Path(os.environ.get("APPDATA") or pathlib.Path.home()) / "Replay Highlights"
    APP_DIR.mkdir(parents=True, exist_ok=True)
else:
    APP_DIR = pathlib.Path(__file__).resolve().parent.parent
SETTINGS_FILE = APP_DIR / "settings.json"
OBS_MUTES_FILE = APP_DIR / "obs_mutes.json"  # only exists while recording

DEFAULTS = {
    # OBS (obs-websocket v5, built into OBS 28+)
    "obs_host": "localhost",
    "obs_port": 4455,
    "obs_password": "",
    "obs_auto_password": True,  # read the password from OBS's own websocket config

    "obs_solo_iracing": True,   # record one copy of iRacing's sound and mute everything else meanwhile

    "output_dir": str(pathlib.Path.home() / "Videos" / "Replay Highlights"),

    # What to make
    "mode": "short",            # short | extended | social | full
    "extended_minutes": 12,     # 10-15
    "social_clips": 5,
    "social_clip_seconds": 40,  # 30-60
    "social_vertical": True,
    "social_widescreen": True,
    "full_highlights": "short",  # short | extended | none

    # Overlays
    "overlay_leaderboard": True,
    "overlay_driver_tag": True,
    "overlay_captions": True,
    "overlay_cards": True,       # intro title card + results card
    "board_rows": 15,            # rows on the leaderboard
    "board_pinned": 5,           # top places that always stay; the other rows cycle through the field
    "board_page_seconds": 6,     # how long each page of the cycle stays up
    "branding": "",              # asked for on first start
    "event_title": "",
    "accent_color": "#E10600",

    # What to show: relative share of screen time, 0 (never) to 10
    "weight_overtake": 8,
    "weight_battle": 6,
    "weight_incident": 6,
    "weight_leader": 2,
    "weight_field": 1,
    "multi_crash_share": 50,     # % of the video (or clips) crashes involving several cars may fill first; 0 = no priority
    "class_weights": {},         # multiclass: class name -> 0..10 share of screen time (missing = 5)
    "finisher_seconds": 6,       # how long each car in your class is shown as it takes the flag (3-12)
    "show_finishers": True,      # show every car in your class crossing the line, and list them in the results
    "my_user_id": 0,             # your iRacing customer id; read from iRacing, or picked in the app

    # Directing
    "focus_drivers": [],         # iRacing UserNames to favour
    "focus_share": 50,           # % of the highlights they get, as far as they have moments for it
    "camera_groups": [],         # enabled camera group names; empty = sensible defaults
    "battle_gap": 1.0,           # seconds between cars to count as a battle

    # Encoding
    "encoder": "auto",           # auto | nvenc | x264
    "output_size": "1080p",      # 1080p | 1440p | 4K (render.SIZES)
    "quality": 19,               # lower = better (CQ/CRF)
}


def load():
    cfg = dict(DEFAULTS)
    try:
        with open(SETTINGS_FILE, "r", encoding="utf-8") as f:
            cfg.update(json.load(f))
    except FileNotFoundError:
        pass
    except (OSError, ValueError):
        pass
    return cfg


def save(cfg):
    tmp = SETTINGS_FILE.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    os.replace(tmp, SETTINGS_FILE)


def obs_websocket_file():
    return pathlib.Path(os.environ.get("APPDATA", "")) / "obs-studio" / "plugin_config" / "obs-websocket" / "config.json"


def enable_obs_websocket():
    """Turn on OBS's WebSocket server in its own settings file (OBS must be closed, or it overwrites it).

    Keeps an existing port and password; makes a random password if there isn't one.
    """
    import secrets
    path = obs_websocket_file()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        data = {}
    data["server_enabled"] = True
    data.setdefault("server_port", 4455)
    if not data.get("server_password"):
        data["server_password"] = secrets.token_urlsafe(12)
        data["auth_required"] = True
    data.setdefault("alerts_enabled", False)
    data["first_load"] = False  # skip OBS's "WebSocket server is new" pop-up
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=4)
    os.replace(tmp, path)


def obs_websocket_config():
    """Return OBS's own websocket settings (enabled, port, password) if present."""
    path = obs_websocket_file()
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    return {
        "enabled": bool(data.get("server_enabled")),
        "port": int(data.get("server_port", 4455)),
        "auth": bool(data.get("auth_required")),
        "password": data.get("server_password", ""),
    }


def obs_connection(cfg):
    """(host, port, password) to use for OBS."""
    host, port, password = cfg["obs_host"], int(cfg["obs_port"]), cfg["obs_password"]
    if cfg.get("obs_auto_password"):
        ws = obs_websocket_config()
        if ws:
            port = ws["port"]
            password = ws["password"] if ws["auth"] else ""
    return host, port, password
