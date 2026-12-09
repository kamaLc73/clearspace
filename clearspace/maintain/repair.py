"""Repair Windows: the system file and disk checks Windows ships with, network fixes, Windows
Security status and scans, drive optimization, restore points and power plans.

Every tool here is a Windows command (sfc, DISM, chkdsk, defrag, netsh, ipconfig, MpCmdRun,
powercfg); Clearspace only starts it and shows its output.
"""
import json
import os
import re
import winreg

from clearspace.core import cleaner
from clearspace.core import tasks
from clearspace.core import winapi

DEFENDER = os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Windows Defender", "MpCmdRun.exe")
S32 = tasks.SYS32
GUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
WINDOWS_PLANS = {"381b4222-f694-41f0-9685-ff5bb260df2e", "8c5e7fda-e8bf-4a96-9a85-a6e23a8c635c",
                 "a1841308-3541-4fab-bc81-f71556f20b4a", "e9a42b02-d5df-448d-aa00-03f14749eb61"}

# id: (name, needs admin, what Windows runs; {drive} is filled in)
TOOLS = {
    "dism": ("Repair the Windows image (DISM)", True,
             f'"{S32}\\dism.exe" /Online /Cleanup-Image /RestoreHealth'),
    "sfc": ("Check system files (SFC)", True, f'"{S32}\\sfc.exe" /scannow'),
    "chkdsk": ("Check the disk for errors", True, f'"{S32}\\chkdsk.exe" {{drive}} /scan'),
    "optimize": ("Optimize the drive", True, f'"{S32}\\defrag.exe" {{drive}} /O /U /V'),
    "dns": ("Clear the DNS cache", False, f'"{S32}\\ipconfig.exe" /flushdns'),
    "netreset": ("Reset the network settings", True,
                 f'"{S32}\\netsh.exe" winsock reset && "{S32}\\netsh.exe" int ip reset && "{S32}\\ipconfig.exe" /flushdns'),
    "scan": ("Quick virus scan (Microsoft Defender)", False, f'"{DEFENDER}" -Scan -ScanType 1'),
    "signatures": ("Update virus definitions", False, f'"{DEFENDER}" -SignatureUpdate'),
    "audio": ("Restart Windows audio", True, None),
    "restore_point": ("Create a restore point", True, None),
}
RESTART_NOTE = {"netreset": "Restart Windows to finish."}

PS_RESTORE_POINT = r"""
$before = @(Get-ComputerRestorePoint | Sort-Object CreationTime | Select-Object -Last 1)
Checkpoint-Computer -Description 'Clearspace' -RestorePointType MODIFY_SETTINGS -WarningAction SilentlyContinue
$after = @(Get-ComputerRestorePoint | Sort-Object CreationTime | Select-Object -Last 1)
$new = $after.Count -and (-not $before.Count -or $after[0].SequenceNumber -ne $before[0].SequenceNumber)
Save @{ created = [bool]$new; last = $(if ($after.Count) { [Management.ManagementDateTimeConverter]::ToDateTime($after[0].CreationTime).ToString('yyyy-MM-dd HH:mm') } else { '' }) }
"""

PS_SECURITY = r"""
$av = @(); try { $av = @(Get-CimInstance -Namespace root/SecurityCenter2 -ClassName AntiVirusProduct |
  ForEach-Object { @{ name = [string]$_.displayName; state = [int]$_.productState } }) } catch {}
$fw = @(); try { $fw = @(Get-NetFirewallProfile | ForEach-Object { @{ name = [string]$_.Name; on = [bool]$_.Enabled } }) } catch {}
$mp = $null; try { $s = Get-MpComputerStatus; $mp = @{ mode = [string]$s.AMRunningMode; realtime = [bool]$s.RealTimeProtectionEnabled;
  signatures = $s.AntivirusSignatureLastUpdated.ToString('yyyy-MM-dd HH:mm');
  quick = $(if ($s.QuickScanEndTime) { $s.QuickScanEndTime.ToString('yyyy-MM-dd HH:mm') } else { '' });
  full = $(if ($s.FullScanEndTime) { $s.FullScanEndTime.ToString('yyyy-MM-dd HH:mm') } else { '' }) } } catch {}
$plans = (& "$env:SystemRoot\System32\powercfg.exe" /list) -join "`n"
Save @{ av = $av; firewall = $fw; defender = $mp; plans = $plans }
"""


def _plans(text):
    plans = []
    for line in (text or "").split("\n"):
        m = re.search(r"([0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12})\s+\((.*)\)\s*(\*)?\s*$", line)
        if m:
            guid = m.group(1).lower()
            plans.append({"guid": guid, "name": m.group(2), "active": bool(m.group(3)),
                          "windows": guid in WINDOWS_PLANS})
    return plans


def _game_mode():
    """Game Mode is on unless the user turned it off (Windows' default since 2019)."""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\GameBar") as k:
            return winreg.QueryValueEx(k, "AutoGameModeEnabled")[0] != 0
    except OSError:
        return True


