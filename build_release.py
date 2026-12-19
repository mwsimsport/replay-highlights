"""Build the shareable app: release\\Replay Highlights <version>.zip

Run with:  python build_release.py   (needs: pip install pyinstaller pyirsdk obsws-python)
Your friends need nothing but the zip; FFmpeg is offered on first start.
"""
import os
import pathlib
import shutil
import subprocess
import sys
import tempfile
import zipfile

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from director import __version__  # noqa: E402

NAME = "Replay Highlights"
OUT = HERE / "release"


def make_icon(path):
    """A simple red clapper-style icon, drawn with Tk so no extra packages are needed."""
    try:
        from PIL import Image, ImageDraw
    except ImportError:
        return None
    img = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((8, 8, 248, 248), 44, fill=(225, 6, 0))
    d.polygon([(96, 70), (96, 186), (190, 128)], fill="white")
    img.save(path, sizes=[(16, 16), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    return path


def main():
    work = pathlib.Path(tempfile.mkdtemp(prefix="rd_build_"))
    icon = make_icon(work / "icon.ico")
    cmd = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--windowed", "--onedir",
           "--name", NAME, "--distpath", str(work / "dist"), "--workpath", str(work / "build"),
           "--specpath", str(work), "--paths", str(HERE),
           "--hidden-import", "irsdk", "--collect-submodules", "obsws_python",
           str(HERE / "Replay Highlights.pyw")]
    if icon:
        cmd[3:3] = ["--icon", str(icon)]
    subprocess.run(cmd, check=True)
    app = work / "dist" / NAME
    shutil.copy(HERE / "FRIENDS README.txt", app / "READ ME FIRST.txt")
    OUT.mkdir(exist_ok=True)
    zip_path = OUT / f"{NAME} {__version__}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for f in app.rglob("*"):
            z.write(f, pathlib.Path(NAME) / f.relative_to(app))
    shutil.rmtree(OUT / NAME, ignore_errors=True)
    shutil.copytree(app, OUT / NAME)
    shutil.rmtree(work, ignore_errors=True)
    print(f"built {zip_path} ({zip_path.stat().st_size / 1e6:.0f} MB)")


if __name__ == "__main__":
    main()
