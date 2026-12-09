"""Leftovers of programs that are no longer installed.

Two uses:
- After an uninstall (Uninstaller): the program's install folder, folders named after it in
  AppData, ProgramData and the Start menu, and its registry keys under Software.
- Program leftovers view (LeftoverFinder): folders in AppData, ProgramData and Program Files that
  belong to no installed program.

A folder is never offered when any of these use it or it belongs to them: an installed program
(desktop or Store, matched by folder, name or publisher), a running program, a PATH entry, a
service, a Run entry, a scheduled task, or a shortcut in Start or on the desktop. Junctions are
never followed or removed. In the leftovers view a folder must also hold no programs (.exe, .dll,
.sys), not have changed for 60 days, and be at least 1 MB. Folders go to the Recycle Bin;
registry keys are saved to a .reg file first (double-click it to restore).
"""
import json
import os
import re
import subprocess
import threading
import time
import winreg
from concurrent.futures import ThreadPoolExecutor

from clearspace.clean import apps
from clearspace.core import cleaner
from clearspace.core import winapi

MIN_SIZE = 1024 * 1024
MIN_AGE_DAYS = 60
WALK_LIMIT = 200_000                     # files per folder before giving up on it
BACKUP_DIR = os.path.join(cleaner.DATA_DIR, "backups", "registry")
REG = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "reg.exe")
NO_WINDOW = 0x08000000
FILE_ATTRIBUTE_REPARSE_POINT = 0x400

PROGRAM_EXT = {".exe", ".dll", ".sys", ".msi", ".ocx", ".com", ".scr", ".vhd", ".vhdx"}
SAVE_RE = re.compile(r"sav(e|ed|es|egames?)\b|savegame|savedata|^saved$|\.(sav|sl2|save|savegame|ess|fos|sl3)$", re.I)
DB_RE = re.compile(r"\.(sqlite3?|db|mdb|accdb|kdbx|neo4j)$", re.I)  # may hold the user's own work
# Folders that belong to Windows, developer tools or Clearspace itself, never to one program.
SKIP_NAMES = {
    "temp", "tmp", "packages", "programs", "microsoft", "comms", "connecteddevicesplatform", "crashdumps",
    "d3dscache", "diagnostics", "elevateddiagnostics", "history", "application data", "temporary internet files",
    "inethistory", "inetcache", "inetcookies", "virtualstore", "publishers", "placeholdertilelogofolder",
    "peerdistrepub", "squirreltemp", "identitynexusintegration", "digitalentitlements", "package cache",
    "packagemanagement", "ssh", "usoshared", "usoprivate", "softwaredistribution", "common files",
    "internet explorer", "modifiablewindowsapps", "reference assemblies", "msbuild", "uninstall information",
    "dotnet", "installer", "nuget", "npm", "npm-cache", "pip", "pypoetry", "python", "jedi", "electron", "cef",
    "clearspace", "claude", "claude-data", "claude-3p", "desktop.ini", "regid.1991-06.com.microsoft",
    "start menu", "templates", "documents", "default", "public", "all users", "backup", "apps", "historique",
    "fonts", "lxss", "wsl", "sentinel", "gnupg", "gpg",
    # data and caches of developer tools and libraries, which never register as installed programs
    "nltk_data", "matplotlib", "seaborn", "jupyter", "ms-playwright", "ms-playwright-go", "node-gyp", "pypa", "conda",
    "deno", "kotlin", "coursier", "bloop", "metals", "scalacli", "scalameta", "fnm", "fnm_multishells", "gradle",
    "maven", "cargo", "rustup", "go-build", "pnpm", "pnpm-cache", "yarn", "bun", "huggingface", "torch", "cache",
    "fontconfig", "electron-builder", "vitest", "dotslash", "ultralytics", "pub", "dart", "flutter", "android",
    "jdks", "uv", "ruff", "pre-commit", "virtualenv", "poetry", "pipx", "composer", "nvm", "volta",
}
SKIP_PREFIX = ("microsoft", "windows", ".", "{", "$", "~")
NAME_NOISE = re.compile(r"\(.*?\)|\[.*?\]|\bv?\d+(\.\d+)+\w*|\b(x64|x86|64-bit|32-bit|amd64|arm64|win64|win32|"
                        r"for windows|version|update|beta|edition)\b", re.I)
