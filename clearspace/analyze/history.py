"""Scan history: every finished Disk usage scan is saved, so two scans can be compared.

A snapshot keeps each folder of at least 10 MB (size and file count), compressed: a full scan
of C: is a few hundred KB. Folders under 10 MB are not kept, so a folder missing from one snapshot
was smaller than 10 MB then (or did not exist); its change is counted from 0 and marked as such.
The last 20 scans of each location are kept.
"""
import gzip
import json
import os
import threading
import time

from clearspace.core import cleaner

DIR = os.path.join(cleaner.DATA_DIR, "history")
INDEX = os.path.join(DIR, "index.json")
MIN_SIZE = 10 * 1024 * 1024
KEEP = 20
LIST_MIN = 50 * 1024 * 1024  # smallest change worth listing
lock = threading.Lock()


def _key(root):
    return os.path.normcase(os.path.abspath(root)).rstrip("\\") or root


def _read_index():
    try:
        with open(INDEX, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return []


def _write_index(entries):
    tmp = INDEX + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(entries, f)
    os.replace(tmp, INDEX)


def snapshot(root_node):
    """{relative folder path: [bytes, files]} for every folder of at least MIN_SIZE."""
    base = root_node.path
    folders = {}
    stack = [root_node]
    while stack:
        n = stack.pop()
        if n.size < MIN_SIZE and n is not root_node:
            continue
        rel = n.path[len(base):].lstrip("\\")
        folders[rel] = [n.size, n.files]
        stack.extend(n.children)
    return folders


def save(scanner):
    """Called when a scan finishes. Never raises: history must not break scanning."""
    try:
        root = scanner.root
        folders = snapshot(root)
        now = time.time()
        sid = f"{int(now * 1000)}"
        meta = {"id": sid, "root": root.path, "key": _key(root.path), "time": now, "size": root.size,
                "files": root.files, "folders": len(folders), "method": scanner.method}
        with lock:
            os.makedirs(DIR, exist_ok=True)
            with gzip.open(os.path.join(DIR, sid + ".json.gz"), "wt", encoding="utf-8") as f:
                json.dump({**meta, "data": folders}, f)
            entries = _read_index() + [meta]
            same = sorted((e for e in entries if e["key"] == meta["key"]), key=lambda e: e["time"])
            for old in same[:-KEEP]:
                entries.remove(old)
                try:
                    os.remove(os.path.join(DIR, old["id"] + ".json.gz"))
                except OSError:
                    pass
            _write_index(entries)
        return meta
    except Exception:
        return None


def scans(root=None):
    entries = sorted(_read_index(), key=lambda e: e["time"], reverse=True)
    if root:
        k = _key(root)
        entries = [e for e in entries if e["key"] == k]
    return entries


def _load(sid):
    if not sid.isdigit():
        raise ValueError("Unknown scan")
    try:
        with gzip.open(os.path.join(DIR, sid + ".json.gz"), "rt", encoding="utf-8") as f:
            return json.load(f)
    except OSError:
        raise ValueError("That scan is no longer saved")


def _parent(rel):
    return rel.rsplit("\\", 1)[0] if "\\" in rel else ("" if rel else None)


def compare(old_id, new_id, limit=200):
    old, new = _load(old_id), _load(new_id)
    if old["key"] != new["key"]:
        raise ValueError("The two scans are of different locations")
    if old["time"] > new["time"]:
        old, new = new, old
    a, b = old["data"], new["data"]
    keys = set(a) | set(b)
    delta = {k: b.get(k, [0, 0])[0] - a.get(k, [0, 0])[0] for k in keys}
    biggest_child = {}
    for k in keys:
        p = _parent(k)
        if p is not None:
            biggest_child[p] = max(biggest_child.get(p, 0), abs(delta[k]))
    changes = []
    for k in keys:
        d = delta[k]
        # List a folder only where the change happens: not when one subfolder explains most of it.
        if abs(d) < LIST_MIN or biggest_child.get(k, 0) > abs(d) / 2:
            continue
        changes.append({"path": os.path.join(new["root"], k) if k else new["root"], "rel": k,
                        "old": a[k][0] if k in a else None, "new": b[k][0] if k in b else None,
                        "delta": d, "files_delta": b.get(k, [0, 0])[1] - a.get(k, [0, 0])[1]})
    changes.sort(key=lambda c: abs(c["delta"]), reverse=True)
    strip = lambda m: {x: m[x] for x in ("id", "root", "time", "size", "files")}
    return {"old": strip(old), "new": strip(new), "delta": new["size"] - old["size"],
            "changes": changes[:limit], "min_size": MIN_SIZE, "list_min": LIST_MIN}
