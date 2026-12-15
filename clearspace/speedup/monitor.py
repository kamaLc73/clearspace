"""Performance monitor: a small bar that stays on top and shows memory, processor, disk and network use.

    Clearspace.exe --monitor        (from source: python app.py --monitor)

It runs as its own process, so it stays when the Clearspace window is closed. One runs at a time: a
second start exits at once. Clearspace closes it through a named event; it can start with Windows
through a value in the user's Run key.

The numbers come from the same Windows performance counters Task Manager uses. Details (the arrow)
lists the programs using the most memory and processor, and can end one after asking.
"""
import ctypes
import json
import os
import subprocess
import sys
import threading
import time
import winreg
from ctypes import wintypes

from clearspace.core import cleaner
from clearspace.core import icons
from clearspace.core import winapi
from clearspace.speedup import fans

MUTEX = "Local\\ClearspaceMonitor"
QUIT_EVENT = "Local\\ClearspaceMonitorQuit"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "Clearspace monitor"
SETTINGS = os.path.join(cleaner.DATA_DIR, "monitor.json")
ERRORS = os.path.join(cleaner.DATA_DIR, "logs", "monitor-errors.txt")
NO_WINDOW = 0x08000000
WINDIR = os.environ.get("SystemRoot", r"C:\Windows")

_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
_k32.CreateMutexW.restype = wintypes.HANDLE
_k32.OpenMutexW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_k32.OpenMutexW.restype = wintypes.HANDLE
_k32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
_k32.CreateEventW.restype = wintypes.HANDLE
_k32.OpenEventW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
_k32.OpenEventW.restype = wintypes.HANDLE
_k32.SetEvent.argtypes = [wintypes.HANDLE]
_k32.ResetEvent.argtypes = [wintypes.HANDLE]
_k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_k32.WaitForSingleObject.restype = wintypes.DWORD
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
_k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                            ctypes.POINTER(wintypes.DWORD)]

# The mutex and the quit event can be opened by any process of this user, administrator or not: a
# monitor started by Clearspace running as administrator can still be closed by a standard process
# (the installer, or Clearspace as a standard user). Everyone may use them; integrity label Low.
class _SA(ctypes.Structure):
    _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", wintypes.BOOL)]


def _open_to_all():
    sd = ctypes.c_void_p()
    adv = ctypes.WinDLL("advapi32")
    adv.ConvertStringSecurityDescriptorToSecurityDescriptorW.argtypes = [
        wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p]
    if not adv.ConvertStringSecurityDescriptorToSecurityDescriptorW("D:(A;;GA;;;WD)S:(ML;;NW;;;LW)", 1,
                                                                    ctypes.byref(sd), None):
        return None
    sa = _SA(ctypes.sizeof(_SA), sd, False)
    return sa

# ================================================================== control (used by Clearspace)


def running():
    h = _k32.OpenMutexW(0x00100000, False, MUTEX)  # SYNCHRONIZE
    if h:
        _k32.CloseHandle(h)
        return True
    return ctypes.get_last_error() == 5  # access denied: it exists, made by a monitor running as administrator


def command():
    """The command line that starts the monitor from this copy of Clearspace."""
    if cleaner.FROZEN:
        return [sys.executable, "--monitor"]
    pyw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")
    return [pyw if os.path.isfile(pyw) else sys.executable, os.path.join(cleaner.ROOT, "app.py"), "--monitor"]


def launch(cmd):
    # A one-file Clearspace.exe started by another one would otherwise share its unpacked files,
    # which are deleted when that one exits.
    env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1")
    subprocess.Popen(cmd, env=env, cwd=WINDIR, creationflags=NO_WINDOW, close_fds=True,
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def start(cmd=None):
    """Start the monitor unless it runs. Returns True once it runs."""
    if running():
        return True
    launch(cmd or command())
    for _ in range(100):  # the one-file .exe unpacks itself first
        if running():
            return True
        time.sleep(0.1)
    return False


def stop():
    """Ask the monitor to close. Returns True once it has, False if it can't be asked (it runs as
    administrator and we don't)."""
    h = _k32.OpenEventW(0x0002, False, QUIT_EVENT)  # EVENT_MODIFY_STATE
    if not h:
        return not running()
    _k32.SetEvent(h)
    _k32.CloseHandle(h)
    for _ in range(40):
        if not running():
            return True
        time.sleep(0.1)
    return False


def _run_value():
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return str(winreg.QueryValueEx(k, RUN_VALUE)[0])
    except OSError:
        return ""


def autostart():
    """True if the monitor starts with Windows (the Run value exists and isn't turned off in Task Manager)."""
    from clearspace.speedup import startup
    return bool(_run_value()) and startup._approval(winreg.HKEY_CURRENT_USER, "Run", RUN_VALUE)[0]


def set_autostart(on):
    from clearspace.speedup import startup
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        if on:
            winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_SZ,
                              " ".join(a if a.startswith("--") else f'"{a}"' for a in command()))
        else:
            try:
                winreg.DeleteValue(k, RUN_VALUE)
            except FileNotFoundError:
                pass
    if on and not startup._approval(winreg.HKEY_CURRENT_USER, "Run", RUN_VALUE)[0]:
        # turned off earlier in Task Manager or Clearspace's Startup view: turn it back on
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{startup.APPROVED}\\Run", 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, RUN_VALUE, 0, winreg.REG_BINARY, startup._approval_bytes(True))
    cleaner.log_action("monitor_autostart", name="Performance monitor", on=bool(on))


def remove_autostart(exe):
    """For uninstall: remove the Run value if it starts this exe. Returns True if removed."""
    if os.path.normcase(os.path.abspath(exe)) not in os.path.normcase(_run_value()):
        return False
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
        winreg.DeleteValue(k, RUN_VALUE)
    return True


def status():
    return {"running": running(), "autostart": autostart()}

# ================================================================== measuring


class _MEM(ctypes.Structure):
    _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]


class _VAL(ctypes.Structure):
    _fields_ = [("CStatus", wintypes.DWORD), ("value", ctypes.c_double)]


class _ITEM(ctypes.Structure):
    _fields_ = [("name", wintypes.LPWSTR), ("val", _VAL)]


PDH_DOUBLE, PDH_NOCAP100, PDH_MORE_DATA = 0x200, 0x8000, 0x800007D2
# Network interfaces that repeat traffic already counted on the real adapter (VPN, virtual switches)
NOT_A_NIC = ("isatap", "teredo", "6to4", "loopback", "pseudo", "miniport", "vpn", "tap adapter", "tap-",
             "virtual", "hyper-v", "vethernet", "wireguard", "tunnel")


