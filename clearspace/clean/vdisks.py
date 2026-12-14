"""WSL and Docker virtual disk compaction.

A WSL or Docker Desktop disk (.vhdx) grows when Linux writes data but never shrinks
when that data is deleted. Compacting it with diskpart gives the unused space back:

    wsl --shutdown
    diskpart: select vdisk file=...  /  attach vdisk readonly  /  compact vdisk  /  detach vdisk

Only disks found in the WSL registry or in Docker Desktop's own folders are listed:
any other .vhdx (Hyper-V VMs, other apps) is never touched. Nothing inside a disk is
deleted. diskpart needs administrator rights, so Windows asks once per run.
"""
import glob
import json
import os
import subprocess
import tempfile
import threading
import time
import winreg

from clearspace.core import cleaner
from clearspace.core import winapi

LXSS_KEY = r"Software\Microsoft\Windows\CurrentVersion\Lxss"
DOCKER_DIRS = ("Docker\\wsl\\disk", "Docker\\wsl\\data", "Docker\\wsl\\main")
# Disk image location chosen in Docker Desktop (Settings > Resources > Advanced).
DOCKER_SETTINGS = ("settings-store.json", "settings.json")
DOCKER_DIR_KEYS = ("customwsldistrodir", "datafolder")
DOCKER_DISK_NAMES = ("docker_data.vhdx", "ext4.vhdx", "dockerdesktop.vhdx", "data.vhdx")
DOCKER_PROCS = ("docker desktop.exe", "com.docker.backend.exe")
NO_WINDOW = 0x08000000  # CREATE_NO_WINDOW
DISKPART = "diskpart.exe"  # replaced in tests


def _run(args, timeout=60):
    env = dict(os.environ, WSL_UTF8="1")  # otherwise wsl.exe prints UTF-16
    return subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace",
                          timeout=timeout, env=env, creationflags=NO_WINDOW)


def running_distros():
    try:
        out = _run(["wsl.exe", "--list", "--running", "--quiet"], timeout=20).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [line.strip().strip("\x00") for line in out.splitlines() if line.strip().strip("\x00")]


def docker_running():
    try:
        out = _run(["tasklist", "/FO", "CSV", "/NH"], timeout=20).stdout.lower()
    except (OSError, subprocess.TimeoutExpired):
        return False
    return any(f'"{p}"' in out for p in DOCKER_PROCS)


def _strip(path):
    return path[4:] if path.startswith("\\\\?\\") else path


def _wsl_disks():
    """(distro name, vhdx path) for every registered WSL 2 distro."""
    found = []
    try:
        root = winreg.OpenKey(winreg.HKEY_CURRENT_USER, LXSS_KEY)
    except OSError:
        return found
    with root:
        i = 0
        while True:
            try:
                sub = winreg.EnumKey(root, i)
            except OSError:
                break
            i += 1
            try:
                with winreg.OpenKey(root, sub) as k:
                    vals = {}
                    for name in ("DistributionName", "BasePath", "VhdFileName", "Version"):
                        try:
                            vals[name] = winreg.QueryValueEx(k, name)[0]
                        except OSError:
                            pass
            except OSError:
                continue
            if vals.get("Version", 2) != 2 or not vals.get("BasePath"):
                continue
            path = os.path.join(_strip(vals["BasePath"]), vals.get("VhdFileName") or "ext4.vhdx")
            found.append((vals.get("DistributionName", sub), path))
    return found


def docker_custom_dirs(appdata=None):
    """Folders Docker Desktop was told to keep its disks in, from its settings file."""
    appdata = appdata or os.environ.get("APPDATA", os.path.expanduser("~\\AppData\\Roaming"))
    dirs = []
    for name in DOCKER_SETTINGS:
        try:
            with open(os.path.join(appdata, "Docker", name), encoding="utf-8") as f:
                data = json.load(f)
        except (OSError, ValueError):
            continue
        for k, v in (data.items() if isinstance(data, dict) else ()):
            if k.lower() in DOCKER_DIR_KEYS and isinstance(v, str) and v.strip() and os.path.isdir(v):
                d = os.path.abspath(os.path.expandvars(v))
                if d not in dirs:
                    dirs.append(d)
    return dirs


