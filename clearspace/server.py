"""The local web server behind the interface, and the command line. Started by app.py.

Run:  python app.py             (opens the UI in your browser)
      python app.py --window    (opens the UI in its own window, as Clearspace.exe does)
      python app.py --no-browser --port 8765
      python app.py --clean-safe  (clean the Junk files items rated Safe, then exit; used by the scheduled task)
Run as administrator to clean Windows' own folders.
"""
import argparse
import ctypes
import json
import mimetypes
import multiprocessing
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.parse
import urllib.request
import webbrowser
import winreg
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import clearspace
from clearspace.clean import browsers
from clearspace.core import cleaner
from clearspace.core import icons
from clearspace.core import tasks
from clearspace.maintain import drivers
from clearspace.maintain import extensions
from clearspace.clean import extras
from clearspace.analyze import history
from clearspace.clean import leftovers
from clearspace.speedup import monitor
from clearspace.clean import regscan
from clearspace.maintain import repair
from clearspace.setup import schedule
from clearspace.setup import shellmenu
from clearspace.setup import updater
from clearspace.clean import shortcuts
from clearspace.maintain import software
from clearspace.speedup import startup
from clearspace.core import winapi
from clearspace.clean.apps import Inventory, Uninstaller, read_programs
from clearspace.clean.dupes import DuplicateFinder
from clearspace.clean.projects import ProjectJunkFinder
from clearspace.analyze.scanner import Scanner
from clearspace.clean.stale import StaleFinder
from clearspace.clean.vdisks import Compactor

VERSION = clearspace.__version__
WEB = os.path.join(cleaner.BUNDLE, "web")
last_ping = [time.time()]
# Open windows: page id -> last check-in. A page says "bye" when its window closes, so Clearspace can
# quit at once instead of waiting for the check-ins to stop.
pages = {}
pages_lock = threading.Lock()
said_bye = [0.0]
TOKEN = secrets.token_urlsafe(24)  # blocks other websites from calling this local API
scanner = Scanner()
scanner.on_done = history.save
finder = DuplicateFinder()
projects = ProjectJunkFinder()
stale = StaleFinder()
orphans = leftovers.LeftoverFinder()
compactor = Compactor()
inventory = Inventory()
uninstaller = Uninstaller(inventory)
junk_cache = {"data": None, "running": False}
programs_sw = software.Software()
devices = drivers.Drivers()
fixer = repair.Repair()
empty_folders = shortcuts.EmptyFolderFinder()
shortcut_cache = {"items": []}
update_remover = extras.UpdateRemover()
shredder = extras.Shredder()
app_update = updater.Updater()
junk_lock = threading.Lock()

SYSTEM_TOOLS = {
    "disk_cleanup": ("cleanmgr.exe", "", True, "Windows Disk Cleanup"),
    "component_analyze": ("cmd.exe", "/k dism /Online /Cleanup-Image /AnalyzeComponentStore", True, "Analyze WinSxS"),
    "component_cleanup": ("cmd.exe", "/k dism /Online /Cleanup-Image /StartComponentCleanup", True, "Clean WinSxS"),
    "storage_sense": ("ms-settings:storagesense", "", False, "Storage Sense settings"),
    "apps_settings": ("ms-settings:appsfeatures", "", False, "Installed apps"),
    "device_manager": ("devmgmt.msc", "", False, "Device Manager"),
    "windows_security": ("windowsdefender:", "", False, "Windows Security"),
    "game_mode": ("ms-settings:gaming-gamemode", "", False, "Game Mode settings"),
    "power_settings": ("ms-settings:powersleep", "", False, "Power settings"),
    "troubleshoot": ("ms-settings:troubleshoot", "", False, "Troubleshooters"),
    "update_history": ("ms-settings:windowsupdate-history", "", False, "Update history"),
    "optional_updates": ("ms-settings:windowsupdate-optionalupdates", "", False, "Optional updates"),
    "system_restore": ("rstrui.exe", "", False, "System Restore"),
    "system_protection": ("SystemPropertiesProtection.exe", "", False, "System Protection"),
}


def shortcuts_scan():
    data = shortcuts.broken_shortcuts()
    shortcut_cache["items"] = data["items"]
    return data


