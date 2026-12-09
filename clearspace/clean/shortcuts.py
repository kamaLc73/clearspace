"""Broken shortcuts and empty folders.

A shortcut is broken when the file or folder it opens is gone from a drive that is connected
now. Shortcuts to network places, to drives that are not connected, and shortcuts without a
plain target (Store apps, Windows Installer shortcuts) are never listed.

An empty folder holds no files at all, in it or in any folder below it. Hidden and system
folders, links, program and Windows folders, the main user folders, tool folders (names that
start with a dot), code repositories and folders changed this week are never listed.
Everything goes to the Recycle Bin, and each item is checked again just before.
"""
import ctypes
import os
import threading
import time

from clearspace.core import cleaner
from clearspace.core import tasks
from clearspace.core import winapi
from clearspace.clean.dupes import SKIP_NAMES
from clearspace.clean.stale import EXTRA_SKIP

MIN_AGE_DAYS = 7  # an empty folder that changed this week may be about to be used

READONLY, HIDDEN, SYSTEM, REPARSE = 0x1, 0x2, 0x4, 0x400
KEEP_START_FOLDERS = {"programs", "startup", "administrative tools", "accessories", "system tools",
                      "accessibility", "maintenance", "windows tools", "windows powershell"}
USER_FOLDERS = {"desktop", "documents", "downloads", "pictures", "videos", "music", "favorites", "links",
                "saved games", "contacts", "searches", "3d objects", "onedrive", "appdata", "templates"}

PS_LINKS = r"""
$sh = New-Object -ComObject WScript.Shell
$places = @(
  @{ where = 'Desktop'; path = [Environment]::GetFolderPath('Desktop'); deep = $false; all = $false },
  @{ where = 'Desktop (all users)'; path = [Environment]::GetFolderPath('CommonDesktopDirectory'); deep = $false; all = $true },
  @{ where = 'Start menu'; path = [Environment]::GetFolderPath('StartMenu'); deep = $true; all = $false },
  @{ where = 'Start menu (all users)'; path = [Environment]::GetFolderPath('CommonStartMenu'); deep = $true; all = $true },
  @{ where = 'Taskbar'; path = "$env:APPDATA\Microsoft\Internet Explorer\Quick Launch"; deep = $true; all = $false },
  @{ where = 'Send to'; path = [Environment]::GetFolderPath('SendTo'); deep = $false; all = $false })
$links = @(); $dirs = @()
foreach ($p in $places) {
  if (-not $p.path -or -not (Test-Path -LiteralPath $p.path)) { continue }
  $files = @(if ($p.deep) { Get-ChildItem -LiteralPath $p.path -Recurse -Filter *.lnk -File -Force -ErrorAction SilentlyContinue }
             else { Get-ChildItem -LiteralPath $p.path -Filter *.lnk -File -Force -ErrorAction SilentlyContinue })
  foreach ($f in $files) {
    try { $l = $sh.CreateShortcut($f.FullName); $links += @{ path = $f.FullName; target = [string]$l.TargetPath;
      args = [string]$l.Arguments; where = $p.where; all = $p.all } } catch {}
  }
  if ($p.deep -and $p.where -like 'Start menu*') {
    $dirs += @(Get-ChildItem -LiteralPath $p.path -Recurse -Directory -Force -ErrorAction SilentlyContinue |
      ForEach-Object { @{ path = $_.FullName; where = $p.where; all = $p.all } })
  }
}
Save @{ links = $links; dirs = $dirs }
"""


def _drive_ok(path):
    """True if the target is on a fixed drive that is connected now (so 'missing' really means gone)."""
    drive = os.path.splitdrive(path)[0]
    if not drive or drive.startswith("\\\\") or len(drive) != 2:
        return False
    return ctypes.windll.kernel32.GetDriveTypeW(drive + "\\") == 3  # DRIVE_FIXED


def _attrs(path):
    try:
        return os.stat(path, follow_symlinks=False).st_file_attributes
    except OSError:
        return None