class Metrics:
    """Whole-PC use, from Windows' performance counters (the numbers Task Manager shows)."""

    def __init__(self):
        self.pdh = ctypes.WinDLL("pdh")
        self.pdh.PdhOpenQueryW.argtypes = [wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(wintypes.HANDLE)]
        self.pdh.PdhAddEnglishCounterW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, ctypes.c_size_t,
                                                   ctypes.POINTER(wintypes.HANDLE)]
        self.pdh.PdhCollectQueryData.argtypes = [wintypes.HANDLE]
        self.pdh.PdhGetFormattedCounterValue.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p,
                                                         ctypes.POINTER(_VAL)]
        self.pdh.PdhGetFormattedCounterArrayW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                          ctypes.POINTER(wintypes.DWORD),
                                                          ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p]
        for f in ("PdhOpenQueryW", "PdhAddEnglishCounterW", "PdhCollectQueryData",
                  "PdhGetFormattedCounterValue", "PdhGetFormattedCounterArrayW"):
            getattr(self.pdh, f).restype = ctypes.c_long
        self.q = wintypes.HANDLE()
        if self.pdh.PdhOpenQueryW(None, 0, ctypes.byref(self.q)):
            self.q = None
        # "% Processor Utility" is what Task Manager shows; older Windows only has "% Processor Time"
        self.cpu = (self._add(r"\Processor Information(_Total)\% Processor Utility")
                    or self._add(r"\Processor(_Total)\% Processor Time"))
        self.idle = self._add(r"\PhysicalDisk(_Total)\% Idle Time")
        self.read = self._add(r"\PhysicalDisk(_Total)\Disk Read Bytes/sec")
        self.write = self._add(r"\PhysicalDisk(_Total)\Disk Write Bytes/sec")
        self.down = self._add(r"\Network Interface(*)\Bytes Received/sec")
        self.up = self._add(r"\Network Interface(*)\Bytes Sent/sec")
        # the PC's thermal zone (the processor area), in tenths of a kelvin; no administrator rights needed
        self.heat = self._add(r"\Thermal Zone Information(*)\High Precision Temperature")
        if self.q:
            self.pdh.PdhCollectQueryData(self.q)  # rates need two samples: the first one is taken now

    def _add(self, path):
        if not self.q:
            return None
        h = wintypes.HANDLE()
        return h if self.pdh.PdhAddEnglishCounterW(self.q, path, 0, ctypes.byref(h)) == 0 else None

    def _value(self, h):
        if not h:
            return None
        v = _VAL()
        if self.pdh.PdhGetFormattedCounterValue(h, PDH_DOUBLE | PDH_NOCAP100, None, ctypes.byref(v)) or v.CStatus > 1:
            return None
        return v.value

    def _nic_total(self, h):
        if not h:
            return None
        size, count = wintypes.DWORD(0), wintypes.DWORD(0)
        r = self.pdh.PdhGetFormattedCounterArrayW(h, PDH_DOUBLE, ctypes.byref(size), ctypes.byref(count), None)
        if (r & 0xFFFFFFFF) != PDH_MORE_DATA or not size.value:
            return 0.0 if r == 0 else None  # no network interface at all
        buf = (ctypes.c_byte * size.value)()
        if self.pdh.PdhGetFormattedCounterArrayW(h, PDH_DOUBLE, ctypes.byref(size), ctypes.byref(count), buf):
            return None
        items = ctypes.cast(buf, ctypes.POINTER(_ITEM))
        total = 0.0
        for i in range(count.value):
            name = (items[i].name or "").lower()
            if items[i].val.CStatus <= 1 and not any(w in name for w in NOT_A_NIC):
                total += items[i].val.value
        return total

    def _hottest(self, h):
        """The hottest thermal zone in degrees Celsius, or None if Windows has no sensor."""
        if not h:
            return None
        size, count = wintypes.DWORD(0), wintypes.DWORD(0)
        r = self.pdh.PdhGetFormattedCounterArrayW(h, PDH_DOUBLE, ctypes.byref(size), ctypes.byref(count), None)
        if (r & 0xFFFFFFFF) != PDH_MORE_DATA or not size.value:
            return None
        buf = (ctypes.c_byte * size.value)()
        if self.pdh.PdhGetFormattedCounterArrayW(h, PDH_DOUBLE, ctypes.byref(size), ctypes.byref(count), buf):
            return None
        items = ctypes.cast(buf, ctypes.POINTER(_ITEM))
        temps = [items[i].val.value / 10 - 273.15 for i in range(count.value) if items[i].val.CStatus <= 1]
        temps = [t for t in temps if 1 < t < 150]  # a zone with no real sensor reports 0 K or nonsense
        return max(temps) if temps else None

    def sample(self):
        if self.q:
            self.pdh.PdhCollectQueryData(self.q)
        mem = _MEM()
        mem.dwLength = ctypes.sizeof(mem)
        _k32.GlobalMemoryStatusEx(ctypes.byref(mem))
        clamp = lambda v: None if v is None else max(0.0, min(100.0, v))  # noqa: E731
        idle = self._value(self.idle)
        return {
            "ram": float(mem.dwMemoryLoad), "ram_used": mem.ullTotalPhys - mem.ullAvailPhys,
            "ram_total": mem.ullTotalPhys,
            "cpu": clamp(self._value(self.cpu)), "disk": None if idle is None else clamp(100 - idle),
            "read": self._value(self.read), "write": self._value(self.write),
            "down": self._nic_total(self.down), "up": self._nic_total(self.up),
            "temp": self._hottest(self.heat),
        }


class GpuHeat:
    """The NVIDIA graphics card's temperature, from the driver's own library (nvml.dll)."""

    def __init__(self):
        self.dev, self.lib, self.tried = None, None, False

    def _open(self):
        self.tried = True
        for path in (os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "nvml.dll"),
                     os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"),
                                  "NVIDIA Corporation", "NVSMI", "nvml.dll")):
            if not os.path.isfile(path):
                continue
            try:
                lib = ctypes.CDLL(path)
                if lib.nvmlInit_v2() != 0:
                    continue
                dev = ctypes.c_void_p()
                if lib.nvmlDeviceGetHandleByIndex_v2(0, ctypes.byref(dev)) == 0:
                    self.lib, self.dev = lib, dev
                    return
            except OSError:
                continue

    def read(self):
        if not self.tried:
            self._open()
        if not self.dev:
            return None
        t = ctypes.c_uint()
        return t.value if self.lib.nvmlDeviceGetTemperature(self.dev, 0, ctypes.byref(t)) == 0 else None


def _under_windows(path):
    w = os.path.normcase(WINDIR).rstrip("\\") + "\\"
    return os.path.normcase(path).startswith(w)


class Programs:
    """Running programs grouped by program file (like Task Manager's list), with memory and processor use."""

    def __init__(self):
        self.last, self.last_t, self.names = {}, 0.0, {}
        self.cpus = os.cpu_count() or 1
        self.own = {os.path.normcase(sys.executable)}

    def name(self, path):
        if path not in self.names:
            desc = ""
            try:
                desc = winapi.file_info(path).get("description", "")
            except OSError:
                pass
            base = os.path.splitext(os.path.basename(path))[0]
            self.names[path] = desc if desc and len(desc) <= 40 else base
        return self.names[path]

    def sample(self):
        now, procs = time.monotonic(), winapi.processes()
        dt = now - self.last_t if self.last_t else 0
        groups = {}
        for p in procs:
            g = groups.setdefault(os.path.normcase(p["path"]),
                                  {"path": p["path"], "mem": 0, "cpu": 0.0, "pids": []})
            g["mem"] += p["mem"]
            g["pids"].append(p["pid"])
            prev = self.last.get(p["pid"])
            if dt and prev and prev[0] == p["created"]:  # same process: process ids are reused
                g["cpu"] += max(0.0, p["cpu"] - prev[1])
        self.last = {p["pid"]: (p["created"], p["cpu"]) for p in procs}
        self.last_t = now
        for key, g in groups.items():
            g["cpu"] = min(100.0, g["cpu"] / (dt * self.cpus) * 100) if dt else None  # None: first sample
            g["name"] = self.name(g["path"])
            g["protected"] = (_under_windows(g["path"]) or key in self.own
                              or os.getpid() in g["pids"] or os.getppid() in g["pids"])
        return list(groups.values())


