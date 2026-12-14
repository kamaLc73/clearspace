"""Installed programs: size on disk, last use, uninstall and leftover folders.

Sources
- Desktop programs: the Uninstall keys in HKLM (64- and 32-bit views) and HKCU, the same list
  Windows' "Installed apps" uses. System components, updates and entries without an uninstaller
  are left out.
- Store apps: Get-AppxPackage (removable, non-framework packages signed by the Store), named with
  the names Start uses (Get-StartApps).
- Last used: UserAssist, Windows' per-user record of programs started from Start, the taskbar,
  the desktop or Explorer, plus Prefetch when running as administrator (covers every start).
  A program only started by a launcher can have no record: it is shown as "No record", never guessed.
Uninstalling runs the program's own uninstaller (or Remove-AppxPackage) and waits until the
program's entry is gone. Nothing is uninstalled silently.
"""
import codecs
import json
import os
import re
import shutil
import struct
import subprocess
import threading
import time
import winreg
from concurrent.futures import ThreadPoolExecutor

from clearspace.core import cleaner
from clearspace.core import icons
from clearspace.core import winapi

UNINSTALL_KEY = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
HIVES = [(winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY, "HKLM"),
         (winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY, "HKLM32"),
         (winreg.HKEY_CURRENT_USER, 0, "HKCU")]
USERASSIST = r"Software\Microsoft\Windows\CurrentVersion\Explorer\UserAssist"
UA_EXE, UA_LNK = "{CEBFF5CD-ACE2-4F4F-9178-9926F41749EA}", "{F4E57C4B-2036-45F0-A9AB-443BCFE33D9F}"
NO_WINDOW = 0x08000000

# Shared pieces other software depends on: listed, with a warning before uninstalling.
# "driver", but not driver updater programs such as Driver Booster
SHARED_RE = re.compile(r"redistributable|runtime|\.net\b|directx|visual c\+\+|"
                       r"\bdrivers?\b(?!\s*&?\s*(booster|easy|updater|genius|talent|max|magician|reviver|support|identifier|fix|installer))|"
                       r"pilote|\bsdk\b|"
                       r"physx|openal|xna framework|webview2|update health|framework", re.I)
PART_OF_WINDOWS = re.compile(r"^microsoft edge( webview2 runtime)?$", re.I)
NOT_A_START = re.compile(r"^(unins\d*|uninst.*|uninstall.*|.*setup.*|update|.*installer.*|.*crash.*|"
                         r"elevation_service|notification_helper)\.exe$", re.I)
VERSION_DIR = re.compile(r"^\d+(\.\d+)+$")
GENERIC_DIRS = {"common files", "microsoft", "microsoft shared", "windowsapps", "installer", "package cache"}


def _ts_from_filetime(ft):
    return ft / 1e7 - 11644473600 if ft else 0


def _norm(p):
    return os.path.normcase(os.path.abspath(p)).rstrip("\\") if p else ""


def _inside(child, parent):
    return child == parent or child.startswith(parent + "\\")


def split_command(cmd):
    """Split an UninstallString into (program, arguments). Handles quoted and unquoted paths."""
    cmd = os.path.expandvars(cmd.strip())
    if cmd.startswith('"'):
        end = cmd.find('"', 1)
        return (cmd[1:end], cmd[end + 1:].strip()) if end > 0 else (cmd.strip('"'), "")
    low = cmd.lower()
    i = low.find(".exe")
    while i != -1:  # unquoted paths with spaces: take the first prefix that is a real program
        exe = cmd[:i + 4]
        if os.path.isfile(exe) or shutil.which(exe):
            return exe, cmd[i + 4:].strip()
        i = low.find(".exe", i + 1)
    first, _, rest = cmd.partition(" ")
    return first, rest.strip()


# ================================================================== inventory

def _read_values(key):
    vals = {}
    for j in range(winreg.QueryInfoKey(key)[1]):
        try:
            name, data, _ = winreg.EnumValue(key, j)
            vals[name] = data
        except OSError:
            break
    return vals