def _is_empty_tree(path):
    """True if no file is anywhere below path, and nothing below is a link or hidden system folder."""
    stack = [path]
    while stack:
        d = stack.pop()
        try:
            with os.scandir(d) as it:
                for e in it:
                    st = e.stat(follow_symlinks=False)
                    if st.st_file_attributes & REPARSE or not e.is_dir(follow_symlinks=False):
                        return False
                    stack.append(e.path)
        except OSError:
            return False
    return True


def broken_shortcuts():
    data = tasks.query(PS_LINKS, timeout=120) or {}
    admin = winapi.is_admin()
    items = []
    for l in data.get("links", []):
        target = os.path.expandvars(l["target"] or "").strip().strip('"')
        if not target or not _drive_ok(target) or os.path.exists(target):
            continue
        try:
            modified = os.path.getmtime(l["path"])
        except OSError:
            continue
        items.append({"path": l["path"], "kind": "shortcut", "name": os.path.splitext(os.path.basename(l["path"]))[0],
                      "where": l["where"], "detail": target, "admin": bool(l["all"]), "modified": modified,
                      "off": bool(l["all"]) and not admin})
    for d in sorted(data.get("dirs", []), key=lambda d: len(d["path"])):
        p = d["path"]
        if any(os.path.normcase(p).startswith(os.path.normcase(i["path"]) + os.sep) for i in items if i["kind"] == "folder"):
            continue  # inside an empty folder already listed
        a = _attrs(p)
        # Windows' own Start menu folders (Programs, Startup, ...) are read-only or system; Startup is often empty.
        if a is None or a & (REPARSE | SYSTEM | READONLY) or os.path.basename(p).lower() in KEEP_START_FOLDERS \
                or not _is_empty_tree(p):
            continue
        items.append({"path": p, "kind": "folder", "name": os.path.basename(p), "where": d["where"],
                      "detail": "Empty Start menu folder", "admin": bool(d["all"]), "modified": os.path.getmtime(p),
                      "off": bool(d["all"]) and not admin})
    return {"items": items, "admin": admin}


def still_broken(paths):
    """Read the shortcuts again: the ones that are still .lnk files whose target is missing from a
    connected drive."""
    paths = [p for p in paths if p.lower().endswith(".lnk") and os.path.isfile(p)]
    if not paths:
        return set()
    script = ("$sh = New-Object -ComObject WScript.Shell\n"
              f"Save @(foreach ($p in @({','.join(_q(p) for p in paths)})) {{ [string]$sh.CreateShortcut($p).TargetPath }})")
    targets = tasks.query(script) or []
    targets = targets if isinstance(targets, list) else [targets]
    broken = set()
    for p, t in zip(paths, targets):
        t = os.path.expandvars(t or "").strip().strip('"')
        if t and _drive_ok(t) and not os.path.exists(t):
            broken.add(os.path.normcase(p))
    return broken if len(targets) == len(paths) else set()


def _q(s):
    return "'" + s.replace("'", "''") + "'"


def remove_shortcuts(paths, known):
    """known: path -> item from the last search. Only those are touched."""
    ok_paths, results = [], []
    broken = still_broken([p for p in paths if known.get(os.path.normcase(p), {}).get("kind") == "shortcut"])
    for p in paths:
        item = known.get(os.path.normcase(p))
        if not item:
            results.append({"path": p, "ok": False, "reason": "Not part of the last search"})
        elif item["kind"] == "shortcut" and os.path.normcase(p) not in broken:
            results.append({"path": p, "ok": False, "reason": "It works now, or it is gone"})
        elif item["kind"] == "folder" and not _is_empty_tree(p):
            results.append({"path": p, "ok": False, "reason": "It is not empty any more"})
        else:
            ok_paths.append(p)
    return cleaner.recycle_paths(ok_paths) + results