def _docker_disks_in(folder, depth=3):
    """Docker disk files under a custom location (only Docker's own file names)."""
    base = folder.rstrip("\\").count("\\")
    for root, subdirs, files in os.walk(folder):
        if root.count("\\") - base >= depth:
            subdirs[:] = []
        for f in files:
            if f.lower() in DOCKER_DISK_NAMES:
                yield os.path.join(root, f)


def discover(appdata=None):
    """All WSL and Docker Desktop disks on this PC, plus what's running."""
    local = os.environ.get("LOCALAPPDATA", os.path.expanduser("~\\AppData\\Local"))
    disks = {}

    def add(path, kind, name, distro=None):
        if not os.path.isfile(path) or os.path.splitext(path)[1].lower() not in (".vhdx", ".vhd"):
            return
        key = os.path.normcase(os.path.abspath(path))
        if key in disks:
            return
        st = os.stat(path)
        disks[key] = {"path": os.path.abspath(path), "kind": kind, "name": name, "distro": distro,
                      "length": st.st_size, "size": winapi.size_on_disk(path), "modified": st.st_mtime,
                      "sparse": bool(st.st_file_attributes & 0x200), "in_use": winapi.file_in_use(path)}

    for distro, path in _wsl_disks():
        docker = distro.lower().startswith("docker-desktop")
        add(path, "docker" if docker else "wsl", ("Docker Desktop system" if docker else distro), distro)
    for d in DOCKER_DIRS:
        for path in glob.glob(os.path.join(local, d, "*.vhdx")):
            stem = os.path.splitext(os.path.basename(path))[0].lower()
            add(path, "docker", "Docker Desktop data" if stem in ("docker_data", "ext4") and "main" not in d
                else "Docker Desktop system", None)
    for folder in docker_custom_dirs(appdata):
        for path in _docker_disks_in(folder):
            low = path.lower()
            if "claude-data" in low:
                continue
            data = os.path.basename(low) == "docker_data.vhdx" or (os.path.basename(low) == "ext4.vhdx"
                                                                    and "\\main\\" not in low)
            add(path, "docker", "Docker Desktop data" if data else "Docker Desktop system", None)
    items = sorted(disks.values(), key=lambda x: -x["size"])
    return {"disks": items, "running": running_distros(), "docker_running": docker_running(),
            "admin": winapi.is_admin(), "total": sum(x["size"] for x in items)}


