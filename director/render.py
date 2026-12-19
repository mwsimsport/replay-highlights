"""Cut, overlay and join video with ffmpeg."""
import glob
import json
import os
import re
import shutil
import subprocess

NO_WINDOW = 0x08000000 if os.name == "nt" else 0
FPS = 60
# Output size setting → widescreen frame. Overlays are laid out at 1920x1080 and libass scales them to the frame.
SIZES = {"1080p": (1920, 1080), "1440p": (2560, 1440), "4K": (3840, 2160)}


def frame(cfg, vertical=False):
    """(width, height) of the finished video for the Output size setting; vertical clips are the same turned 90°."""
    w, h = SIZES.get((cfg or {}).get("output_size"), SIZES["1080p"])
    return (h, w) if vertical else (w, h)


class RenderError(RuntimeError):
    pass


def _find(tool):
    p = shutil.which(tool)
    if p:
        return p
    base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet")
    for pattern in (os.path.join(base, "Links", tool + ".exe"),
                    os.path.join(base, "Packages", "Gyan.FFmpeg*", "*", "bin", tool + ".exe"),
                    os.path.join("C:\\", "ffmpeg", "bin", tool + ".exe")):
        hits = sorted(glob.glob(pattern))
        if hits:
            return hits[-1]
    raise RenderError(f"{tool} not found. Install it with: winget install -e --id Gyan.FFmpeg")


def ffmpeg():
    return _find("ffmpeg")


def ffprobe():
    return _find("ffprobe")


def probe(path):
    out = subprocess.run([ffprobe(), "-v", "error", "-show_streams", "-show_format", "-of", "json", path],
                         capture_output=True, text=True, creationflags=NO_WINDOW)
    if out.returncode != 0:
        raise RenderError(f"Can't read video {path}: {out.stderr.strip()[:300]}")
    info = json.loads(out.stdout)
    streams = info.get("streams", [])
    v = next((s for s in streams if s.get("codec_type") == "video"), None)
    return {
        "duration": float(info.get("format", {}).get("duration", 0) or 0),
        "has_audio": any(s.get("codec_type") == "audio" for s in streams),
        "width": int(v["width"]) if v else 0,
        "height": int(v["height"]) if v else 0,
    }


def peak_volume(path):
    """Loudest level in dB, or None if it can't be read."""
    out = subprocess.run([ffmpeg(), "-hide_banner", "-nostats", "-vn", "-i", path, "-map", "0:a:0",
                          "-af", "volumedetect", "-f", "null", "-"],
                         capture_output=True, text=True, creationflags=NO_WINDOW)
    m = re.search(r"max_volume: (-?[\d.]+) dB", out.stderr)
    return float(m.group(1)) if m else None


_encoder_cache = {}


def encoder_args(cfg):
    choice = cfg.get("encoder", "auto")
    q = str(int(cfg.get("quality", 19)))
    if choice == "auto":
        if "nvenc" not in _encoder_cache:
            test = subprocess.run([ffmpeg(), "-hide_banner", "-v", "error", "-f", "lavfi", "-i",
                                   "color=s=320x240:d=0.2", "-c:v", "h264_nvenc", "-f", "null", "-"],
                                  capture_output=True, creationflags=NO_WINDOW)
            _encoder_cache["nvenc"] = test.returncode == 0
        choice = "nvenc" if _encoder_cache["nvenc"] else "x264"
    if choice == "nvenc":
        v = ["-c:v", "h264_nvenc", "-preset", "p5", "-rc", "vbr", "-cq", q, "-b:v", "0", "-profile:v", "high"]
    else:
        v = ["-c:v", "libx264", "-preset", "medium", "-crf", q]
    return v + ["-pix_fmt", "yuv420p", "-r", str(FPS), "-g", str(FPS * 2),
                "-c:a", "aac", "-b:a", "192k", "-ar", "48000", "-ac", "2", "-video_track_timescale", "90000"]