GET_ROUTES = {  # route -> function(query) for the maintenance views
    "window/text_size": lambda q: {"size": text_size()},
    "software": lambda q: programs_sw.status(),
    "drivers": lambda q: devices.status(),
    "drivers/problems": lambda q: devices.problems(),
    "drivers/store": lambda q: devices.store(),
    "drivers/sysinfo": lambda q: devices.sysinfo(),
    "drivers/graphics": lambda q: drivers.graphics(),
    "repair": lambda q: fixer.status(),
    "repair/security": lambda q: fixer.security(),
    "shortcuts": lambda q: shortcuts_scan(),
    "empty/status": lambda q: empty_folders.status(),
    "empty/results": lambda q: empty_folders.results(),
    "regscan": lambda q: regscan.scan(),
    "extensions": lambda q: extensions.scan(),
    "apps/icons": lambda q: [{"name": a["name"], "icon": a["icon"]} for a in read_programs() if a["icon"]],
    "apps/updates": lambda q: {"items": extras.installed_updates(), "admin": winapi.is_admin()},
    "apps/updates/status": lambda q: update_remover.job.status(),
    "shred/status": lambda q: shredder.job.status(),
    "usage/search": lambda q: scanner.search(q.get("q", "")),
    "monitor": lambda q: monitor.status(),
    "update/check": lambda q: updater.check(),
    "update/status": lambda q: app_update.status(),
}


def _ok(fn):
    def run(b):
        fn(b)
        return {"ok": True}
    return run


def _download_dir():
    d = os.path.join(os.path.expanduser("~"), "Downloads")
    return d if os.path.isdir(d) else os.path.expanduser("~")


def _export_usage(b):
    path = scanner.export_csv(_download_dir())
    winapi.reveal_in_explorer(path)
    return {"path": path}


POST_ROUTES = {  # route -> function(body)
    "window/text_size": lambda b: set_text_size(str(b.get("size", ""))),
    "software/check": _ok(lambda b: programs_sw.check()),
    "software/install": _ok(lambda b: programs_sw.install(list(b["ids"]))),
    "software/stop": _ok(lambda b: setattr(programs_sw, "stop", True)),
    "software/ignore": _ok(lambda b: programs_sw.set_ignored(str(b["id"]), bool(b["ignore"]))),
    "drivers/search": _ok(lambda b: devices.search()),
    "drivers/install": _ok(lambda b: devices.install(list(b["ids"]))),
    "drivers/remove_old": _ok(lambda b: devices.remove_old(list(b["infs"]))),
    "drivers/backup": _ok(lambda b: devices.backup(b["folder"])),
    "drivers/restore": _ok(lambda b: devices.restore(b["folder"])),
    "drivers/ghosts": _ok(lambda b: devices.scan_ghosts()),
    "drivers/ghosts/remove": _ok(lambda b: devices.remove_ghosts(list(b["ids"]))),
    "drivers/graphics/open": _ok(lambda b: drivers.open_vendor(str(b["vid"]), str(b["kind"]))),
    "drivers/device": _ok(lambda b: devices.device_action(b["action"], b.get("id", ""))),
    "repair/run": _ok(lambda b: fixer.run(b["tool"], b.get("drive", ""))),
    "repair/plan": _ok(lambda b: fixer.set_plan(b["guid"])),
    "repair/plan/delete": _ok(lambda b: fixer.delete_plan(b["guid"])),
    "shortcuts/remove": lambda b: {"results": shortcuts.remove_shortcuts(
        list(b["paths"]), {os.path.normcase(i["path"]): i for i in shortcut_cache["items"]})},
    "empty": _ok(lambda b: empty_folders.start(b["path"])),
    "empty/cancel": _ok(lambda b: empty_folders.cancel()),
    "empty/remove": lambda b: {"results": empty_folders.remove(list(b["paths"]))},
    "regscan/remove": lambda b: {"results": regscan.remove(list(b["keys"]))},
    "extensions/open": _ok(lambda b: extensions.open_page(b["bid"], b.get("profile_dir", ""), b.get("id", ""))),
    "extensions/policy/remove": lambda b: extensions.remove_policy(b["key"], b["value"]),
    "apps/uninstall/batch": _ok(lambda b: uninstaller.start_batch(list(b["keys"]), bool(b.get("quiet")))),
    "apps/updates/uninstall": _ok(lambda b: update_remover.start(b["kb"])),
    "shred": _ok(lambda b: shredder.start(list(b["paths"]))),
    "shred/cancel": _ok(lambda b: shredder.cancel()),
    "usage/export": _export_usage,
    "monitor/start": lambda b: {"ok": monitor.start()},
    "monitor/stop": lambda b: {"ok": monitor.stop()},
    "monitor/autostart": _ok(lambda b: monitor.set_autostart(bool(b["on"]))),
    "update/install": _ok(lambda b: app_update.start()),
}