PUB_NOISE = re.compile(r"\b(inc|llc|ltd|limited|gmbh|corp|corporation|co|company|sa|srl|ag|bv|plc|pty|"
                       r"software|technologies|technology|studios?|interactive|entertainment|international)\b\.?", re.I)
GENERIC_WORDS = {"desktop", "launcher", "installer", "games", "game", "monitor", "windows", "explorer", "visual",
                 "studio", "update", "updater", "helper", "service", "services", "client", "tools", "tool", "apps",
                 "player", "driver", "drivers", "manager", "center", "cloud", "mobile", "online", "data", "software",
                 "system", "systems", "scripts", "common", "shared", "files", "program", "programs", "setup",
                 "runtime", "plugin", "plugins", "extension", "extensions", "framework", "support", "local", "user"}
REG_SKIP = {"microsoft", "classes", "policies", "wow6432node", "clients", "registeredapplications", "odbc",
            "windows", "intel", "nvidia", "amd", "google", "apple", "adobe", "oracle", "python"}

PS_REFS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$sh = New-Object -ComObject WScript.Shell
$deep = @([Environment]::GetFolderPath('Programs'), [Environment]::GetFolderPath('CommonPrograms'),
          "$env:APPDATA\Microsoft\Internet Explorer\Quick Launch")
$flat = @([Environment]::GetFolderPath('Desktop'), [Environment]::GetFolderPath('CommonDesktopDirectory'))
$files = @(foreach ($d in $deep) { if ($d) { Get-ChildItem -LiteralPath $d -Recurse -Filter *.lnk -File } }) +
         @(foreach ($d in $flat) { if ($d) { Get-ChildItem -LiteralPath $d -Filter *.lnk -File } })
$lnk = @($files | ForEach-Object { $sh.CreateShortcut($_.FullName).TargetPath })
$tasks = @(Get-ScheduledTask | ForEach-Object { $_.Actions | Where-Object { $_.Execute } | ForEach-Object { $_.Execute } })
$store = @(Get-AppxPackage | ForEach-Object { @{ name = $_.Name; publisher = $_.PublisherId; dn = $_.Publisher } })
@{ lnk = $lnk; tasks = $tasks; store = $store } | ConvertTo-Json -Depth 3 -Compress
"""


# ================================================================== names

def key(s):
    return re.sub(r"[^0-9a-z]", "", (s or "").lower())


def publisher_keys(publisher):
    if not publisher:
        return set()
    out = {key(publisher), key(PUB_NOISE.sub(" ", publisher.replace(",", " ")))}
    return {k for k in out if len(k) >= 3 and k not in GENERIC_WORDS}


def name_keys(name, publisher=""):
    """Ways a program's folders and registry keys are usually named."""
    n = NAME_NOISE.sub(" ", name or "")
    n = re.split(r"\s[-\u2013:]\s|\s-$", n)[0].strip(" -_")
    out = {key(n)}
    words = n.split()
    if words and len(key(words[0])) >= 4:
        out.add(key(words[0]))
    for pk in publisher_keys(publisher):
        if key(n).startswith(pk) and len(key(n)) - len(pk) >= 3:
            out.add(key(n)[len(pk):])  # "Mozilla Firefox" -> "firefox"
    return {k for k in out if len(k) >= 3 and k not in GENERIC_WORDS}


def relates(folder_key, keys):
    """True when a folder name could belong to a program with these name keys (errs on 'yes')."""
    if not folder_key:
        return True
    if folder_key in keys:
        return True
    if len(folder_key) < 4:
        return False
    return any(len(k) >= 4 and (folder_key in k or k in folder_key) for k in keys)


# ================================================================== what is in use

def _norm(p):
    return apps._norm(p)


def _inside(child, parent):
    return apps._inside(child, parent)


def _exe_of(command):
    exe = apps.split_command(command or "")[0] if command else ""
    exe = os.path.expandvars(exe.strip('"'))
    return exe if os.path.isabs(exe) else ""


def _reg_values(hive, path, flag=0):
    try:
        with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | flag) as k:
            return apps._read_values(k)
    except OSError:
        return {}


def _service_paths():
    out = []
    try:
        root = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Services")
    except OSError:
        return out
    with root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            try:
                name = winreg.EnumKey(root, i)
                with winreg.OpenKey(root, name) as k:
                    img = winreg.QueryValueEx(k, "ImagePath")[0]
            except OSError:
                continue
            img = re.sub(r"^\\\?\?\\", "", str(img))
            exe = _exe_of(img)
            if exe:
                out.append(exe)
    return out


