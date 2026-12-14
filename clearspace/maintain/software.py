"""Program updates and game components through winget, the Windows Package Manager.

winget prints tables in the language of Windows, so columns are found by position: each
header word starts a column, and the line of dashes under it marks a table. Rows are cut
at those display positions (wide characters count as two), and an ID is used only if it
looks like a real winget ID: anything else could make winget install the wrong package.
"""
import glob
import json
import os
import re
import shutil
import subprocess
import unicodedata
import winreg
from concurrent.futures import ThreadPoolExecutor

from clearspace.core import cleaner
from clearspace.core import tasks
from clearspace.core import winapi

FLAGS = "--accept-source-agreements --disable-interactivity"
# winget's codes for the failures seen most (winget error <code> lists them all), in plain words.
WINGET_ERRORS = {
    0x8A150011: "The maker changed its installer, so it no longer matches winget's record. Update it from "
                "the program itself, or try again in a few days.",
    0x8A150049: "Its installer stopped with an error. Close the program (and its tray icon) and try again.",
    0x8A150006: "Its installer could not run or download. Try again later.",
    0x8A15002B: "Windows has no update that applies to this copy.",
    0x8A15008E: "The new version installs a different way. Uninstall it, then install it again.",
    0x8A150114: "Its installer cannot update an existing copy. Update it from the program itself.",
    0x8A150030: "Its old version could not be removed first.",
    0x8A15007D: "It is installed for your account only, and Windows does not let an administrator update it. "
                "Open Clearspace without administrator rights and update it there.",
    0x8A150056: "The program is running. Close it and try again.",
    0x8A15010D: "Another installation is running. Wait for it to end and try again.",
}
IGNORE_FILE = os.path.join(cleaner.DATA_DIR, "ignored_updates.json")
WINGET_ID = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.+_\-]*\.[A-Za-z0-9+_\-]+$")
STORE_ID = re.compile(r"^[0-9A-Z]{12}$")
PF = os.environ.get("ProgramFiles", r"C:\Program Files")
WOW64 = os.path.join(tasks.WINDIR, "SysWOW64")


# ---------------------------------------------------------------- winget tables

def winget():
    return shutil.which("winget")


def _width(ch):
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def _cut(line, start, end):
    """Text of `line` between two display columns."""
    out, col = [], 0
    for ch in line:
        if col >= start and (end is None or col < end):
            out.append(ch)
        col += _width(ch)
    return "".join(out).strip()


def _starts(header):
    starts, col, gap = [], 0, True
    for ch in header:
        if ch != " " and gap:
            starts.append(col)
        gap = ch == " "
        col += _width(ch)
    return starts


def parse_tables(text):
    """Rows of every table winget printed, as dicts with name, id, version, available, source."""
    lines = text.split("\n")
    rows = []
    for i in range(1, len(lines)):
        if not re.fullmatch(r"-{10,}", lines[i].strip()):
            continue
        starts = _starts(lines[i - 1])
        if len(starts) == 5:
            keys = ("name", "id", "version", "available", "source")
        elif len(starts) == 4:
            keys = ("name", "id", "version", "source")
        elif len(starts) == 3:
            keys = ("name", "id", "version")
        else:
            raise RuntimeError("winget printed a table Clearspace does not understand.")
        for line in lines[i + 1:]:
            if not line.strip() or re.fullmatch(r"-{10,}", line.strip()):
                break
            cells = [_cut(line, s, starts[n + 1] if n + 1 < len(starts) else None) for n, s in enumerate(starts)]
            row = dict(zip(keys, cells))
            row.setdefault("available", "")
            row.setdefault("source", "")
            # A row needs an ID without spaces that starts right at the ID column, after a space;
            # footer lines and cut-off text fail this.
            if not row["id"] or " " in row["id"] or "\u2026" in row["id"] or not row["version"]:
                continue
            if _cut(line, starts[1] - 1, starts[1]):
                continue
            rows.append(row)
    return rows


