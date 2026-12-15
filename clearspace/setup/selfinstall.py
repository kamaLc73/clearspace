"""Register Clearspace with Windows (Installed apps, Start menu, Desktop) and remove it again.

Installing (tools/build_exe.py) writes a per-user Uninstall entry, so Clearspace shows in Settings >
Apps > Installed apps like any other program, and puts shortcuts on the Desktop and in Start.

Uninstalling (Clearspace.exe --uninstall) removes only what belongs to this copy:
- the Uninstall entry, if its InstallLocation is this copy's folder;
- shortcuts on the Desktop and in Start whose target is this copy's exe;
- the "Analyze with Clearspace" right-click entry, if it starts this copy's exe;
- the scheduled cleaning task, if it runs this copy's exe;
- this copy's own files by name (Clearspace.exe, Clearspace-*.ico), then the folder if it is empty.
Clearspace's data (activity log, scan history, caches, registry backups) is removed only when the
person chooses to. Services set to Manual in Clearspace stay as they are.
"""
import ctypes
import json
import os
import re
import subprocess
import time
import winreg

from clearspace.core import cleaner
from clearspace.core import winapi

APP_KEY = "Clearspace"
UNINSTALL_ROOT = r"Software\Microsoft\Windows\CurrentVersion\Uninstall"
APP_FILES = re.compile(r"^(clearspace\.exe|clearspace-[0-9a-f]{8}\.ico)$", re.I)
NO_WINDOW = 0x08000000
TITLE = "Uninstall Clearspace"

PS_DIRS = r"""
$sh = New-Object -ComObject WScript.Shell
@{ desktop = $sh.SpecialFolders('Desktop'); programs = $sh.SpecialFolders('Programs') } | ConvertTo-Json -Compress
"""
PS_TARGETS = r"""
$sh = New-Object -ComObject WScript.Shell
$out = @{}
foreach ($d in ($env:CS_DIRS | ConvertFrom-Json)) {
  if ($d -and (Test-Path -LiteralPath $d)) {
    Get-ChildItem -LiteralPath $d -Filter *.lnk -File | ForEach-Object { $out[$_.FullName] = $sh.CreateShortcut($_.FullName).TargetPath }
  }
}
$out | ConvertTo-Json -Compress
"""
PS_SHORTCUT = r"""
$sh = New-Object -ComObject WScript.Shell
$lnk = $sh.CreateShortcut($env:CS_LNK)
$lnk.TargetPath = $env:CS_EXE
$lnk.WorkingDirectory = $env:CS_DIR
$lnk.IconLocation = $env:CS_ICON + ',0'
$lnk.Description = 'Disk usage analyzer and cleaner'
$lnk.Save()
"""


def _ps(script, env=None):
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command",
                        "[Console]::OutputEncoding = [Text.Encoding]::UTF8; " + script],
                       capture_output=True, text=True, encoding="utf-8", errors="replace",
                       creationflags=NO_WINDOW, env=dict(os.environ, **(env or {})))
    return r.stdout.strip()


def shortcut_dirs():
    try:
        d = json.loads(_ps(PS_DIRS) or "{}")
    except ValueError:
        d = {}
    return [x for x in (d.get("desktop"), d.get("programs")) if x]


def _same(a, b):
    return bool(a and b) and os.path.normcase(os.path.abspath(a)) == os.path.normcase(os.path.abspath(b))


# ================================================================== install