def _install_date(vals, key_mtime):
    d = str(vals.get("InstallDate") or "")
    if re.fullmatch(r"\d{8}", d):
        try:
            return time.mktime(time.strptime(d, "%Y%m%d"))
        except ValueError:
            pass
    return key_mtime


def _clean_location(p):
    if not isinstance(p, str):
        return ""
    p = os.path.expandvars(p.strip().strip('"').strip())
    return os.path.abspath(p).rstrip("\\") if p and os.path.isabs(p) else ""


def _guess_location(vals):
    """Folder of the program from its icon or uninstaller, when InstallLocation is missing."""
    cands = []
    icon = vals.get("DisplayIcon")
    if isinstance(icon, str) and icon.strip():
        cands.append(re.sub(r",\s*-?\d+$", "", icon.strip()).strip('"'))
    if isinstance(vals.get("UninstallString"), str):
        cands.append(split_command(vals["UninstallString"])[0])
    for c in cands:
        c = os.path.expandvars(c)
        if not os.path.isabs(c) or not os.path.isfile(c):
            continue
        d = os.path.dirname(c)
        while os.path.basename(d).lower() in ("installer", "uninstall", "bin") or VERSION_DIR.match(os.path.basename(d)):
            d = os.path.dirname(d)
        n = _norm(d)
        if (n.count("\\") < 2 or "\\package cache" in n or "\\windows\\" in n + "\\" or "\\installer" in n
                or os.path.basename(n) in GENERIC_DIRS or n in (_norm(t) for t in cleaner.PROTECTED_TREES)
                or n in cleaner.PROTECTED_EXACT):
            continue
        return d
    return ""


def _icon_source(vals):
    """Where the program's icon is: its DisplayIcon, else its uninstaller (most carry the program's icon)."""
    icon = vals.get("DisplayIcon")
    if isinstance(icon, str) and icon.strip():
        return os.path.expandvars(icon.strip())
    exe = split_command(str(vals.get("UninstallString") or ""))[0] if vals.get("UninstallString") else ""
    return "" if not exe or os.path.basename(exe).lower() in ("msiexec.exe", "rundll32.exe") else exe


def _main_exe(folder):
    """A program file in the install folder (or its bin folder), for the icon when none is recorded."""
    for d in (folder, os.path.join(folder, "bin")) if folder else ():
        try:
            exes = sorted(n for n in os.listdir(d) if n.lower().endswith(".exe") and not n.lower().startswith(("unins", "uninst", "setup", "update")))
        except OSError:
            continue
        if exes:
            return os.path.join(d, exes[0])
    return ""


def read_programs():
    """Desktop programs from the Uninstall registry keys."""
    out, seen = [], set()
    for hive, flag, tag in HIVES:
        try:
            root = winreg.OpenKey(hive, UNINSTALL_KEY, 0, winreg.KEY_READ | flag)
        except OSError:
            continue
        with root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                try:
                    sub = winreg.EnumKey(root, i)
                    with winreg.OpenKey(root, sub) as k:
                        vals = _read_values(k)
                        mtime = _ts_from_filetime(winreg.QueryInfoKey(k)[2])
                except OSError:
                    continue
                name = str(vals.get("DisplayName") or "").strip()
                if (not name or vals.get("SystemComponent") == 1 or vals.get("ParentKeyName")
                        or vals.get("ReleaseType") or not vals.get("UninstallString")):
                    continue
                version = str(vals.get("DisplayVersion") or "")
                if (name.lower(), version) in seen:  # same program in both registry views
                    continue
                seen.add((name.lower(), version))
                loc = _clean_location(vals.get("InstallLocation"))
                loc_src = "registry" if loc and os.path.isdir(loc) else ""
                if not loc_src:
                    loc = _guess_location(vals)
                    loc_src = "guessed" if loc else ""
                est = vals.get("EstimatedSize")
                out.append({
                    "key": f"{tag}\\{sub}", "kind": "program", "name": name, "icon": _icon_source(vals) or _main_exe(loc),
                    "publisher": str(vals.get("Publisher") or "").strip(), "version": version,
                    "location": loc, "loc_src": loc_src,
                    "reported": int(est) * 1024 if isinstance(est, int) and est > 0 else 0,
                    "installed": _install_date(vals, mtime),
                    "uninstall": str(vals["UninstallString"]), "machine": tag != "HKCU",
                    "quiet": str(vals.get("QuietUninstallString") or ""),
                    "shared_component": bool(SHARED_RE.search(name)),
                    "blocked": "Part of Windows" if PART_OF_WINDOWS.match(name)
                               else "This is Clearspace: close it, then uninstall it from Settings > Apps"
                               if tag == "HKCU" and sub == "Clearspace"
                               else "The installer does not allow removing it" if vals.get("NoRemove") == 1 else "",
                })
    return out