def usable_id(row):
    """True if this row's ID can be passed to winget safely."""
    if row["source"] == "winget":
        return bool(WINGET_ID.match(row["id"]))
    if row["source"] == "msstore":
        return bool(STORE_ID.match(row["id"]))
    return False


def _winget(args, timeout=300):
    exe = winget()
    if not exe:
        raise RuntimeError("winget is not installed. Install App Installer from the Microsoft Store.")
    r = subprocess.run([exe, *args.split()], capture_output=True, timeout=timeout,
                       creationflags=tasks.NO_WINDOW)
    text = r.stdout.decode("utf-8", "replace").replace("\r\n", "\n")
    return r.returncode, "\n".join(line.split("\r")[-1] for line in text.split("\n"))


# ---------------------------------------------------------------- game components

def _arp_names():
    names = []
    for root, path in ((winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
                       (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
                       (winreg.HKEY_CURRENT_USER, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall")):
        try:
            with winreg.OpenKey(root, path) as k:
                for i in range(winreg.QueryInfoKey(k)[0]):
                    try:
                        with winreg.OpenKey(k, winreg.EnumKey(k, i)) as sub:
                            names.append(str(winreg.QueryValueEx(sub, "DisplayName")[0]))
                    except OSError:
                        pass
        except OSError:
            pass
    return names


def _reg(path, name, view=0):
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path, 0, winreg.KEY_READ | view) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return None


def _vc14(arch):
    """The Visual C++ 2015 and later runtime, found the way Microsoft documents it."""
    view = winreg.KEY_WOW64_32KEY
    path = rf"SOFTWARE\Microsoft\VisualStudio\14.0\VC\Runtimes\{arch}"
    if _reg(path, "Installed", view) == 1:
        return str(_reg(path, "Version", view) or "").lstrip("v") or "installed"
    return None


def _arp(pattern):
    def find(names):
        return "installed" if any(re.search(pattern, n, re.I) for n in names) else None
    return find


def _files(*paths):
    return "installed" if all(os.path.isfile(p) for p in paths) else None


def _desktop_runtimes():
    """Major versions of the .NET Desktop Runtime (64-bit) that are installed, with their newest version."""
    found = {}
    for d in glob.glob(os.path.join(PF, "dotnet", "shared", "Microsoft.WindowsDesktop.App", "*")):
        v = os.path.basename(d)
        m = re.match(r"(\d+)\.", v)
        if m and os.path.isdir(d):
            major = int(m.group(1))
            found.setdefault(major, []).append(v)
    return {k: sorted(v, key=lambda s: [int(x) if x.isdigit() else 0 for x in re.split(r"[.\-]", s)])[-1]
            for k, v in found.items()}


VC = [  # winget ID, name, pattern of its Apps & features name
    ("Microsoft.VCRedist.2005.x86", "Visual C++ 2005 (32-bit)", r"Visual C\+\+ 2005 Redistributable($| \(x86\))"),
    ("Microsoft.VCRedist.2005.x64", "Visual C++ 2005 (64-bit)", r"Visual C\+\+ 2005 Redistributable \(x64\)"),
    ("Microsoft.VCRedist.2008.x86", "Visual C++ 2008 (32-bit)", r"Visual C\+\+ 2008 Redistributable - x86"),
    ("Microsoft.VCRedist.2008.x64", "Visual C++ 2008 (64-bit)", r"Visual C\+\+ 2008 Redistributable - x64"),
    ("Microsoft.VCRedist.2010.x86", "Visual C++ 2010 (32-bit)", r"Visual C\+\+ 2010\s+x86 Redistributable"),
    ("Microsoft.VCRedist.2010.x64", "Visual C++ 2010 (64-bit)", r"Visual C\+\+ 2010\s+x64 Redistributable"),
    ("Microsoft.VCRedist.2012.x86", "Visual C++ 2012 (32-bit)", r"Visual C\+\+ 2012 Redistributable \(x86\)"),
    ("Microsoft.VCRedist.2012.x64", "Visual C++ 2012 (64-bit)", r"Visual C\+\+ 2012 Redistributable \(x64\)"),
    ("Microsoft.VCRedist.2013.x86", "Visual C++ 2013 (32-bit)", r"Visual C\+\+ 2013 Redistributable \(x86\)"),
    ("Microsoft.VCRedist.2013.x64", "Visual C++ 2013 (64-bit)", r"Visual C\+\+ 2013 Redistributable \(x64\)"),
]
LTS_DOTNET = 10  # the current long-term .NET release, offered even when it is missing


def components(installed_ids):
    """Runtimes that games and many programs need. installed_ids: winget ID -> installed version."""
    names = _arp_names()
    out = []

    def add(wid, name, why, found, kind="winget"):
        version = installed_ids.get(wid) or found
        shown = version if version and re.search(r"\d", version) else ""
        out.append({"id": wid, "name": name, "why": why, "kind": kind, "installed": bool(version), "version": shown})

    for wid, name, pattern in VC:
        add(wid, name, "Older games and programs built with Visual Studio " + name.split()[2] + ".",
            _arp(pattern)(names))
    add("Microsoft.VCRedist.2015+.x86", "Visual C++ 2015-2022 (32-bit)",
        "Needed by most programs and games made since 2015, 32-bit ones.", _vc14("x86"))
    add("Microsoft.VCRedist.2015+.x64", "Visual C++ 2015-2022 (64-bit)",
        "Needed by most programs and games made since 2015.", _vc14("x64"))
    add("Microsoft.DirectX", "DirectX End-User Runtime (June 2010)",
        "The DirectX 9, 10 and 11 extras (D3DX, XInput 1.3, XAudio 2.7) that older games ask for. "
        "Windows already includes DirectX 12.",
        _files(os.path.join(tasks.SYS32, "d3dx9_43.dll"), os.path.join(WOW64, "d3dx9_43.dll"),
               os.path.join(WOW64, "xinput1_3.dll")))
    add("Microsoft.XNARedist", "XNA Framework 4.0", "Indie games from around 2010 to 2015.",
        _arp(r"XNA Framework Redistributable 4\.0")(names))
    add("CreativeTechnology.OpenAL", "OpenAL", "3D sound in some older games.",
        _files(os.path.join(WOW64, "OpenAL32.dll")) or _arp(r"^OpenAL$")(names))
    runtimes = _desktop_runtimes()
    for major in sorted(set(runtimes) | {LTS_DOTNET}):
        wid = f"Microsoft.DotNet.DesktopRuntime.{major}"
        add(wid, f".NET Desktop Runtime {major}", f"Programs built for .NET {major}. Each major version is separate.",
            runtimes.get(major))
    netfx3 = _reg(r"SOFTWARE\Microsoft\NET Framework Setup\NDP\v3.5", "Install") == 1
    out.append({"id": "NetFx3", "name": ".NET Framework 3.5", "kind": "feature", "installed": netfx3, "version": "",
                "why": "Older programs and games. A part of Windows that is turned on, downloaded from Windows Update."})
    return out


# ---------------------------------------------------------------- the view

class Software:
    def __init__(self):
        self.job = tasks.Job("A software task")
        self.updates = None
        self.components = None
        self.error = ""
        self.stop = False

    def ignored(self):
        try:
            with open(IGNORE_FILE, encoding="utf-8") as f:
                return set(json.load(f))
        except (OSError, ValueError):
            return set()

    def set_ignored(self, pid, ignore):
        ids = self.ignored()
        ids.add(pid) if ignore else ids.discard(pid)
        os.makedirs(os.path.dirname(IGNORE_FILE), exist_ok=True)
        with open(IGNORE_FILE, "w", encoding="utf-8") as f:
            json.dump(sorted(ids), f)

    def status(self):
        return {"winget": bool(winget()), "admin": winapi.is_admin(), "updates": self.updates,
                "components": self.components, "ignored": sorted(self.ignored()), "error": self.error,
                "job": self.job.status()}

    def check(self):
        self.job.start("check", self._check)

    def _check(self, job):
        job.stage = "Asking winget which programs have updates"
        self.error = ""
        try:
            # both questions at once: each one waits seconds on winget's package sources
            with ThreadPoolExecutor(2) as pool:
                upgrade = pool.submit(_winget, f"upgrade {FLAGS}")
                listed = pool.submit(_winget, f"list {FLAGS}")
                _, text = upgrade.result()
                updates = []
                for r in parse_tables(text):
                    if r["available"]:
                        updates.append({**r, "usable": usable_id(r)})
                job.stage, job.percent = "Checking game components", 50
                _, text = listed.result()
            installed = {}
            for r in parse_tables(text):
                if r["source"] == "winget" and WINGET_ID.match(r["id"]):
                    installed[r["id"]] = r["version"]
            comps = components(installed)
            newer = {u["id"]: u["available"] for u in updates}
            for c in comps:
                c["available"] = newer.get(c["id"], "") if c["installed"] else ""
        except (OSError, RuntimeError, ValueError) as e:
            self.error = str(e)
            return {"ok": False, "message": str(e)}
        self.updates, self.components = updates, comps
        return {"ok": True}

    def install(self, ids):
        """Update or install the given IDs, one at a time."""
        known = {u["id"]: ("upgrade", u["name"]) for u in (self.updates or []) if u["usable"]}
        for c in self.components or []:
            if c["kind"] == "winget" and (not c["installed"] or c.get("available")):
                known[c["id"]] = ("upgrade" if c["installed"] else "install", c["name"])
            elif c["kind"] == "feature" and not c["installed"]:
                known[c["id"]] = ("feature", c["name"])
        plan = [(i, *known[i]) for i in ids if i in known]
        if not plan:
            raise ValueError("Nothing to install. Check again and choose programs from the list.")
        self.stop = False
        self.job.start("install", self._install, plan)

    def _install(self, job, plan):
        exe = winget()
        results = []
        for n, (pid, how, name) in enumerate(plan):
            if self.stop:
                results.append({"id": pid, "name": name, "ok": False, "message": "Not started: you pressed Stop."})
                continue
            job.stage = f"{'Updating' if how == 'upgrade' else 'Installing'} {name} ({n + 1} of {len(plan)})"
            job.percent = 100 * n / len(plan)

            def progress(text, n=n):
                job.percent = 100 * (n + tasks.percent(text) / 100) / len(plan)

            try:
                if how == "feature":
                    code, text = tasks.run(f'"{tasks.SYS32}\\dism.exe" /Online /Enable-Feature /FeatureName:{pid} '
                                           "/All /NoRestart", admin=True, on_poll=progress)
                    ok = code in (0, 3010)
                    message = "Turned on. Restart Windows to finish." if code == 3010 else (
                        "Turned on." if ok else tasks.tail(text, 3))
                else:
                    code, text = tasks.run(f'"{exe}" {how} --id {pid} --exact --silent '
                                           f"--accept-package-agreements {FLAGS}", on_poll=progress)
                    ok = code == 0
                    message = "Done." if ok else WINGET_ERRORS.get(code & 0xFFFFFFFF) or (
                        tasks.tail(text, 2) or f"winget stopped with code {code & 0xFFFFFFFF:#x}.")
            except PermissionError as e:
                ok, message = False, str(e)
            results.append({"id": pid, "name": name, "ok": ok, "message": message})
            cleaner.log_action("software", name=f"{'Updated' if how == 'upgrade' else 'Installed'}: {name}", ok=ok,
                               **({} if ok else {"reason": message[:300]}))
        job.stage, job.percent = "Checking again", 100
        self._check(job)
        return {"ok": all(r["ok"] for r in results), "results": results}
