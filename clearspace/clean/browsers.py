"""Browser data per profile: cache, offline site data, history and cookies.

Chromium browsers (Chrome, Edge, Brave, Vivaldi, Opera) keep one "User Data" folder with a
"lockfile" that is held open while the browser runs. Firefox locks "parent.lock" in each profile.
Nothing is removed from a running browser: it would rewrite the files or lose data.
Passwords, bookmarks, extensions, IndexedDB and settings are never touched.
"""
import configparser
import glob
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor

from clearspace.core import cleaner
from clearspace.core import winapi

LOCAL = os.environ.get("LOCALAPPDATA", "")
ROAMING = os.environ.get("APPDATA", "")

CHROMIUM = [
    ("chrome", "Chrome", os.path.join(LOCAL, "Google", "Chrome", "User Data")),
    ("edge", "Edge", os.path.join(LOCAL, "Microsoft", "Edge", "User Data")),
    ("brave", "Brave", os.path.join(LOCAL, "BraveSoftware", "Brave-Browser", "User Data")),
    ("vivaldi", "Vivaldi", os.path.join(LOCAL, "Vivaldi", "User Data")),
    ("opera", "Opera", os.path.join(ROAMING, "Opera Software", "Opera Stable")),
    ("operagx", "Opera GX", os.path.join(ROAMING, "Opera Software", "Opera GX Stable")),
]

# What each kind removes, relative to a Chromium profile folder.
KINDS = {
    "cache": {
        "label": "Cache", "delete": "permanent",
        "help": "Copies of pages, images and scripts. Pages load a little slower the first time.",
        "chromium": ["Cache", "Code Cache", "GPUCache", "DawnWebGPUCache", "DawnGraphiteCache"],
        "firefox_local": ["cache2", "startupCache", "thumbnails"],
    },
    "offline": {
        "label": "Offline site data", "delete": "permanent",
        "help": "Files sites saved to work offline (service worker caches). Sites download them again.",
        "chromium": [os.path.join("Service Worker", "CacheStorage"), os.path.join("Service Worker", "ScriptCache")],
        "firefox_roaming": [os.path.join("storage", "default", "*", "cache")],
    },
    "history": {
        "label": "History", "delete": "recycle",
        "help": "Pages you visited and the suggestions made from them. Bookmarks stay.",
        "chromium": ["History", "History-journal", "Visited Links", "Top Sites", "Top Sites-journal"],
        # Firefox keeps history and bookmarks in the same file (places.sqlite), so it is not offered.
    },
    "cookies": {
        "label": "Cookies", "delete": "recycle",
        "help": "Sign-ins and site preferences. You will be signed out of websites.",
        "chromium": [os.path.join("Network", "Cookies"), os.path.join("Network", "Cookies-journal"),
                     "Cookies", "Cookies-journal"],
        "firefox_roaming": ["cookies.sqlite", "cookies.sqlite-wal", "cookies.sqlite-shm"],
    },
}
# Caches the browser shares between its profiles.
CHROMIUM_SHARED = ["GrShaderCache", "GraphiteDawnCache", "ShaderCache", "GPUPersistentCache"]


def _paths(base, names):
    out = []
    for n in names:
        out += glob.glob(os.path.join(glob.escape(base), n))
    return out


def _chromium_profiles(user_data):
    try:
        with open(os.path.join(user_data, "Local State"), encoding="utf-8") as f:
            cache = json.load(f).get("profile", {}).get("info_cache", {})
    except (OSError, ValueError):
        cache = {}
    names = {d: (v.get("name") or d) for d, v in cache.items()}
    if not names and os.path.isdir(os.path.join(user_data, "Default")):
        names = {"Default": "Default"}
    # Opera keeps its single profile in the User Data folder itself.
    if not names and os.path.exists(os.path.join(user_data, "Preferences")):
        names = {"": "Default"}
    return [(d, n) for d, n in names.items() if os.path.isdir(os.path.join(user_data, d))]