def register(exe, icon, version, key_name=APP_KEY):
    """Per-user Uninstall entry: Clearspace in Settings > Apps > Installed apps."""
    folder = os.path.dirname(exe)
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, f"{UNINSTALL_ROOT}\\{key_name}") as k:
        for name, kind, value in (
                ("DisplayName", winreg.REG_SZ, "Clearspace"),
                ("DisplayVersion", winreg.REG_SZ, version),
                ("Publisher", winreg.REG_SZ, "Clearspace"),
                ("DisplayIcon", winreg.REG_SZ, icon),
                ("InstallLocation", winreg.REG_SZ, folder),
                ("InstallDate", winreg.REG_SZ, time.strftime("%Y%m%d")),
                ("UninstallString", winreg.REG_SZ, f'"{exe}" --uninstall'),
                ("QuietUninstallString", winreg.REG_SZ, f'"{exe}" --uninstall --quiet'),
                ("EstimatedSize", winreg.REG_DWORD, max(1, os.path.getsize(exe) // 1024)),
                ("NoModify", winreg.REG_DWORD, 1),
                ("NoRepair", winreg.REG_DWORD, 1)):
            winreg.SetValueEx(k, name, 0, kind, value)


def create_shortcuts(exe, icon, dirs=None):
    made = []
    for d in dirs or shortcut_dirs():
        lnk = os.path.join(d, "Clearspace.lnk")
        _ps(PS_SHORTCUT, {"CS_LNK": lnk, "CS_EXE": exe, "CS_DIR": os.path.dirname(exe), "CS_ICON": icon})
        if os.path.isfile(lnk):
            made.append(lnk)
    return made


# ================================================================== uninstall

def _entry(key_name):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{UNINSTALL_ROOT}\\{key_name}") as k:
            return winreg.QueryValueEx(k, "InstallLocation")[0]
    except OSError:
        return None


def _others_running(exe):
    from clearspace.core import winapi
    mine = {os.getpid(), os.getppid()}  # a one-file exe runs as two processes
    return [p for p in winapi.processes() if p["pid"] not in mine and _same(p.get("path"), exe)]


def _box(text, flags):
    return ctypes.windll.user32.MessageBoxW(None, text, TITLE, flags | 0x10000)  # MB_SETFOREGROUND


def uninstall(exe, quiet=False, remove_data=False, key_name=APP_KEY, dirs=None, data_dir=None, task=None):
    """Remove this copy of Clearspace. Returns (code, list of what was done)."""
    from clearspace.setup import schedule
    from clearspace.speedup import startup
    exe = os.path.abspath(exe)
    here = os.path.dirname(exe)
    data_dir = data_dir or cleaner.DATA_DIR
    task = task or schedule.TASK
    if not _same(_entry(key_name), here):
        if not quiet:
            _box("This copy of Clearspace is not the installed one, so there is nothing to uninstall.\n\n"
                 f"{exe}", 0x40)
        return 1, ["not installed here"]
    from clearspace.speedup import monitor
    # The performance monitor is a running copy too: close it, and show it again if we stop here.
    had_monitor = monitor.running() and monitor.stop()
    for _ in range(10 if had_monitor else 0):  # its launcher process ends a moment after it
        if not _others_running(exe):
            break
        time.sleep(0.3)
    if _others_running(exe):
        if had_monitor:
            monitor.start([exe, "--monitor"])
        if not quiet:
            _box("Clearspace is open. Close it (File > Exit) and try again.", 0x30)
        return 2, ["running"]
    if not quiet:
        manual = list(startup._our_services()) if _same(os.path.dirname(startup.SERVICES_FILE), data_dir) else []
        note = (f"\n\nServices you set to Manual in Clearspace stay that way: {', '.join(manual)}." if manual else "")
        if _box("Uninstall Clearspace?\n\nThis removes the app, its shortcuts, its scheduled cleaning and its "
                "performance monitor. Nothing it cleaned or changed is undone." + note, 0x01 | 0x20) != 1:
            if had_monitor:
                monitor.start([exe, "--monitor"])
            return 3, ["cancelled"]
        remove_data = _box("Also delete Clearspace's own data?\n\nActivity log, scan history, duplicate search cache "
                           f"and registry backups in:\n{data_dir}\n\nChoose No to keep them.", 0x04 | 0x20 | 0x100) == 6
    done = []
    # scheduled cleaning that runs this copy
    st = schedule.status(task)
    if st.get("exe") and _same(st["exe"], exe):
        schedule._schtasks("/Delete", "/TN", task, "/F")
        done.append(f"task {task}")
    # the fan speed task (HP OMEN / Victus): it runs as SYSTEM, so removing it needs administrator
    try:
        from clearspace.speedup import fans
        if fans.task_set_up() and not quiet:
            job = winapi.start_elevated(os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "cmd.exe"),
                                        fans.remove_command())
            if job is not None:
                for _ in range(60):
                    if job.poll() is not None:
                        break
                    time.sleep(0.5)
                done.append(f"task {fans.FAN_TASK}")
    except OSError:
        pass
    # the performance monitor starting with Windows
    try:
        if monitor.remove_autostart(exe):
            done.append(f"startup {monitor.RUN_VALUE}")
    except OSError:
        pass
    # "Analyze with Clearspace" in Explorer's right-click menu
    try:
        from clearspace.setup import shellmenu
        if shellmenu.unregister(exe):
            done.append("right-click menu entry")
    except OSError:
        pass
    # shortcuts pointing at this exe
    try:
        targets = json.loads(_ps(PS_TARGETS, {"CS_DIRS": json.dumps(dirs or shortcut_dirs())}) or "{}")
    except ValueError:
        targets = {}
    for lnk, target in (targets or {}).items():
        if _same(target, exe):
            try:
                os.remove(lnk)
                done.append(lnk)
            except OSError:
                pass
    # the Installed apps entry
    try:
        winreg.DeleteKey(winreg.HKEY_CURRENT_USER, f"{UNINSTALL_ROOT}\\{key_name}")
        done.append(f"entry {key_name}")
    except OSError:
        pass
    # data, only when asked and only Clearspace's own folder
    if remove_data and os.path.basename(data_dir.rstrip("\\")).lower() == "clearspace" and os.path.isdir(data_dir):
        import shutil
        shutil.rmtree(data_dir, ignore_errors=True)
        done.append(f"data {data_dir}")
    # own files by name; the running exe is deleted by cmd once this process has exited
    files = [os.path.join(here, f) for f in os.listdir(here) if APP_FILES.match(f)]
    if files:
        quoted = " ".join(f'"{f}"' for f in files)
        subprocess.Popen(f'cmd /c ping -n 4 127.0.0.1 >nul & del /f /q {quoted} & rmdir "{here}"',
                         cwd=os.environ.get("SystemRoot", "C:\\Windows"), creationflags=NO_WINDOW)
        done += files
    if not quiet:
        _box("Clearspace was uninstalled." + ("" if remove_data else f"\n\nIts data was kept in {data_dir}."), 0x40)
    return 0, done
