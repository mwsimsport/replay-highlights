"""Control OBS recording directly over obs-websocket (no fake hotkeys)."""
import json
import logging
import os
import subprocess
import time

import obsws_python

logging.getLogger("obsws_python").setLevel(logging.CRITICAL)


class OBSError(RuntimeError):
    pass


def obs_exe():
    """Path to obs64.exe, from OBS's install record or the usual folder, or None."""
    folders = []
    try:
        import winreg
        for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
            try:
                with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\OBS Studio", 0, winreg.KEY_READ | view) as k:
                    folders.append(winreg.QueryValue(k, None))
            except OSError:
                pass
    except ImportError:
        pass
    folders += [os.path.join(os.environ.get(v, ""), "obs-studio") for v in ("ProgramFiles", "ProgramFiles(x86)")]
    for f in folders:
        exe = os.path.join(f, "bin", "64bit", "obs64.exe")
        if f and os.path.exists(exe):
            return exe
    return None


def obs_running():
    out = subprocess.run(["tasklist", "/FI", "IMAGENAME eq obs64.exe", "/NH"], capture_output=True, text=True,
                         creationflags=0x08000000)
    return "obs64.exe" in out.stdout.lower()


def close_obs(timeout=20):
    """Ask OBS to close (like clicking its X) and wait. True once it has gone."""
    if not obs_running():
        return True
    subprocess.run(["taskkill", "/IM", "obs64.exe"], capture_output=True, creationflags=0x08000000)
    for _ in range(timeout * 2):
        time.sleep(0.5)
        if not obs_running():
            time.sleep(1.0)  # let it finish writing its settings before we change them
            return True
    return False


def open_obs():
    """Start OBS. Returns 'running', 'started' or 'missing'."""
    if obs_running():
        return "running"
    exe = obs_exe()
    if not exe:
        return "missing"
    # OBS has to be started from its own folder or it can't find its files.
    subprocess.Popen([exe], cwd=os.path.dirname(exe), creationflags=0x00000008)  # DETACHED_PROCESS
    return "started"


class OBS:
    def __init__(self, host, port, password):
        try:
            self.client = obsws_python.ReqClient(host=host, port=int(port), password=password or "", timeout=10)
        except Exception as e:  # connection refused, auth failed, ...
            raise OBSError(
                "Couldn't connect to OBS. Make sure OBS is open and its WebSocket server is on "
                "(OBS → Tools → WebSocket Server Settings). Details: " + str(e)) from e

    def _send(self, req, data=None):
        try:
            return self.client.send(req, data, raw=True) or {}
        except Exception as e:
            raise OBSError(f"OBS refused '{req}': {e}") from e

    def version(self):
        return self._send("GetVersion").get("obsVersion", "?")

    def record_dir(self):
        return self._send("GetRecordDirectory").get("recordDirectory", "")

    def is_recording(self):
        return bool(self._send("GetRecordStatus").get("outputActive"))

    def start(self, timeout=10.0):
        if self.is_recording():
            self.stop()
        self._send("StartRecord")
        end = time.time() + timeout
        while time.time() < end:
            if self.is_recording():
                return True
            time.sleep(0.02)
        raise OBSError("OBS didn't start recording.")

    def stop(self, timeout=30.0):
        path = self._send("StopRecord").get("outputPath", "")
        end = time.time() + timeout
        while time.time() < end and self.is_recording():
            time.sleep(0.1)
        # Wait for OBS to finish writing the file.
        last = -1
        while path and time.time() < end:
            try:
                size = os.path.getsize(path)
            except OSError:
                size = -1
            if size > 0 and size == last:
                break
            last = size
            time.sleep(0.4)
        return path

    # ---- sound -------------------------------------------------------------------
    def solo_iracing(self, state_file, log):
        """Mute everything but one copy of iRacing's sound while recording.

        Scenes often pick iRacing up twice (Desktop Audio plus an app capture). The copies arrive a few
        milliseconds apart, which makes the recording sound hollow and robotic.
        """
        self.restore_sound(state_file)
        scene = self._send("GetCurrentProgramScene").get("currentProgramSceneName", "")
        items = self._send("GetSceneItemList", {"sceneName": scene}).get("sceneItems", [])
        visible = {i["sourceName"] for i in items if i.get("sceneItemEnabled")}
        kinds = {i["inputName"]: i.get("unversionedInputKind") or i.get("inputKind", "")
                 for i in self._send("GetInputList").get("inputs", [])}
        keep = []
        for name, kind in kinds.items():
            if name in visible and kind in ("wasapi_process_output_capture", "game_capture", "window_capture"):
                st = self._send("GetInputSettings", {"inputName": name}).get("inputSettings", {})
                if "iracingsim" in str(st.get("window", "")).lower() and (
                        kind == "wasapi_process_output_capture" or st.get("capture_audio")):
                    keep.append((kind != "wasapi_process_output_capture", name))
        if keep:
            keep = [min(keep)[1]]
        else:  # no iRacing-only source: use the desktop sound
            keep = [n for n, k in kinds.items() if k == "wasapi_output_capture"][:1]
        if not keep:
            log("OBS has no source for iRacing's sound, so its audio settings are left as they are.")
            return
        muted = {}
        for name in kinds:
            try:
                muted[name] = bool(self._send("GetInputMute", {"inputName": name}).get("inputMuted"))
            except OBSError:
                pass  # this source has no sound
        change = {n: m for n, m in muted.items() if m != (n not in keep)}
        with open(state_file, "w", encoding="utf-8") as f:  # so mutes can be put back even after a crash
            json.dump(change, f)
        for name in change:
            self._send("SetInputMute", {"inputName": name, "inputMuted": name not in keep})
        off = [n for n in change if n not in keep]
        log(f"Recording sound from '{keep[0]}' only" + (f" (muted for now: {', '.join(off)})." if off else "."))

    def restore_sound(self, state_file):
        """Put OBS's mutes back as they were before solo_iracing."""
        try:
            with open(state_file, encoding="utf-8") as f:
                before = json.load(f)
        except (OSError, ValueError):
            return
        failed = {}
        for name, was in before.items():
            try:
                self._send("SetInputMute", {"inputName": name, "inputMuted": was})
            except OBSError:
                failed[name] = was
        if failed and len(failed) == len(before):
            return  # OBS has gone; keep the file and try again next time
        os.remove(state_file)

    def close(self):
        try:
            self.client.disconnect()
        except Exception:
            pass
