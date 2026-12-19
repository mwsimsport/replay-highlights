"""Offline end-to-end test: synthetic race -> moments -> plans -> overlays -> rendered videos.

Usage: python tests/run_offline_test.py <output folder> [--render] [--multiclass] [--size=1440p]
"""
import os
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.dirname(__file__))

from director import config, planner, render  # noqa: E402
from director.pipeline import Project  # noqa: E402
from synthetic import make_race  # noqa: E402


def fake_recording(path, duration):
    """A test-pattern 'OBS recording' with a running clock and a tone."""
    if os.path.exists(path):
        return
    subprocess.run([render.ffmpeg(), "-hide_banner", "-v", "error", "-y",
                    "-f", "lavfi", "-i", f"testsrc2=s=1280x720:r=30:d={duration}",
                    "-f", "lavfi", "-i", f"sine=f=330:d={duration}:sample_rate=48000",
                    "-c:v", "libx264", "-preset", "ultrafast", "-crf", "30", "-c:a", "aac", "-shortest", path],
                   check=True)


def main():
    out_root = sys.argv[1]
    do_render = "--render" in sys.argv
    multiclass = "--multiclass" in sys.argv
    size = next((a.split("=", 1)[1] for a in sys.argv if a.startswith("--size=")), "1080p")  # 1080p | 1440p | 4K
    os.makedirs(out_root, exist_ok=True)
    data = make_race(multiclass=multiclass)
    print(f"samples={len(data['samples'])} green={data['green_time']} checkered={data['checkered_time']}")

    results = {}
    for mode in ("short", "extended", "social", "full"):
        cfg = dict(config.DEFAULTS)
        cfg.update(mode=mode, output_dir=out_root, focus_drivers=["Kenji Sato"], extended_minutes=10,
                   social_clips=4, social_clip_seconds=30, full_highlights="short", output_size=size)
        folder = os.path.join(out_root, mode)
        p = Project(cfg, folder)
        p.set_data(data)
        if mode == "short":
            m = p.model
            print("lap times:", {k: round(v, 2) for k, v in m.lap_time.items()})
            print("finishers:", len(m.finish))
            kinds = {}
            for e in p.events:
                kinds[e["type"]] = kinds.get(e["type"], 0) + 1
            print("events:", kinds)
            for e in sorted(p.events, key=lambda e: -e["score"])[:8]:
                print(f"   {e['t']:7.1f}s {e['type']:9s} {e['score']:5.1f}  {e['label']}")
            print("classification:", [(m.cars[r['k']]['name'], r['gap']) for r in m.classification()[:5]])
        plan = p.make_plan()
        segs = plan["segments"] or plan["clips"]
        print(f"[{mode}] items={len(segs)} planned={planner.plan_duration(plan):.0f}s "
              f"full={'yes' if plan['full'] else 'no'}")
        for s in segs:
            assert s["end"] > s["start"], s
            assert s["shots"] and s["shots"][0]["t"] == round(s["start"], 2), s["shots"][:1]
        results[mode] = p

    if not do_render:
        return
    race_len = data["samples"][-1]["t"] + 5
    rec = os.path.join(out_root, "fake_recording.mp4")
    fake_recording(rec, race_len)
    log = print
    never = lambda: False  # noqa: E731

    # Pretend OBS recorded everything from race time 0.
    for mode, p in results.items():
        if mode == "extended":
            continue
        for item in p.plan["segments"] + p.plan["clips"] + ([p.plan["full"]] if p.plan["full"] else []):
            item["recording"] = rec
            item["rec_t0"] = 0.0
        outs = p.render_all(log, never)
        for o in outs:
            info = render.probe(o)
            print(f"[{mode}] {os.path.basename(o)}: {info['duration']:.1f}s {info['width']}x{info['height']} "
                  f"audio={info['has_audio']}")


if __name__ == "__main__":
    main()
