"""Fan control, two ways.

- Windows' power mode (Settings > System > Power): Quiet, Balanced or Performance. The PC's own
  fan curve follows it. Any PC, no administrator rights.
- HP OMEN and Victus laptops: the Max fan switch and the fan speeds, from the BIOS through HP's WMI
  interface (the calls HP's OMEN Gaming Hub and Linux's hp-wmi driver make). Needs administrator.
  Only three calls are made: read the fan speeds (0x2D), read Max fan (0x26), set Max fan (0x27, on
  or off). Nothing else is ever sent to the BIOS. HP's OMEN service may also change Max fan by itself.
"""
import ctypes
import json
import os
import subprocess
import time
import winreg
from ctypes import wintypes

from clearspace.core import cleaner

STATE = os.path.join(cleaner.DATA_DIR, "fans.json")  # the last Max fan state and speeds read as administrator
NO_WINDOW = 0x08000000

# ---------------------------------------------------------------- Windows power mode


class _GUID(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_ulong), ("Data2", ctypes.c_ushort), ("Data3", ctypes.c_ushort),
                ("Data4", ctypes.c_ubyte * 8)]


def _guid(text):
    g = _GUID()
    ctypes.windll.ole32.CLSIDFromString("{" + text + "}", ctypes.byref(g))
    return g


def _text(g):
    return "%08x-%04x-%04x-%s-%s" % (g.Data1, g.Data2, g.Data3, bytes(g.Data4[:2]).hex(), bytes(g.Data4[2:]).hex())


MODES = (  # key, label, Windows' power mode overlay
    ("quiet", "Quiet", "961cc777-2547-4f9d-8174-7d86181b8a7a"),        # Best power efficiency
    ("balanced", "Balanced", "00000000-0000-0000-0000-000000000000"),  # Balanced
    ("performance", "Performance", "ded574b5-45a0-4f42-8737-46345c09c238"),  # Best performance
)

try:
    _pp = ctypes.WinDLL("powrprof")
    _pp.PowerGetEffectiveOverlayScheme.argtypes = [ctypes.POINTER(_GUID)]
    _pp.PowerGetEffectiveOverlayScheme.restype = wintypes.DWORD
    _pp.PowerSetActiveOverlayScheme.argtypes = [_GUID]
    _pp.PowerSetActiveOverlayScheme.restype = wintypes.DWORD
except (OSError, AttributeError):  # Windows before 10 1709 has no power modes
    _pp = None


def power_mode():
    """'quiet', 'balanced' or 'performance'; None if this PC has no power modes."""
    if not _pp:
        return None
    g = _GUID()
    if _pp.PowerGetEffectiveOverlayScheme(ctypes.byref(g)) != 0:
        return None
    current = _text(g)
    return next((key for key, _, guid in MODES if guid == current), None)


def _on_battery():
    class _Status(ctypes.Structure):
        _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("pct", ctypes.c_ubyte),
                    ("saver", ctypes.c_ubyte), ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]
    st = _Status()
    return bool(ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(st))) and st.ac == 0


def set_power_mode(key):
    """Choose the power mode for the current power source (plugged in or battery), as Settings does.
    Returns True if Windows now uses it; some PCs keep another mode (an energy saver or the maker's app)."""
    guid = next((guid for k, _, guid in MODES if k == key), None)
    if not _pp or guid is None:
        return False
    g = _guid(guid)
    name = "PowerSetUserConfigured%sPowerMode" % ("DC" if _on_battery() else "AC")
    fn = getattr(_pp, name, None)  # Windows 11 24H2 and later
    if fn is not None:
        fn.argtypes, fn.restype = [ctypes.POINTER(_GUID)], wintypes.DWORD
        fn(ctypes.byref(g))
    else:
        _pp.PowerSetActiveOverlayScheme(g)
    return power_mode() == key


# ---------------------------------------------------------------- HP OMEN / Victus BIOS


