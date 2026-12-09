"""Windows Update files: the component store (C:\\Windows\\WinSxS) and update caches.

WinSxS holds every version of Windows' own components. Explorer shows it far larger than it is,
because most of its files are hard links shared with C:\\Windows. Only DISM can tell the real
size and remove superseded versions safely:
  dism /Online /Cleanup-Image /AnalyzeComponentStore
  dism /Online /Cleanup-Image /StartComponentCleanup [/ResetBase]
DISM needs administrator rights and can't be stopped safely once it runs. Output is forced to
English (/English) so it can be read on any Windows language; it goes to a file because an
elevated process can't hand its output back.
"""
import json
import os
import re
import shutil
import subprocess
import threading
import time

from clearspace.core import cleaner
from clearspace.core import winapi

WINDIR = os.environ.get("WINDIR", r"C:\Windows")
DISM = os.path.join(WINDIR, "System32", "Dism.exe")
CMD = os.path.join(WINDIR, "System32", "cmd.exe")
WORK = os.path.join(cleaner.DATA_DIR, "dism")
ANALYSIS_FILE = os.path.join(WORK, "analysis.json")
NO_WINDOW = 0x08000000
UNITS = {"bytes": 1, "b": 1, "kb": 1024, "mb": 1024 ** 2, "gb": 1024 ** 3, "tb": 1024 ** 4}
FIELDS = {
    "explorer_size": r"Windows Explorer Reported Size of Component Store",
    "actual_size": r"Actual Size of Component Store",
    "shared": r"Shared with Windows",
    "backups": r"Backups and Disabled Features",
    "cache": r"Cache and Temporary Data",
}


def _size(text):
    m = re.match(r"\s*([\d.,]+)\s*([KMGT]?B|bytes)", text, re.I)
    if not m:
        return None
    return int(float(m.group(1).replace(",", "")) * UNITS[m.group(2).lower()])


def parse_analysis(text):
    """AnalyzeComponentStore output -> dict, or None if it has no results."""
    out = {}
    for key, label in FIELDS.items():
        m = re.search(rf"^\s*{label}\s*:\s*(.+)$", text, re.M)
        if m:
            out[key] = _size(m.group(1))
    m = re.search(r"^\s*Date of Last Cleanup\s*:\s*(.+)$", text, re.M)
    out["last_cleanup"] = m.group(1).strip() if m else ""
    m = re.search(r"^\s*Number of Reclaimable Packages\s*:\s*(\d+)", text, re.M)
    out["reclaimable"] = int(m.group(1)) if m else 0
    m = re.search(r"^\s*Component Store Cleanup Recommended\s*:\s*(\w+)", text, re.M)
    out["recommended"] = bool(m) and m.group(1).lower() == "yes"
    return out if out.get("actual_size") else None


def dism_error(text):
    m = re.search(r"^Error:\s*(\S+)\s*\n+(.+?)(?:\n\n|\Z)", text, re.M | re.S)
    if not m:
        return ""
    code, msg = m.group(1), " ".join(m.group(2).split())
    if code.lower() in ("0x800f0806", "0x800f082f"):
        msg = "Windows has updates waiting for a restart. Restart the PC, then try again."
    return f"{msg} ({code})"


def _read(path):
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return ""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return raw.decode("utf-16", "replace")
    return raw.decode("mbcs", "replace").replace("\r\n", "\n")


def _progress(text):
    found = re.findall(r"(\d{1,3}(?:\.\d)?)%", text)
    return float(found[-1]) if found else 0.0


def load_analysis():
    try:
        with open(ANALYSIS_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


_auto = {"value": None, "at": 0}


def last_automatic_cleanup():
    """When Windows' own StartComponentCleanup task last ran (it runs by itself when the PC is idle)."""
    if time.time() - _auto["at"] < 600:
        return _auto["value"]
    ps = ("$i = Get-ScheduledTask -TaskPath '\\Microsoft\\Windows\\Servicing\\' -TaskName StartComponentCleanup "
          "-ErrorAction SilentlyContinue | Get-ScheduledTaskInfo; if ($i -and $i.LastRunTime.Year -gt 2000) "
          "{ [DateTimeOffset]::new($i.LastRunTime).ToUnixTimeSeconds() }")
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", ps],
                           capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW)
        _auto["value"] = int(r.stdout.strip()) if r.stdout.strip().isdigit() else 0
    except (OSError, subprocess.TimeoutExpired, ValueError):
        _auto["value"] = 0
    _auto["at"] = time.time()
    return _auto["value"]


