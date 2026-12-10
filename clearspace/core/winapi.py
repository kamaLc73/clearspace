"""Thin ctypes wrappers around the Windows APIs we need (no third-party packages)."""
import ctypes
import os
import shutil
import string
import subprocess
import time
from ctypes import wintypes

shell32 = ctypes.windll.shell32
kernel32 = ctypes.windll.kernel32

# ---------------------------------------------------------------- admin / drives

def is_admin() -> bool:
    try:
        return bool(shell32.IsUserAnAdmin())
    except Exception:
        return False


def list_drives():
    """Fixed and removable drives with total/used/free bytes."""
    mask = kernel32.GetLogicalDrives()
    drives = []
    for i, letter in enumerate(string.ascii_uppercase):
        if not mask & (1 << i):
            continue
        root = f"{letter}:\\"
        dtype = kernel32.GetDriveTypeW(root)
        if dtype not in (2, 3):  # 2 = removable, 3 = fixed
            continue
        try:
            usage = shutil.disk_usage(root)
        except OSError:
            continue
        label = ctypes.create_unicode_buffer(261)
        fs = ctypes.create_unicode_buffer(261)
        kernel32.GetVolumeInformationW(root, label, 261, None, None, None, fs, 261)
        drives.append({
            "root": root,
            "label": label.value or ("Local Disk" if dtype == 3 else "Removable"),
            "fs": fs.value,
            "total": usage.total,
            "used": usage.used,
            "free": usage.free,
        })
    return drives

# ---------------------------------------------------------------- recycle bin

class SHFILEOPSTRUCTW(ctypes.Structure):
    _fields_ = [
        ("hwnd", wintypes.HWND),
        ("wFunc", wintypes.UINT),
        ("pFrom", wintypes.LPCWSTR),
        ("pTo", wintypes.LPCWSTR),
        ("fFlags", ctypes.c_ushort),
        ("fAnyOperationsAborted", wintypes.BOOL),
        ("hNameMappings", ctypes.c_void_p),
        ("lpszProgressTitle", wintypes.LPCWSTR),
    ]

FO_DELETE = 3
FOF_SILENT = 0x0004
FOF_NOCONFIRMATION = 0x0010
FOF_ALLOWUNDO = 0x0040
FOF_NOERRORUI = 0x0400
FOF_WANTNUKEWARNING = 0x4000


RECYCLE_BATCH = 500


def _recycle_call(paths):
    op = SHFILEOPSTRUCTW()
    op.wFunc = FO_DELETE
    op.pFrom = "\0".join(paths) + "\0\0"
    op.fFlags = FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | FOF_WANTNUKEWARNING
    shell32.SHFileOperationW(ctypes.byref(op))


def can_delete(path: str) -> bool:
    """False if Windows would refuse to delete or move this file now (open without delete sharing, or
    no permission). Asks for delete access only, so antivirus doesn't scan the file."""
    h = _k32.CreateFileW(path, 0x00010000, 7, None, 3, 0x02200000, None)  # DELETE, share all, OPEN_EXISTING,
    if h == wintypes.HANDLE(-1).value or h is None:                       # backup semantics + reparse point
        return False
    _k32.CloseHandle(h)
    return True


def recycle_many(paths):
    """Move many files or folders to the Recycle Bin in a few shell calls. Returns {path: moved}.

    One call costs about 0.1 s whatever it holds, so one call per file made large cleanups take
    minutes. Files in use are left out first. A call still stops at the first item it can't move
    (each such stop costs about 1 s); that item is marked failed and the rest go in the next call."""
    originals = list(paths)
    paths = list(dict.fromkeys(os.path.abspath(p) for p in originals))
    done = {p: False for p in paths}
    todo = [p for p in paths if os.path.lexists(p) and (not os.path.isfile(p) or can_delete(p))]
    for i in range(0, len(todo), RECYCLE_BATCH):
        group = todo[i:i + RECYCLE_BATCH]
        while group:
            _recycle_call(group)
            left = [p for p in group if os.path.lexists(p)]
            for p in group:
                done[p] = p not in left
            group = left[1:]  # items are handled in order: left[0] stopped the call
    return {p: done[os.path.abspath(p)] for p in originals}


class SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_int64), ("i64NumItems", ctypes.c_int64)]


def recycle_bin_info():
    info = SHQUERYRBINFO()
    info.cbSize = ctypes.sizeof(info)
    if shell32.SHQueryRecycleBinW(None, ctypes.byref(info)) != 0:
        return 0, 0
    return info.i64Size, info.i64NumItems


def empty_recycle_bin() -> bool:
    SHERB_NOCONFIRMATION, SHERB_NOPROGRESSUI, SHERB_NOSOUND = 0x1, 0x2, 0x4
    flags = SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND
    res = shell32.SHEmptyRecycleBinW(None, None, flags)
    return res in (0, -2147418113)  # S_OK, or E_UNEXPECTED when already empty

# ---------------------------------------------------------------- shell helpers