class Compactor:
    def __init__(self):
        self.state, self.stage, self.results, self.known = "idle", "", [], {}
        self.started = self.finished = 0.0
        self.lock = threading.Lock()

    def refresh(self):
        info = discover()
        self.known = {os.path.normcase(d["path"]): d for d in info["disks"]}
        return info

    def status(self):
        end = self.finished or time.time()
        return {"state": self.state, "stage": self.stage, "results": self.results,
                "elapsed": round(end - self.started, 1) if self.started else 0}

    def start(self, paths):
        with self.lock:
            if self.state == "running":
                raise RuntimeError("Compaction is already running")
            if not self.known:
                self.refresh()
            picked = []
            for p in paths:
                d = self.known.get(os.path.normcase(os.path.abspath(p)))
                if not d:
                    raise ValueError(f"Not a WSL or Docker disk from the list: {p}")
                picked.append(d)
            if not picked:
                raise ValueError("Pick at least one disk")
            if docker_running():
                raise RuntimeError("Quit Docker Desktop first (right-click its tray icon, then Quit)")
            self.state, self.stage, self.results = "running", "Stopping WSL", []
            self.started, self.finished = time.time(), 0.0
        threading.Thread(target=self._run, args=(picked,), daemon=True).start()

    # ------------------------------------------------------------ work
    def _run(self, picked):
        try:
            self._compact(picked)
        except Exception as e:  # noqa: BLE001 - report anything to the UI
            self.stage = f"Error: {e}"
        self.state, self.finished = "done", time.time()
        self.known = {}

    def _compact(self, picked):
        try:
            _run(["wsl.exe", "--shutdown"], timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            pass  # WSL not installed or slow: the in-use check below decides
        ready = []
        for d in picked:
            deadline = time.time() + 20
            while winapi.file_in_use(d["path"]) and time.time() < deadline:
                time.sleep(1)  # the WSL VM can take a few seconds to release its disks
            if winapi.file_in_use(d["path"]):
                self.results.append(self._result(d, False, "Still in use by another program. Close it and try again."))
            else:
                ready.append(d)
        if not ready:
            self.stage = "Nothing compacted"
            return

        work = tempfile.mkdtemp(prefix="clearspace-vdisk-")
        lines = ["@echo off"]
        for i, d in enumerate(ready):
            d["before"] = winapi.size_on_disk(d["path"])
            script = os.path.join(work, f"d{i}.txt")
            detach = os.path.join(work, f"d{i}-detach.txt")
            # diskpart reads ANSI scripts. COMPACT VDISK takes no options (noerr is refused), and a failed
            # command ends a script: detaching is a second script that runs either way.
            with open(script, "w", encoding="mbcs", errors="strict") as f:
                f.write(f'select vdisk file="{d["path"]}"\nattach vdisk readonly\ncompact vdisk\ndetach vdisk\n')
            with open(detach, "w", encoding="mbcs", errors="strict") as f:
                f.write(f'select vdisk file="{d["path"]}"\ndetach vdisk\n')
            lines.append(f'{DISKPART} /s "{script}" > "{script[:-4]}.log" 2>&1')
            lines.append(f'echo %errorlevel% > "{script[:-4]}.code"')
            lines.append(f'{DISKPART} /s "{detach}" > nul 2>&1')
        runner = os.path.join(work, "run.cmd")
        with open(runner, "w", encoding="mbcs") as f:
            f.write("\r\n".join(lines) + "\r\n")

        if winapi.is_admin():
            proc = subprocess.Popen(["cmd.exe", "/d", "/c", runner], creationflags=NO_WINDOW)
        else:
            self.stage = "Waiting for permission (check the Windows prompt)"
            proc = winapi.start_elevated("cmd.exe", f'/d /c "{runner}"')
            if proc is None:
                for d in ready:
                    self.results.append(self._result(d, False, "Windows permission was declined"))
                self.stage = "Permission declined"
                return
        self._wait(proc, ready, work)

        for i, d in enumerate(ready):
            code = self._read(os.path.join(work, f"d{i}.code")).strip()
            log = self._read(os.path.join(work, f"d{i}.log"), oem=True)
            after = winapi.size_on_disk(d["path"])
            ok = code == "0" and after <= d["before"]
            r = self._result(d, ok, "" if ok else (log.strip()[-600:] or "diskpart did not run"), d["before"], after)
            self.results.append(r)
            cleaner.log_action("compact", name=d["name"], path=d["path"], freed=max(d["before"] - after, 0),
                               ok=ok, **({} if ok else {"reason": (log.strip().splitlines() or ["diskpart did not run"])[-1][:300]}))
        self.stage = f"Done: {sum(1 for r in self.results if r['ok'])} of {len(self.results)} disks compacted"
        self.results.sort(key=lambda r: -r["saved"])

    def _wait(self, proc, ready, work):
        """Wait for the runner, showing which disk diskpart is on."""
        elevated = isinstance(proc, winapi.ElevatedProcess)
        while True:
            done = (proc.poll(500) if elevated else proc.poll()) is not None
            if done:
                return
            if not elevated:
                time.sleep(0.5)
            n = sum(os.path.exists(os.path.join(work, f"d{i}.code")) for i in range(len(ready)))
            if n < len(ready):
                self.stage = f"Compacting {ready[n]['name']} ({n + 1} of {len(ready)})"

    @staticmethod
    def _read(path, oem=False):
        try:
            with open(path, "rb") as f:
                data = f.read()
        except OSError:
            return ""
        return data.decode("oem" if oem else "ascii", errors="replace")

    @staticmethod
    def _result(d, ok, error, before=None, after=None):
        before = d["size"] if before is None else before
        after = before if after is None else after
        return {"path": d["path"], "name": d["name"], "ok": ok, "error": error,
                "before": before, "after": after, "saved": max(before - after, 0)}
