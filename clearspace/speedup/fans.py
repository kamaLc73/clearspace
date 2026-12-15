"""Fan control on HP OMEN and Victus laptops: the Max fan switch and the fan speeds, from the BIOS
through HP's WMI interface (the calls HP's OMEN Gaming Hub and Linux's hp-wmi driver make). Needs
administrator. Only three calls are made: read the fan speeds (0x2D), read Max fan (0x26), set Max fan
(0x27, on or off). Nothing else is ever sent to the BIOS. HP's OMEN service may also change Max fan by itself.
"""
import base64
import json
import os
import subprocess
import tempfile
import time
import winreg
from xml.sax.saxutils import escape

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
    """The newest state read from the BIOS (by the fan task or an administrator call), if it is recent
    (HP's service changes Max fan too), or None."""
    states = [_live()]
    try:
        with open(STATE, encoding="utf-8") as f:
            states.append(json.load(f))
    except (OSError, ValueError):
        pass
    best = None
    for state in states:
        try:
            if isinstance(state, dict) and 0 <= time.time() - float(state.get("at") or 0) <= max_age \
                    and (best is None or float(state["at"]) > float(best["at"])):
                best = state
        except (TypeError, ValueError):
            continue
    return best


# Live speeds without prompts: a Task Scheduler task, created once by Clearspace running as administrator,
# runs this fixed script as SYSTEM from Windows start. While a Clearspace process runs, it asks the BIOS
# every 3 seconds with the same two read-only calls as hp_read (0x26 Max fan, 0x2D speeds); otherwise it
# only checks for Clearspace every 5 seconds. It writes to a volatile HKLM key: only administrators can
# change it, everyone can read it, and it lives in memory only (no disk writes, gone after a restart).
FAN_TASK = r"\Clearspace\Fan speeds"
REG_KEY = r"SOFTWARE\Clearspace"
REG_VALUE = "Fans"
PS_TASK = r"""
$ErrorActionPreference = 'Stop'
$key = [Microsoft.Win32.Registry]::LocalMachine.CreateSubKey('SOFTWARE\Clearspace', $true, [Microsoft.Win32.RegistryOptions]::Volatile)
$key.SetValue('Task', 1)  # tells uninstall that this task is set up
$bios = $null
function Ask([uint32]$query) {
  $in = New-CimInstance -Namespace root/wmi -ClassName hpqBDataIn -ClientOnly -Property @{
    Sign = [byte[]](0x53, 0x45, 0x43, 0x55); Command = [uint32]0x20008; CommandType = $query
    Size = [uint32]4; hpqBData = [byte[]](0, 0, 0, 0) }
  $r = Invoke-CimMethod -InputObject $bios -MethodName hpqBIOSInt128 -Arguments @{ InData = [CimInstance]$in }
  if ($r.OutData.rwReturnCode -ne 0) { return $null }
  return ,@($r.OutData.Data | Select-Object -First 4)
}
while ($true) {
  if (-not (Get-Process -Name Clearspace, pythonw -ErrorAction SilentlyContinue)) { Start-Sleep -Seconds 5; continue }
  try {
    if ($null -eq $bios) { $bios = Get-CimInstance -Namespace root/wmi -ClassName hpqBIntM }
    $flag = Ask 0x26
    $speeds = Ask 0x2D
    if ($null -ne $flag) {
      $rpm = @($speeds | Select-Object -First 2 | Where-Object { $_ -gt 0 } | ForEach-Object { [int]$_ * 100 })
      $at = [DateTimeOffset]::UtcNow.ToUnixTimeMilliseconds() / 1000
      $key.SetValue('Fans', (@{ max = [bool]$flag[0]; rpm = $rpm; at = $at } | ConvertTo-Json -Compress))
    }
    Start-Sleep -Seconds 3
  } catch { $bios = $null; Start-Sleep -Seconds 30 }
}
"""


def _task_args():
    script = base64.b64encode(PS_TASK.encode("utf-16-le")).decode("ascii")
    return f"-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand {script}"


def _task_xml():
    ps = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), r"System32\WindowsPowerShell\v1.0\powershell.exe")
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Clearspace: reads the fan speeds from HP's BIOS for the performance monitor, while Clearspace runs. Read only.</Description></RegistrationInfo>
  <Triggers><BootTrigger><Enabled>true</Enabled></BootTrigger><LogonTrigger><Enabled>true</Enabled></LogonTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>S-1-5-18</UserId><RunLevel>HighestAvailable</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit>
    <RestartOnFailure><Interval>PT1M</Interval><Count>3</Count></RestartOnFailure>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author"><Exec><Command>{escape(ps)}</Command><Arguments>{escape(_task_args())}</Arguments></Exec></Actions>
</Task>
"""


def _schtasks(*args):
    return subprocess.run(["schtasks", *args], capture_output=True, creationflags=NO_WINDOW)


def task_current():
    """True if the fan task exists with this version's script (administrators only can see it)."""
    r = _schtasks("/Query", "/TN", FAN_TASK, "/XML")
    if r.returncode != 0:
        return False
    for enc in ("utf-16", "utf-8", "mbcs"):
        try:
            text = r.stdout.decode(enc)
        except UnicodeDecodeError:
            continue
        if "<Task" in text:
            return escape(_task_args()) in text or _task_args() in text
    return False


def ensure_task():
    """Create (or update) the fan task and start it. Administrator only. Returns True when it runs."""
    if not task_current():
        _schtasks("/End", "/TN", FAN_TASK)  # an older version may be running: replace it
        fd, path = tempfile.mkstemp(suffix=".xml")
        try:
            with os.fdopen(fd, "w", encoding="utf-16") as f:
                f.write(_task_xml())
            if _schtasks("/Create", "/TN", FAN_TASK, "/XML", path, "/F").returncode != 0:
                return False
        finally:
            os.remove(path)
    return _schtasks("/Run", "/TN", FAN_TASK).returncode == 0  # already running: nothing happens


def remove_command():
    """What uninstall runs as administrator: the task, then its registry key (Clearspace has nothing else there)."""
    return (f'/c schtasks /End /TN "{FAN_TASK}" & schtasks /Delete /TN "{FAN_TASK}" /F & '
            f'reg delete "HKLM\\{REG_KEY}" /f /reg:64')


def task_set_up():
    """True if the fan task ran since Windows started (a normal user cannot see a SYSTEM task)."""
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REG_KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            winreg.QueryValueEx(k, "Task")
        return True
    except OSError:
        return False


def _live():
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, REG_KEY, 0, winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as k:
            state = json.loads(winreg.QueryValueEx(k, REG_VALUE)[0])
        return state if isinstance(state, dict) else None
    except (OSError, ValueError, TypeError):
        return None


def speeds(state, max_age=10):
    """The fan speeds in a state, if they were read in the last few seconds."""
    if not state or not 0 <= time.time() - float(state.get("at") or 0) <= max_age:
        return []
    return [int(r) for r in state.get("rpm") or [] if r]


def run_cli(action):
    """Clearspace.exe --fan toggle | max-on | max-off | read | install (started with a UAC prompt by the monitor).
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
    elif action == "install":
        return 0 if ensure_task() else 1
    else:
        return 2
    return 0 if state is not None else 1