# Two PowerShell runs at once (Get-StartApps alone takes seconds), while the desktop programs are
# already listed and measured.
PS_STORE = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$store = @(Get-AppxPackage | Where-Object { -not $_.IsFramework -and -not $_.NonRemovable -and $_.SignatureKind -eq 'Store' } |
  ForEach-Object { [ordered]@{ name = $_.Name; full = $_.PackageFullName; family = $_.PackageFamilyName;
                               loc = $_.InstallLocation; version = "$($_.Version)"; publisher = $_.Publisher } })
$sh = New-Object -ComObject WScript.Shell
$lnk = @{}
$list = $env:CS_LNKS | ConvertFrom-Json  # PowerShell 5 returns the array as one object
foreach ($p in $list) { if ($p -and (Test-Path -LiteralPath $p)) { $lnk[$p] = $sh.CreateShortcut($p).TargetPath } }
[ordered]@{ store = $store; lnk = $lnk } | ConvertTo-Json -Depth 4 -Compress
"""
PS_START_APPS = r"""
$ErrorActionPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$start = @(Get-StartApps | ForEach-Object { [ordered]@{ name = $_.Name; id = $_.AppID } })
[ordered]@{ start = $start } | ConvertTo-Json -Depth 4 -Compress
"""


def _powershell(script, env=None, timeout=120):
    return subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                           "-Command", "[Console]::OutputEncoding = [Text.Encoding]::UTF8; " + script],
                          capture_output=True, text=True, encoding="utf-8",
                          errors="replace", timeout=timeout, creationflags=NO_WINDOW,
                          env=dict(os.environ, **(env or {})))


def _publisher_name(dn):
    m = re.search(r"(?:^|,\s*)O=([^,]+)", dn or "") or re.search(r"^CN=([^,]+)", dn or "")
    v = m.group(1).strip().strip('"') if m else ""
    return "" if re.fullmatch(r"[0-9A-F-]{20,}", v, re.I) else v


def user_assist():
    """{exe path: last start}, {store family: last start}, {shortcut path: last start}."""
    exes, families, lnks = {}, {}, {}
    folders = {}
    for guid in (UA_EXE, UA_LNK):
        try:
            key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{USERASSIST}\\{guid}\\Count")
        except OSError:
            continue
        with key:
            for i in range(winreg.QueryInfoKey(key)[1]):
                try:
                    raw, data, _ = winreg.EnumValue(key, i)
                except OSError:
                    break
                if not isinstance(data, bytes) or len(data) < 68:
                    continue
                count, ft = struct.unpack_from("<I", data, 4)[0], struct.unpack_from("<Q", data, 60)[0]
                if not count or not ft:
                    continue
                ts = _ts_from_filetime(ft)
                name = codecs.decode(raw, "rot13")
                m = re.match(r"^(\{[0-9A-Fa-f-]{36}\})(.*)$", name)
                if m:
                    if m.group(1) not in folders:
                        folders[m.group(1)] = winapi.known_folder(m.group(1))
                    if not folders[m.group(1)]:
                        continue
                    name = folders[m.group(1)] + m.group(2)
                low = name.lower()
                if low.endswith(".lnk"):
                    lnks[name] = max(lnks.get(name, 0), ts)
                elif low.endswith(".exe"):
                    p = _norm(name)
                    exes[p] = max(exes.get(p, 0), ts)
                elif "!" in name and "\\" not in name:
                    fam = low.split("!")[0]
                    families[fam] = max(families.get(fam, 0), ts)
    return exes, families, lnks


def prefetch_times():
    """{EXE NAME: last start} from C:\\Windows\\Prefetch (readable as administrator only)."""
    out = {}
    d = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Prefetch")
    try:
        for e in os.scandir(d):
            if e.name.lower().endswith(".pf") and "-" in e.name:
                exe = e.name.rsplit("-", 1)[0].upper()
                out[exe] = max(out.get(exe, 0), e.stat().st_mtime)
    except OSError:
        pass
    return out


def measure(path, want_exes=True):
    """(bytes, files, set of .exe names in the top three levels). Junctions are not followed."""
    total = files = 0
    exes = set()
    stack = [(path, 0)]
    while stack:
        d, depth = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                try:
                    st = e.stat(follow_symlinks=False)
                    if st.st_file_attributes & 0x400:
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append((e.path, depth + 1))
                    else:
                        total += st.st_size
                        files += 1
                        if want_exes and depth <= 3 and e.name.lower().endswith(".exe") and not NOT_A_START.match(e.name):
                            exes.add(e.name.upper())
                except OSError:
                    continue
    return total, files, exes


class Inventory:
    def __init__(self):
        self.state, self.stage, self.items = "idle", "", []
        self.done = self.total = 0
        self.started = self.finished = 0.0
        self.lock = threading.Lock()

    def status(self):
        end = self.finished or time.time()
        return {"state": self.state, "stage": self.stage, "measured": self.done, "to_measure": self.total,
                "elapsed": round(end - self.started, 1) if self.started else 0}

    def start(self):
        with self.lock:
            if self.state == "running":
                return
            self.state, self.stage, self.done, self.total = "running", "Reading installed programs", 0, 0
            self.started, self.finished = time.time(), 0.0
        threading.Thread(target=self._run, daemon=True).start()

    def find(self, key):
        return next((a for a in self.items if a["key"] == key), None)

    # ------------------------------------------------------------ work
    def _run(self):
        try:
            self._collect()
        except Exception as e:  # noqa: BLE001 - shown in the UI
            self.stage = f"Error: {e}"
        self.state, self.finished = "done", time.time()

    def _collect(self):
        programs = read_programs()
        exes, families, lnks = user_assist()
        for a in programs:
            a.update(size=0, files=0, size_src="", used=0, used_src="", exes=[], shared_with="")
        self._mark_shared(programs)
        self.items = list(programs)  # desktop programs show at once; Store apps follow

        def ps_json(script, env=None):
            try:
                return json.loads(_powershell(script, env).stdout or "{}") or {}
            except (OSError, subprocess.TimeoutExpired, ValueError):
                return {}

        def measure_one(a):
            if self._measurable(a):
                size, files, ex = measure(a["location"])
                a.update(size=size, files=files, size_src="measured", exes=sorted(ex))
                self.done += 1
            elif a["reported"]:
                a.update(size=a["reported"], size_src="reported")

        self.stage, self.total = "Measuring program folders", sum(1 for a in programs if self._measurable(a))
        with ThreadPoolExecutor(2) as ps_pool, ThreadPoolExecutor(6) as pool:
            store_job = ps_pool.submit(ps_json, PS_STORE, {"CS_LNKS": json.dumps(list(lnks))})
            start_job = ps_pool.submit(ps_json, PS_START_APPS)
            prefetch = prefetch_times() if winapi.is_admin() else {}
            list(pool.map(measure_one, sorted(programs, key=lambda a: -a["reported"])))
            ps, starts = store_job.result(), start_job.result()
            start_names = {}
            for s in starts.get("start") or []:
                if s.get("id") and "!" in s["id"]:
                    start_names.setdefault(s["id"].split("!")[0].lower(), s.get("name"))
            lnk_targets = {}  # target folder-ish path -> last start through that shortcut
            for p, target in (ps.get("lnk") or {}).items():
                if target and p in lnks:
                    t = _norm(target)
                    lnk_targets[t] = max(lnk_targets.get(t, 0), lnks[p])
            store = []
            for s in ps.get("store") or []:
                loc = s.get("loc") or ""
                store.append({
                    "key": "appx\\" + s["full"], "kind": "store", "full": s["full"], "family": s["family"],
                    "icon": icons.store_logo(loc),
                    "name": start_names.get(s["family"].lower()) or s["name"], "publisher": _publisher_name(s.get("publisher")),
                    "version": s.get("version", ""), "location": loc, "loc_src": "package" if loc else "",
                    "reported": 0, "installed": os.path.getctime(loc) if loc and os.path.isdir(loc) else 0,
                    "uninstall": f"Remove-AppxPackage -Package {s['full']}", "machine": False, "quiet": "",
                    "shared_component": False, "blocked": "",
                    "size": 0, "files": 0, "size_src": "", "used": 0, "used_src": "", "exes": [], "shared_with": "",
                })
            items = programs + store
            self.total += sum(1 for a in store if self._measurable(a))
            self.items = items
            list(pool.map(measure_one, store))
        for a in items:
            self._last_used(a, exes, families, lnk_targets, prefetch)
        self.stage = "Done"

    @staticmethod
    def _measurable(a):
        return bool(a["location"]) and os.path.isdir(a["location"]) and not a["shared_with"]

    @staticmethod
    def _mark_shared(items):
        """Programs whose folders overlap can't be measured or cleaned up separately."""
        locs = [(a, _norm(a["location"])) for a in items if a["location"] and a["kind"] == "program"]
        for a, la in locs:
            for b, lb in locs:
                if a is not b and (_inside(la, lb) or _inside(lb, la)):
                    a["shared_with"] = b["name"]
                    break

    @staticmethod
    def _last_used(a, exes, families, lnk_targets, prefetch):
        best, src = 0, ""
        if a["kind"] == "store":
            t = families.get(a["family"].lower(), 0)
            if t > best:
                best, src = t, "Start menu record"
            marker = "\\windowsapps\\" + a["family"].split("_")[0].lower() + "_"
            for p, t in exes.items():
                if marker in p and t > best:
                    best, src = t, "Start menu record"
        elif a["location"] and not a["shared_with"]:
            root = _norm(a["location"])
            for p, t in exes.items():
                if t > best and _inside(p, root) and not NOT_A_START.match(os.path.basename(p)):
                    best, src = t, "Start menu record"
            for target, t in lnk_targets.items():
                if t > best and _inside(target, root) and not NOT_A_START.match(os.path.basename(target)):
                    best, src = t, "shortcut record"
            for exe in a["exes"]:
                t = prefetch.get(exe, 0)
                if t > best:
                    best, src = t, "Prefetch"
        a["used"], a["used_src"] = best, src