def measure_junk():
    with junk_lock:
        if junk_cache["running"]:
            return
        junk_cache["running"] = True
    try:
        junk_cache["data"] = cleaner.measure_all()
    finally:
        junk_cache["running"] = False


def remeasure_junk(ids):
    """After a clean, measure again only what was cleaned (and the Recycle Bin), not every item."""
    data = junk_cache["data"]
    if data is None or junk_cache["running"]:
        threading.Thread(target=measure_junk, daemon=True).start()
        return
    rules = [r for r in cleaner.load_rules() if r["id"] in ids or r.get("type") == "recycle_bin"]
    with ThreadPoolExecutor(max_workers=8) as pool:
        fresh = {m["id"]: m for m in pool.map(cleaner.measure_rule, rules)}
    data["items"] = [fresh.get(it["id"], it) for it in data["items"]]
    data["measured_at"] = time.time()


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    # ------------------------------------------------------------ helpers
    def _json(self, data, code=200):
        body = json.dumps(data).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _authorized(self):
        return secrets.compare_digest(self.headers.get("X-Token", ""), TOKEN)

    def _body(self):
        length = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(length) or b"{}")

    def _static(self, rel):
        path = os.path.normpath(os.path.join(WEB, rel))
        if not path.startswith(WEB) or not os.path.isfile(path):
            self.send_error(404)
            return
        with open(path, "rb") as f:
            data = f.read()
        if rel == "index.html":
            data = data.replace(b"__TOKEN__", TOKEN.encode())
        self.send_response(200)
        self.send_header("Content-Type", (mimetypes.guess_type(path)[0] or "text/plain") + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _icon(self, q):
        if not secrets.compare_digest(q.get("t", ""), TOKEN):
            return self._json({"error": "unauthorized"}, 403)
        try:
            data = icons.png(q.get("src", ""), int(q.get("s") or 32))
        except (ValueError, OSError):
            data = None
        if not data:
            self.send_response(404)
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "max-age=3600")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "max-age=3600")  # the page asks once per program
        self.end_headers()
        self.wfile.write(data)

    # ------------------------------------------------------------ routes
    def do_GET(self):
        url = urlparse(self.path)
        q = {k: v[0] for k, v in parse_qs(url.query).items()}
        if not url.path.startswith("/api/"):
            rel = url.path.lstrip("/") or "index.html"
            return self._static(rel)
        if url.path == "/api/icon":  # a picture tag can't send the header: the token comes in the address
            return self._icon(q)
        if not self._authorized():
            return self._json({"error": "unauthorized"}, 403)
        route = url.path[5:]
        if route in GET_ROUTES:
            try:
                return self._json(GET_ROUTES[route](q))
            except (KeyError, ValueError, RuntimeError, OSError) as e:
                return self._json({"error": str(e)}, 400)
        if route == "ping":
            last_ping[0] = time.time()
            if q.get("page"):
                with pages_lock:
                    pages[q["page"]] = last_ping[0]
            return self._json({"ok": True})
        if route == "bye":
            with pages_lock:
                pages.pop(q.get("page"), None)
            said_bye[0] = time.time()
            return self._json({"ok": True})
        if route == "system":
            size, count = winapi.recycle_bin_info()
            return self._json({"drives": winapi.list_drives(), "admin": winapi.is_admin(),
                               "home": os.path.expanduser("~"), "recycle": {"size": size, "count": count},
                               "system_drive": os.environ.get("SystemDrive", "C:"), "version": VERSION,
                               "log_file": cleaner.LOG_FILE})
        if route == "scan/status":
            return self._json(scanner.status())
        if route == "tree":
            info = scanner.node_info(q.get("path"))
            return self._json(info or {"error": "Not scanned"}, 200 if info else 404)
        if route == "history":
            return self._json(history.scans(q.get("root")))
        if route == "history/compare":
            try:
                return self._json(history.compare(q.get("old", ""), q.get("new", "")))
            except ValueError as e:
                return self._json({"error": str(e)}, 400)
        if route == "largest":
            return self._json(scanner.largest_files(int(q.get("limit", 100))))
        if route == "types":
            return self._json(scanner.file_types())
        if route == "junk":
            if junk_cache["data"] is None and not junk_cache["running"]:
                threading.Thread(target=measure_junk, daemon=True).start()
            return self._json({"running": junk_cache["running"], "data": junk_cache["data"]})
        if route == "browsers":
            return self._json(browsers.measure())
        if route == "startup":
            return self._json(startup.list_items())
        if route == "schedule":
            return self._json({**schedule.status(), "items": [r["name"] for r in schedule.safe_rules(False)]})
        if route == "log":
            return self._json(cleaner.read_log())
        if route == "dupes/status":
            return self._json(finder.status())
        if route == "dupes/results":
            return self._json(finder.results())
        if route == "projects/status":
            return self._json(projects.status())
        if route == "projects/results":
            return self._json(projects.results())
        if route == "leftovers/status":
            return self._json(orphans.status())
        if route == "leftovers/results":
            return self._json(orphans.results())
        if route == "stale/status":
            return self._json(stale.status())
        if route == "stale/results":
            return self._json(stale.results())
        if route == "vdisks":
            return self._json(compactor.refresh())
        if route == "vdisks/status":
            return self._json(compactor.status())
        if route == "apps/status":
            if inventory.state == "idle":
                inventory.start()
            return self._json({"inventory": inventory.status(), "uninstall": uninstaller.status(),
                               "admin": winapi.is_admin()})
        if route == "apps":
            fields = ("key", "kind", "name", "publisher", "version", "location", "loc_src", "size", "files",
                      "size_src", "installed", "used", "used_src", "uninstall", "shared_component", "blocked",
                      "shared_with")
            return self._json([{**{f: a[f] for f in fields}, "quiet": bool(Uninstaller.quiet_command(a)),
                                "icon": a.get("icon", ""), "family": a.get("family", "")}
                               for a in inventory.items])
        return self._json({"error": "not found"}, 404)

    def do_POST(self):
        if not self._authorized():
            return self._json({"error": "unauthorized"}, 403)
        route = urlparse(self.path).path[5:]
        try:
            body = self._body()
        except ValueError:
            return self._json({"error": "bad json"}, 400)
        try:
            if route in POST_ROUTES:
                return self._json(POST_ROUTES[route](body))
            if route == "scan":
                scanner.start(body["path"])
                return self._json({"ok": True})
            if route == "scan/cancel":
                scanner.cancel()
                return self._json({"ok": True})
            if route == "junk/refresh":
                junk_cache["data"] = None
                threading.Thread(target=measure_junk, daemon=True).start()
                return self._json({"ok": True})
            if route == "clean":
                results = cleaner.clean(body.get("ids", []))
                remeasure_junk(set(body.get("ids", [])))
                return self._json({"results": results})
            if route == "recycle/empty":
                size, count = winapi.recycle_bin_info()
                ok = winapi.empty_recycle_bin()
                if ok and count:
                    cleaner.log_action("empty_recycle_bin", name="Recycle Bin", freed=size, count=count)
                return self._json({"ok": ok, "freed": size if ok else 0, "count": count if ok else 0})
            if route == "recycle":
                return self._json({"results": cleaner.recycle_paths(body.get("paths", []))})
            if route == "dupes":
                finder.start(body["path"], body.get("min_size", 1024 * 1024))
                return self._json({"ok": True})
            if route == "dupes/cancel":
                finder.cancel()
                return self._json({"ok": True})
            if route == "dupes/remove":
                allowed, refused = finder.check_removal(body.get("paths", []))
                results = cleaner.recycle_paths(allowed)
                removed = [r["path"] for r in results if r["ok"]]
                finder.forget(removed)
                refused += [r for r in results if not r["ok"]]
                return self._json({"removed": removed, "refused": refused})
            if route == "projects":
                projects.start(body["path"])
                return self._json({"ok": True})
            if route == "projects/cancel":
                projects.cancel()
                return self._json({"ok": True})
            if route == "projects/delete":
                return self._json({"results": projects.delete(body.get("paths", []))})
            if route == "stale":
                stale.start(body["path"], body.get("min_size", 100 * 1024 * 1024), body.get("min_days", 180))
                return self._json({"ok": True})
            if route == "stale/cancel":
                stale.cancel()
                return self._json({"ok": True})
            if route == "stale/remove":
                return self._json({"results": stale.remove(body.get("paths", []))})
            if route == "vdisks/compact":
                compactor.start(body.get("paths", []))
                return self._json({"ok": True})
            if route == "apps/refresh":
                inventory.start()
                return self._json({"ok": True})
            if route == "apps/uninstall":
                uninstaller.start(body["key"])
                return self._json({"ok": True})
            if route == "apps/uninstall/seen":
                uninstaller.mark_seen()
                return self._json({"ok": True})
            if route == "apps/uninstall/stop":
                uninstaller.stop_waiting()
                return self._json({"ok": True})
            if route == "apps/leftovers":
                return self._json(uninstaller.remove_leftovers(body["key"], body.get("ids", [])))
            if route == "leftovers":
                orphans.start()
                return self._json({"ok": True})
            if route == "leftovers/cancel":
                orphans.cancel()
                return self._json({"ok": True})
            if route == "leftovers/remove":
                return self._json({"results": orphans.remove(body.get("paths", []))})
            if route == "browsers/clean":
                return self._json({"results": browsers.clean(body.get("ids", []), body.get("kinds", []))})
            if route == "startup/toggle":
                return self._json(startup.toggle(body["id"], bool(body["enable"]), body.get("name", "")))
            if route == "schedule":
                return self._json(schedule.set_schedule(body["frequency"], body.get("day", "Sunday"),
                                                        body.get("time", "12:00")))
            if route == "reveal":
                winapi.reveal_in_explorer(body["path"])
                return self._json({"ok": True})
            if route == "tool":
                exe, params, elevated, _ = SYSTEM_TOOLS[body["id"]]
                ok = winapi.run_elevated(exe, params) if elevated else winapi.run_normal(exe, params)
                cleaner.log_action("tool", tool=body["id"], started=ok)
                return self._json({"ok": ok})
            if route == "restart_admin":
                args = f"--port {self.server.server_port + 1}"
                if not cleaner.FROZEN:
                    args = f'"{os.path.join(cleaner.ROOT, "app.py")}" {args}' + (" --window" if self.server.window else "")
                ok = elevate_self(args) if cleaner.FROZEN else winapi.run_elevated(sys.executable, args)
                return self._json({"ok": ok})
            if route == "update/restart":
                if app_update.state != "ready":
                    return self._json({"error": "No update is ready"}, 400)
                # the new copy takes over this port once we have stopped; this window reloads into it
                monitor_on = app_update.monitor_here and monitor.stop()
                exe = os.path.abspath(sys.executable)
                monitor.launch([exe, "--reattach", "--port", str(self.server.server_port)])
                if monitor_on:
                    threading.Thread(target=monitor.start, args=([exe, "--monitor"],), daemon=True).start()
                self._json({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return None
            if route == "window/restart":
                # a new copy waits for this one to stop, then opens a window with the new text size
                port = str(self.server.server_port)
                cmd = [os.path.abspath(sys.executable)] + ([] if cleaner.FROZEN else [
                    os.path.join(cleaner.ROOT, "app.py"), "--window"]) + ["--restart-window", "--port", port]
                monitor.launch(cmd)
                self._json({"ok": True})

                def stop():
                    time.sleep(0.5)
                    close_window_edge()  # before stopping: this process ends when the server does
                    self.server.shutdown()
                threading.Thread(target=stop, daemon=True).start()
                return None
            if route == "quit":
                self._json({"ok": True})
                threading.Thread(target=self.server.shutdown, daemon=True).start()
                return None
        except (KeyError, ValueError, RuntimeError, OSError) as e:
            return self._json({"error": str(e)}, 400)
        return self._json({"error": "not found"}, 404)


class Server(ThreadingHTTPServer):
    # On Windows SO_REUSEADDR lets a second process bind a port that is already in use,
    # so two instances would silently share one port. Ask for the port exclusively instead.
    allow_reuse_address = False
    daemon_threads = True

    def server_bind(self):
        self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


# ---------------------------------------------------------------- desktop window

def find_edge():
    """Microsoft Edge is part of Windows 10/11; its --app mode gives a plain window without browser UI."""
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            p = os.path.join(base, "Microsoft", "Edge", "Application", "msedge.exe")
            if os.path.isfile(p):
                return p
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\msedge.exe") as k:
            p = winreg.QueryValue(k, None)
            return p if os.path.isfile(p) else None
    except OSError:
        return None


# What Edge downloaded into Clearspace's own window profile before Clearspace turned that off.
# The window doesn't use any of it. Default (the page's settings, such as the theme) is kept.
EDGE_DOWNLOADS = ("component_crx_cache", "extensions_crx_cache", "ProvenanceData", "ProvenanceDataAllowList",
                  "ProvenanceDataTensors", "BrowserMetrics", "DeferredBrowserMetrics", "Edge Entity Extraction",
                  "Edge Wallet", "Edge Shopping", "Edge Sidebar", "Edge Signal Triggers", "Edge3pSerp",
                  "EdgeLanguageDetectionModel", "OnDeviceHeadSuggestModel", "Speech Recognition",
                  "Subresource Filter", "Ad Blocking", "Typosquatting", "ZxcvbnData", "hyphen-data",
                  "EdgeEmojiLocales", "Nurturing", "WidevineCdm", "MEIPreload")


def trim_profile(profile):
    """Remove Edge's downloads from Clearspace's window profile, only while no Edge uses it."""
    import shutil
    lock = os.path.join(profile, "lockfile")
    try:
        if os.path.exists(lock):
            os.remove(lock)  # refused while Edge runs with this profile
    except OSError:
        return
    for name in EDGE_DOWNLOADS:
        path = os.path.join(profile, name)
        if os.path.isdir(path):
            shutil.rmtree(path, ignore_errors=True)


# Text size of the window: Edge scales the whole page (text, buttons, rows) like its own zoom, on top
# of Windows' display scaling. Edge reads it when the window's Edge starts.
TEXT_SIZE_FILE = os.path.join(cleaner.DATA_DIR, "window.json")
TEXT_SIZES = {"normal": 1.0, "large": 1.1, "larger": 1.2}
DEFAULT_TEXT_SIZE = "large"


def text_size():
    try:
        with open(TEXT_SIZE_FILE, encoding="utf-8") as f:
            size = json.load(f).get("text_size")
        return size if size in TEXT_SIZES else DEFAULT_TEXT_SIZE
    except (OSError, ValueError, AttributeError):
        return DEFAULT_TEXT_SIZE


def set_text_size(size):
    if size not in TEXT_SIZES:
        raise ValueError("Unknown text size")
    os.makedirs(os.path.dirname(TEXT_SIZE_FILE), exist_ok=True)
    with open(TEXT_SIZE_FILE, "w", encoding="utf-8") as f:
        json.dump({"text_size": size}, f)
    return {"size": size}


def _scale_flags():
    """Edge's scale for the window: Windows' display scale times the chosen text size."""
    extra = TEXT_SIZES[text_size()]
    if extra == 1.0:
        return []  # Windows' own scaling, per monitor
    try:
        system = ctypes.windll.shcore.GetScaleFactorForDevice(0) / 100 or 1.0
    except (OSError, AttributeError):
        system = 1.0
    return [f"--force-device-scale-factor={round(system * extra, 3)}"]


def read_fans_while_open():
    """Clearspace opened as administrator on an HP OMEN / Victus: keep the monitor's fan speeds live."""
    from clearspace.speedup import fans
    if winapi.is_admin() and fans.hp_gaming():
        threading.Thread(target=fans.start_watch, args=(os.getpid(),), daemon=True).start()


def window_profile():
    # A separate profile keeps the window apart from the user's own Edge windows and settings.
    return os.path.join(cleaner.APP_DATA, "window-admin" if winapi.is_admin() else "window")


def close_window_edge():
    """End the Edge that shows Clearspace's window (only the one using Clearspace's own profile), so
    the next window starts with new settings. Returns once it has gone (or after 10 seconds)."""
    script = ("$p = $env:CS_PROFILE; Get-CimInstance Win32_Process -Filter \"Name='msedge.exe'\" | "
              "Where-Object { $_.CommandLine -and $_.CommandLine.Contains('--user-data-dir=' + $p) } | "
              "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }")
    subprocess.run([tasks.POWERSHELL, "-NoProfile", "-NonInteractive", "-Command", script],
                   env=dict(os.environ, CS_PROFILE=window_profile()), creationflags=0x08000000,
                   capture_output=True, timeout=30)


def open_window(url):
    """Open the UI in an app window. Returns the window's process, or None if a browser tab was used."""
    edge = find_edge()
    if not edge:
        webbrowser.open(url)
        return None
    profile = window_profile()
    trim_profile(profile)
    return subprocess.Popen([edge, f"--app={url}", f"--user-data-dir={profile}", "--start-maximized", *_scale_flags(),
                             "--no-first-run", "--no-default-browser-check", "--disable-sync",
                             # keep checking in while minimized or covered
                             "--disable-background-timer-throttling", "--disable-renderer-backgrounding",
                             "--disable-backgrounding-occluded-windows",
                             # the window shows a local page: no Edge downloads (shopping, wallet, AI models...)
                             "--disable-component-update", "--disable-background-networking",
                             "--disable-features=Translate,msEdgeSidebarV2"])


def watch_window(proc, server):
    """Stop the server when its window is closed."""
    started = time.time()
    if proc is not None:
        proc.wait()
        if time.time() - started > 5:
            server.shutdown()
            return
    # Edge passed the window to an Edge process that was already running (or a browser tab was
    # used), so we can't wait on it: stop when the last window said bye, or stopped checking in.
    # While a Clearspace window is open (also minimized, or after the PC slept) we keep running.
    while True:
        time.sleep(1)
        if window_open():
            last_ping[0] = time.time()
            continue
        now = time.time()
        if now - last_ping[0] >= 150:
            break
        with pages_lock:
            for k in [k for k, t in pages.items() if now - t >= 150]:
                del pages[k]  # closed without saying bye
            # a reload says bye then checks in again within a second: wait a few seconds
            if said_bye[0] and not pages and now - said_bye[0] >= 6:
                break
    server.shutdown()


def window_open():
    """A Clearspace app window (Edge shows the page title, "Clearspace", as the window title)."""
    try:
        return winapi.window_exists("Clearspace", "Chrome_WidgetWin_1")
    except OSError:
        return False


def register_menu():
    """Keep "Analyze with Clearspace" in Explorer's right-click menu pointing at the installed copy."""
    try:
        from clearspace.setup import selfinstall
        exe = os.path.abspath(sys.executable)
        if selfinstall._same(selfinstall._entry(selfinstall.APP_KEY), os.path.dirname(exe)):
            shellmenu.register(exe)
    except OSError:
        pass


def elevate_self(params=""):
    """Start this Clearspace.exe again as administrator (Windows asks). Returns True if it started."""
    os.environ["PYINSTALLER_RESET_ENVIRONMENT"] = "1"  # its own unpacked files: ours go when we exit
    try:
        return winapi.run_elevated(sys.executable, params)
    finally:
        os.environ.pop("PYINSTALLER_RESET_ENVIRONMENT", None)


def already_running(port):
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=2) as r:
            return b"<title>Clearspace</title>" in r.read(4096)
    except OSError:
        return False


def main():
    multiprocessing.freeze_support()  # the fast scan's worker processes re-run this executable
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--no-browser", action="store_true")
    parser.add_argument("--window", action="store_true", help="open in an app window instead of a browser tab")
    parser.add_argument("--clean-safe", action="store_true", help="clean the items rated Safe and exit")
    parser.add_argument("--uninstall", action="store_true", help="remove the installed app (asks first)")
    parser.add_argument("--quiet", action="store_true", help="with --uninstall: no questions, keep the data")
    parser.add_argument("--monitor", action="store_true", help="show the performance monitor bar")
    parser.add_argument("--fan", choices=("toggle", "max-on", "max-off", "read", "watch"), help=argparse.SUPPRESS)  # HP fans
    parser.add_argument("--parent", type=int, default=0, help=argparse.SUPPRESS)  # --fan watch: until it ends
    parser.add_argument("--reattach", action="store_true", help=argparse.SUPPRESS)  # after an update
    parser.add_argument("--restart-window", action="store_true", help=argparse.SUPPRESS)  # new text size
    parser.add_argument("--analyze", metavar="FOLDER", help="open Disk usage and scan this folder (Explorer's right-click)")
    args = parser.parse_args()
    if args.uninstall:
        if not cleaner.FROZEN:
            sys.exit("--uninstall works only for the installed Clearspace.exe")
        from clearspace.setup import selfinstall
        sys.exit(selfinstall.uninstall(sys.executable, quiet=args.quiet)[0])
    if args.fan:  # started by the monitor with a UAC prompt
        from clearspace.speedup import fans
        sys.exit(fans.run_cli(args.fan, args.parent))
    if args.monitor:
        sys.exit(monitor.main())
    if args.clean_safe:
        freed, removed, failed = schedule.run_clean()
        print(f"Removed {removed} files ({freed / 1e6:.1f} MB), skipped {failed}")
        return
    updater.cleanup_old()
    if not args.monitor:
        threading.Thread(target=updater.cleanup_unpacked, daemon=True).start()
    window = (args.window or cleaner.FROZEN) and not args.no_browser
    folder = shellmenu.clean_path(args.analyze) if args.analyze else ""
    page = "#analyze=" + urllib.parse.quote(folder) if folder else ""
    if window and cleaner.FROZEN and not args.reattach and not args.restart_window:
        register_menu()
    if args.restart_window:  # wait for the copy that started this one to let go of its port
        for _ in range(100):
            if not already_running(args.port):
                break
            time.sleep(0.2)
        time.sleep(1.5)  # and for its window's Edge to end
    if args.reattach:
        # Started by an update: take over the port once the old copy has stopped; its window reloads.
        server = None
        for _ in range(100):
            try:
                server = Server(("127.0.0.1", args.port), Handler)
                break
            except OSError:
                time.sleep(0.2)
        if server is None:
            return
        server.window = True
        read_fans_while_open()
        threading.Thread(target=watch_window, args=(None, server), daemon=True).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        server.server_close()
        return
    if window and cleaner.FROZEN and not winapi.is_admin() and not already_running(args.port) \
            and not args.restart_window:  # a restart keeps the rights the window had
        # Clearspace runs as administrator: Windows asks at each start. If you say no, it runs as a
        # standard user. The monitor, the scheduled cleaning and the uninstaller never ask.
        params = f"--port {args.port}" if args.port != 8765 else ""
        if folder:  # no backslash before the closing quote: it would escape it
            params += f' --analyze "{folder.rstrip(chr(92))}"'
        if elevate_self(params.strip()):
            return
    try:
        server = Server(("127.0.0.1", args.port), Handler)  # local only
    except OSError:
        if already_running(args.port):  # second launch: show the running instance
            url = f"http://127.0.0.1:{args.port}/"
            open_window(url + page) if window else webbrowser.open(url + page)
            return
        server = Server(("127.0.0.1", 0), Handler)  # port taken by something else
    server.window = window
    read_fans_while_open()
    url = f"http://127.0.0.1:{server.server_port}/"
    print(f"Clearspace running at {url}  (admin: {winapi.is_admin()})  Ctrl+C to stop")
    if window:
        threading.Thread(target=watch_window, args=(open_window(url + page), server), daemon=True).start()
    elif not args.no_browser:
        webbrowser.open(url + page)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    server.server_close()


if __name__ == "__main__":
    main()