def hp_gaming():
    """True on an HP OMEN or Victus PC (the ones with the Max fan BIOS switch)."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\BIOS") as k:
            maker = str(winreg.QueryValueEx(k, "SystemManufacturer")[0]).upper()
            model = str(winreg.QueryValueEx(k, "SystemProductName")[0]).upper()
    except OSError:
        return False
    return maker.startswith("HP") and ("OMEN" in model or "VICTUS" in model)


# One call to the BIOS: command 0x20008 (gaming), a query type, 4 bytes of input. Method
# hpqBIOSInt128 returns up to 128 bytes, hpqBIOSInt0 nothing (used for the set, like hp-wmi).
PS_CALL = r"""
$bios = Get-CimInstance -Namespace root/wmi -ClassName hpqBIntM -ErrorAction Stop
$in = New-CimInstance -Namespace root/wmi -ClassName hpqBDataIn -ClientOnly -Property @{
    Sign = [byte[]](0x53, 0x45, 0x43, 0x55); Command = [uint32]0x20008; CommandType = [uint32]%(query)d
    Size = [uint32]4; hpqBData = [byte[]](%(data)s)
}
$r = Invoke-CimMethod -InputObject $bios -MethodName %(method)s -Arguments @{ InData = [CimInstance]$in } -ErrorAction Stop
$d = $r.OutData
"$($d.rwReturnCode)|$((@($d.Data) | Select-Object -First 4) -join ',')"
"""

ALLOWED = {0x2D: "hpqBIOSInt128", 0x26: "hpqBIOSInt128", 0x27: "hpqBIOSInt0"}  # nothing else is sent


def _call(query, data=(0, 0, 0, 0)):
    """Returns the first output bytes, or None if the BIOS refused (or this is not run as administrator)."""
    method = ALLOWED[query]
    script = PS_CALL % {"query": query, "data": ", ".join(str(int(b) & 0xFF) for b in data), "method": method}
    try:
        out = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                             capture_output=True, text=True, timeout=30, creationflags=NO_WINDOW).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    line = out.strip().splitlines()[-1] if out.strip() else ""
    code, _, values = line.partition("|")
    if code.strip() != "0":
        return None
    return [int(v) for v in values.split(",") if v.strip().isdigit()]


def hp_read():
    """{'max': bool, 'rpm': [..]} from the BIOS, or None. Administrator only."""
    flag = _call(0x26)
    if flag is None:
        return None
    speeds = _call(0x2D) or []
    return {"max": bool(flag and flag[0]), "rpm": [s * 100 for s in speeds[:2] if s]}  # hundreds of RPM


def hp_set_max(on):
    """Turn Max fan on or off, then read it back. Returns the new state, or None."""
    _call(0x27, (1 if on else 0, 0, 0, 0))
    state = hp_read()
    if state is not None:
        save(state)
    return state


def save(state):
    state = dict(state, at=time.time())
    try:
        os.makedirs(os.path.dirname(STATE), exist_ok=True)
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump(state, f)
    except OSError:
        pass


def last(max_age=120):
    """The state the last administrator call saw, if it is recent (HP's service changes it too), or None."""
    try:
        with open(STATE, encoding="utf-8") as f:
            state = json.load(f)
        if not isinstance(state, dict) or not 0 <= time.time() - float(state.get("at") or 0) <= max_age:
            return None
        return state
    except (OSError, ValueError, TypeError):
        return None


def run_cli(action):
    """Clearspace.exe --fan toggle | max-on | max-off | read (started with a UAC prompt by the monitor).
    toggle reads Max fan first: HP's own OMEN service can change it at any time."""
    if action == "toggle":
        now = hp_read()
        state = None if now is None else hp_set_max(not now["max"])
    elif action == "read":
        state = hp_read()
        if state is not None:
            save(state)
    elif action in ("max-on", "max-off"):
        state = hp_set_max(action == "max-on")
    else:
        return 2
    return 0 if state is not None else 1