def end_program(path, pids):
    """End every process of one program. Returns (ended, refused)."""
    ended = refused = 0
    want = os.path.normcase(path)
    for pid in pids:
        if pid in (0, 4, os.getpid(), os.getppid()):
            continue
        h = _k32.OpenProcess(0x0001 | 0x1000, False, pid)  # PROCESS_TERMINATE | QUERY_LIMITED_INFORMATION
        if not h:
            refused += 1
            continue
        try:
            buf, n = ctypes.create_unicode_buffer(1024), wintypes.DWORD(1024)
            same = (_k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n))
                    and os.path.normcase(buf.value) == want)  # the id may belong to another process by now
            if same and _k32.TerminateProcess(h, 1):
                ended += 1
            elif same:
                refused += 1
        finally:
            _k32.CloseHandle(h)
    return ended, refused


_psapi = ctypes.WinDLL("psapi")
_psapi.EmptyWorkingSet.argtypes = [wintypes.HANDLE]


def _available():
    mem = _MEM()
    mem.dwLength = ctypes.sizeof(mem)
    _k32.GlobalMemoryStatusEx(ctypes.byref(mem))
    return mem.ullAvailPhys


def free_memory():
    """Free up RAM: empty the working sets of the programs we may (the memory each holds right now), so
    Windows can give it to others; a program takes back what it needs when it next uses it. Windows'
    file cache is left alone. The program in front (a game, say) is skipped so it doesn't stutter.
    Returns (bytes of memory that became available, programs trimmed)."""
    before = _available()
    front = wintypes.DWORD()
    _u32.GetWindowThreadProcessId(_u32.GetForegroundWindow(), ctypes.byref(front))
    skip = {0, 4, os.getpid(), front.value}
    trimmed = 0
    for proc in winapi.processes():
        if proc["pid"] in skip:
            continue
        h = _k32.OpenProcess(0x0100 | 0x1000, False, proc["pid"])  # PROCESS_SET_QUOTA | QUERY_LIMITED_INFORMATION
        if not h:
            continue
        try:
            trimmed += bool(_psapi.EmptyWorkingSet(h))
        finally:
            _k32.CloseHandle(h)
    time.sleep(1)  # Windows moves the pages to its free lists in the background
    return max(0, _available() - before), trimmed


def log_error():
    """Keep what went wrong: the monitor has no console to show it."""
    import traceback
    try:
        os.makedirs(os.path.dirname(ERRORS), exist_ok=True)
        mode = "w" if os.path.isfile(ERRORS) and os.path.getsize(ERRORS) > 200_000 else "a"
        with open(ERRORS, mode, encoding="utf-8") as f:
            f.write(time.strftime("%Y-%m-%d %H:%M:%S ") + traceback.format_exc() + "\n")
    except OSError:
        pass


def size(n):
    if n is None:
        return "–"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if n < 1024 or unit == "TB":
            return f"{n:.0f} {unit}" if unit == "B" or n >= 100 else f"{n:.1f} {unit}"
        n /= 1024
    return ""


def speed(n):
    return "–" if n is None else size(n) + "/s"


def pct(v):
    return "–" if v is None else f"{v:.0f}%"

# ================================================================== window


BG, LINE, TEXT, MUTED = "#202020", "#3b3b3b", "#e4e4e4", "#9a9a9a"
ACCENT, WARN, BAD, HOVER = "#3d8ee0", "#d6a536", "#e0605a", "#2e2e2e"
CHIP, CHIP_ON = "#2b2b2b", "#24405e"  # the Max fan button, off and on
SEE_THROUGH = 0.82  # window opacity when the mouse is not over the bar
TOP = 5  # programs listed in Details


def level(v):
    return TEXT if v is None or v < 80 else WARN if v < 90 else BAD


class _RECT(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class _MONINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT), ("rcWork", _RECT), ("dwFlags", wintypes.DWORD)]


_u32 = ctypes.WinDLL("user32")
_u32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
_u32.MonitorFromPoint.restype = wintypes.HANDLE
_u32.GetMonitorInfoW.argtypes = [wintypes.HANDLE, ctypes.POINTER(_MONINFO)]
_u32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
_u32.GetAncestor.restype = wintypes.HWND
_u32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
_u32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
_u32.SetForegroundWindow.argtypes = [wintypes.HWND]
_u32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
_u32.FindWindowW.restype = wintypes.HWND
_u32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
_u32.SetWindowLongPtrW.restype = ctypes.c_void_p
_u32.GetForegroundWindow.restype = wintypes.HWND
_u32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
_u32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                              ctypes.c_int, wintypes.UINT]


def work_area(x, y, nearest=True):
    """The usable part (without the taskbar) of the screen that holds the point, or None if no screen does."""
    mon = _u32.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2 if nearest else 0)
    if not mon:
        return None
    info = _MONINFO()
    info.cbSize = ctypes.sizeof(info)
    if not _u32.GetMonitorInfoW(mon, ctypes.byref(info)):
        return None
    r = info.rcWork
    return r.left, r.top, r.right, r.bottom


def open_clearspace():
    if cleaner.FROZEN:
        launch([sys.executable])
    else:
        launch([sys.executable.replace("pythonw.exe", "python.exe"), os.path.join(cleaner.ROOT, "app.py"), "--window"])


