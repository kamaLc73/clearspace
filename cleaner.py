"""Cleanup rules, size measurement, safe deletion and the action log."""
import glob
import json
import os
import stat
import sys
import time
from concurrent.futures import ThreadPoolExecutor

import winapi

FROZEN = getattr(sys, "frozen", False)  # running from the packaged Clearspace.exe
HERE = os.path.dirname(os.path.abspath(__file__))
BUNDLE = getattr(sys, "_MEIPASS", HERE)  # read-only files shipped with the app
APP_DATA = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "Clearspace")
DATA_DIR = APP_DATA if FROZEN else HERE  # the .exe can't write next to itself reliably
RULES_FILE = os.path.join(BUNDLE, "rules.json")
LOG_FILE = os.path.join(DATA_DIR, "logs", "actions.jsonl")

# ---------------------------------------------------------------- protection

def _env(name, default=""):
    return os.path.normcase(os.path.abspath(os.environ.get(name, default))) if os.environ.get(name, default) else ""

def _protected_trees():
    """Folders whose contents the Explorer view must never delete."""
    sysdrive = os.environ.get("SystemDrive", "C:") + "\\"
    trees = [
        _env("WINDIR", r"C:\Windows"),
        _env("ProgramFiles"), _env("ProgramFiles(x86)"), _env("ProgramW6432"),
        os.path.normcase(os.path.join(sysdrive, "$Recycle.Bin")),
        os.path.normcase(os.path.join(sysdrive, "System Volume Information")),
        os.path.normcase(os.path.join(sysdrive, "Recovery")),
        os.path.normcase(os.path.join(sysdrive, "Boot")),
    ]
    return [t for t in trees if t]

def _protected_exact():
    """Folders that must not be deleted themselves (their contents may be)."""
    home = _env("USERPROFILE")
    exact = {os.path.normcase(os.environ.get("SystemDrive", "C:") + "\\"),
             _env("ProgramData"), home, os.path.normcase(os.path.dirname(home)) if home else ""}
    for sub in ("Desktop", "Documents", "Downloads", "Pictures", "Videos", "Music", "AppData",
                r"AppData\Local", r"AppData\Roaming", r"AppData\LocalLow", "OneDrive"):
        exact.add(os.path.normcase(os.path.join(home, sub)))
    exact.discard("")
    return exact

PROTECTED_TREES = _protected_trees()
PROTECTED_EXACT = _protected_exact()
PROTECTED_NAMES = {"pagefile.sys", "hiberfil.sys", "swapfile.sys", "bootmgr", "ntuser.dat", "desktop.ini"}


def is_protected(path: str):
    """Returns a reason string if the path must not be deleted from the Explorer view, else None."""
    p = os.path.normcase(os.path.abspath(path))
    if len(p) <= 3:
        return "Drive root"
    if p in PROTECTED_EXACT:
        return "Important user or system folder"
    if os.path.basename(p) in PROTECTED_NAMES:
        return "Windows system file"
    for tree in PROTECTED_TREES:
        if p == tree or p.startswith(tree + os.sep):
            return "Inside a Windows or program folder: uninstall apps from Settings instead"
    if "\\windowsapps" in p:
        return "Store apps folder"
    return None

# ---------------------------------------------------------------- logging