def other_files():
    rules = {r["id"]: r for r in cleaner.load_rules()}
    out = []
    for rid in ("update_cache", "delivery_optimization"):
        if rid in rules:
            m = cleaner.measure_rule(rules[rid])
            out.append({"id": rid, "name": m["name"], "size": m["size"], "description": m["description"],
                        "partial": bool(rules[rid].get("admin")) and not winapi.is_admin()})
    for path, name in ((os.path.join(os.environ.get("SystemDrive", "C:") + "\\", "Windows.old"),
                        "Previous Windows installation (Windows.old)"),):
        if os.path.isdir(path):
            out.append({"id": "windows_old", "name": name, "size": None, "partial": True,
                        "description": "Kept for 10 days after a Windows upgrade so you can go back. "
                                       "Remove it in Settings > System > Storage > Temporary files."})
    return out


class _Local:
    """A process started without UAC, with the same poll() as winapi.ElevatedProcess."""

    def __init__(self, popen):
        self.p = popen

    def poll(self, wait_ms=0):
        try:
            return self.p.wait(wait_ms / 1000)
        except subprocess.TimeoutExpired:
            return None


class Servicing:
    def __init__(self):
        self.state, self.action, self.stage, self.percent, self.result = "idle", "", "", 0.0, None
        self.lock = threading.Lock()

    def status(self):
        return {"state": self.state, "action": self.action, "stage": self.stage, "percent": self.percent,
                "result": self.result}

    def start(self, action, reset_base=False):
        if action not in ("analyze", "clean"):
            raise ValueError("Unknown action")
        with self.lock:
            if self.state == "running":
                raise RuntimeError("DISM is already running")
            self.state, self.action, self.percent, self.result = "running", action, 0.0, None
            self.stage = "Waiting for administrator permission"
        threading.Thread(target=self._run, args=(action, reset_base), daemon=True).start()

    def _run(self, action, reset_base):
        try:
            self.result = self._work(action, reset_base)
        except Exception as e:  # never leave the job stuck in "running"
            self.result = {"ok": False, "message": f"Unexpected error: {e}"}
        finally:
            self.stage = ""  # the outcome is in result
            self.state = "done"

    def _work(self, action, reset_base):
        os.makedirs(WORK, exist_ok=True)
        afile, cfile = os.path.join(WORK, "analyze.txt"), os.path.join(WORK, "cleanup.txt")
        for f in (afile, cfile):
            try:
                os.remove(f)
            except OSError:
                pass
        analyze = f'"{DISM}" /English /Online /Cleanup-Image /AnalyzeComponentStore > "{afile}" 2>&1'
        if action == "clean":
            clean = f'"{DISM}" /English /Online /Cleanup-Image /StartComponentCleanup' + (" /ResetBase" if reset_base else "")
            line = f'{clean} > "{cfile}" 2>&1 & {analyze}'  # one prompt: clean, then measure again
        else:
            line = analyze
        free_before = shutil.disk_usage(WINDIR).free
        if winapi.is_admin():
            proc = _Local(subprocess.Popen(f'"{CMD}" /c "{line}"', creationflags=NO_WINDOW))
        else:
            proc = winapi.start_elevated(CMD, f'/c "{line}"')
            if proc is None:
                err = winapi.last_start_error()
                return {"ok": False, "message": "Administrator permission was not given." if err == 1223
                        else f"Could not start DISM (error {err})."}
        while proc.poll(700) is None:
            if action == "clean" and not os.path.exists(afile):
                self.stage, self.percent = "Removing superseded components", _progress(_read(cfile))
            else:
                self.stage, self.percent = "Measuring the component store", _progress(_read(afile))
        atext = _read(afile)
        analysis = parse_analysis(atext)
        if analysis:
            analysis["at"] = time.time()
            with open(ANALYSIS_FILE, "w", encoding="utf-8") as f:
                json.dump(analysis, f)
        if action == "analyze":
            if not analysis:
                return {"ok": False, "message": dism_error(atext) or "DISM gave no result."}
            return {"ok": True, "message": "Analysis finished."}
        ctext = _read(cfile)
        err = dism_error(ctext)
        freed = max(0, shutil.disk_usage(WINDIR).free - free_before)
        ok = not err and "operation completed successfully" in ctext.lower()
        cleaner.log_action("winsxs_cleanup", name="Windows Update components" + (" (reset base)" if reset_base else ""),
                           freed=freed, ok=ok)
        return {"ok": ok, "freed": freed,
                "message": err or ("Cleanup finished." if ok else "DISM did not report success.")}


servicing = Servicing()


def status():
    return {"admin": winapi.is_admin(), "job": servicing.status(), "analysis": load_analysis(),
            "auto_cleanup": last_automatic_cleanup(), "other": other_files()}
