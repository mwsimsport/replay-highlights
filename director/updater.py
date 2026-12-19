"""Updates from GitHub Releases.

On start the packaged app asks GitHub for the latest release. If it's newer, the user is asked; on yes the
zip is downloaded and unpacked, a small script waits for the app to close, copies the new files over the old
ones and starts it again. Settings live in %APPDATA%\\Replay Highlights, so they are untouched.
"""
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

from . import __repo__, __version__

API = "https://api.github.com/repos/{}/releases/latest"
AGENT = "Replay-Highlights-updater"


def parse(v):
    """'v1.2.3' → (1, 2, 3)."""
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:3]) or (0,)


def frozen():
    return bool(getattr(sys, "frozen", False))


def app_dir():
    return pathlib.Path(sys.executable).resolve().parent


def latest(repo=None, timeout=8):
    """The newest release as {'version', 'zip', 'page', 'notes'}, or None. Raises on network errors."""
    repo = repo or __repo__
    if not repo:
        return None
    req = urllib.request.Request(API.format(repo), headers={"User-Agent": AGENT,
                                                            "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        rel = json.load(r)
    zips = [a for a in rel.get("assets", []) if a.get("name", "").lower().endswith(".zip")]
    return {"version": rel.get("tag_name", "").lstrip("vV"), "zip": zips[0]["browser_download_url"] if zips else None,
            "page": rel.get("html_url"), "notes": (rel.get("body") or "").strip()}


def newer(rel, current=__version__):
    return bool(rel and rel.get("zip") and parse(rel["version"]) > parse(current))


def writable(folder):
    try:
        probe = pathlib.Path(folder) / ".update_probe"
        probe.write_text("x")
        probe.unlink()
        return True
    except OSError:
        return False


def download(url, progress=None):
    """Download and unpack the release zip. Returns the folder holding the new app (with the exe in it)."""
    work = pathlib.Path(tempfile.mkdtemp(prefix="replay_highlights_update_"))
    zpath = work / "update.zip"
    req = urllib.request.Request(url, headers={"User-Agent": AGENT})
    with urllib.request.urlopen(req, timeout=30) as r, open(zpath, "wb") as f:
        total = int(r.headers.get("Content-Length") or 0)
        done = 0
        while True:
            chunk = r.read(1 << 16)
            if not chunk:
                break
            f.write(chunk)
            done += len(chunk)
            if progress and total:
                progress(done / total)
    out = work / "new"
    with zipfile.ZipFile(zpath) as z:
        for name in z.namelist():  # never write outside the folder
            target = (out / name).resolve()
            if out.resolve() not in target.parents and target != out.resolve():
                raise ValueError("bad file in update zip: " + name)
        z.extractall(out)
    exe = next(out.rglob("Replay Highlights.exe"), None)
    if not exe:
        raise ValueError("the update zip has no Replay Highlights.exe")
    return exe.parent


def install(new_dir, target=None, pid=None, restart=True):
    """Start the swap script. The caller must quit right after so the files can be replaced."""
    target = pathlib.Path(target or app_dir())
    pid = pid or os.getpid()
    exe = target / "Replay Highlights.exe"
    new_dir = pathlib.Path(new_dir)
    work = next((p for p in new_dir.parents if p.name.startswith("replay_highlights_update_")), new_dir.parent)
    script = work / "swap.cmd"
    lines = [
        "@echo off",
        ":wait",
        f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul && (ping -n 2 127.0.0.1 >nul & goto wait)',
        f'robocopy "{new_dir}" "{target}" /E /R:5 /W:1 /NFL /NDL /NJH /NJS /NP >nul',
    ]
    if restart:
        lines.append(f'start "" "{exe}"')
    lines.append(f'cd /d "{target.parent}" & rmdir /s /q "{work}"')
    script.write_text("\r\n".join(lines) + "\r\n", encoding="mbcs")
    # a hidden console, not DETACHED_PROCESS: robocopy and timeout do nothing without a console
    subprocess.Popen(["cmd", "/c", str(script)], cwd=str(target.parent), creationflags=subprocess.CREATE_NO_WINDOW,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                     close_fds=True)


def cleanup_old():
    """Remove leftover download folders from earlier updates."""
    for p in pathlib.Path(tempfile.gettempdir()).glob("replay_highlights_update_*"):
        shutil.rmtree(p, ignore_errors=True)