def log_action(action: str, **data):
    os.makedirs(os.path.dirname(LOG_FILE), exist_ok=True)
    entry = {"time": time.strftime("%Y-%m-%d %H:%M:%S"), "action": action, **data}
    with open(LOG_FILE, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def read_log(limit=200):
    if not os.path.exists(LOG_FILE):
        return []
    with open(LOG_FILE, encoding="utf-8") as f:
        lines = f.readlines()[-limit:]
    out = []
    for line in reversed(lines):
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out

# ---------------------------------------------------------------- rules

def load_rules():
    with open(RULES_FILE, encoding="utf-8") as f:
        return json.load(f)["rules"]


def _expand(pattern):
    expanded = os.path.expandvars(pattern)
    if "%" in expanded:  # unknown variable: skip
        return []
    return [p for p in glob.glob(expanded) if os.path.exists(p)]


def _targets(rule):
    seen, out = set(), []
    for pattern in rule.get("paths", []):
        for p in _expand(pattern):
            key = os.path.normcase(os.path.abspath(p))
            if len(key) <= 3 or (key in PROTECTED_EXACT and rule.get("mode") != "files"):
                continue  # safety net: a bad rule must never empty a drive root or a main folder
            if key not in seen:
                seen.add(key)
                out.append(p)
    return out


def _iter_files(rule, root):
    """Yield (path, size) of files the rule would remove under root."""
    now = time.time()
    min_age = rule.get("min_age_hours", 0) * 3600
    exts = {e.lower() for e in rule.get("extensions", [])}
    if os.path.isfile(root):
        try:
            st = os.stat(root)
            yield root, st.st_size
        except OSError:
            pass
        return
    if rule.get("mode") == "files":
        try:
            entries = list(os.scandir(root))
        except OSError:
            return
        for e in entries:
            try:
                if e.is_file(follow_symlinks=False) and os.path.splitext(e.name)[1].lower() in exts:
                    st = e.stat(follow_symlinks=False)
                    if now - st.st_mtime >= min_age:
                        yield e.path, st.st_size
            except OSError:
                continue
        return
    stack = [root]
    while stack:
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
                        stack.append(e.path)
                    elif now - st.st_mtime >= min_age:
                        yield e.path, st.st_size
                except OSError:
                    continue


def measure_rule(rule):
    item = {k: rule.get(k) for k in ("id", "group", "name", "description", "level", "delete", "admin")}
    item["admin"] = bool(rule.get("admin"))
    item["size"] = 0
    item["count"] = 0
    item["locations"] = []
    kind = rule.get("type")
    if kind == "recycle_bin":
        item["size"], item["count"] = winapi.recycle_bin_info()
        item["delete"] = "permanent"
        return item
    if kind == "root_file":
        root = os.environ.get("SystemDrive", "C:") + "\\"
        try:
            for e in os.scandir(root):
                if e.name.lower() == rule["file"].lower():
                    item["size"] = e.stat(follow_symlinks=False).st_size
                    item["count"] = 1
                    item["locations"] = [e.path]
        except OSError:
            pass
        return item
    for target in _targets(rule):
        size = count = 0
        for _, sz in _iter_files(rule, target):
            size += sz
            count += 1
        if count:
            item["locations"].append(target)
        item["size"] += size
        item["count"] += count
    return item


def measure_all():
    rules = load_rules()
    with ThreadPoolExecutor(max_workers=8) as pool:
        items = list(pool.map(measure_rule, rules))
    return {"items": items, "admin": winapi.is_admin(), "measured_at": time.time()}

# ---------------------------------------------------------------- deletion

def _force_remove(path):
    try:
        os.remove(path)
    except PermissionError:
        os.chmod(path, stat.S_IWRITE)  # clear read-only and retry
        os.remove(path)


def _remove_empty_dirs(root):
    for dirpath, dirnames, filenames in os.walk(root, topdown=False):
        if os.path.normcase(dirpath) == os.path.normcase(root):
            continue
        try:
            os.rmdir(dirpath)
        except OSError:
            pass


def clean_rule(rule):
    result = {"id": rule["id"], "name": rule["name"], "freed": 0, "removed": 0, "failed": 0}
    kind = rule.get("type")
    if rule.get("level") == "info":
        return result
    if kind == "recycle_bin":
        size, count = winapi.recycle_bin_info()
        if winapi.empty_recycle_bin():
            result["freed"], result["removed"] = size, count
        else:
            result["failed"] = 1
        return result
    recycle = rule.get("delete") == "recycle"
    for target in _targets(rule):
        for path, size in list(_iter_files(rule, target)):
            try:
                if recycle:
                    if not winapi.send_to_recycle_bin(path):
                        raise OSError("recycle failed")
                else:
                    _force_remove(path)
                result["freed"] += size
                result["removed"] += 1
            except OSError:
                result["failed"] += 1  # usually in use by a running app
        if rule.get("mode") != "files" and os.path.isdir(target):
            _remove_empty_dirs(target)
    return result


def clean(rule_ids):
    rules = {r["id"]: r for r in load_rules()}
    results = []
    for rid in rule_ids:
        rule = rules.get(rid)
        if not rule:
            continue
        res = clean_rule(rule)
        results.append(res)
        log_action("clean", rule=rid, name=rule["name"], freed=res["freed"],
                   removed=res["removed"], failed=res["failed"],
                   method="recycle" if rule.get("delete") == "recycle" else "permanent")
    return results


def recycle_paths(paths):
    """Explorer view: move user-picked files/folders to the Recycle Bin, never protected ones."""
    results = []
    for p in paths:
        reason = is_protected(p)
        if reason:
            results.append({"path": p, "ok": False, "reason": reason})
            continue
        if not os.path.exists(p):
            results.append({"path": p, "ok": False, "reason": "Not found"})
            continue
        ok = winapi.send_to_recycle_bin(p)
        results.append({"path": p, "ok": ok, "reason": None if ok else "Could not move (in use or no permission)"})
        if ok:
            log_action("recycle", path=p)
    return results