class Repair:
    def __init__(self):
        self.job = tasks.Job("A repair tool")
        self.last = {}  # tool id -> its last result

    def status(self):
        drives = [d for d in winapi.list_drives() if d["fs"].upper() in ("NTFS", "REFS")]
        return {"admin": winapi.is_admin(), "job": self.job.status(), "last": self.last,
                "drives": [{"root": d["root"][:2], "label": d["label"], "fs": d["fs"]} for d in drives],
                "system_drive": os.environ.get("SystemDrive", "C:").upper(), "defender_cli": os.path.isfile(DEFENDER),
                "tools": {k: {"name": v[0], "admin": v[1]} for k, v in TOOLS.items()}}

    def security(self):
        data = tasks.query(PS_SECURITY, timeout=60) or {}
        for a in data.get("av", []):
            st = a.pop("state")
            a["on"] = (st >> 12) & 0xF == 1
            a["current"] = (st >> 4) & 0xF == 0
        data["plans"] = _plans(data.get("plans"))
        data["game_mode"] = _game_mode()
        return data

    # ------------------------------------------------------------ tools
    def run(self, tool, drive=""):
        if tool not in TOOLS:
            raise ValueError("Unknown tool")
        if tool in ("chkdsk", "optimize"):
            known = {d["root"][:2].upper() for d in winapi.list_drives() if d["fs"].upper() in ("NTFS", "REFS")}
            drive = (drive or "")[:2].upper()
            if drive not in known:
                raise ValueError("Choose an NTFS drive from the list.")
        if tool in ("scan", "signatures") and not os.path.isfile(DEFENDER):
            raise ValueError("Microsoft Defender is not installed on this PC.")
        self.job.start(tool, self._run, tool, drive)

    def _run(self, job, tool, drive):
        name, admin, line = TOOLS[tool]
        job.stage = f"{name}: waiting for administrator permission" if admin and not winapi.is_admin() else name

        def poll(text):
            job.stage = name
            job.output = tasks.tail(text, 8)
            job.percent = tasks.percent(text)
        try:
            if tool == "audio":
                code, text = tasks.ps_script("Restart-Service -Name AudioEndpointBuilder -Force\n"
                                             "Start-Service -Name Audiosrv\nSave @{ ok = $true }", admin=True)
                ok, message = code == 0, "Windows audio was restarted." if code == 0 else _error(text)
            elif tool == "restore_point":
                code, text = tasks.ps_script(PS_RESTORE_POINT, admin=True)
                data = _json(text)
                if "error" in data or code != 0:
                    ok, message = False, data.get("error") or text or "Windows could not create it. " \
                        "Turn on System Protection for the system drive."
                elif data.get("created"):
                    ok, message = True, f"Created a restore point ({data['last']})."
                else:
                    ok, message = True, (f"Windows made none: it allows one a day, and the last is from {data['last']}."
                                         if data.get("last") else "Windows made none. Turn on System Protection.")
            else:
                code, text = tasks.run(line.format(drive=drive), admin=admin, on_poll=poll)
                ok = code == 0
                job.output = tasks.tail(text, 8)
                message = _summary(tool, code, text)
        except PermissionError as e:
            ok, message = False, str(e)
        result = {"ok": ok, "message": message, "tool": tool, "drive": drive}
        self.last[tool] = result
        cleaner.log_action("repair", name=name + (f" {drive}" if drive else ""), ok=ok)
        return result

    # ------------------------------------------------------------ power plans
    def set_plan(self, guid):
        plans = {p["guid"]: p for p in self.security()["plans"]}
        if guid not in plans or not GUID.match(guid):
            raise ValueError("That power plan is gone. Refresh the list.")
        code, text = tasks.run(f'"{S32}\\powercfg.exe" /setactive {guid}')
        if code != 0:
            raise RuntimeError(text or f"powercfg stopped with code {code}.")
        cleaner.log_action("system_setting", name=f"Power plan: {plans[guid]['name']}")

    def delete_plan(self, guid):
        plans = {p["guid"]: p for p in self.security()["plans"]}
        p = plans.get(guid)
        if not p or not GUID.match(guid):
            raise ValueError("That power plan is gone. Refresh the list.")
        if p["active"] or p["windows"]:
            raise ValueError("The active plan and the plans that come with Windows are kept.")
        code, text = tasks.run(f'"{S32}\\powercfg.exe" /delete {guid}')
        if code != 0:
            raise RuntimeError(text or f"powercfg stopped with code {code}.")
        cleaner.log_action("system_setting", name=f"Removed power plan: {p['name']}")


def _json(text):
    try:
        data = json.loads(text)
        return data if isinstance(data, dict) else {}
    except ValueError:
        return {}


def _error(text):
    return _json(text).get("error") or text or "It did not work."


def _summary(tool, code, text):
    """The command's own last line says best how it went (sfc, DISM, chkdsk and defrag end with a verdict)."""
    lines = [x.strip() for x in text.split("\n") if x.strip() and not re.fullmatch(r"[\[\]=\s\d.%-]+", x.strip())]
    last = lines[-1] if lines else ""
    if code == 0:
        return " ".join(x for x in (last or "Finished.", RESTART_NOTE.get(tool, "")) if x)
    return f"{last} (code {code})" if last else f"It stopped with code {code}."