def _run_paths():
    out = []
    for hive, path, flag in ((winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Run", 0),
                             (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Run", winreg.KEY_WOW64_64KEY),
                             (winreg.HKEY_LOCAL_MACHINE, r"Software\Microsoft\Windows\CurrentVersion\Run", winreg.KEY_WOW64_32KEY)):
        for v in _reg_values(hive, path, flag).values():
            if isinstance(v, str) and _exe_of(v):
                out.append(_exe_of(v))
    return out


def _wsl_paths():
    try:
        from clearspace.clean import vdisks
        return [p for _, p in vdisks._wsl_disks()]
    except Exception:  # noqa: BLE001 - optional
        return []


class Context:
    """Installed programs and every path in use, read once per search."""

    def __init__(self, programs=None, exclude_key=None):
        progs = programs if programs is not None else apps.read_programs()
        progs = [p for p in progs if p.get("key") != exclude_key]
        try:
            r = apps._powershell(PS_REFS, timeout=120)
            ps = json.loads(r.stdout or "{}")
        except (OSError, ValueError, subprocess.TimeoutExpired):
            ps = {}
        self.keys = set()
        self.locations = []
        for p in progs:
            self.keys |= name_keys(p["name"], p.get("publisher", "")) | publisher_keys(p.get("publisher", ""))
            if p.get("location"):
                self.locations.append(p["location"])
                for part in (os.path.basename(p["location"]), os.path.basename(os.path.dirname(p["location"]))):
                    if len(key(part)) >= 3:
                        self.keys.add(key(part))
        for s in ps.get("store") or []:
            self.keys |= name_keys(re.sub(r"^[^.]+\.", "", s.get("name") or "")) | {key(s.get("name"))}
            self.keys |= publisher_keys(apps._publisher_name(s.get("dn")))
        procs = [p["path"] for p in winapi.processes() if p.get("path")]
        for exe in procs:
            self.keys.add(key(os.path.splitext(os.path.basename(exe))[0]))
        for d in os.environ.get("PATH", "").split(";"):
            d = os.path.expandvars(d.strip()).rstrip("\\")
            for part in (os.path.basename(d), os.path.basename(os.path.dirname(d))):
                k = key(part)
                if len(k) >= 4 and k not in GENERIC_WORDS and k not in ("bin", "cmd", "sbin", "system32", "windows"):
                    self.keys.add(k)
        self.keys -= GENERIC_WORDS
        self.keys.discard("")
        used = procs + _service_paths() + _run_paths() + _wsl_paths()
        used += [t for t in (ps.get("lnk") or []) if t] + [os.path.expandvars(t) for t in (ps.get("tasks") or []) if t]
        used += [os.path.expandvars(p) for p in os.environ.get("PATH", "").split(";") if p.strip()]
        used += [cleaner.DATA_DIR, os.path.join(os.environ.get("LOCALAPPDATA", ""), "Claude-Data")]
        self.used = sorted({_norm(u) for u in used if u and os.path.isabs(os.path.expandvars(u))})

    def in_use(self, path):
        """Why a folder is in use, or None."""
        p = _norm(path)
        reason = apps.leftover_refusal(path, self.locations)
        if reason:
            return reason
        for u in self.used:
            if _inside(u, p):
                return "In use (a running program, service, shortcut, task or PATH entry points inside it)"
        return None


# ================================================================== folders

def bases():
    """(label, folder, needs administrator) for every place leftovers are searched."""
    home = os.environ.get("USERPROFILE", os.path.expanduser("~"))
    local = os.environ.get("LOCALAPPDATA", os.path.join(home, "AppData", "Local"))
    out = [("AppData\\Roaming", os.environ.get("APPDATA", os.path.join(home, "AppData", "Roaming")), False),
           ("AppData\\Local", local, False),
           ("AppData\\LocalLow", os.path.join(home, "AppData", "LocalLow"), False),
           ("AppData\\Local\\Programs", os.path.join(local, "Programs"), False),
           ("ProgramData", os.environ.get("ProgramData", r"C:\ProgramData"), True)]
    seen = set()
    for var in ("ProgramW6432", "ProgramFiles", "ProgramFiles(x86)"):
        p = os.environ.get(var)
        if p and _norm(p) not in seen:
            seen.add(_norm(p))
            out.append((os.path.basename(p), p, True))
    return [b for b in out if os.path.isdir(b[1])]


def _is_junction(entry):
    try:
        return entry.is_junction() or entry.is_symlink() or bool(
            entry.stat(follow_symlinks=False).st_file_attributes & FILE_ATTRIBUTE_REPARSE_POINT)
    except OSError:
        return True


def _children(folder):
    try:
        with os.scandir(folder) as it:
            return [e for e in it if e.is_dir(follow_symlinks=False) and not _is_junction(e)]
    except OSError:
        return []


def walk(folder, stop_at_program=True):
    """Size, file count, newest change, and whether it holds programs or saved games."""
    size = files = 0
    newest = 0.0
    program = saves = db = False
    stack = [folder]
    while stack:
        d = stack.pop()
        try:
            it = os.scandir(d)
        except OSError:
            continue
        with it:
            for e in it:
                if SAVE_RE.search(e.name):
                    saves = True
                elif DB_RE.search(e.name):
                    db = True
                try:
                    if _is_junction(e):
                        continue
                    if e.is_dir(follow_symlinks=False):
                        stack.append(e.path)
                        continue
                    st = e.stat(follow_symlinks=False)
                except OSError:
                    continue
                files += 1
                size += st.st_size
                newest = max(newest, st.st_mtime)
                if os.path.splitext(e.name)[1].lower() in PROGRAM_EXT:
                    program = True
                    if stop_at_program:
                        return {"size": size, "files": files, "newest": newest, "program": True, "saves": saves, "db": db}
                if files > WALK_LIMIT:
                    return {"size": size, "files": files, "newest": time.time(), "program": program, "saves": saves, "db": db}
    return {"size": size, "files": files, "newest": newest, "program": program, "saves": saves, "db": db}


def _skip_name(name):
    low = name.lower()
    return (low in SKIP_NAMES or low.startswith(SKIP_PREFIX) or len(key(name)) < 3
            or re.fullmatch(r"[0-9a-f-]{20,}", low) is not None)


class LeftoverFinder:
    """Program leftovers view: folders of programs that are no longer installed."""

    def __init__(self):
        self.state, self.stage = "idle", ""
        self.items, self.checked, self.found = [], 0, 0
        self.started = self.finished = 0.0
        self._cancel = False
        self.lock = threading.Lock()

    def status(self):
        end = self.finished or time.time()
        return {"state": self.state, "stage": self.stage, "checked": self.checked, "found": self.found,
                "elapsed": round(end - self.started, 1) if self.started else 0}

    def results(self):
        return {"items": self.items, "admin": winapi.is_admin(), "total": sum(i["size"] for i in self.items),
                "min_age_days": MIN_AGE_DAYS}

    def start(self):
        with self.lock:
            if self.state == "running":
                return
            self.state, self.stage, self.items, self.checked, self.found = "running", "Reading installed programs", [], 0, 0
            self.started, self.finished, self._cancel = time.time(), 0.0, False
        threading.Thread(target=self._run, daemon=True).start()

    def cancel(self):
        self._cancel = True

    def _run(self):
        try:
            self.items = find_orphans(self)
            self.state = "cancelled" if self._cancel else "done"
            self.stage = "Stopped" if self._cancel else "Done"
        except Exception as e:  # noqa: BLE001 - shown in the UI
            self.stage, self.state = f"Error: {e}", "done"
        self.finished = time.time()

    def remove(self, paths):
        known = {os.path.normcase(i["path"]): i for i in self.items}
        ctx = None
        results, allowed = [], []
        for p in paths:
            it = known.get(os.path.normcase(p))
            if not it:
                results.append({"path": p, "ok": False, "reason": "Not in the search results"})
                continue
            if it["admin"] and not winapi.is_admin():
                results.append({"path": p, "ok": False, "reason": "Needs administrator: restart Clearspace as administrator"})
                continue
            ctx = ctx or Context()
            reason = ctx.in_use(p)
            if not reason and walk(p)["program"]:
                reason = "Now holds programs"
            if reason:
                results.append({"path": p, "ok": False, "reason": reason})
                continue
            allowed.append((p, it))
        moved = winapi.recycle_many([p for p, _ in allowed])
        for p, it in allowed:
            ok = moved.get(p, False)
            results.append({"path": p, "ok": ok, "reason": None if ok else "Could not move (in use or no permission)"})
            if ok:
                cleaner.log_action("recycle", path=p, name=f"Leftover folder {it['name']}", freed=it["size"])
        gone = {os.path.normcase(r["path"]) for r in results if r["ok"]}
        self.items = [i for i in self.items if os.path.normcase(i["path"]) not in gone]
        return results


def advice(w):
    if w["saves"]:
        return "Holds what look like saved games. Keep it if you may play again."
    if w["db"]:
        return "Holds a database, which may contain your own work (projects, notes, connections). Open it to check."
    return "Settings, caches or logs a program left behind. Open it (double-click) if you're unsure what it is."


def find_orphans(job=None, ctx=None, places=None):
    job = job or LeftoverFinder()
    ctx = ctx or Context()
    job.stage = "Checking folders"
    cands = []
    for label, base, admin in (places or bases()):
        for e in _children(base):
            if _skip_name(e.name) or relates(key(e.name), ctx.keys):
                continue
            if ctx.in_use(e.path):
                continue
            cands.append((label, admin, e))
    cutoff = time.time() - MIN_AGE_DAYS * 86400
    out = []

    def check(c):
        label, admin, e = c
        if job._cancel:
            return
        w = walk(e.path)
        job.checked += 1
        if w["program"] or w["size"] < MIN_SIZE or w["newest"] > cutoff:
            return
        job.found += 1
        out.append({"path": e.path, "name": e.name, "base": label, "size": w["size"], "files": w["files"],
                    "modified": w["newest"], "admin": admin,
                    "level": "personal" if w["saves"] else "review", "advice": advice(w)})

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(check, cands))
    return sorted(out, key=lambda i: -i["size"])


# ================================================================== after an uninstall

def _reg_exists(hive, path, flag=0):
    try:
        winreg.CloseKey(winreg.OpenKey(hive, path, 0, winreg.KEY_READ | flag))
        return True
    except OSError:
        return False


def _subkeys(hive, path, flag=0):
    try:
        with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | flag) as k:
            return [winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])]
    except OSError:
        return []