def reveal_in_explorer(path: str):
    path = os.path.abspath(path)
    if os.path.isdir(path):
        subprocess.Popen(["explorer", path])
    else:
        subprocess.Popen(["explorer", "/select,", path])


def run_elevated(exe: str, params: str = ""):
    """Launch a program with a UAC prompt (ShellExecute 'runas'). Returns True if started."""
    return shell32.ShellExecuteW(None, "runas", exe, params, None, 1) > 32


def run_normal(exe: str, params: str = ""):
    return shell32.ShellExecuteW(None, "open", exe, params, None, 1) > 32

# ---------------------------------------------------------------- elevated process we can wait on

class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD), ("fMask", ctypes.c_ulong), ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR), ("lpFile", wintypes.LPCWSTR), ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR), ("nShow", ctypes.c_int), ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p), ("lpClass", wintypes.LPCWSTR), ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD), ("hIconOrMonitor", wintypes.HANDLE), ("hProcess", wintypes.HANDLE),
    ]


# Own DLL handles, so the argtypes set here don't affect other modules.
_sh = ctypes.WinDLL("shell32", use_last_error=True)
_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_sh.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
_sh.ShellExecuteExW.restype = wintypes.BOOL
_k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
_k32.WaitForSingleObject.restype = wintypes.DWORD
_k32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
_k32.CloseHandle.argtypes = [wintypes.HANDLE]
_k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p,
                             wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
_k32.CreateFileW.restype = wintypes.HANDLE
_k32.GetCompressedFileSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
_k32.GetCompressedFileSizeW.restype = wintypes.DWORD


class ElevatedProcess:
    """A process started with a UAC prompt. poll() returns its exit code, or None while it runs."""

    def __init__(self, handle):
        self.handle = handle

    def poll(self, wait_ms=0):
        if _k32.WaitForSingleObject(self.handle, wait_ms) != 0:  # 0 = WAIT_OBJECT_0 (finished)
            return None
        code = wintypes.DWORD()
        _k32.GetExitCodeProcess(self.handle, ctypes.byref(code))
        _k32.CloseHandle(self.handle)
        self.handle = None
        return code.value


def start_elevated(exe: str, params: str = "", show=False, verb="runas"):
    """Start a program (with a UAC prompt for verb 'runas') and return an ElevatedProcess.
    Returns None if it could not start; last_start_error() then says why (1223 = the user said no)."""
    info = SHELLEXECUTEINFOW()
    info.cbSize = ctypes.sizeof(info)
    info.fMask = 0x40 | 0x400  # SEE_MASK_NOCLOSEPROCESS | SEE_MASK_FLAG_NO_UI
    info.lpVerb, info.lpFile, info.lpParameters = verb, exe, params
    info.nShow = 1 if show else 0
    if not _sh.ShellExecuteExW(ctypes.byref(info)):
        _last_error[0] = ctypes.get_last_error()
        return None
    if not info.hProcess:  # started through another process (e.g. an app alias): nothing to wait on
        _last_error[0] = 0
        return None
    return ElevatedProcess(info.hProcess)


_last_error = [0]


def last_start_error() -> int:
    return _last_error[0]


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort),
                ("Data4", ctypes.c_ubyte * 8)]


_ole32 = ctypes.WinDLL("ole32")
_ole32.CLSIDFromString.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(_GUID)]
_ole32.CoTaskMemFree.argtypes = [ctypes.c_void_p]
_sh.SHGetKnownFolderPath.argtypes = [ctypes.POINTER(_GUID), wintypes.DWORD, wintypes.HANDLE,
                                     ctypes.POINTER(ctypes.c_void_p)]
_sh.SHGetKnownFolderPath.restype = ctypes.c_long


def known_folder(guid: str):
    """Path of a Windows known folder such as {6D809377-6AF0-444B-8957-A3773F02200E} (Program Files)."""
    g = _GUID()
    if _ole32.CLSIDFromString(guid, ctypes.byref(g)) != 0:
        return None
    p = ctypes.c_void_p()
    if _sh.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(p)) != 0:
        return None
    try:
        return ctypes.wstring_at(p.value)
    finally:
        _ole32.CoTaskMemFree(p)


def file_in_use(path: str) -> bool:
    """True if another process has the file open (we ask for exclusive access and see if Windows refuses)."""
    h = _k32.CreateFileW(path, 0x80000000, 0, None, 3, 0x80, None)  # GENERIC_READ, no sharing, OPEN_EXISTING
    if h == wintypes.HANDLE(-1).value or h is None:
        return ctypes.get_last_error() in (32, 33)  # sharing / lock violation
    _k32.CloseHandle(h)
    return False


def size_on_disk(path: str) -> int:
    """Bytes the file really takes on disk (smaller than its length for sparse or compressed files)."""
    high = wintypes.DWORD()
    low = _k32.GetCompressedFileSizeW(path, ctypes.byref(high))
    if low == 0xFFFFFFFF and ctypes.get_last_error():
        return os.path.getsize(path)
    return (high.value << 32) + low


# ---------------------------------------------------------------- file version info, running processes

