"""Duplicate file finder.

Pipeline (each step only looks at files that are still candidates):
  1. List files at least min_size bytes and group them by size.
  2. Quick fingerprint: hash of the first and last 64 KB.
  3. Full content hash (BLAKE2b) to confirm.
Hard links to the same file are not counted as duplicates.

Fingerprints are kept between searches (dupes_cache.db, SQLite). A file whose path, size and
modified time are unchanged is not read again; any change to the file changes its modified time,
so a stale fingerprint is never used. Entries not seen for 90 days are dropped.
"""
import hashlib
import os
import sqlite3
import threading
from contextlib import closing
import time
from concurrent.futures import ThreadPoolExecutor

from clearspace.core import cleaner

CHUNK = 1024 * 1024
EDGE = 64 * 1024
HASH_WORKERS = 8
MAX_GROUPS = 500

# Folders skipped while walking: removing copies inside them breaks apps, games or projects.
SKIP_NAMES = {
    "appdata", "node_modules", ".git", ".svn", ".hg", ".venv", "venv", "env", "site-packages",
    "__pycache__", ".gradle", ".nuget", ".m2", ".cargo", ".rustup", ".conda", "anaconda3", "miniconda3",
    "steamapps", "epic games", "windowsapps", "$recycle.bin", "system volume information", ".cache",
}
# Copies in these places are suggested for removal first.
LESS_IMPORTANT = ("\\downloads\\", "\\temp\\", "\\tmp\\", "\\backup", "\\old\\", "\\copy", "\\.trash")
COPY_MARKERS = (" - copy", "(1)", "(2)", "(3)", " copy.", "_copy", "-copy")
CACHE_FILE = os.path.join(cleaner.DATA_DIR, "dupes_cache.db")
CACHE_DAYS = 90


class HashCache:
    """(path, size, mtime) -> quick and full fingerprints, kept between searches."""

    def __init__(self, path=None):
        self.path = path or CACHE_FILE
        self.rows, self.new = {}, {}
        self.lock = threading.Lock()
        try:
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS h (path TEXT PRIMARY KEY, size INTEGER, mtime REAL,"
                           " quick TEXT, full TEXT, seen REAL)")
                for path_, size, mtime, quick, full in db.execute("SELECT path, size, mtime, quick, full FROM h"):
                    self.rows[path_] = (size, mtime, quick, full)
        except sqlite3.Error:
            self.rows = {}

    def get(self, f, kind):
        row = self.rows.get(os.path.normcase(f[0]))
        if row and row[0] == f[2] and abs(row[1] - f[1]) < 0.001:
            return row[2] if kind == "quick" else row[3]
        return None

    def put(self, f, kind, value):
        key = os.path.normcase(f[0])
        with self.lock:
            old = self.new.get(key) or self.rows.get(key)
            same = old and old[0] == f[2] and abs(old[1] - f[1]) < 0.001
            quick = value if kind == "quick" else (old[2] if same else None)
            full = value if kind == "full" else (old[3] if same else None)
            self.new[key] = (f[2], f[1], quick, full)

    def touch(self, f):
        """Mark a cached file as seen so it isn't dropped as old."""
        key = os.path.normcase(f[0])
        if key in self.rows and key not in self.new:
            with self.lock:
                self.new[key] = self.rows[key]

    def save(self):
        now = time.time()
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            with closing(sqlite3.connect(self.path)) as db, db:
                db.execute("CREATE TABLE IF NOT EXISTS h (path TEXT PRIMARY KEY, size INTEGER, mtime REAL,"
                           " quick TEXT, full TEXT, seen REAL)")
                db.executemany("INSERT OR REPLACE INTO h VALUES (?, ?, ?, ?, ?, ?)",
                               [(k, *v, now) for k, v in self.new.items()])
                db.execute("DELETE FROM h WHERE seen < ?", (now - CACHE_DAYS * 86400,))
        except sqlite3.Error:
            pass