REG_ROOTS = [("HKCU", winreg.HKEY_CURRENT_USER, "Software", 0),
             ("HKLM", winreg.HKEY_LOCAL_MACHINE, "SOFTWARE", winreg.KEY_WOW64_64KEY),
             ("HKLM", winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node", winreg.KEY_WOW64_64KEY)]


def registry_leftovers(program, ctx):
    """Software keys named after the program (or its publisher, when nothing else is under it)."""
    nk = name_keys(program["name"], program.get("publisher", ""))
    pk = publisher_keys(program.get("publisher", ""))
    out = []
    for tag, hive, base, flag in REG_ROOTS:
        for sub in _subkeys(hive, base, flag):
            k = key(sub)
            if sub.lower() in REG_SKIP:
                continue
            if k in nk and not relates(k, ctx.keys):
                out.append({"hive": tag, "path": f"{base}\\{sub}"})
            elif k in pk:
                inner = _subkeys(hive, f"{base}\\{sub}", flag)
                mine = [s for s in inner if key(s) in nk and not relates(key(s), ctx.keys)]
                if mine and len(mine) == len(inner) and not relates(k, ctx.keys):
                    out.append({"hive": tag, "path": f"{base}\\{sub}"})
                else:
                    out += [{"hive": tag, "path": f"{base}\\{sub}\\{s}"} for s in mine]
    for r in out:
        r["full"] = f"{r['hive']}\\{r['path']}"
    return out


def folder_leftovers(program, ctx):
    """Folders named after the program in AppData, ProgramData and the Start menu, plus its install folder."""
    nk = name_keys(program["name"], program.get("publisher", ""))
    pk = publisher_keys(program.get("publisher", ""))
    places = [(label, base) for label, base, _ in bases() if "Program Files" not in label]
    for var in ("APPDATA", "ProgramData"):
        sm = os.path.join(os.environ.get(var, ""), "Microsoft", "Windows", "Start Menu", "Programs")
        if os.path.isdir(sm):
            places.append(("Start menu", sm))
    found = []
    loc = program.get("location")
    if program.get("loc_src") == "registry" and loc and os.path.isdir(loc):
        found.append(("Install folder", loc))
    for label, base in places:
        for e in _children(base):
            k = key(e.name)
            if k in nk and not relates(k, ctx.keys):
                found.append((label, e.path))
            elif k in pk:
                inner = _children(e.path)
                mine = [x for x in inner if key(x.name) in nk and not relates(key(x.name), ctx.keys)]
                if mine and len(mine) == len(inner) and not relates(k, ctx.keys) and not any(
                        f.is_file() for f in os.scandir(e.path)):
                    found.append((label, e.path))
                else:
                    found += [(label, x.path) for x in mine]
    out, seen = [], set()
    for label, path in found:
        n = _norm(path)
        if n in seen or any(_inside(n, s) for s in seen) or ctx.in_use(path):
            continue
        seen.add(n)
        w = walk(path, stop_at_program=False)
        out.append({"kind": "folder", "where": label, "path": path, "size": w["size"], "files": w["files"],
                    "personal": w["saves"], "advice": advice(w)})
    return out


def after_uninstall(program, remaining):
    """Everything an uninstalled program left behind. remaining: programs still installed."""
    ctx = Context(programs=remaining)
    items = folder_leftovers(program, ctx)
    items += [{"kind": "registry", "where": "Registry", "path": r["full"], "size": 0, "files": 0, "personal": False,
               "advice": "Settings the program kept in the registry. A backup (.reg) is saved before removing it."}
              for r in registry_leftovers(program, ctx)]
    for i, it in enumerate(items):
        it["id"] = i
        it["admin"] = it["kind"] == "registry" and it["path"].startswith("HKLM") or (
            it["kind"] == "folder" and not _norm(it["path"]).startswith(_norm(os.environ.get("USERPROFILE", "~")) + "\\"))
    return items


def _backup_name(full):
    os.makedirs(BACKUP_DIR, exist_ok=True)
    safe = re.sub(r"[^\w.-]+", "_", full)[-120:]
    return os.path.join(BACKUP_DIR, f"{time.strftime('%Y%m%d-%H%M%S')}-{safe}.reg")


def remove_registry(keys, elevated_runner=None):
    """Export each key to a .reg file, then delete it. HKLM keys need administrator permission."""
    results = []
    direct = [k for k in keys if k.startswith("HKCU\\") or winapi.is_admin()]
    elevated = [k for k in keys if k not in direct]
    for k in direct:
        b = _backup_name(k)
        e = subprocess.run([REG, "export", k, b, "/y"], capture_output=True, creationflags=NO_WINDOW)
        if e.returncode != 0:
            results.append({"path": k, "ok": False, "reason": "Could not save a backup, so it was kept"})
            continue
        d = subprocess.run([REG, "delete", k, "/f"], capture_output=True, creationflags=NO_WINDOW)
        results.append({"path": k, "ok": d.returncode == 0, "backup": b,
                        "reason": None if d.returncode == 0 else "Windows refused to delete it"})
    if elevated:
        parts, backups = [], {}
        for k in elevated:
            b = backups[k] = _backup_name(k)
            parts.append(f'"{REG}" export "{k}" "{b}" /y && "{REG}" delete "{k}" /f')
        runner = elevated_runner or _run_elevated
        ok, msg = runner("cmd.exe", '/c "' + " & ".join(parts) + '"')
        for k in elevated:
            gone = not _reg_exists_full(k)
            results.append({"path": k, "ok": gone, "backup": backups[k] if gone else None,
                            "reason": None if gone else (msg or "Windows refused to delete it")})
    for r in results:
        if r["ok"]:
            cleaner.log_action("registry_removed", path=r["path"], backup=r["backup"])
    return results


def _reg_exists_full(full):
    hive_tag, _, path = full.partition("\\")
    hive = winreg.HKEY_CURRENT_USER if hive_tag == "HKCU" else winreg.HKEY_LOCAL_MACHINE
    return _reg_exists(hive, path, winreg.KEY_WOW64_64KEY if hive_tag == "HKLM" else 0)


def _run_elevated(exe, params):
    proc = winapi.start_elevated(exe, params)
    if proc is None:
        return False, ("Administrator permission was not given." if winapi.last_start_error() == 1223
                       else f"Could not start (error {winapi.last_start_error()}).")
    for _ in range(240):
        if proc.poll(500) is not None:
            return True, ""
    return False, "Still waiting for the change."
