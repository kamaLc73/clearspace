"""Check GitHub for a newer Clearspace and install it.

Checking asks GitHub for the latest release of kamaLc73/clearspace; nothing about this PC is sent.
Installing downloads that release's Clearspace.exe next to the running one, checks it (size, SHA-256
when GitHub gives one, a Windows program), then swaps the files: Windows lets a running program be
renamed, so the running copy becomes Clearspace.old and the download becomes Clearspace.exe. The old
copy is deleted at the next start. Shortcuts, the scheduled cleaning and the monitor's startup entry
point at Clearspace.exe, so they use the new version without changes.
"""
import hashlib
import json
import os
import re
import sys
import threading
import urllib.request
import winreg

import clearspace
from clearspace.core import cleaner

REPO = "kamaLc73/clearspace"
LATEST = os.environ.get("CLEARSPACE_UPDATE_URL") or f"https://api.github.com/repos/{REPO}/releases/latest"  # override: tests
ASSET = "Clearspace.exe"
HEADERS = {"User-Agent": "Clearspace-updater", "Accept": "application/vnd.github+json"}


def _parse(v):
    return tuple(int(x) for x in re.findall(r"\d+", v or "")[:4])


def newer(latest, current):
    a, b = _parse(latest), _parse(current)
    return bool(a) and a > b


def _get(url, timeout=15):
    with urllib.request.urlopen(urllib.request.Request(url, headers=HEADERS), timeout=timeout) as r:
        return r.read()


def check():
    """The latest release, and whether it is newer than this copy."""
    rel = json.loads(_get(LATEST))
    tag = rel.get("tag_name", "")
    asset = next((a for a in rel.get("assets", []) if a.get("name") == ASSET), None)
    return {
        "current": clearspace.__version__,
        "latest": tag.lstrip("vV"),
        "newer": newer(tag, clearspace.__version__) and asset is not None,
        "notes": (rel.get("body") or "").strip(),
        "page": rel.get("html_url", f"https://github.com/{REPO}/releases"),
        "size": asset.get("size", 0) if asset else 0,
        "url": asset.get("browser_download_url", "") if asset else "",
        "digest": asset.get("digest") or "" if asset else "",
        "installable": cleaner.FROZEN,
    }


class Updater:
    def __init__(self):
        self.lock = threading.Lock()
        self.state = "idle"  # idle, downloading, ready, error
        self.done = self.total = 0
        self.error = ""
        self.version = ""
        self.monitor_here = False  # the performance monitor runs from this copy: restart it too

    def status(self):
        return {"state": self.state, "done": self.done, "total": self.total, "error": self.error,
                "version": self.version}

    def start(self):
        if not cleaner.FROZEN:
            raise RuntimeError("Updates install only in the installed Clearspace.exe. From source, use git pull.")
        with self.lock:
            if self.state == "downloading":
                return
            self.state, self.done, self.total, self.error = "downloading", 0, 0, ""
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        new = None
        try:
            info = check()
            if not info["newer"]:
                raise RuntimeError(f"Clearspace {info['current']} is the latest version.")
            self.version, self.total = info["latest"], info["size"]
            exe = os.path.abspath(sys.executable)
            new = exe + ".new"
            sha = hashlib.sha256()
            req = urllib.request.Request(info["url"], headers={"User-Agent": HEADERS["User-Agent"]})
            with urllib.request.urlopen(req, timeout=60) as r, open(new, "wb") as f:
                while True:
                    chunk = r.read(1 << 16)
                    if not chunk:
                        break
                    f.write(chunk)
                    sha.update(chunk)
                    self.done += len(chunk)
            verify(new, info["size"], info["digest"], sha.hexdigest())
            self.monitor_here = monitor_runs_from(exe)
            swap(exe, new)
            new = None
            register_version(exe, info["latest"])
            self.state = "ready"
        except Exception as e:  # shown in the window; the installed copy is untouched
            self.state, self.error = "error", str(e) or e.__class__.__name__
        finally:
            if new and os.path.exists(new):
                try:
                    os.remove(new)
                except OSError:
                    pass


def verify(path, size, digest, sha256):
    got = os.path.getsize(path)
    if size and got != size:
        raise RuntimeError(f"The download is incomplete ({got} of {size} bytes).")
    if digest.lower().startswith("sha256:") and digest[7:].lower() != sha256:
        raise RuntimeError("The download does not match GitHub's checksum.")
    with open(path, "rb") as f:
        if f.read(2) != b"MZ":
            raise RuntimeError("The download is not a Windows program.")


def swap(exe, new):
    """Put the new file in place of the running one; the running one becomes Clearspace.old."""
    old = os.path.splitext(exe)[0] + ".old"
    if os.path.exists(old):
        os.remove(old)
    os.replace(exe, old)  # renaming a running program is allowed
    try:
        os.replace(new, exe)
    except OSError:
        os.replace(old, exe)  # put the running copy back
        raise


def monitor_runs_from(exe):
    from clearspace.core import winapi
    from clearspace.speedup import monitor
    if not monitor.running():
        return False
    mine = {os.getpid(), os.getppid()}  # a one-file exe runs as two processes
    return any(p["pid"] not in mine and p.get("path") and
               os.path.normcase(os.path.abspath(p["path"])) == os.path.normcase(exe) for p in winapi.processes())


def cleanup_old():
    """Delete the copy an update replaced (it was still running then)."""
    if not cleaner.FROZEN:
        return
    old = os.path.splitext(os.path.abspath(sys.executable))[0] + ".old"
    try:
        os.remove(old)
    except OSError:
        pass


def cleanup_unpacked():
    """Delete unpack folders (%TEMP%\\_MEI...) that copies of Clearspace left when they were ended
    by force; a normal exit deletes its own. Only folders with Clearspace's files, not changed in
    the last 5 minutes, and only when Windows lets us delete their Python DLL: a running copy has
    that DLL loaded, so its folder is never touched."""
    import glob
    import shutil
    import time
    if not cleaner.FROZEN:
        return 0
    mine = os.path.normcase(getattr(sys, "_MEIPASS", ""))
    removed = 0
    for d in glob.glob(os.path.join(os.environ.get("TEMP", ""), "_MEI*")):
        try:
            if os.path.normcase(d) == mine or not os.path.isdir(d) or time.time() - os.path.getmtime(d) < 300:
                continue
            if not (os.path.isfile(os.path.join(d, "rules.json")) and
                    os.path.isfile(os.path.join(d, "web", "index.html"))):
                continue  # another program's unpack folder
            dlls = glob.glob(os.path.join(d, "python3*.dll"))
            if not dlls:
                continue
            os.remove(dlls[0])  # refused while a running copy uses this folder
        except OSError:
            continue
        shutil.rmtree(d, ignore_errors=True)
        removed += 1
    return removed


def register_version(exe, version):
    """Show the new version in Settings > Apps, if this copy is the installed one."""
    from clearspace.setup import selfinstall
    key = f"{selfinstall.UNINSTALL_ROOT}\\{selfinstall.APP_KEY}"
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_READ | winreg.KEY_SET_VALUE) as k:
            if selfinstall._same(winreg.QueryValueEx(k, "InstallLocation")[0], os.path.dirname(exe)):
                winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, version)
                winreg.SetValueEx(k, "EstimatedSize", 0, winreg.REG_DWORD, max(1, os.path.getsize(exe) // 1024))
    except OSError:
        pass