def _quick_hash(path, size):
    h = hashlib.blake2b(digest_size=16)
    with open(path, "rb") as f:
        h.update(f.read(EDGE))
        if size > 2 * EDGE:
            f.seek(-EDGE, os.SEEK_END)
            h.update(f.read(EDGE))
    return h.hexdigest()


class DuplicateFinder:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.state = "idle"     # idle | running | done | cancelled
        self.stage = ""
        self.root = None
        self.min_size = 0
        self.listed = 0
        self.candidates = 0
        self.to_hash = 0        # bytes to fully hash
        self.hashed = 0
        self.cached = 0         # files whose fingerprint came from an earlier search
        self.started = self.finished = 0.0
        self.groups = []
        self._cancel = False

    # ------------------------------------------------------------ public
    def start(self, path, min_size):
        path = os.path.abspath(path)
        if not os.path.isdir(path):
            raise ValueError(f"Not a folder: {path}")
        if self.state == "running":
            raise RuntimeError("A duplicate search is already running")
        self.reset()
        self.root, self.min_size = path, max(int(min_size), 1)
        self.state, self.started = "running", time.time()
        threading.Thread(target=self._run, daemon=True).start()

    def cancel(self):
        self._cancel = True

    def status(self):
        end = self.finished or time.time()
        return {
            "state": self.state, "stage": self.stage, "root": self.root, "listed": self.listed,
            "candidates": self.candidates, "to_hash": self.to_hash, "hashed": self.hashed, "cached": self.cached,
            "elapsed": round(end - self.started, 1) if self.started else 0,
        }

    def results(self):
        wasted = sum(g["wasted"] for g in self.groups)
        return {"root": self.root, "groups": self.groups, "wasted": wasted,
                "files": sum(len(g["files"]) for g in self.groups)}

    def check_removal(self, paths):
        """Refuse removals that would delete every copy of a group. Returns (allowed, refused)."""
        wanted = {os.path.normcase(p) for p in paths}
        allowed, refused = [], []
        known = set()
        for g in self.groups:
            members = [f["path"] for f in g["files"]]
            keys = [os.path.normcase(p) for p in members]
            known.update(keys)
            picked = [p for p, k in zip(members, keys) if k in wanted]
            if len(picked) == len(members):
                refused.append({"path": picked[-1], "reason": "Last copy is always kept"})
                picked = picked[:-1]
            for p in picked:
                f = next(x for x in g["files"] if x["path"] == p)
                try:
                    st = os.stat(p)
                    if st.st_size != g["size"] or abs(st.st_mtime - f["mtime"]) > 2:
                        refused.append({"path": p, "reason": "File changed since the search"})
                        continue
                except OSError:
                    refused.append({"path": p, "reason": "Not found"})
                    continue
                allowed.append(p)
        for p in paths:
            if os.path.normcase(p) not in known:
                refused.append({"path": p, "reason": "Not part of the last search"})
        return allowed, refused

    def forget(self, removed):
        """Drop removed files from the results; groups with one file left disappear."""
        gone = {os.path.normcase(p) for p in removed}
        groups = []
        for g in self.groups:
            g["files"] = [f for f in g["files"] if os.path.normcase(f["path"]) not in gone]
            if len(g["files"]) > 1:
                g["wasted"] = g["size"] * (len(g["files"]) - 1)
                groups.append(g)
        self.groups = groups

    # ------------------------------------------------------------ pipeline
    def _run(self):
        try:
            self.stage = "Listing files"
            by_size = self._list()
            if self._cancel:
                return self._finish("cancelled")

            self.stage = "Comparing quick fingerprints"
            self.cache = HashCache()
            groups = [paths for paths in by_size.values() if len(paths) > 1]
            groups = [self._drop_hardlinks(g) for g in groups]
            groups = [g for g in groups if len(g) > 1]
            self.candidates = sum(len(g) for g in groups)
            groups = self._split(groups, lambda f: self._cached(f, "quick", lambda: _quick_hash(f[0], f[2])))
            if self._cancel:
                return self._finish("cancelled")

            self.stage = "Verifying full contents"
            self.to_hash = sum(f[2] for g in groups for f in g)
            groups = self._split(groups, lambda f: self._cached(f, "full", lambda: self._full_hash(f), count=True))
            if self._cancel:
                return self._finish("cancelled")

            self.groups = self._build(groups)
            self.cache.save()
            self._finish("done")
        except Exception as e:  # keep the UI informed instead of hanging
            self.stage = f"Error: {e}"
            self._finish("done")

    def _finish(self, state):
        self.finished = time.time()
        self.state = state

    def _list(self):
        by_size = {}
        stack = [self.root]
        protected = [t for t in cleaner.PROTECTED_TREES]
        while stack and not self._cancel:
            d = stack.pop()
            try:
                it = os.scandir(d)
            except OSError:
                continue
            with it:
                for e in it:
                    try:
                        st = e.stat(follow_symlinks=False)
                        if st.st_file_attributes & 0x400:  # reparse point
                            continue
                        if e.is_dir(follow_symlinks=False):
                            low = os.path.normcase(e.path)
                            if e.name.lower() in SKIP_NAMES or any(low == t or low.startswith(t + os.sep) for t in protected):
                                continue
                            stack.append(e.path)
                        elif st.st_size >= self.min_size:
                            by_size.setdefault(st.st_size, []).append((e.path, st.st_mtime, st.st_size))
                            self.listed += 1
                    except OSError:
                        continue
        return by_size

    @staticmethod
    def _drop_hardlinks(files):
        seen, out = set(), []
        for f in files:
            try:
                st = os.stat(f[0])
                key = (st.st_dev, st.st_ino)
            except OSError:
                continue
            if st.st_ino and key in seen:
                continue
            seen.add(key)
            out.append(f)
        return out

    def _cached(self, f, kind, compute, count=False):
        value = self.cache.get(f, kind)
        if value:
            self.cache.touch(f)
            if count:
                with self.lock:
                    self.hashed += f[2]
                    self.cached += 1
            return value
        value = compute()
        self.cache.put(f, kind, value)
        return value

    def _full_hash(self, f):
        h = hashlib.blake2b(digest_size=20)
        with open(f[0], "rb") as fh:
            while True:
                if self._cancel:
                    raise InterruptedError
                buf = fh.read(CHUNK)
                if not buf:
                    break
                h.update(buf)
                with self.lock:
                    self.hashed += len(buf)
        return h.hexdigest()

    def _split(self, groups, keyfn):
        """Re-group each candidate group by keyfn (run in parallel); keep sub-groups with 2+ files."""
        flat = [f for g in groups for f in g]

        def safe(f):
            if self._cancel:
                return None
            try:
                return keyfn(f)
            except (OSError, InterruptedError):
                return None

        with ThreadPoolExecutor(max_workers=HASH_WORKERS) as pool:
            keys = list(pool.map(safe, flat))
        out, i = [], 0
        for g in groups:
            sub = {}
            for f in g:
                k = keys[i]
                i += 1
                if k is not None:
                    sub.setdefault(k, []).append(f)
            out.extend(s for s in sub.values() if len(s) > 1)
        return out

    @staticmethod
    def _keep_score(f):
        """Lower is better to keep: normal location, no copy marker, shallow path, oldest."""
        low = f[0].lower()
        name = os.path.basename(low)
        return (any(m in low for m in LESS_IMPORTANT), any(m in name for m in COPY_MARKERS),
                low.count("\\"), f[1])

    def _build(self, groups):
        out = []
        for g in groups:
            g = sorted(g, key=self._keep_score)
            size = g[0][2]
            out.append({
                "id": len(out), "name": os.path.basename(g[0][0]), "size": size,
                "wasted": size * (len(g) - 1),
                "files": [{"path": p, "mtime": m, "keep": i == 0} for i, (p, m, _) in enumerate(g)],
            })
        out.sort(key=lambda x: x["wasted"], reverse=True)
        for i, g in enumerate(out):
            g["id"] = i
        return out[:MAX_GROUPS]