# ================================================================== uninstall

def _key_exists(key):
    tag, _, sub = key.partition("\\")
    for hive, flag, t in HIVES:
        if t == tag:
            try:
                winreg.CloseKey(winreg.OpenKey(hive, f"{UNINSTALL_KEY}\\{sub}", 0, winreg.KEY_READ | flag))
                return True
            except OSError:
                return False
    return False


def leftover_refusal(path, remaining):
    """Why a leftover folder must not be removed, or None. remaining: locations of installed programs."""
    p = _norm(path)
    if not p or not os.path.isdir(p):
        return "Folder not found"
    if len(p) <= 3 or p.count("\\") < 2:
        return "Top-level folder"
    if os.path.basename(p) in GENERIC_DIRS:
        return "Shared Windows folder"
    win = _norm(os.environ.get("WINDIR", r"C:\Windows"))
    if _inside(p, win) or "\\windowsapps" in p:
        return "Windows folder"
    if p in cleaner.PROTECTED_EXACT or p in (_norm(t) for t in cleaner.PROTECTED_TREES):
        return "Important user or system folder"
    if any(_inside(x, p) for x in cleaner.PROTECTED_EXACT):
        return "Contains important user folders"
    for other in remaining:
        o = _norm(other)
        if o and (_inside(o, p) or _inside(p, o)):
            return "Another installed program uses this folder"
    return None