def _firefox_profiles():
    ini = os.path.join(ROAMING, "Mozilla", "Firefox", "profiles.ini")
    cp = configparser.ConfigParser(interpolation=None)
    try:
        cp.read(ini, encoding="utf-8")
    except (OSError, configparser.Error):
        return []
    out = []
    for sec in cp.sections():
        if not sec.startswith("Profile") or "Path" not in cp[sec]:
            continue
        rel = cp[sec].get("IsRelative", "1") == "1"
        path = cp[sec]["Path"].replace("/", "\\")
        roaming = os.path.join(ROAMING, "Mozilla", "Firefox", path) if rel else path
        local = os.path.join(LOCAL, "Mozilla", "Firefox", path) if rel else path
        if os.path.isdir(roaming):
            out.append((cp[sec].get("Name", path), roaming, local))
    return out


def _running(lockfile):
    return os.path.exists(lockfile) and winapi.file_in_use(lockfile)


def profiles():
    """Every browser profile with the files each kind would remove (not measured yet)."""
    out = []
    for bid, browser, user_data in CHROMIUM:
        if not os.path.isdir(user_data):
            continue
        running = _running(os.path.join(user_data, "lockfile"))
        for d, name in _chromium_profiles(user_data):
            base = os.path.join(user_data, d)
            out.append({"id": f"{bid}|{d}", "browser": browser, "profile": name, "folder": base, "running": running,
                        "paths": {k: _paths(base, v["chromium"]) for k, v in KINDS.items()}})
        shared = _paths(user_data, CHROMIUM_SHARED)
        if shared:
            out.append({"id": f"{bid}|*", "browser": browser, "profile": "Shared by all profiles", "folder": user_data,
                        "running": running, "paths": {"cache": shared, "offline": [], "history": [], "cookies": []}})
    for name, roaming, local in _firefox_profiles():
        paths = {}
        for k, v in KINDS.items():
            paths[k] = _paths(local, v.get("firefox_local", [])) + _paths(roaming, v.get("firefox_roaming", []))
        out.append({"id": f"firefox|{os.path.basename(roaming)}", "browser": "Firefox", "profile": name,
                    "folder": roaming, "running": _running(os.path.join(roaming, "parent.lock")), "paths": paths})
    return out


def _rule(kind, paths):
    """A cleanup rule (see cleaner.py) for one kind in one profile."""
    return {"id": kind, "name": KINDS[kind]["label"], "paths": [glob.escape(p) for p in paths],
            "mode": "contents", "delete": KINDS[kind]["delete"], "level": "review"}


def _measure(p):
    sizes = {}
    for k, paths in p["paths"].items():
        m = cleaner.measure_rule(_rule(k, paths))
        sizes[k] = m["size"]
    return {"id": p["id"], "browser": p["browser"], "profile": p["profile"], "folder": p["folder"],
            "running": p["running"], "sizes": sizes,
            "offered": [k for k, paths in p["paths"].items() if paths]}


def measure():
    items = profiles()
    with ThreadPoolExecutor(max_workers=6) as pool:
        out = list(pool.map(_measure, items))
    return {"items": out, "kinds": {k: {"label": v["label"], "help": v["help"], "delete": v["delete"]}
                                    for k, v in KINDS.items()},
            "measured_at": time.time()}


def clean(ids, kinds):
    """Remove the chosen kinds from the chosen profiles. Running browsers are refused."""
    kinds = [k for k in kinds if k in KINDS]
    by_id = {p["id"]: p for p in profiles()}  # read again: the browser may have started since
    results = []
    for pid in ids:
        p = by_id.get(pid)
        if not p:
            results.append({"id": pid, "ok": False, "reason": "Profile not found"})
            continue
        if p["running"]:
            results.append({"id": pid, "browser": p["browser"], "profile": p["profile"], "ok": False,
                            "reason": f"{p['browser']} is running. Close it (check the taskbar corner too) and try again."})
            continue
        freed = removed = failed = 0
        for k in kinds:
            if not p["paths"].get(k):
                continue
            res = cleaner.clean_rule(_rule(k, p["paths"][k]))
            freed, removed, failed = freed + res["freed"], removed + res["removed"], failed + res["failed"]
            if res["removed"] or res["failed"]:
                cleaner.log_action("clean", rule=f"browser_{k}", name=f"{p['browser']} ({p['profile']}): {KINDS[k]['label']}",
                                   freed=res["freed"], removed=res["removed"], failed=res["failed"],
                                   method=KINDS[k]["delete"])
        results.append({"id": pid, "browser": p["browser"], "profile": p["profile"], "ok": True,
                        "freed": freed, "removed": removed, "failed": failed})
    return results