_ver = ctypes.WinDLL("version")
_ver.GetFileVersionInfoSizeW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD)]
_ver.GetFileVersionInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p]
_ver.VerQueryValueW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p),
                                ctypes.POINTER(wintypes.UINT)]


def file_info(path: str) -> dict:
    """CompanyName and FileDescription from a program's version resource ({} if it has none)."""
    size = _ver.GetFileVersionInfoSizeW(path, None)
    if not size:
        return {}
    buf = ctypes.create_string_buffer(size)
    if not _ver.GetFileVersionInfoW(path, 0, size, buf):
        return {}
    p, n = ctypes.c_void_p(), wintypes.UINT()
    langs = []
    if _ver.VerQueryValueW(buf, r"\VarFileInfo\Translation", ctypes.byref(p), ctypes.byref(n)) and n.value >= 4:
        arr = ctypes.cast(p, ctypes.POINTER(ctypes.c_ushort * (n.value // 2))).contents
        langs = [f"{arr[i]:04x}{arr[i + 1]:04x}" for i in range(0, len(arr) - 1, 2)]
    out = {}
    for lang in langs + ["040904b0", "040904e4", "04090000"]:
        for key, name in (("company", "CompanyName"), ("description", "FileDescription")):
            if key in out:
                continue
            if _ver.VerQueryValueW(buf, rf"\StringFileInfo\{lang}\{name}", ctypes.byref(p), ctypes.byref(n)) and n.value:
                v = ctypes.wstring_at(p.value, n.value).split("\0")[0].strip()  # n can run past the text
                if v:
                    out[key] = v
    return out


class _PMC(ctypes.Structure):
    _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD),
                ("PeakWorkingSetSize", ctypes.c_size_t), ("WorkingSetSize", ctypes.c_size_t),
                ("QuotaPeakPagedPoolUsage", ctypes.c_size_t), ("QuotaPagedPoolUsage", ctypes.c_size_t),
                ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t), ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                ("PagefileUsage", ctypes.c_size_t), ("PeakPagefileUsage", ctypes.c_size_t),
                ("PrivateUsage", ctypes.c_size_t)]


class _IO(ctypes.Structure):
    _fields_ = [(n, ctypes.c_ulonglong) for n in ("ReadOps", "WriteOps", "OtherOps", "ReadBytes", "WriteBytes", "OtherBytes")]


_psapi = ctypes.WinDLL("psapi")
_psapi.EnumProcesses.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
_psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(_PMC), wintypes.DWORD]
_k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
_k32.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(wintypes.FILETIME)] * 4
_k32.GetProcessIoCounters.argtypes = [wintypes.HANDLE, ctypes.POINTER(_IO)]


def _ft(ft):
    return (ft.dwHighDateTime << 32) | ft.dwLowDateTime


def processes():
    """Running processes we may look at: path, memory (private bytes), CPU seconds, bytes read, start time."""
    ids = (wintypes.DWORD * 4096)()
    got = wintypes.DWORD()
    if not _psapi.EnumProcesses(ids, ctypes.sizeof(ids), ctypes.byref(got)):
        return []
    out = []
    for pid in ids[:got.value // 4]:
        h = _k32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            continue
        try:
            buf = ctypes.create_unicode_buffer(1024)
            n = wintypes.DWORD(1024)
            if not _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
                continue
            pmc = _PMC()
            pmc.cb = ctypes.sizeof(pmc)
            mem = pmc.PrivateUsage if _psapi.GetProcessMemoryInfo(h, ctypes.byref(pmc), pmc.cb) else 0
            c, e, k, u = (wintypes.FILETIME() for _ in range(4))
            cpu = created = 0
            if _k32.GetProcessTimes(h, ctypes.byref(c), ctypes.byref(e), ctypes.byref(k), ctypes.byref(u)):
                cpu = (_ft(k) + _ft(u)) / 1e7
                created = _ft(c) / 1e7 - 11644473600
            io = _IO()
            read = io.ReadBytes if _k32.GetProcessIoCounters(h, ctypes.byref(io)) else 0
            out.append({"pid": pid, "path": buf.value, "mem": mem, "cpu": cpu, "read": read, "created": created})
        finally:
            _k32.CloseHandle(h)
    return out


def boot_time() -> float:
    _k32.GetTickCount64.restype = ctypes.c_ulonglong
    return time.time() - _k32.GetTickCount64() / 1000


_WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)


def window_exists(title: str, class_name: str) -> bool:
    """True if a top-level window with exactly this title and class exists (open or minimized)."""
    user32 = ctypes.windll.user32
    found = []
    buf = ctypes.create_unicode_buffer(256)

    def each(hwnd, _):
        if user32.IsWindowVisible(hwnd) and user32.GetClassNameW(hwnd, buf, 256) and buf.value == class_name:
            if user32.GetWindowTextW(hwnd, buf, 256) and buf.value == title:
                found.append(hwnd)
                return False
        return True

    user32.EnumWindows(_WNDENUMPROC(each), 0)
    return bool(found)