class Uninstaller:
    def __init__(self, inventory):
        self.inv = inventory
        self.state, self.stage, self.result, self.app = "idle", "", None, None
        self.results = {}  # key -> result of each program of the last run, for removing leftovers
        self.seen = False  # the UI has shown the result: it must not pop up again on the next poll
        self._stop = False
        self.lock = threading.Lock()

    def status(self):
        return {"state": self.state, "stage": self.stage, "result": self.result, "seen": self.seen,
                "app": self.app and {"key": self.app["key"], "name": self.app["name"]}}

    def start(self, key):
        self.start_batch([key], False)

    def start_batch(self, keys, quiet):
        """Uninstall programs one after another. quiet: use the uninstaller's own silent mode where
        the program offers one (its QuietUninstallString, or Windows Installer's basic UI)."""
        with self.lock:
            if self.state == "running":
                raise RuntimeError("Another uninstall is running")
            apps = []
            for key in dict.fromkeys(keys):
                a = self.inv.find(key)
                if not a:
                    raise ValueError("Not in the current list. Refresh and try again.")
                if a["blocked"]:
                    raise ValueError(f"{a['name']}: {a['blocked']}")
                apps.append(a)
            if not apps:
                raise ValueError("Choose a program first.")
            self.state, self.app, self.result, self._stop, self.seen = "running", apps[0], None, False, False
            self.results = {}
            self.stage = "Starting the uninstaller"
        threading.Thread(target=self._run_batch, args=(apps, bool(quiet)), daemon=True).start()

    def mark_seen(self):
        self.seen = True

    def stop_waiting(self):
        self._stop = True

    def _run_batch(self, apps, quiet):
        done = []
        for n, a in enumerate(apps):
            if self._stop:
                done.append({"key": a["key"], "name": a["name"], "removed": False, "leftovers": [],
                             "message": "Not started: you pressed Stop."})
                continue
            self.app = a
            prefix = f"{n + 1} of {len(apps)}: " if len(apps) > 1 else ""
            done.append(self._one(a, quiet, prefix))
        self.results = {r["key"]: r for r in done}
        self.result = done[0] if len(done) == 1 else {"batch": True, "items": done, "admin": winapi.is_admin()}
        self.stage, self.state = "", "done"

    def _one(self, a, quiet, prefix):
        try:
            self.stage = prefix + f"Starting the {a['name']} uninstaller"
            removed, msg = self._uninstall_store(a) if a["kind"] == "store" else self._uninstall_program(a, quiet, prefix)
            found = []
            if removed and a["kind"] == "program":
                self.stage = prefix + f"Looking for leftovers of {a['name']}"
                from clearspace.clean import leftovers  # not at the top: leftovers imports this module
                found = leftovers.after_uninstall(a, self._remaining(a))
            result = {"key": a["key"], "name": a["name"], "removed": removed, "message": msg,
                      "leftovers": found, "admin": winapi.is_admin()}
            cleaner.log_action("uninstall", name=a["name"], path=a["location"], freed=a["size"] if removed else 0,
                               ok=removed, **({} if removed else {"reason": msg[:300]}))
            if removed:
                self.inv.items = [x for x in self.inv.items if x is not a]
            return result
        except Exception as e:  # noqa: BLE001
            return {"key": a["key"], "name": a["name"], "removed": False, "message": f"Error: {e}", "leftovers": []}

    @staticmethod
    def quiet_command(a):
        """The silent uninstall command for a program, or '' if it has none."""
        if a.get("quiet"):
            return a["quiet"]
        if "msiexec" not in a["uninstall"].lower():  # cheap test first: the list asks this for every program
            return ""
        exe, args = split_command(a["uninstall"])
        if os.path.basename(exe).lower() == "msiexec.exe" and re.search(r"/[IX]\s*\{", args, re.I):
            return a["uninstall"] + " /qb"  # Windows Installer with a progress bar and no questions
        return ""

    def _uninstall_program(self, a, quiet=False, prefix=""):
        command = (quiet and self.quiet_command(a)) or a["uninstall"]
        exe, args = split_command(command)
        if os.path.basename(exe).lower() == "msiexec.exe":
            args = re.sub(r"/I\s*(\{)", r"/X\1", args, flags=re.I)  # some entries say "install" (repair)
        verb = "runas" if a["machine"] else "open"
        proc = winapi.start_elevated(exe, args, show=True, verb=verb)
        if proc is None and winapi.last_start_error() == 1223:
            return False, "Windows permission was declined"
        if proc is None and winapi.last_start_error():
            return False, f"The uninstaller could not be started (error {winapi.last_start_error()})"
        self.stage = prefix + f"Waiting for the {a['name']} uninstaller. Its window may be behind this one."
        began = time.time()
        while proc is not None and proc.poll(500) is None:
            if self._stop:
                return False, "Stopped waiting. Refresh the list to see if it was removed."
        # Many uninstallers hand over to a copy of themselves and exit at once: wait for the entry to go.
        # One that ran for a while and closed was finished or cancelled: some remove their entry minutes
        # later (Rockstar Games Launcher), so wait a few minutes for the registry.
        deadline = time.time() + (15 * 60 if time.time() - began < 10 else 5 * 60)
        while time.time() < deadline:
            if not _key_exists(a["key"]):
                return True, "Uninstalled"
            if self._stop:
                return False, "Stopped waiting. Refresh the list to see if it was removed."
            time.sleep(2)
        return False, "Still installed (the uninstaller was closed or cancelled)"

    def _uninstall_store(self, a):
        self.stage = f"Removing {a['name']}"
        r = _powershell(f"$ErrorActionPreference='Stop'; Remove-AppxPackage -Package '{a['full']}'; 'OK'", timeout=600)
        if r.stdout.strip().endswith("OK"):
            return True, "Uninstalled"
        return False, (r.stderr.strip().splitlines() or ["Could not remove the app"])[0][:300]

    def _remaining(self, a):
        return [x for x in self.inv.items if x is not a and x["kind"] == "program"] or \
            [x for x in read_programs() if x["key"] != a["key"]]

    def remove_leftovers(self, key, ids):
        """Move the picked leftover folders to the Recycle Bin and remove the picked registry keys."""
        from clearspace.clean import leftovers  # not at the top: leftovers imports this module
        r = self.results.get(key)
        if not r or not r.get("leftovers"):
            raise ValueError("No leftovers recorded for this program")
        picked = [x for x in r["leftovers"] if x["id"] in set(ids)]
        ctx = leftovers.Context(programs=self._remaining({"key": key}))
        results, allowed = [], []
        for it in (x for x in picked if x["kind"] == "folder"):
            reason = ctx.in_use(it["path"])
            if reason:
                results.append({"path": it["path"], "ok": False, "reason": reason})
            else:
                allowed.append(it)
        moved = winapi.recycle_many([it["path"] for it in allowed])
        for it in allowed:
            ok = moved.get(it["path"], False)
            results.append({"path": it["path"], "ok": ok, "reason": None if ok else
                            "Could not move (in use, or needs administrator permission)"})
            if ok:
                cleaner.log_action("recycle", path=it["path"], name=f"Leftover of {r['name']}", freed=it["size"])
        keys = [x["path"] for x in picked if x["kind"] == "registry"]
        if keys:
            results += leftovers.remove_registry(keys)
        done = {x["path"] for x in results if x["ok"]}
        r["leftovers"] = [x for x in r["leftovers"] if x["path"] not in done]
        return {"results": results}
