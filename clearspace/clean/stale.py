"""Large stale files: big files nobody has opened or changed for a long time.

"Last used" is the newer of the last-modified and last-access times, so a file
someone still opens is not reported (Windows may update access times lazily,
which only makes the list more conservative).
"""
import os
import threading
import time

from clearspace.core import cleaner
from clearspace.clean.dupes import SKIP_NAMES
from clearspace.analyze.scanner import EXT_TO_GROUP

# Files under these folders belong to installed games or apps: remove them by uninstalling.
GAME_MARKERS = ("\\steamapps\\", "\\epic games\\", "\\games\\", "\\ubisoft\\", "\\rockstar games\\",
                "\\ea games\\", "\\origin games\\", "\\xboxgames\\", "\\gog galaxy\\games\\")

# Parts of installed programs: never listed, removing them breaks the program.
PROGRAM_EXTS = {".dll", ".so", ".dylib", ".lib", ".a", ".pyd", ".obj", ".o", ".pdb", ".sys", ".node",
                ".jar", ".ocx", ".drv", ".mui", ".exp", ".ilk"}
EXTRA_SKIP = {"miniforge3", "mambaforge", "micromamba", "miniconda", "anaconda", ".android", "android sdk",
              "sdk", "jdks", ".gradle", ".m2", ".docker", "docker", "wsl"}

ADVICE = {
    "Archives & installers": ("Installer or archive: usually safe to remove once installed or extracted", "safe"),
    "Disk images & VMs": ("Virtual disk: remove only if you no longer use that VM or WSL distro", "review"),
    "AI models": ("Model or dataset file: remove it if you can download or rebuild it", "review"),
    "Video": ("Personal video: back it up or move it to another drive before removing", "personal"),
    "Images": ("Personal image: back it up before removing", "personal"),
    "Audio": ("Personal audio: back it up before removing", "personal"),
    "Documents": ("Document: check you don't need it", "personal"),
}


class StaleFinder:
    def __init__(self):
        self.reset()

    def reset(self):
        self.state, self.stage = "idle", ""
        self.root = None
        self.listed = self.dirs = 0
        self.started = self.finished = 0.0
        self.items = []
        self._cancel = False

    def start(self, path, min_size, min_days):
        path = os.path.abspath(path)
        if not os.path.isdir(path):
            raise ValueError(f"Not a folder: {path}")
        if self.state == "running":
            raise RuntimeError("A search is already running")
        self.reset()
        self.root, self.min_size, self.min_days = path, max(int(min_size), 1), max(int(min_days), 0)
        self.state, self.stage, self.started = "running", "Looking for big old files", time.time()
        threading.Thread(target=self._run, daemon=True).start()

    def cancel(self):
        self._cancel = True

    def status(self):
        end = self.finished or time.time()
        return {"state": self.state, "stage": self.stage, "root": self.root, "dirs": self.dirs,
                "found": len(self.items) if self.state != "running" else self.listed,
                "elapsed": round(end - self.started, 1) if self.started else 0}

    def results(self):
        groups = {}
        for it in self.items:
            g = groups.setdefault(it["group"], [0, 0])
            g[0] += it["size"]
            g[1] += 1
        return {"root": self.root, "items": self.items, "total": sum(i["size"] for i in self.items),
                "groups": sorted(([k, v[0], v[1]] for k, v in groups.items()), key=lambda x: -x[1]),
                "min_days": self.min_days}

    # ------------------------------------------------------------ search
    def _run(self):
        try:
            cutoff = time.time() - self.min_days * 86400
            found = []
            protected = cleaner.PROTECTED_TREES
            stack = [self.root]
            while stack and not self._cancel:
                d = stack.pop()
                self.dirs += 1
                try:
                    it = os.scandir(d)
                except OSError:
                    continue
                with it:
                    for e in it:
                        try:
                            st = e.stat(follow_symlinks=False)
                            if st.st_file_attributes & 0x400:  # junction / symlink
                                continue
                            if e.is_dir(follow_symlinks=False):
                                low = os.path.normcase(e.path)
                                nm = e.name.lower()
                                if (nm in SKIP_NAMES or nm in EXTRA_SKIP
                                        or any(low == t or low.startswith(t + os.sep) for t in protected)
                                        or os.path.isdir(os.path.join(e.path, "conda-meta"))):
                                    continue  # app/tool installs and conda environments
                                stack.append(e.path)
                            elif st.st_size >= self.min_size and os.path.splitext(e.name)[1].lower() not in PROGRAM_EXTS:
                                used = max(st.st_mtime, st.st_atime)
                                if used <= cutoff and not cleaner.is_protected(e.path):
                                    found.append(self._item(e.path, e.name, st, used))
                                    self.listed += 1
                        except OSError:
                            continue
            if self._cancel:
                self.state = "cancelled"
            else:
                found.sort(key=lambda i: i["size"], reverse=True)
                self.items = found
                self.state = "done"
        except Exception as e:
            self.stage = f"Error: {e}"
            self.state = "done"
        self.finished = time.time()

    @staticmethod
    def _item(path, name, st, used):
        dot = name.rfind(".")
        group = EXT_TO_GROUP.get(name[dot:].lower(), "Other") if dot > 0 else "Other"
        low = path.lower()
        if any(m in low for m in GAME_MARKERS):
            advice, level, locked = "Part of an installed game: uninstall it from its launcher instead", "locked", True
        else:
            advice, level = ADVICE.get(group, ("Check what this file is before removing it", "review"))
            locked = False
        return {"path": path, "name": name, "folder": os.path.dirname(path), "size": st.st_size,
                "mtime": st.st_mtime, "used": used, "group": group, "advice": advice, "level": level,
                "locked": locked}

    # ------------------------------------------------------------ remove
    def remove(self, paths):
        known = {os.path.normcase(i["path"]): i for i in self.items}
        allowed, refused = [], []
        for p in paths:
            item = known.get(os.path.normcase(p))
            if not item:
                refused.append({"path": p, "ok": False, "reason": "Not part of the last search"})
                continue
            if item["locked"]:
                refused.append({"path": p, "ok": False, "reason": "Part of an installed game"})
                continue
            try:
                st = os.stat(p)
                if st.st_size != item["size"] or abs(st.st_mtime - item["mtime"]) > 2:
                    refused.append({"path": p, "ok": False, "reason": "File changed since the search"})
                    continue
            except OSError:
                refused.append({"path": p, "ok": False, "reason": "Not found"})
                continue
            allowed.append(p)
        results = cleaner.recycle_paths(allowed) + refused
        gone = {os.path.normcase(r["path"]) for r in results if r["ok"]}
        self.items = [i for i in self.items if os.path.normcase(i["path"]) not in gone]
        return results
