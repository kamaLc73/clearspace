"""Fan control on HP OMEN and Victus laptops: the Max fan switch and the fan speeds, from the BIOS
through HP's WMI interface (the calls HP's OMEN Gaming Hub and Linux's hp-wmi driver make). Needs
administrator. Only three calls are made: read the fan speeds (0x2D), read Max fan (0x26), set Max fan
(0x27, on or off). Nothing else is ever sent to the BIOS. HP's OMEN service may also change Max fan by itself.
"""
import json
import os
import subprocess
import time
import winreg

from clearspace.core import cleaner

STATE = os.path.join(cleaner.DATA_DIR, "fans.json")  # the last Max fan state and speeds read as administrator
NO_WINDOW = 0x08000000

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