def run(args, cwd, log=None, duration=None, label=""):
    cmd = [ffmpeg(), "-hide_banner", "-y", "-v", "error", "-progress", "pipe:1", "-nostats"] + args
    proc = subprocess.Popen(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                            creationflags=NO_WINDOW)
    last_pct = -1
    for line in proc.stdout:
        if duration and log and line.startswith("out_time_us="):
            try:
                done = int(line.split("=")[1]) / 1e6
            except ValueError:
                continue
            pct = int(100 * done / duration) // 10 * 10
            if pct > last_pct and duration > 90:
                last_pct = pct
                log(f"  {label} {min(pct, 100)}%")
    err = proc.stderr.read()
    proc.wait()
    if proc.returncode != 0:
        raise RenderError(f"ffmpeg failed ({label}): {err.strip()[-800:]}")


def _fade(dur, fade):
    if fade <= 0 or dur <= 2 * fade:
        return "", ""
    v = f",fade=t=in:st=0:d={fade},fade=t=out:st={dur - fade:.3f}:d={fade}"
    a = f"afade=t=in:st=0:d={fade},afade=t=out:st={dur - fade:.3f}:d={fade}"
    return v, a


def encode_clip(cfg, src, start, dur, ass_name, out, cwd, vertical=False, fade=0.3, log=None, label=""):
    """Cut [start, start+dur] from src (seconds into the file), burn ASS overlay, encode."""
    info = probe(src)
    start = max(0.0, start)
    if info["duration"] and start + dur > info["duration"] + 0.5:
        dur = max(1.0, info["duration"] - start)
    vf_fade, af = _fade(dur, fade)
    ass = f",ass={ass_name}" if ass_name else ""
    w, h = frame(cfg, vertical)
    if vertical:
        blur = round(40 * w / 1080)
        filt = (f"[0:v]fps={FPS},split=2[a][b];"
                f"[a]scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},gblur=sigma={blur},"
                f"eq=brightness=-0.12[bg];[b]scale={w}:-2:flags=lanczos[fg];"
                f"[bg][fg]overlay=(W-w)/2:(H-h)/2,setsar=1{ass}{vf_fade}[v]")
    else:
        filt = (f"[0:v]scale={w}:{h}:flags=lanczos:force_original_aspect_ratio=decrease,"
                f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,fps={FPS},setsar=1{ass}{vf_fade}[v]")
    args = ["-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", src]
    if info["has_audio"]:
        filt += f";[0:a:0]aresample=48000{',' + af if af else ''}[a]"
    else:
        args += ["-f", "lavfi", "-t", f"{dur:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
        filt += ";[1:a]anull[a]"
    args += ["-filter_complex", filt, "-map", "[v]", "-map", "[a]"] + encoder_args(cfg) + ["-t", f"{dur:.3f}", out]
    run(args, cwd, log, dur, label)
    return out


def encode_card(cfg, ass_name, dur, out, cwd, background="0x0B0D12", vertical=False):
    size = "{}x{}".format(*frame(cfg, vertical))
    vf, af = _fade(dur, 0.4)
    args = ["-f", "lavfi", "-i", f"color=c={background}:s={size}:r={FPS}:d={dur}",
            "-f", "lavfi", "-t", str(dur), "-i", "anullsrc=r=48000:cl=stereo",
            "-filter_complex", f"[0:v]ass={ass_name}{vf}[v]", "-map", "[v]", "-map", "1:a"] \
        + encoder_args(cfg) + ["-t", str(dur), out]
    run(args, cwd, label="card")
    return out


def concat(files, out, cwd):
    list_name = os.path.splitext(os.path.basename(out))[0] + "_list.txt"
    list_path = os.path.join(cwd, list_name)
    with open(list_path, "w", encoding="utf-8") as f:
        for p in files:
            f.write("file '" + os.path.abspath(p).replace("\\", "/").replace("'", "'\\''") + "'\n")
    run(["-f", "concat", "-safe", "0", "-i", list_name, "-c", "copy", "-movflags", "+faststart", out], cwd,
        label="join")
    return out
