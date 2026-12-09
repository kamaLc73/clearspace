"""Hibernation file (hiberfil.sys) and page file (pagefile.sys): what they use and their settings.

Reading needs no rights. Changes run as administrator (one UAC prompt):
  hibernation   powercfg /hibernate off | on + /type reduced | full
  page file     the PagingFiles registry value, which Windows' own Virtual Memory dialog writes.
                A page file change takes effect after a restart.
"""
import ctypes
import os
import re
import shutil
import threading
import time
import winreg
from ctypes import wintypes

from clearspace.core import cleaner
from clearspace.core import winapi

POWER = r"SYSTEM\CurrentControlSet\Control\Power"
BOOT = r"SYSTEM\CurrentControlSet\Control\Session Manager\Power"
MEMORY = r"SYSTEM\CurrentControlSet\Control\Session Manager\Memory Management"
SYSDRIVE = os.environ.get("SystemDrive", "C:")
REG_EXE = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "reg.exe")
POWERCFG = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "powercfg.exe")
CMD = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "cmd.exe")
MIN_PAGEFILE_MB = 1024


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


def ram_bytes():
    m = MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(m)
    ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
    return m.ullTotalPhys


def _reg(path, name, default=None):
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path) as k:
            return winreg.QueryValueEx(k, name)[0]
    except OSError:
        return default


def _root_file(drive, name):
    """Size of a hidden system file in a drive root (os.stat can be refused; the directory listing is not)."""
    try:
        for e in os.scandir(drive + "\\"):
            if e.name.lower() == name:
                return e.stat(follow_symlinks=False).st_size
    except OSError:
        pass
    return None


def parse_paging(entries):
    """PagingFiles registry lines -> (mode, [{drive, initial_mb, max_mb}]).
    mode: auto (Windows manages all drives), system (system-managed size), custom, none."""
    if isinstance(entries, str):
        entries = [entries]
    files = []
    for line in entries or []:
        parts = line.strip().split()
        if not parts:
            continue
        drive = parts[0][:2].upper()
        if drive == "?:":
            return "auto", []
        nums = [int(x) for x in parts[1:3] if x.isdigit()]
        initial, maximum = (nums + [0, 0])[:2]
        files.append({"drive": drive, "initial_mb": initial, "max_mb": maximum})
    if not files:
        return "none", []
    return ("system" if all(f["initial_mb"] == 0 and f["max_mb"] == 0 for f in files) else "custom"), files


def status():
    ram = ram_bytes()
    hib_on = bool(_reg(POWER, "HibernateEnabled", 0))
    hib_size = _root_file(SYSDRIVE, "hiberfil.sys") or 0
    ftype = _reg(POWER, "HiberFileType")
    if ftype in (1, 2):
        hib_type = "reduced" if ftype == 1 else "full"
    else:  # not set: Windows picks; a reduced file is about 20% of RAM, a full one about 40%
        hib_type = ("reduced" if hib_size < ram * 0.3 else "full") if hib_size else ""
    mode, files = parse_paging(_reg(MEMORY, "PagingFiles", []))
    current = []
    for d in winapi.list_drives():
        size = _root_file(d["root"][:2], "pagefile.sys")
        if size:
            current.append({"drive": d["root"][:2], "size": size, "free": d["free"]})
    try:
        free = shutil.disk_usage(SYSDRIVE + "\\").free
    except OSError:
        free = 0
    return {
        "ram": ram, "admin": winapi.is_admin(), "system_drive": SYSDRIVE, "system_free": free,
        "hibernation": {"enabled": hib_on, "size": hib_size, "type": hib_type,
                        "fast_startup": bool(_reg(BOOT, "HiberbootEnabled", 0)) and hib_on},
        "pagefile": {"mode": mode, "settings": files, "current": current,
                     "min_mb": MIN_PAGEFILE_MB},
        "job": job.status(),
    }


class Job:
    """One change at a time, run as administrator and waited on."""

    def __init__(self):
        self.state, self.message, self.what = "idle", "", ""
        self.lock = threading.Lock()

    def status(self):
        return {"state": self.state, "message": self.message, "what": self.what}

    def start(self, what, exe, params, describe, log):
        with self.lock:
            if self.state == "running":
                raise RuntimeError("Another change is still running")
            self.state, self.message, self.what = "running", "Waiting for administrator permission", what
        threading.Thread(target=self._run, args=(exe, params, describe, log), daemon=True).start()

    def _run(self, exe, params, describe, log):
        try:
            proc = winapi.start_elevated(exe, params)
            if proc is None:
                err = winapi.last_start_error()
                self.message = "Cancelled: administrator permission was not given." if err == 1223 \
                    else f"Could not start (error {err})."
                return
            self.message = "Applying"
            code = None
            for _ in range(240):
                code = proc.poll(500)
                if code is not None:
                    break
            if code is None:
                self.message = "Still running after 2 minutes; check again later."
            elif code == 0:
                self.message = describe
                cleaner.log_action("system_setting", name=describe, **log)
            else:
                self.message = f"Windows refused the change (exit code {code})."
        finally:
            self.state = "done"


job = Job()


def set_hibernation(mode):
    """mode: off | reduced | full."""
    if mode == "off":
        params = f'/c ""{POWERCFG}" /hibernate off"'
        text = "Hibernation turned off. hiberfil.sys was removed; Fast Startup and Hibernate are no longer available."
    elif mode in ("reduced", "full"):
        params = f'/c ""{POWERCFG}" /hibernate on && "{POWERCFG}" /hibernate /type {mode}"'
        text = ("Hibernation file set to reduced: enough for Fast Startup; Hibernate is not available."
                if mode == "reduced" else "Hibernation turned on with a full file: Hibernate is available, "
                "and Fast Startup can be used if it is turned on.")
    else:
        raise ValueError("Unknown hibernation mode")
    job.start("hibernation", CMD, params, text, {"setting": "hibernation", "value": mode})


def paging_value(mode, initial_mb=0, max_mb=0):
    """The PagingFiles value for a mode (always on the system drive)."""
    if mode == "auto":
        return r"?:\pagefile.sys"
    if mode == "custom":
        initial_mb, max_mb = int(initial_mb), int(max_mb)
        if initial_mb < MIN_PAGEFILE_MB:
            raise ValueError(f"The initial size must be at least {MIN_PAGEFILE_MB} MB")
        if max_mb < initial_mb:
            raise ValueError("The maximum size must be at least the initial size")
        free = shutil.disk_usage(SYSDRIVE + "\\").free
        current = _root_file(SYSDRIVE, "pagefile.sys") or 0
        if max_mb * 1024 * 1024 > free + current:
            raise ValueError("The maximum size is larger than the free space on the system drive")
        return rf"{SYSDRIVE}\pagefile.sys {initial_mb} {max_mb}"
    raise ValueError("Unknown page file mode")


def set_pagefile(mode, initial_mb=0, max_mb=0, key=MEMORY, root="HKLM"):
    value = paging_value(mode, initial_mb, max_mb)
    if not re.fullmatch(r"(\?|[A-Z]):\\pagefile\.sys( \d+ \d+)?", value):
        raise ValueError("Bad page file value")
    params = f'add "{root}\\{key}" /v PagingFiles /t REG_MULTI_SZ /d "{value}" /f'
    text = ("Page file set to Windows-managed size." if mode == "auto"
            else f"Page file on {SYSDRIVE} set to {int(initial_mb):,} to {int(max_mb):,} MB.") + " Restart to apply."
    job.start("pagefile", REG_EXE, params, text, {"setting": "pagefile", "value": value})
    return params