class EmptyFolderFinder:
    def __init__(self):
        self.state, self.stage, self.root, self.items = "idle", "", None, []
        self.dirs, self.started, self.finished, self._cancel = 0, 0.0, 0.0, False

    def start(self, path):
        path = os.path.abspath(path or "")
        if not os.path.isdir(path):
            raise ValueError(f"Not a folder: {path}")
        if self.state == "running":
            raise RuntimeError("A search is already running")
        self.state, self.stage, self.root, self.items = "running", "Looking for empty folders", path, []
        self.dirs, self.started, self.finished, self._cancel = 0, time.time(), 0.0, False
        self.cutoff = time.time() - MIN_AGE_DAYS * 86400
        threading.Thread(target=self._run, daemon=True).start()

    def cancel(self):
        self._cancel = True

    def status(self):
        end = self.finished or time.time()
        return {"state": self.state, "stage": self.stage, "root": self.root, "checked": self.dirs,
                "found": len(self.items), "elapsed": round(end - self.started, 1) if self.started else 0}

    def results(self):
        return {"root": self.root, "items": self.items}

    @staticmethod
    def _keep(path, name, attrs):
        """Folders never listed and never looked into: hidden, system, links, Windows and program folders,
        tool and settings folders (their names start with a dot), installed tools, and code repositories,
        where programs often rely on empty folders (locks, markers, git internals)."""
        if attrs & (HIDDEN | SYSTEM | REPARSE):
            return True
        low = os.path.normcase(path)
        nm = name.lower()
        if nm.startswith(".") or nm in SKIP_NAMES or nm in EXTRA_SKIP or nm.endswith(".lock"):
            return True
        if any(low == t or low.startswith(t + os.sep) for t in cleaner.PROTECTED_TREES) or "\\windowsapps" in low:
            return True
        return os.path.exists(os.path.join(path, ".git"))

    def _walk(self, path):
        """Returns True if path holds no files; adds its top-most empty subfolders to the results."""
        self.dirs += 1
        empty, children = True, []
        try:
            with os.scandir(path) as it:
                entries = list(it)
        except OSError:
            return False
        for e in entries:
            if self._cancel:
                return False
            try:
                st = e.stat(follow_symlinks=False)
            except OSError:
                empty = False
                continue
            if not e.is_dir(follow_symlinks=False) or self._keep(e.path, e.name, st.st_file_attributes):
                empty = False
                continue
            if self._walk(e.path) and st.st_mtime < self.cutoff:
                children.append((e.path, e.name, st.st_mtime))
            else:
                empty = False  # holds files, or changed lately (a program may be about to use it)
        here = os.path.normcase(path)
        user_folder = os.path.basename(here) in USER_FOLDERS and os.path.dirname(here) == os.path.normcase(
            os.path.expanduser("~"))
        if empty and path != self.root and not user_folder and not cleaner.is_protected(path):
            return True
        for p, name, mtime in children:  # this folder stays, so its empty children are the results
            self.items.append({"path": p, "name": name, "folder": os.path.dirname(p), "modified": mtime})
        return False

    def _run(self):
        try:
            self._walk(self.root)
            self.state = "cancelled" if self._cancel else "done"
        except RecursionError:
            self.stage, self.state = "Folders are nested too deeply to check", "done"
        except Exception as e:
            self.stage, self.state = f"Error: {e}", "done"
        self.finished = time.time()

    def remove(self, paths):
        known = {os.path.normcase(i["path"]): i for i in self.items}
        ok_paths, results = [], []
        for p in paths:
            if os.path.normcase(p) not in known:
                results.append({"path": p, "ok": False, "reason": "Not part of the last search"})
            elif not os.path.isdir(p) or not _is_empty_tree(p):
                results.append({"path": p, "ok": False, "reason": "It is not empty any more"})
            else:
                ok_paths.append(p)
        results = cleaner.recycle_paths(ok_paths) + results
        gone = {os.path.normcase(r["path"]) for r in results if r["ok"]}
        self.items = [i for i in self.items if os.path.normcase(i["path"]) not in gone]
        return results
