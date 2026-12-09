"""Multi-threaded disk scanner.

Walks a folder tree with os.scandir (which reuses the metadata Windows returns while listing,
so no extra stat call per file), builds an in-memory tree of folders with recursive sizes,
and keeps the largest files and per-extension totals.

Whole NTFS drives scanned as administrator use the fast path in mft.py (reads the
Master File Table directly, like WizTree); anything else falls back to the folder walk.
"""
import csv
import fnmatch
import heapq
import os
import queue
import re
import threading
import time

from clearspace.analyze import mft
from clearspace.core import winapi

FILE_ATTRIBUTE_REPARSE_POINT = 0x400
TOP_FILES_PER_DIR = 40
TOP_FILES_GLOBAL = 300
WORKERS = 16

EXT_GROUPS = {
    "Video": {".mp4", ".mkv", ".avi", ".mov", ".wmv", ".webm", ".m4v", ".flv"},
    "Images": {".jpg", ".jpeg", ".png", ".gif", ".bmp", ".webp", ".heic", ".raw", ".tif", ".tiff", ".psd", ".svg"},
    "Audio": {".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".wma"},
    "Documents": {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".txt", ".csv", ".odt", ".rtf", ".md", ".epub"},
    "Archives & installers": {".zip", ".7z", ".rar", ".tar", ".gz", ".iso", ".msi", ".exe", ".cab", ".whl", ".msix", ".appx"},
    "Game & app data": {".pak", ".bundle", ".assets", ".forge", ".vpk", ".bin", ".dat", ".arc", ".wad", ".big"},
    "Code & dev": {".py", ".js", ".ts", ".pyc", ".dll", ".so", ".lib", ".obj", ".pdb", ".jar", ".class", ".json", ".ipynb"},
    "AI models": {".pt", ".pth", ".onnx", ".ckpt", ".safetensors", ".gguf", ".h5", ".pb", ".tflite", ".weights", ".npy", ".npz", ".pkl"},
    "Disk images & VMs": {".vhdx", ".vhd", ".vmdk", ".vdi", ".qcow2"},
    "System": {".sys", ".log", ".etl", ".tmp", ".cache", ".db"},
}
EXT_TO_GROUP = {ext: g for g, exts in EXT_GROUPS.items() for ext in exts}


class Node:
    __slots__ = ("name", "path", "parent", "children", "own_size", "size",
                 "files", "own_files", "dirs", "mtime", "top_files", "error")

    def __init__(self, name, path, parent=None):
        self.name = name
        self.path = path
        self.parent = parent
        self.children = []
        self.own_size = 0      # bytes of files directly inside
        self.size = 0          # recursive bytes
        self.own_files = 0
        self.files = 0         # recursive file count
        self.dirs = 0          # recursive folder count
        self.mtime = 0.0
        self.top_files = []    # [(size, name, mtime)] largest files directly inside
        self.error = False


class Scanner:
    def __init__(self):
        self.lock = threading.Lock()
        self.reset()

    def reset(self):
        self.root = None
        self.index = {}
        self.state = "idle"     # idle | scanning | done | cancelled | error
        self.started = 0.0
        self.finished = 0.0
        self.scanned_files = 0
        self.scanned_dirs = 0
        self.scanned_bytes = 0
        self.skipped = 0
        self.current = ""
        self.largest = []       # min-heap of (size, path, mtime)
        self.ext_totals = {}    # group -> [bytes, count]
        self.method = "walk"    # walk | mft
        self.stage = ""
        self.progress = 0.0
        self.note = ""
        self.timing = {}
        self._cancel = False

    # ------------------------------------------------------------ public
    def start(self, path: str):
        path = os.path.abspath(path)
        if not os.path.isdir(path):
            raise ValueError(f"Not a folder: {path}")
        if self.state == "scanning":
            raise RuntimeError("A scan is already running")
        self.reset()
        self.state = "scanning"
        self.started = time.time()
        root_name = path if path.endswith("\\") else os.path.basename(path) or path
        self.root = Node(root_name, path)
        self.index[path.lower()] = self.root
        threading.Thread(target=self._run, daemon=True).start()

    def cancel(self):
        self._cancel = True

    def status(self):
        end = self.finished or time.time()
        return {
            "state": "scanning" if self.state == "done" and getattr(self, "_saving", False) else self.state,
            "root": self.root.path if self.root else None,
            "files": self.scanned_files,
            "dirs": self.scanned_dirs,
            "bytes": self.scanned_bytes,
            "skipped": self.skipped,
            "current": self.current,
            "elapsed": round(end - self.started, 1) if self.started else 0,
            "method": self.method,
            "stage": self.stage,
            "progress": round(self.progress, 3),
            "note": self.note,
            "timing": self.timing,
        }

    def node_info(self, path=None, limit=200):
        if not self.root:
            return None
        node = self.root if not path else self.index.get(os.path.abspath(path).lower())
        if node is None:
            return None
        items = [{
            "type": "dir", "name": c.name, "path": c.path, "size": c.size,
            "files": c.files, "dirs": c.dirs, "mtime": c.mtime, "error": c.error,
        } for c in node.children]
        shown = 0
        for size, name, mtime in node.top_files:
            items.append({"type": "file", "name": name, "path": os.path.join(node.path, name),
                          "size": size, "mtime": mtime})
            shown += size
        rest = node.own_size - shown
        if rest > 0:
            items.append({"type": "rest", "name": f"{node.own_files - len(node.top_files)} smaller files",
                          "path": node.path, "size": rest})
        items.sort(key=lambda i: i["size"], reverse=True)
        crumbs = []
        n = node
        while n:
            crumbs.append({"name": n.name, "path": n.path})
            n = n.parent
        return {
            "path": node.path, "name": node.name, "size": node.size, "files": node.files,
            "dirs": node.dirs, "items": items[:limit], "crumbs": crumbs[::-1],
            "complete": self.state == "done",
        }

    def largest_files(self, limit=100):
        return [{"path": p, "name": os.path.basename(p), "size": s, "mtime": m}
                for s, p, m in sorted(self.largest, reverse=True)[:limit]]

    def search(self, query, limit=500):
        """Folders, and the files the scan kept (the largest of each folder), whose name matches.
        A query with * or ? is a wildcard pattern; anything else matches part of the name."""
        q = (query or "").strip().lower()
        if not q or not self.root:
            return {"items": [], "more": False}
        pattern = q if any(c in q for c in "*?") else f"*{q}*"
        out = []
        for node in list(self.index.values()):
            if node is not self.root and fnmatch.fnmatchcase(node.name.lower(), pattern):
                out.append({"type": "dir", "name": node.name, "path": node.path, "size": node.size,
                            "files": node.files, "mtime": node.mtime})
            for size, name, mtime in node.top_files:
                if fnmatch.fnmatchcase(name.lower(), pattern):
                    out.append({"type": "file", "name": name, "path": os.path.join(node.path, name), "size": size,
                                "files": 1, "mtime": mtime})
        out.sort(key=lambda i: i["size"], reverse=True)
        return {"items": out[:limit], "more": len(out) > limit, "total": len(out)}

    def export_csv(self, dest_dir):
        """Write every folder of the scan, and the files it kept, to a CSV file. Returns its path."""
        if not self.root or self.state != "done":
            raise ValueError("Finish a scan first.")
        os.makedirs(dest_dir, exist_ok=True)
        stamp = time.strftime("%Y-%m-%d %H%M")
        label = re.sub(r"[^\w-]+", "_", self.root.path.rstrip("\\/")).strip("_") or "scan"
        path = os.path.join(dest_dir, f"Clearspace disk usage {label} {stamp}.csv")
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            w = csv.writer(f)
            w.writerow(["Path", "Type", "Size (bytes)", "Files", "Folders", "Modified"])
            for node in sorted(self.index.values(), key=lambda n: n.path.lower()):
                w.writerow([node.path, "Folder", node.size, node.files, node.dirs,
                            time.strftime("%Y-%m-%d %H:%M", time.localtime(node.mtime)) if node.mtime else ""])
                for size, name, mtime in node.top_files:
                    w.writerow([os.path.join(node.path, name), "File", size, "", "",
                                time.strftime("%Y-%m-%d %H:%M", time.localtime(mtime)) if mtime else ""])
        return path

    def file_types(self):
        out = [{"group": g, "size": v[0], "count": v[1]} for g, v in self.ext_totals.items()]
        return sorted(out, key=lambda x: x["size"], reverse=True)

    # ------------------------------------------------------------ internals
    on_done = None  # called with the scanner when a scan finishes (scan history)

    def _run(self):
        self._saving = True  # report "scanning" until the history is saved, so the UI reads it complete
        try:
            self._run_scan()
            if self.state == "done" and self.on_done:
                self.on_done(self)
        finally:
            self._saving = False

    def _run_scan(self):
        if mft.is_ntfs_root(self.root.path):
            if winapi.is_admin():
                try:
                    self._run_mft()
                    return
                except InterruptedError:
                    self.state = "cancelled"
                    self.finished = time.time()
                    return
                except Exception as e:  # any parsing problem: fall back to the reliable walk
                    self.note = f"Fast scan unavailable ({e}); used the normal scan."
                    self._reset_tree()
            else:
                self.note = "Run as administrator to scan whole drives in seconds."
        self.method, self.stage = "walk", "Scanning folders"
        self._run_walk()

    def _reset_tree(self):
        path = self.root.path
        self.root = Node(self.root.name, path)
        self.index = {path.lower(): self.root}
        self.scanned_files = self.scanned_dirs = self.scanned_bytes = 0
        self.largest, self.ext_totals = [], {}

    def _run_mft(self):
        self.method, self.stage = "mft", "Reading file table"

        def progress(done, total):
            self.progress = done / total if total else 0
            self.scanned_bytes = done

        scan = mft.MftScan(self.root.path, progress, lambda: self._cancel).run()
        tree_start = time.perf_counter()
        self.stage, self.progress, self.scanned_bytes = "Building folder tree", 1.0, 0
        n, flags, parent, names = scan.n, scan.flags, scan.parent, scan.names
        used = scan.used
        sizes, mtimes = scan.size, scan.mtime
        root = self.root
        root.mtime = mtimes[mft.ROOT_FRN]
        nodes = {mft.ROOT_FRN: root}
        bad = set()
        index = self.index

        def node_for(frn):
            chain = []
            f = frn
            while f not in nodes:
                if f in bad or f >= n or flags[f] & 3 != 3 or names[f] is None or len(chain) > 2048:
                    bad.update(chain)
                    bad.add(f)
                    return None
                chain.append(f)
                f = parent[f]
            p = nodes[f]
            for x in reversed(chain):
                nm = names[x]
                base = p.path
                child = Node(nm, (base + nm) if base.endswith("\\") else (base + "\\" + nm), p)
                child.mtime = mtimes[x]
                p.children.append(child)
                nodes[x] = child
                index[child.path.lower()] = child
                p = child
            return p

        for frn in used:
            if flags[frn] == 3 and frn not in nodes:
                node_for(frn)
        self.scanned_dirs = len(nodes) - 1

        tops = {}
        ext_totals = self.ext_totals
        largest = self.largest
        big = 50 * 1024 * 1024
        files = total = 0
        for frn in used:
            if flags[frn] != 1:
                continue
            name = names[frn]
            if name is None:
                continue
            node = nodes.get(parent[frn])
            if node is None:
                continue
            sz = sizes[frn]
            mt = mtimes[frn]
            node.own_size += sz
            node.own_files += 1
            files += 1
            total += sz
            top = tops.get(node)
            if top is None:
                tops[node] = [(sz, name, mt)]
            elif len(top) < TOP_FILES_PER_DIR:
                heapq.heappush(top, (sz, name, mt))
            elif sz > top[0][0]:
                heapq.heapreplace(top, (sz, name, mt))
            dot = name.rfind(".")
            group = EXT_TO_GROUP.get(name[dot:].lower(), "Other") if dot > 0 else "Other"
            acc = ext_totals.get(group)
            if acc is None:
                ext_totals[group] = [sz, 1]
            else:
                acc[0] += sz
                acc[1] += 1
            if sz > big:
                entry = (sz, os.path.join(node.path, name), mt)
                if len(largest) < TOP_FILES_GLOBAL:
                    heapq.heappush(largest, entry)
                elif sz > largest[0][0]:
                    heapq.heapreplace(largest, entry)
        # Ordinary files were already summed per parent folder inside the worker processes.
        for agg in scan.aggs:
            for par, (sz, count, top_part) in agg.items():
                node = nodes.get(par)
                if node is None:
                    continue
                node.own_size += sz
                node.own_files += count
                files += count
                total += sz
                top = tops.get(node)
                if top is None:
                    tops[node] = top_part
                else:
                    top.extend(top_part)  # trimmed to TOP_FILES_PER_DIR below
        for g, (b, c) in scan.ext_totals.items():
            acc = ext_totals.get(g)
            if acc is None:
                ext_totals[g] = [b, c]
            else:
                acc[0] += b
                acc[1] += c
        for sz, par, name, mt in scan.big:
            node = nodes.get(par)
            if node is None:
                continue
            entry = (sz, (node.path + name) if node.path.endswith("\\") else (node.path + "\\" + name), mt)
            if len(largest) < TOP_FILES_GLOBAL:
                heapq.heappush(largest, entry)
            elif sz > largest[0][0]:
                heapq.heapreplace(largest, entry)
        for node, top in tops.items():
            node.top_files = heapq.nlargest(TOP_FILES_PER_DIR, top) if len(top) > TOP_FILES_PER_DIR \
                else sorted(top, reverse=True)
        self.scanned_files, self.scanned_bytes = files, total
        self._aggregate()
        self.timing = {**{k: round(v, 2) for k, v in scan.timing.items()},
                       "tree": round(time.perf_counter() - tree_start, 2), **scan.stats}
        self.finished = time.time()
        self.state = "done"

    def _run_walk(self):
        q = queue.Queue()
        q.put(self.root)
        threads = [threading.Thread(target=self._worker, args=(q,), daemon=True) for _ in range(WORKERS)]
        for t in threads:
            t.start()
        q.join()
        for _ in threads:
            q.put(None)
        if self._cancel:
            self.state = "cancelled"
        self._aggregate()
        self.finished = time.time()
        if self.state == "scanning":
            self.state = "done"

    def _worker(self, q):
        while True:
            node = q.get()
            if node is None:
                q.task_done()
                return
            try:
                if not self._cancel:
                    self._scan_dir(node, q)
            finally:
                q.task_done()

    def _scan_dir(self, node, q):
        self.current = node.path
        files = dirs = 0
        size_total = 0
        top = []
        ext_local = {}
        big_local = []
        try:
            with os.scandir(node.path) as it:
                for entry in it:
                    try:
                        st = entry.stat(follow_symlinks=False)
                    except OSError:
                        continue
                    if st.st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT:
                        continue  # junctions/symlinks: skip to avoid loops and double counting
                    if entry.is_dir(follow_symlinks=False):
                        child = Node(entry.name, entry.path, node)
                        child.mtime = st.st_mtime
                        node.children.append(child)
                        dirs += 1
                        with self.lock:
                            self.index[entry.path.lower()] = child
                        q.put(child)
                    else:
                        sz = st.st_size
                        files += 1
                        size_total += sz
                        item = (sz, entry.name, st.st_mtime)
                        if len(top) < TOP_FILES_PER_DIR:
                            heapq.heappush(top, item)
                        elif sz > top[0][0]:
                            heapq.heapreplace(top, item)
                        ext = os.path.splitext(entry.name)[1].lower()
                        group = EXT_TO_GROUP.get(ext, "Other")
                        acc = ext_local.setdefault(group, [0, 0])
                        acc[0] += sz
                        acc[1] += 1
                        if sz > 50 * 1024 * 1024:
                            big_local.append((sz, entry.path, st.st_mtime))
        except OSError:
            node.error = True
            with self.lock:
                self.skipped += 1
            return

        node.own_size = size_total
        node.own_files = files
        node.top_files = sorted(top, reverse=True)
        with self.lock:
            self.scanned_files += files
            self.scanned_dirs += dirs
            self.scanned_bytes += size_total
            for g, (b, c) in ext_local.items():
                acc = self.ext_totals.setdefault(g, [0, 0])
                acc[0] += b
                acc[1] += c
            for item in big_local:
                if len(self.largest) < TOP_FILES_GLOBAL:
                    heapq.heappush(self.largest, item)
                elif item[0] > self.largest[0][0]:
                    heapq.heapreplace(self.largest, item)

    def _aggregate(self):
        """Post-order pass computing recursive sizes (iterative: deep trees exceed recursion limits)."""
        order = []
        stack = [self.root]
        while stack:
            n = stack.pop()
            order.append(n)
            stack.extend(n.children)
        for n in reversed(order):
            n.size = n.own_size + sum(c.size for c in n.children)
            n.files = n.own_files + sum(c.files for c in n.children)
            n.dirs = len(n.children) + sum(c.dirs for c in n.children)
            n.children.sort(key=lambda c: c.size, reverse=True)