class Bar:
    def __init__(self, quit_event):
        import tkinter as tk
        import tkinter.font as tkfont
        self.tk = tk
        self.quit_event = quit_event
        self.metrics, self.programs, self.gpu_heat = Metrics(), Programs(), GpuHeat()
        self.gpu_temp = None
        self.ticks, self.drag, self.moved_back, self.last = 0, None, None, None
        self.freeing, self.tip_after, self.tip_kind = False, None, None
        self.settings = self._load()

        root = self.root = tk.Tk()
        root.report_callback_exception = lambda *a: log_error()
        root.withdraw()
        root.title("Clearspace monitor")
        root.overrideredirect(True)
        root.configure(bg=BG)
        self.s = root.winfo_fpixels("1i") / 96  # screen scale (125 %, 150 %...)
        fams = set(tkfont.families())
        semibold = "Segoe UI Semibold" if "Segoe UI Semibold" in fams else "Segoe UI"
        icons = next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in fams), None)
        self.f_label = tkfont.Font(family="Segoe UI", size=6)
        self.f_value = tkfont.Font(family=semibold, size=9)
        self.f_text = tkfont.Font(family="Segoe UI", size=8)
        self.f_head = tkfont.Font(family=semibold, size=7)
        self.f_icon = tkfont.Font(family=icons or "Segoe UI", size=8 if icons else 8)
        self.glyphs = ("\ue70d", "\ue70e") if icons else ("\u25be", "\u25b4")  # arrow down, up
        self.f_close = tkfont.Font(family=icons or "Segoe UI", size=7 if icons else 8)
        self.f_boost = tkfont.Font(family=icons or semibold, size=11 if icons else 6)
        self.boost_glyph = "\ue945" if icons else "RAM"  # a lightning bolt
        self.x_glyph = "\ue711" if icons else "\u2715"
        p = self.px

        bar = self.bar = tk.Frame(root, bg=BG)
        bar.pack(fill="x")
        self.boost = tk.Canvas(bar, width=p(16), height=p(16), bg=BG, highlightthickness=0, cursor="hand2")
        self.boost.grid(row=0, column=0, padx=(p(5), p(3)), pady=p(3))
        self.boost.bind("<Enter>", lambda e: self._boost_hover(True), add="+")
        self.boost.bind("<Leave>", lambda e: self._boost_hover(False), add="+")
        self.values, self.meters = {}, {}
        col = 1
        parts = ((("ram", "RAM", 4), ("cpu", "CPU", 4), ("disk", "DISK", 4), ("temp", "CPU TEMP", 4))
                 + ((("gpu", "GPU TEMP", 4),) if self.gpu_heat.read() is not None else ())
                 + (("net", "NET", 9),))
        for key, label, width in parts:
            if col > 1:  # a thin line between the parts
                tk.Frame(bar, bg=LINE, width=1).grid(row=0, column=2 * col - 2, sticky="ns", pady=p(6))
            cell = tk.Frame(bar, bg=BG)
            cell.grid(row=0, column=2 * col - 1, padx=(p(4) if col == 1 else p(6), p(6)), pady=p(2), sticky="w")
            tk.Label(cell, text=label, font=self.f_label, fg=MUTED, bg=BG, anchor="w", bd=0, pady=0).pack(fill="x")
            v = tk.Label(cell, text="–", font=self.f_value, fg=TEXT, bg=BG, anchor="w", width=width, pady=0, bd=0)
            v.pack(fill="x")
            # a thin usage meter under each percentage (none for the network: it has no 100 %)
            m = tk.Canvas(cell, height=p(2), width=1, bg=LINE if key != "net" else BG, highlightthickness=0)
            m.pack(fill="x", pady=(p(1), 0))
            self.values[key] = v
            if key != "net":
                self.meters[key] = (m, m.create_rectangle(0, 0, 0, p(2), fill=ACCENT, outline=""))
            col += 1
        # the show-details arrow sits in a small round button
        d = p(20)
        self.arrow = tk.Canvas(bar, width=d, height=d, bg=BG, highlightthickness=0, cursor="hand2")
        self.arrow.grid(row=0, column=2 * col + 1, padx=(p(3), p(6)))
        self.discs = {False: self._disc_image(d, "#333333"), True: self._disc_image(d, "#424242")}
        self.arrow_disc = self.arrow.create_image(d / 2, d / 2, image=self.discs[False])
        self.arrow_icon = self.arrow.create_text(d / 2, d / 2 + p(0.5), text=self.glyphs[0], font=self.f_icon, fill=MUTED)
        self.arrow.bind("<Enter>", lambda e: self._arrow_hover(True), add="+")
        self.arrow.bind("<Leave>", lambda e: self._arrow_hover(False), add="+")

        self.details = tk.Frame(root, bg=BG)
        self._build_details()

        self.menu = tk.Menu(root, tearoff=False, bg="#272727", fg=TEXT, activebackground="#24405e",
                            activeforeground=TEXT, selectcolor=TEXT, disabledforeground=MUTED, font=self.f_text)
        self.menu.add_command(label="Free up RAM", command=self.free_ram)
        self.menu.add_command(label="Open Clearspace", command=open_clearspace)
        self.menu.add_command(label="Show details", command=self.toggle)
        self.menu.add_separator()
        self.on_top = tk.BooleanVar(value=bool(self.settings.get("on_top")))
        self.menu.add_checkbutton(label="Keep on top of windows", variable=self.on_top, command=self._set_layer)
        self.see_through = tk.BooleanVar(value=self.settings.get("see_through", True))
        self.menu.add_checkbutton(label="See-through background", variable=self.see_through,
                                  command=self._set_see_through)
        self.auto = tk.BooleanVar(value=False)
        self.menu.add_checkbutton(label="Start with Windows", variable=self.auto, command=self._set_auto)
        self.menu.add_separator()
        self.menu.add_command(label="Close the monitor", command=self.close)

        # the button fills the bar's height, with a small margin; the bar keeps its height
        bar.update_idletasks()
        margin = p(3)
        self.boost.grid_configure(pady=margin)
        self._draw_boost(bar.winfo_reqheight() - 2 * margin)
        self._bind_tree(bar)
        root.update_idletasks()
        self._style_window()
        # A fixed size, with and without details: changing numbers and names never resize or move it.
        root.update_idletasks()
        self.w, self.h_bar = root.winfo_reqwidth(), root.winfo_reqheight()
        self.details.pack(fill="x")
        root.update_idletasks()
        self.w, self.h_full = max(self.w, root.winfo_reqwidth()), root.winfo_reqheight()
        self.details.pack_forget()
        self._build_tip()
        x, y = self._start_position()
        root.geometry(f"{self.w}x{self.h_bar}+{x}+{y}")
        root.deiconify()
        if self.settings.get("details"):
            self.toggle()
        self.alpha = None
        self._watch_pointer()
        self.tick()

    def _watch_pointer(self):
        """See-through, except while the mouse is over the bar (then solid, easy to read)."""
        try:
            x, y = self.root.winfo_pointerxy()
            rx, ry = self.root.winfo_rootx(), self.root.winfo_rooty()
            inside = rx <= x < rx + self.root.winfo_width() and ry <= y < ry + self.root.winfo_height()
            alpha = 1.0 if inside or not self.see_through.get() else SEE_THROUGH
            if alpha != self.alpha:
                self.root.attributes("-alpha", alpha)
                self.alpha = alpha
        except self.tk.TclError:
            return
        self.root.after(120, self._watch_pointer)

    def _set_see_through(self):
        self.settings["see_through"] = self.see_through.get()
        self._save()

    def px(self, n):
        return max(1, round(n * self.s))

    # ---------------------------------------------------------------- building

    def _build_details(self):
        tk, p, d = self.tk, self.px, self.details
        tk.Frame(d, bg=LINE, height=1).pack(fill="x")
        body = tk.Frame(d, bg=BG)
        body.pack(fill="x", padx=p(10), pady=(p(4), p(8)))
        body.columnconfigure(0, weight=1)
        self.rows, row = {}, 0
        for key, title in (("mem", "MEMORY"), ("cpu", "PROCESSOR")):
            tk.Label(body, text=title, font=self.f_head, fg=MUTED, bg=BG, anchor="w").grid(
                row=row, column=0, sticky="w", pady=(p(5), p(1)))
            total = tk.Label(body, text="", font=self.f_text, fg=MUTED, bg=BG, anchor="e", width=18)
            total.grid(row=row, column=1, columnspan=2, sticky="e", pady=(p(5), p(1)))
            row += 1
            items = []
            for _ in range(TOP):
                name = tk.Label(body, text="", font=self.f_text, fg=TEXT, bg=BG, anchor="w", width=1,
                                compound="left", image=self._icon(None), padx=0)
                name.grid(row=row, column=0, sticky="we")
                val = tk.Label(body, text="", font=self.f_text, fg=TEXT, bg=BG, anchor="e", width=7)
                val.grid(row=row, column=1, sticky="e")
                end = tk.Label(body, text="", font=self.f_close, fg=MUTED, bg=BG, padx=p(6), cursor="hand2", width=2)
                end.grid(row=row, column=2, sticky="e")
                item = {"name": name, "val": val, "end": end, "prog": None, "over": False}
                end.bind("<Button-1>", lambda e, it=item: self.end(it))
                self._hover(end, MUTED, BAD)
                for w in (name, val, end):  # the x shows only on the row under the mouse
                    w.bind("<Enter>", lambda e, it=item: self._row_hover(it, True), add="+")
                    w.bind("<Leave>", lambda e, it=item: self._row_hover(it, False), add="+")
                items.append(item)
                row += 1
            self.rows[key] = (total, items)
        self.io = {}
        for key, title in (("disk", "DISK"), ("net", "NETWORK"), ("temp", "TEMPERATURE")):
            line = tk.Frame(body, bg=BG)
            line.grid(row=row, column=0, columnspan=3, sticky="we", pady=(p(6), 0))
            tk.Label(line, text=title, font=self.f_head, fg=MUTED, bg=BG, anchor="w").pack(side="left")
            pair = []
            for _ in range(2):
                v = tk.Label(line, text="", font=self.f_text, fg=TEXT, bg=BG, anchor="e", width=15)
                v.pack(side="right")
                pair.insert(0, v)
            self.io[key] = pair
            row += 1
        # FANS, on HP OMEN / Victus: the speeds and the BIOS Max fan switch
        self.max_fan = None
        self.fan_job = None
        if fans.hp_gaming():
            line = tk.Frame(body, bg=BG)
            line.grid(row=row, column=0, columnspan=3, sticky="we", pady=(p(6), 0))
            tk.Label(line, text="FANS", font=self.f_head, fg=MUTED, bg=BG, anchor="w").pack(side="left")
            self.max_fan = tk.Label(line, text="Max fan", font=self.f_text, fg=MUTED, bg=CHIP, padx=p(7),
                                    pady=p(2), cursor="hand2")
            self.max_fan.pack(side="right")
            self.max_fan.bind("<Button-1>", lambda e: self._toggle_max_fan())
            self.fan_rpm = tk.Label(line, text="", font=self.f_text, fg=TEXT, bg=BG, anchor="e")
            self.fan_rpm.pack(side="right", padx=(0, p(10)))
            self.fan_rpm.bind("<Button-1>", lambda e: self._watch_fans())
            self.fan_watch_asked = time.time()  # the fan task answers within seconds of the monitor starting
            self._show_max_fan(fans.last())
            row += 1
        links = tk.Frame(body, bg=BG)
        links.grid(row=row, column=0, columnspan=3, sticky="we", pady=(p(8), 0))
        for text, fn, side in (("Open Clearspace", open_clearspace, "left"),
                               ("Task Manager", lambda: winapi.run_normal("taskmgr.exe"), "right")):
            link = tk.Label(links, text=text, font=self.f_text, fg=ACCENT, bg=BG, cursor="hand2")
            link.pack(side=side)
            link.bind("<Button-1>", lambda e, f=fn: f())
            self._hover(link, ACCENT, TEXT)

    def _draw_boost(self, n):
        """A lightning bolt in the accent colour, n pixels square: an outline, filled in under the mouse."""
        c = self.boost
        c.configure(width=n, height=n)
        self.bolts = None
        if self.boost_glyph != "RAM":
            try:
                self.bolts = {"normal": self._bolt_image(n, ACCENT, False), "hover": self._bolt_image(n, ACCENT, True),
                              "busy": self._bolt_image(n, MUTED, False)}
            except Exception:  # GDI could not draw it: the font's own outline, without the fill
                self.bolts = None
        if self.bolts:
            self.boost_icon = c.create_image(n / 2, n / 2, image=self.bolts["normal"])
        else:
            self.boost_icon = c.create_text(n / 2, n / 2, text=self.boost_glyph, font=self.f_boost, fill=ACCENT)

    def _bolt(self, state):
        """Show the bolt as normal, hover (filled in) or busy (dimmed)."""
        if self.bolts:
            self.boost.itemconfigure(self.boost_icon, image=self.bolts[state])
        else:
            self.boost.itemconfigure(self.boost_icon,
                                     fill={"normal": ACCENT, "hover": "#6aaef0", "busy": MUTED}[state])

    def _bolt_image(self, n, colour, filled):
        """The icon font's bolt, drawn by GDI four times larger and scaled down for smooth edges. Filled:
        everything inside the outline is coloured too (what can't be reached from the edge of the picture)."""
        g = ctypes.WinDLL("gdi32")
        vp = ctypes.c_void_p
        for name, res, args in (("CreateCompatibleDC", vp, [vp]), ("CreateDIBSection", vp, [vp, vp, ctypes.c_uint, vp, vp, ctypes.c_uint]),
                                ("CreateFontW", vp, [ctypes.c_int] * 5 + [ctypes.c_uint] * 8 + [ctypes.c_wchar_p]),
                                ("SelectObject", vp, [vp, vp]), ("DeleteObject", ctypes.c_int, [vp]),
                                ("DeleteDC", ctypes.c_int, [vp]), ("SetBkMode", ctypes.c_int, [vp, ctypes.c_int]),
                                ("SetTextColor", ctypes.c_uint, [vp, ctypes.c_uint]),
                                ("TextOutW", ctypes.c_int, [vp, ctypes.c_int, ctypes.c_int, ctypes.c_wchar_p, ctypes.c_int])):
            getattr(g, name).restype, getattr(g, name).argtypes = res, args
        ss = 4
        size = self.f_boost.actual("size")
        em = round((-size if size < 0 else size * self.root.winfo_fpixels("1p")) * ss)
        m = em * 2
        header = (ctypes.c_uint32 * 10)(40, m, (-m) & 0xFFFFFFFF, 1 | (32 << 16), 0, 0, 0, 0, 0, 0)
        bits = vp()
        dc = g.CreateCompatibleDC(None)
        bmp = g.CreateDIBSection(dc, ctypes.byref(header), 0, ctypes.byref(bits), None, 0)
        font = g.CreateFontW(-em, 0, 0, 0, 400, 0, 0, 0, 1, 0, 0, 3, 0, self.f_boost.actual("family"))
        try:
            g.SelectObject(dc, bmp)
            g.SelectObject(dc, font)
            g.SetBkMode(dc, 1)
            g.SetTextColor(dc, 0xFFFFFF)
            g.TextOutW(dc, em // 2, em // 2, self.boost_glyph, 1)
            raw = ctypes.string_at(bits, m * m * 4)
        finally:
            g.DeleteObject(font)
            g.DeleteObject(bmp)
            g.DeleteDC(dc)
        ink = bytearray(1 if raw[i * 4 + 1] > 127 else 0 for i in range(m * m))
        if filled:  # mark the outside, from the edges; everything else is the bolt
            outside, todo = bytearray(m * m), [i for i in range(m)] + [i * m for i in range(m)]
            while todo:
                i = todo.pop()
                if outside[i] or ink[i]:
                    continue
                outside[i] = 1
                x, y = i % m, i // m
                if x > 0: todo.append(i - 1)
                if x < m - 1: todo.append(i + 1)
                if y > 0: todo.append(i - m)
                if y < m - 1: todo.append(i + m)
            ink = bytearray(0 if o else 1 for o in outside)
        xs = [i % m for i in range(m * m) if ink[i]]
        ys = [i // m for i in range(m * m) if ink[i]]
        if not xs:
            raise ValueError("no bolt drawn")
        cx, cy = (min(xs) + max(xs) + 1) / 2, (min(ys) + max(ys) + 1) / 2
        ox, oy = round(cx - n * ss / 2), round(cy - n * ss / 2)
        fg = tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))
        bg = tuple(int(BG[i:i + 2], 16) for i in (1, 3, 5))
        rows = []
        for y in range(n):
            row = []
            for x in range(n):
                hit = 0
                for sy in range(ss):
                    by = oy + y * ss + sy
                    if 0 <= by < m:
                        base = by * m
                        for sx in range(ss):
                            bx = ox + x * ss + sx
                            if 0 <= bx < m and ink[base + bx]:
                                hit += 1
                t = hit / (ss * ss)
                row.append("#%02x%02x%02x" % tuple(round(bg[k] + (fg[k] - bg[k]) * t) for k in range(3)))
            rows.append("{" + " ".join(row) + "}")
        import tkinter as tk
        img = tk.PhotoImage(master=self.root, width=n, height=n)
        img.put(" ".join(rows))
        return img

    def _row_hover(self, it, over):
        it["over"] = over
        g = it["prog"]
        it["end"].configure(text=self.x_glyph if over and g and not g["protected"] else "")

    def _arrow_hover(self, over):
        self.arrow.itemconfigure(self.arrow_disc, image=self.discs[over])
        self.arrow.itemconfigure(self.arrow_icon, fill=TEXT if over else MUTED)

    def _disc_image(self, n, colour):
        """A filled circle n pixels across on the bar's background, with smooth edges."""
        import tkinter as tk
        fg = tuple(int(colour[i:i + 2], 16) for i in (1, 3, 5))
        bg = tuple(int(BG[i:i + 2], 16) for i in (1, 3, 5))
        ss, r, rows = 4, n / 2, []
        for y in range(n):
            row = []
            for x in range(n):
                hit = sum(1 for sy in range(ss) for sx in range(ss)
                          if (x + (sx + 0.5) / ss - r) ** 2 + (y + (sy + 0.5) / ss - r) ** 2 <= r * r)
                t = hit / (ss * ss)
                row.append("#%02x%02x%02x" % tuple(round(bg[k] + (fg[k] - bg[k]) * t) for k in range(3)))
            rows.append("{" + " ".join(row) + "}")
        img = tk.PhotoImage(master=self.root, width=n, height=n)
        img.put(" ".join(rows))
        return img

    def _hover(self, w, normal, over):
        w.bind("<Enter>", lambda e: w.configure(fg=over), add="+")
        w.bind("<Leave>", lambda e: w.configure(fg=normal), add="+")

    def _bind_tree(self, w):
        w.bind("<ButtonPress-1>", self._press, add="+")
        w.bind("<B1-Motion>", self._motion, add="+")
        w.bind("<ButtonRelease-1>", self._release, add="+")
        w.bind("<Button-3>", self._menu, add="+")
        for c in w.winfo_children():
            self._bind_tree(c)

    def _style_window(self):
        hwnd = _u32.GetAncestor(self.root.winfo_id(), 2) or self.root.winfo_id()  # GA_ROOT
        self.hwnd = hwnd
        # a tool window that never takes the focus: clicking it leaves the game or program in front active
        ex = _u32.GetWindowLongW(hwnd, -20)
        _u32.SetWindowLongW(hwnd, -20, ex | 0x80 | 0x08000000)  # WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE
        _u32.SetWindowPos(hwnd, None, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0010 | 0x0020)
        rounded = False
        try:
            dwm = ctypes.WinDLL("dwmapi")
            corner, border = ctypes.c_int(2), ctypes.c_uint(0x3b3b3b)  # DWMWCP_ROUND; COLORREF is 0xBBGGRR
            rounded = dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), 33, ctypes.byref(corner), 4) == 0
            if rounded:
                dwm.DwmSetWindowAttribute(wintypes.HWND(hwnd), 34, ctypes.byref(border), 4)
        except OSError:
            pass
        if not rounded:  # Windows 10: square corners, so draw a border ourselves
            self.root.configure(highlightthickness=1, highlightbackground=LINE, highlightcolor=LINE)
        self._set_layer(save=False)

    def _set_layer(self, save=True):
        """On the desktop (default): under every window, owned by the desktop so it stays when you show
        the desktop (Win+D). Or on top of every window, for games."""
        top = self.on_top.get()
        self.root.attributes("-topmost", top)
        desktop = None if top else _u32.FindWindowW("Progman", None)
        _u32.SetWindowLongPtrW(self.hwnd, -8, desktop)  # GWLP_HWNDPARENT: the owner window
        self._restack()
        if save:
            self.settings["on_top"] = top
            self._save()

    def _restack(self):
        # HWND_TOPMOST or HWND_BOTTOM; no move, no size, no activation
        _u32.SetWindowPos(self.hwnd, wintypes.HWND(-1 if self.on_top.get() else 1), 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0010)

    # ---------------------------------------------------------------- position

    def _load(self):
        try:
            with open(SETTINGS, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self):
        try:
            os.makedirs(os.path.dirname(SETTINGS), exist_ok=True)
            with open(SETTINGS, "w", encoding="utf-8") as f:
                json.dump(self.settings, f)
        except OSError:
            pass

    def _start_position(self):
        w, h = self.w, self.h_bar
        x, y = self.settings.get("x"), self.settings.get("y")
        if isinstance(x, int) and isinstance(y, int) and work_area(x + w // 2, y + h // 2, nearest=False):
            return self._inside(x, y)
        area = work_area(0, 0) or (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight())
        return area[2] - w - self.px(16), area[1] + self.px(16)  # top right of the main screen

    def _inside(self, x, y, snap=False):
        """Keep the window on the screen it is on; near an edge, stick to it."""
        w, h = self.w, self.h_full if self.details.winfo_ismapped() else self.h_bar
        area = work_area(x + w // 2, y + h // 2)
        if not area:
            return x, y
        left, top, right, bottom = area
        if snap:
            near = self.px(16)
            x = left if abs(x - left) < near else right - w if abs(x + w - right) < near else x
            y = top if abs(y - top) < near else bottom - h if abs(y + h - bottom) < near else y
        return max(left, min(x, right - w)), max(top, min(y, bottom - h))

    def _press(self, e):
        self.drag = (e.x_root, e.y_root, self.root.winfo_x(), self.root.winfo_y(), False)

    def _motion(self, e):
        if not self.drag:
            return
        sx, sy, wx, wy, moved = self.drag
        dx, dy = e.x_root - sx, e.y_root - sy
        if not moved and abs(dx) + abs(dy) < self.px(4):
            return
        self.drag = (sx, sy, wx, wy, True)
        self.root.geometry(f"+{wx + dx}+{wy + dy}")

    def _release(self, e):
        drag, self.drag = self.drag, None
        if not drag:
            return
        if drag[4]:  # moved: stay on the screen, remember the place
            x, y = self._inside(self.root.winfo_x(), self.root.winfo_y(), snap=True)
            self.root.geometry(f"+{x}+{y}")
            self.moved_back = None
            self.settings.update(x=x, y=y)
            self._save()
        elif e.widget is self.boost:
            self.free_ram()
        else:  # a click anywhere else on the bar opens or closes the details
            self.toggle()

    def _menu(self, e):
        self.auto.set(autostart())
        self.menu.entryconfigure(2, label="Hide details" if self.details.winfo_ismapped() else "Show details")
        self._front()
        self.menu.tk_popup(e.x_root, e.y_root)

    def _front(self):
        # The bar never takes the focus by itself (WS_EX_NOACTIVATE); a menu or question needs it,
        # or Windows doesn't close the menu when you click elsewhere.
        _u32.SetForegroundWindow(self.hwnd)

    def _set_auto(self):
        try:
            set_autostart(self.auto.get())
        except OSError as err:
            from tkinter import messagebox
            messagebox.showerror("Clearspace monitor", f"Could not change it: {err}", parent=self.root)
        self.auto.set(autostart())

    # ---------------------------------------------------------------- details

    def toggle(self):
        root = self.root
        if self.details.winfo_ismapped():
            self.details.pack_forget()
            self.arrow.itemconfigure(self.arrow_icon, text=self.glyphs[0])
            y = root.winfo_y() if self.moved_back is None else self.moved_back  # it moved up to make room: go back
            root.geometry(f"{self.w}x{self.h_bar}+{root.winfo_x()}+{y}")
            self.moved_back = None
            self.settings["details"] = False
            self.programs.last_t = 0  # processor use is measured again from the next opening
        else:
            self.details.pack(fill="x")
            self.arrow.itemconfigure(self.arrow_icon, text=self.glyphs[1])
            x, y = root.winfo_x(), root.winfo_y()
            area = work_area(x + self.w // 2, y)
            if area and y + self.h_full > area[3]:
                self.moved_back = y
                y = max(area[1], area[3] - self.h_full)
            root.geometry(f"{self.w}x{self.h_full}+{x}+{y}")
            root.update_idletasks()  # the name column's width is known from here
            self.settings["details"] = True
            self._update_details(self.last or self.metrics.sample())
        self._save()

    def _update_details(self, m):
        if self.max_fan and not self.fan_job:
            self._show_max_fan(fans.last())  # an old reading is dropped: HP's service changes it too
        progs = self.programs.sample()
        for key, field, fmt in (("mem", "mem", size), ("cpu", "cpu", pct)):
            total, items = self.rows[key]
            top = sorted(progs, key=lambda g: g[field] or 0, reverse=True)[:TOP]
            total.configure(text=f"{size(m['ram_used'])} of {size(m['ram_total'])}" if key == "mem"
                            else pct(m["cpu"]))
            for i, it in enumerate(items):
                g = top[i] if i < len(top) else None
                it["prog"] = g
                name = g["name"] if g else ""
                it["name"].configure(text="  " + self._fit(name, it["name"].winfo_width() - self.px(4) - self.icon_px - self.px(6)),
                                     image=self._icon(g["path"] if g else None))
                it["val"].configure(text=fmt(g[field]) if g else "")
                it["end"].configure(text=self.x_glyph if it["over"] and g and not g["protected"] else "")
        for key, (a, b) in (("disk", (f"Read {speed(m['read'])}", f"Write {speed(m['write'])}")),
                            ("net", (f"Down {speed(m['down'])}", f"Up {speed(m['up'])}")),
                            ("temp", self._temps(m))):
            self.io[key][0].configure(text=a)
            self.io[key][1].configure(text=b)
        need = self.root.winfo_reqheight()
        if need > self.h_full:  # program icons made the rows taller: show everything
            self.h_full = need
            self.root.geometry(f"{self.w}x{need}")

    def _show_max_fan(self, state):
        if not self.max_fan:
            return
        on = bool(state and state.get("max"))
        self.max_fan.configure(text="Max fan: On" if on else "Max fan: Off" if state else "Max fan",
                               bg=CHIP_ON if on else CHIP, fg=TEXT if on else MUTED)
        rpm = fans.speeds(state)
        if rpm:  # read in the last few seconds
            self.fan_rpm.configure(text=" · ".join(f"{r:,} RPM" for r in rpm), fg=TEXT, cursor="")
        elif time.time() - self.fan_watch_asked < 15:
            self.fan_rpm.configure(text="", cursor="")
        else:  # no fan task yet: only an administrator can set it up (Clearspace opened as administrator does)
            self.fan_rpm.configure(text="Show speeds", fg=ACCENT, cursor="hand2")

    def _elevated_fan(self, params):
        """Run Clearspace --fan ... with a UAC prompt (HP's BIOS answers administrators only)."""
        if cleaner.FROZEN:
            exe = sys.executable
        else:
            exe = sys.executable.replace("pythonw.exe", "python.exe")
            params = f'"{os.path.join(cleaner.ROOT, "app.py")}" {params}'
        self._front()
        return winapi.start_elevated(exe, params)

    def _watch_fans(self):
        """Set up the fan task: one prompt, ever. From then on the speeds show by themselves."""
        if fans.speeds(fans.last()) or time.time() - self.fan_watch_asked < 15:
            return
        if self._elevated_fan("--fan install") is None:
            return  # the user said no to the prompt
        self.fan_watch_asked = time.time()
        self._show_max_fan(fans.last())

    def _toggle_max_fan(self):
        """Max fan on or off: Clearspace asks for administrator rights (the BIOS needs them), sets it and
        reads it back."""
        if self.fan_job:
            return
        # on or off is decided by the elevated call, from what the BIOS says right then
        job = self._elevated_fan("--fan toggle")
        if job is None:
            return  # the user said no to the prompt
        self.fan_job = (job, time.time())
        self.max_fan.configure(text="Max fan…")
        self.root.after(500, self._wait_max_fan)

    def _wait_max_fan(self):
        job, started = self.fan_job
        code = job.poll()
        if code is None and time.time() - started < 60:
            self.root.after(500, self._wait_max_fan)
            return
        self.fan_job = None
        self._show_max_fan(fans.last())
        if code != 0:
            self._tip("The BIOS did not change Max fan", 4000, "result")

    def _icon(self, path):
        """The program's icon (16 px, scaled with the screen), or an empty picture of the same size."""
        if not hasattr(self, "icons"):
            self.icons, self.icon_px = {}, self.px(16)
        if path not in self.icons:
            img = None
            if path:
                import base64
                try:
                    data = icons.png(path, self.icon_px)
                    if data:
                        img = self.tk.PhotoImage(master=self.root, data=base64.b64encode(data))
                        k = img.width() / self.icon_px
                        if k >= 1.5:  # a bigger picture than asked: shrink it to fit
                            img = img.subsample(round(k))
                except Exception:  # noqa: BLE001 - a broken icon must not stop the monitor
                    img = None
            if img is None:
                img = self.icons.get(None) or self.tk.PhotoImage(master=self.root, width=self.icon_px, height=self.icon_px)
            if len(self.icons) > 300:
                self.icons = {None: self.icons.get(None)}
            self.icons[path] = img
        return self.icons[path]

    def _temps(self, m):
        cpu = m.get("temp")
        gpu = self.gpu_temp if "gpu" in self.values else self.gpu_heat.read()
        return ("" if cpu is None else f"Processor {cpu:.0f}°C", "" if gpu is None else f"Graphics {gpu}°C")

    def _fit(self, text, width):
        """The text, cut with "…" to fit the width in pixels."""
        if width <= 1 or self.f_text.measure(text) <= width:
            return text
        while text and self.f_text.measure(text + "…") > width:
            text = text[:-1]
        return text.rstrip() + "…"

    def end(self, item):
        g = item["prog"]
        if not g or g["protected"]:
            return
        from tkinter import messagebox
        self._front()
        n = len(g["pids"])
        if not messagebox.askyesno(
                "End program", f"End {g['name']}?\n\n{g['path']}\n\n"
                f"{'Its ' + str(n) + ' processes are' if n > 1 else 'It is'} closed at once: "
                "work that isn't saved in it is lost.", icon="warning", default="no", parent=self.root):
            return
        ended, refused = end_program(g["path"], g["pids"])
        cleaner.log_action("end_task", name=g["name"], path=g["path"], ended=ended, refused=refused)
        if refused and not ended:
            messagebox.showinfo("End program", f"Windows did not allow ending {g['name']}. It may run as "
                                "administrator: end it in Task Manager.", parent=self.root)
        self._update_details(self.last or self.metrics.sample())

    # ---------------------------------------------------------------- free up RAM

    def _build_tip(self):
        """A small label under the button. It is never hidden, only moved off the screen: showing a
        window could take the focus from the game in front."""
        tk, p = self.tk, self.px
        tip = self.tip = tk.Toplevel(self.root, bg=LINE)
        tip.title("Clearspace monitor tip")
        tip.overrideredirect(True)
        tip.attributes("-topmost", True)
        self.tip_label = tk.Label(tip, text="", font=self.f_text, fg=TEXT, bg="#2b2b2b", padx=p(8), pady=p(3))
        self.tip_label.pack(padx=1, pady=1)
        tip.geometry("+-32000+-32000")
        tip.update_idletasks()
        h = _u32.GetAncestor(tip.winfo_id(), 2) or tip.winfo_id()
        _u32.SetWindowLongW(h, -20, _u32.GetWindowLongW(h, -20) | 0x80 | 0x08000000 | 0x20)  # + click-through

    def _tip(self, text, ms=None, kind="hover"):
        """Show text under the button (kind "hover": its name; "result": what Free up RAM did), or hide it."""
        if self.tip_after:
            self.root.after_cancel(self.tip_after)
            self.tip_after = None
        self.tip_kind = kind if text else None
        if not text:
            self.tip.geometry("+-32000+-32000")
            return
        self.tip_label.configure(text=text)
        self.tip.update_idletasks()
        x = self.boost.winfo_rootx()
        y = self.root.winfo_rooty() + self.h_bar + self.px(4)
        area = work_area(x, self.root.winfo_rooty())
        if area and y + self.tip.winfo_reqheight() > area[3]:  # no room below: above the bar
            y = self.root.winfo_rooty() - self.tip.winfo_reqheight() - self.px(4)
        self.tip.geometry(f"+{x}+{y}")
        if ms:
            self.tip_after = self.root.after(ms, self._tip, None)

    def _boost_hover(self, over):
        if self.freeing:
            return
        self._bolt("hover" if over else "normal")
        if self.tip_kind == "result":  # leave what Free up RAM did on screen until it times out
            return
        if over:
            self.tip_after = self.root.after(400, self._tip, "Free up RAM")
        else:
            self._tip(None)

    def free_ram(self):
        if self.freeing:
            return
        self.freeing = True
        self._bolt("busy")  # dimmed while it works
        self._tip("Freeing up RAM…", kind="result")
        result = {}

        def work():
            try:
                result["done"] = free_memory()
            except Exception:  # noqa: BLE001
                log_error()
                result["done"] = None
        threading.Thread(target=work, daemon=True).start()

        def wait():
            if "done" not in result:
                self.root.after(150, wait)
                return
            self.freeing = False
            self._bolt("normal")
            if result["done"] is None:
                self._tip("Could not free up RAM", 3000, "result")
                return
            freed, trimmed = result["done"]
            cleaner.log_action("free_ram", name="Free up RAM", freed=freed, programs=trimmed)
            self._tip(f"Freed {size(freed)} of RAM" if freed >= 1 << 20 else "Nothing to free right now", 3000, "result")
        wait()

    # ---------------------------------------------------------------- loop

    def tick(self):
        try:
            if _k32.WaitForSingleObject(self.quit_event, 0) == 0:
                return self.close()
            m = self.last = self.metrics.sample()
            if "gpu" in self.values and self.ticks % 3 == 0:  # the graphics card every 3 seconds
                self.gpu_temp = self.gpu_heat.read()
            for key, v in (("ram", m["ram"]), ("cpu", m["cpu"]), ("disk", m["disk"]), ("temp", m["temp"]),
                           ("gpu", self.gpu_temp)):
                if key not in self.values:
                    continue
                self._set(self.values[key], (pct(v) if key not in ("temp", "gpu") else "–" if v is None
                                             else f"{v:.0f}°C"), level(v))
                canvas, rect = self.meters[key]
                canvas.coords(rect, 0, 0, canvas.winfo_width() * (v or 0) / 100, self.px(2))
                canvas.itemconfigure(rect, fill=ACCENT if level(v) == TEXT else level(v))
            self._set(self.values["net"], speed(None if m["down"] is None else m["down"] + (m["up"] or 0)), TEXT)
            if self.details.winfo_ismapped() and self.ticks % 2 == 0:
                self._update_details(m)
            if self.ticks % 2 == 0 and not self.drag:  # stay under (or above) the other windows
                self._restack()
            self.ticks += 1
        except Exception:  # noqa: BLE001 - a bad sample must not stop the monitor
            if self.ticks < 5 or self.ticks % 600 == 0:
                log_error()
            self.ticks += 1
        self.root.after(1000, self.tick)

    @staticmethod
    def _set(label, text, color):
        if label.cget("text") != text or label.cget("fg") != color:
            label.configure(text=text, fg=color)

    def close(self):
        self._save()
        self.root.destroy()


def main():
    """Show the monitor. Returns at once if one is already running."""
    if running():
        return 0
    sa = _open_to_all()
    sa_ref = ctypes.byref(sa) if sa else None
    quit_event = _k32.CreateEventW(sa_ref, True, False, QUIT_EVENT)
    _k32.ResetEvent(quit_event)
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)  # sharp text on scaled screens
    except (OSError, AttributeError):
        pass
    try:
        bar = Bar(quit_event)
    except Exception:  # noqa: BLE001
        log_error()
        return 1
    # Only now: running() then means the bar is on screen. Two started at once: the second one leaves.
    mutex = _k32.CreateMutexW(sa_ref, False, MUTEX)
    if not mutex or ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        bar.root.destroy()
        return 0
    bar.root.mainloop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
