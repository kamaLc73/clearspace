"""Programs that start when you sign in, and turning them on or off.

Sources (the same ones Task Manager's Startup apps page shows):
  Run keys           HKCU and HKLM ...\\CurrentVersion\\Run (and the 32-bit HKLM view)
  Startup folders    your own and the one for all users
  Store apps         startup tasks declared by packaged apps
  Scheduled tasks    tasks (outside the Microsoft folder) that run at sign-in or at boot
  Services           services from other publishers set to start automatically

On/off works like Task Manager: the entry itself is kept and Windows is told to skip it
(StartupApproved values for Run keys and folders, the task's State for Store apps). Turning an
item off never deletes anything, and turning it on again restores it exactly.
Entries for all users live in HKLM, so changing them needs administrator permission.
Scheduled tasks are enabled or disabled. A service is never disabled: turning it off sets it to
start only when a program asks for it (Manual), and turning it on restores the start type it had.
"""
import json
import re
import os
import struct
import subprocess
import time
import winreg
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor

from clearspace.core import cleaner
from clearspace.core import icons
from clearspace.core import winapi
from clearspace.clean.apps import _powershell, split_command

RUN = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN32 = r"Software\WOW6432Node\Microsoft\Windows\CurrentVersion\Run"
APPROVED = r"Software\Microsoft\Windows\CurrentVersion\Explorer\StartupApproved"
APPMODEL = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\SystemAppData"
USER_FOLDER = os.path.join(os.environ.get("APPDATA", ""), r"Microsoft\Windows\Start Menu\Programs\Startup")
COMMON_FOLDER = os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), r"Microsoft\Windows\Start Menu\Programs\StartUp")
HIVES = {"HKCU": winreg.HKEY_CURRENT_USER, "HKLM": winreg.HKEY_LOCAL_MACHINE}
REG_EXE = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "reg.exe")
NO_WINDOW = 0x08000000
# Store app startup task states: 0 off (default), 1 off (by you), 2 on, 3 off by policy, 4 on by policy
STORE_STATES = {0: False, 1: False, 2: True, 3: False, 4: True}
SERVICES_FILE = os.path.join(cleaner.DATA_DIR, "startup_services.json")  # services we set to Manual
SCHTASKS = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "schtasks.exe")
SC = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "System32", "sc.exe")

# Three PowerShell runs at once (each takes a second or more to start), so the list shows sooner.
PS_LINKS_TASKS = r"""
$ErrorActionPreference = 'SilentlyContinue'
$sh = New-Object -ComObject WScript.Shell
$lnks = @{}
$list = $env:CS_LNKS | ConvertFrom-Json
foreach ($p in $list) { $l = $sh.CreateShortcut($p); $lnks[$p] = @($l.TargetPath, $l.Arguments) }
# Task Scheduler's own COM interface: the same tasks as Get-ScheduledTask, several times faster.
$STATES = @{ 0 = 'Unknown'; 1 = 'Disabled'; 2 = 'Queued'; 3 = 'Ready'; 4 = 'Running' }
$tasks = @()
$svc = New-Object -ComObject Schedule.Service
$svc.Connect()
function Walk($folder) {
  foreach ($t in $folder.GetTasks(1)) {
    $d = $t.Definition
    $trig = @($d.Triggers | Where-Object { $_.Type -in 8, 9 })  # boot, logon
    if (-not $trig.Count) { continue }
    $a = @($d.Actions | Where-Object { $_.Type -eq 0 -and $_.Path })[0]  # start a program
    if (-not $a) { continue }
    $script:tasks += @{ path = $t.Path; name = $t.Name; state = $STATES[[int]$t.State]; exe = $a.Path;
                        args = $a.Arguments; user = [string]$d.Principal.UserId;
                        level = $(if ($d.Principal.RunLevel -eq 1) { 'Highest' } else { 'Limited' });
                        boot = [bool]($trig | Where-Object { $_.Type -eq 8 }) }
  }
  foreach ($f in $folder.GetFolders(0)) { if ($f.Path -ne '\Microsoft') { Walk $f } }
}
Walk ($svc.GetFolder('\'))
@{ lnks = $lnks; tasks = $tasks } | ConvertTo-Json -Depth 4 -Compress
"""
PS_SERVICES = r"""
$ErrorActionPreference = 'SilentlyContinue'
$mine = @($env:CS_SVCS | ConvertFrom-Json)
$svcs = @(Get-CimInstance Win32_Service | Where-Object { $_.StartMode -eq 'Auto' -or $mine -contains $_.Name } | ForEach-Object {
  @{ name = $_.Name; display = $_.DisplayName; state = [string]$_.State; mode = [string]$_.StartMode;
     delayed = [bool]$_.DelayedAutoStart; path = $_.PathName; pid = [int]$_.ProcessId } })
@{ services = $svcs } | ConvertTo-Json -Depth 4 -Compress
"""
PS_APP_NAMES = r"""
$ErrorActionPreference = 'SilentlyContinue'
$apps = @{}
foreach ($a in Get-StartApps) { $f = $a.AppID.Split('!')[0]; if (-not $apps.ContainsKey($f)) { $apps[$f] = $a.Name } }
@{ apps = $apps } | ConvertTo-Json -Depth 4 -Compress
"""
_app_names = {"at": 0.0, "names": {}}  # Store app names change rarely: asked again after 10 minutes


def _values(hive, path):
    try:
        with winreg.OpenKey(hive, path) as k:
            out = {}
            for i in range(winreg.QueryInfoKey(k)[1]):
                name, data, _ = winreg.EnumValue(k, i)
                out[name] = data
            return out
    except OSError:
        return {}


def _approval(hive, sub, name):
    """(enabled, time it was turned off or 0). No value means on."""
    data = _values(hive, f"{APPROVED}\\{sub}").get(name)
    if not isinstance(data, bytes) or not data:
        return True, 0
    off = bool(data[0] & 1)
    ft = struct.unpack("<Q", data[4:12])[0] if len(data) >= 12 else 0
    return not off, (ft / 1e7 - 11644473600) if off and ft else 0


def _approval_bytes(enable):
    if enable:
        return b"\x02" + b"\0" * 11
    return b"\x03\0\0\0" + struct.pack("<Q", int((time.time() + 11644473600) * 1e7))


def _ps_json(script, env=None):
    try:
        r = _powershell(script, env=env, timeout=90)
        return json.loads(r.stdout or "{}") or {}
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}


def _names(lnks, need_apps=True):
    fresh = time.time() - _app_names["at"] < 600
    with ThreadPoolExecutor(max_workers=3) as pool:
        lt = pool.submit(_ps_json, PS_LINKS_TASKS, {"CS_LNKS": json.dumps(lnks)})
        sv = pool.submit(_ps_json, PS_SERVICES, {"CS_SVCS": json.dumps(list(_our_services()))})
        ap = pool.submit(_ps_json, PS_APP_NAMES) if need_apps and not fresh else None
        a, b = lt.result(), sv.result()
        if ap is not None:
            names = ap.result().get("apps") or {}
            if names:
                _app_names.update(at=time.time(), names=names)
    return a.get("lnks") or {}, _app_names["names"], a.get("tasks") or [], b.get("services") or []


def _our_services():
    try:
        with open(SERVICES_FILE, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _save_our_services(d):
    os.makedirs(os.path.dirname(SERVICES_FILE), exist_ok=True)
    with open(SERVICES_FILE, "w", encoding="utf-8") as f:
        json.dump(d, f)


def _service_exe(path_name):
    exe, _ = split_command(path_name or "")
    return exe


def _plain(name):
    """Task names often end with the user's SID or a GUID; drop that for display."""
    name = re.sub(r"[-_ ]?(sid-)?S-1-5-21(-\d+)+.*$", "", name, flags=re.I)
    name = re.sub(r"(User)?(Core|UA)?\{[0-9A-F-]{36}\}$", "", name, flags=re.I)
    return name.strip(" -_") or name


def _usage(paths_of_procs):
    """Add up running processes per program path."""
    out = {}
    for p in winapi.processes():
        key = os.path.normcase(p["path"])
        u = out.setdefault(key, {"count": 0, "mem": 0, "cpu": 0.0, "read": 0, "started": 0})
        u["count"] += 1
        u["mem"] += p["mem"]
        u["cpu"] += p["cpu"]
        u["read"] += p["read"]
        u["started"] = min(u["started"] or p["created"], p["created"])
    return out


def boot_report():
    """Windows' boot diagnostics (administrator only): last boot time and programs that slowed it."""
    if not winapi.is_admin():
        return None
    q = "*[System[(EventID=100 or EventID=101 or EventID=103)]]"  # boot, slow program, slow service
    try:
        r = subprocess.run(["wevtutil", "qe", "Microsoft-Windows-Diagnostics-Performance/Operational",
                            f"/q:{q}", "/c:300", "/rd:true", "/f:xml"], capture_output=True, timeout=30,
                           creationflags=NO_WINDOW)
    except (OSError, subprocess.TimeoutExpired):
        return None
    return parse_boot_events(r.stdout.decode("utf-8", "replace"))


def parse_boot_events(xml_text):
    ns = {"e": "http://schemas.microsoft.com/win/2004/08/events/event"}
    report = {"boot_ms": 0, "boot_at": "", "slow": {}}
    try:
        root = ET.fromstring(f"<r>{xml_text}</r>")
    except ET.ParseError:
        return report
    for ev in root.findall("e:Event", ns):
        eid = ev.findtext("e:System/e:EventID", "", ns)
        when = ev.find("e:System/e:TimeCreated", ns)
        when = when.get("SystemTime", "")[:10] if when is not None else ""
        data = {d.get("Name"): (d.text or "") for d in ev.findall("e:EventData/e:Data", ns)}
        if eid == "100" and not report["boot_ms"]:
            report["boot_ms"], report["boot_at"] = int(data.get("BootTime") or 0), when
        elif eid in ("101", "103"):
            name = (data.get("Name") or data.get("FileName") or "").lower()
            if name:  # newest first; one file name can belong to several programs (updater.exe)
                report["slow"].setdefault(name, []).append({"ms": int(data.get("DegradationTime") or 0), "date": when,
                                                            "friendly": (data.get("FriendlyName") or "").strip()})
    return report


def match_slow(slow, exe, description):
    """The newest slow-startup record for this program, or None.

    Windows records only the file name and the file's description ("friendly name"). A record counts
    when both match, so another program's updater.exe is not blamed on this one."""
    events = (slow or {}).get(os.path.basename(exe or "").lower()) or []
    desc = (description or "").strip().lower()
    known = {e["friendly"].lower() for e in events if e["friendly"]}
    for e in events:
        f = e["friendly"].lower()
        if (desc and f == desc) or not known:
            return {"ms": e["ms"], "date": e["date"]}
    return None


def list_items():
    items = []
    # Run keys
    for hive_name, path, sub in (("HKCU", RUN, "Run"), ("HKLM", RUN, "Run"), ("HKLM", RUN32, "Run32")):
        hive = HIVES[hive_name]
        for name, cmd in _values(hive, path).items():
            if not isinstance(cmd, str) or not cmd.strip():
                continue
            exe, args = split_command(cmd)
            on, off_at = _approval(hive, sub, name)
            items.append({"id": f"run|{hive_name}|{sub}|{name}", "kind": "run", "entry": name, "command": cmd,
                          "exe": exe, "machine": hive_name == "HKLM", "enabled": on, "off_at": off_at,
                          "where": f"{hive_name}\\{path}"})
    # Startup folders
    lnks = []
    for folder, machine in ((USER_FOLDER, False), (COMMON_FOLDER, True)):
        try:
            names = [n for n in os.listdir(folder) if n.lower() != "desktop.ini"]
        except OSError:
            continue
        for n in names:
            full = os.path.join(folder, n)
            on, off_at = _approval(HIVES["HKLM" if machine else "HKCU"], "StartupFolder", n)
            items.append({"id": f"folder|{'HKLM' if machine else 'HKCU'}|StartupFolder|{n}", "kind": "folder",
                          "entry": n, "command": full, "exe": full, "machine": machine, "enabled": on,
                          "off_at": off_at, "where": folder})
            if n.lower().endswith(".lnk"):
                lnks.append(full)
    # Store apps
    stores = []
    for fam in _subkeys(winreg.HKEY_CURRENT_USER, APPMODEL):
        for task in _subkeys(winreg.HKEY_CURRENT_USER, f"{APPMODEL}\\{fam}"):
            st = _values(winreg.HKEY_CURRENT_USER, f"{APPMODEL}\\{fam}\\{task}").get("State")
            if isinstance(st, int) and st in STORE_STATES:
                stores.append({"id": f"store|{fam}|{task}", "kind": "store", "entry": task, "family": fam,
                               "icon": icons.family_logo(fam),
                               "command": "", "exe": "", "machine": False, "enabled": STORE_STATES[st],
                               "state": st, "off_at": 0, "where": f"HKCU\\{APPMODEL}\\{fam}\\{task}"})
    items += stores
    targets, app_names, tasks, services = _names(lnks, need_apps=bool(stores))
    me = os.environ.get("USERNAME", "").lower()
    for t in tasks:
        exe = os.path.expandvars((t.get("exe") or "").strip('"'))
        user = (t.get("user") or "").lower()
        items.append({"id": f"task|{t['path']}", "kind": "task", "entry": _plain(t["name"]), "task_name": t["name"],
                      "command": f'"{exe}" {t.get("args") or ""}'.strip(), "exe": exe,
                      "machine": t.get("level") == "Highest" or not (user == me or user.endswith("\\" + me)),
                      "enabled": t.get("state") != "Disabled", "off_at": 0, "where": "Task Scheduler: " + t["path"],
                      "trigger": "boot" if t.get("boot") else "sign-in"})
    ours = _our_services()
    for sv in services:
        exe = _service_exe(sv.get("path"))
        low = exe.lower()
        if "\\windows\\system32\\svchost.exe" in low or "\\windows\\syswow64\\svchost.exe" in low:
            continue
        on = sv.get("mode") == "Auto"
        if not on and sv["name"] not in ours:
            continue
        items.append({"id": f"service|{sv['name']}", "kind": "service", "entry": sv["name"],
                      "display": sv.get("display") or sv["name"], "command": sv.get("path") or "", "exe": exe,
                      "machine": True, "enabled": on, "off_at": 0, "pid": sv.get("pid") or 0,
                      "service_state": sv.get("state", ""), "delayed": sv.get("delayed", False),
                      "where": f"Services: {sv['name']}"})
    usage = _usage(None)
    by_pid = {}
    for proc in winapi.processes():
        by_pid[proc["pid"]] = proc
    report = boot_report()
    slow = (report or {}).get("slow", {})
    for it in items:
        if it["kind"] == "folder" and it["command"] in targets:
            tgt, args = (targets[it["command"]] + ["", ""])[:2]
            if tgt:
                it["exe"], it["command"] = tgt, f'"{tgt}" {args}'.strip()
        if it["kind"] == "store":
            fam = it["family"]
            it["name"] = app_names.get(fam) or fam.split("_")[0].split(".")[-1]
            it["publisher"] = ""
            it["locked"] = "Turned off by your organization" if it["state"] == 3 else \
                "Turned on by your organization" if it["state"] == 4 else ""
            prefix = "\\windowsapps\\" + fam.split("_")[0].lower() + "_"
            runs = [u for k, u in usage.items() if prefix in k]
        else:
            info = winapi.file_info(it["exe"]) if os.path.isfile(it["exe"]) else {}
            base = os.path.splitext(it["entry"])[0]
            it["name"] = info.get("description") or base
            if it["name"].lower() in ("", "launcher", "application", "app") or len(it["name"]) < 3:
                it["name"] = base
            it["publisher"] = info.get("company", "")
            if it["kind"] == "service":
                it["name"] = it["display"]
            elif it["kind"] == "task" and not info.get("description"):
                it["name"] = it["entry"]
            it["missing"] = it["kind"] in ("run", "task") and not os.path.isfile(it["exe"]) and not it["exe"].lower().endswith(
                ("rundll32.exe", "cmd.exe", "powershell.exe"))
            it["locked"] = ""
            runs = [usage[os.path.normcase(it["exe"])]] if os.path.normcase(it["exe"]) in usage else []
            if it["kind"] == "service" and not runs and it.get("pid") in by_pid:
                p = by_pid[it["pid"]]
                runs = [{"count": 1, "mem": p["mem"], "cpu": p["cpu"], "read": p["read"], "started": p["created"]}]
        it["running"] = {"count": sum(u["count"] for u in runs), "mem": sum(u["mem"] for u in runs),
                         "cpu": sum(u["cpu"] for u in runs), "read": sum(u["read"] for u in runs),
                         "started": min((u["started"] for u in runs), default=0)} if runs else None
        it["slowed"] = None if it["kind"] == "store" else match_slow(slow, it["exe"], info.get("description"))
    # Microsoft's own services and tasks are part of Windows or its apps: not listed (like Autoruns).
    items = [it for it in items if not (it["kind"] in ("service", "task") and (
        it["publisher"].lower().startswith("microsoft") or it["publisher"].startswith("Windows (R)")))]
    seen = {}
    for it in items:
        seen[it["name"].lower()] = seen.get(it["name"].lower(), 0) + 1
    for it in items:  # two entries with one name (Spotify has two startup tasks): tell them apart
        if seen[it["name"].lower()] > 1 and it["entry"].lower() != it["name"].lower():
            it["name"] += f" ({os.path.splitext(it['entry'])[0]})"
    return {"items": items, "admin": winapi.is_admin(), "boot": report, "booted": winapi.boot_time()}


def _subkeys(hive, path):
    try:
        with winreg.OpenKey(hive, path) as k:
            return [winreg.EnumKey(k, i) for i in range(winreg.QueryInfoKey(k)[0])]
    except OSError:
        return []


def set_enabled(item_id, enable, approved_root=APPROVED, appmodel_root=APPMODEL):
    """Turn one item on or off. Returns (ok, message)."""
    kind, *rest = item_id.split("|")
    if kind == "store":
        fam, task = rest
        key = f"{appmodel_root}\\{fam}\\{task}"
        st = _values(winreg.HKEY_CURRENT_USER, key).get("State")
        if st not in (0, 1, 2):
            return False, "This startup task is set by your organization and can't be changed here."
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key, 0, winreg.KEY_SET_VALUE) as k:
            winreg.SetValueEx(k, "State", 0, winreg.REG_DWORD, 2 if enable else 1)
        return True, ""
    if kind == "task":
        path = "|".join(rest)
        if not path.startswith("\\") or '"' in path or path.lower().startswith("\\microsoft\\"):
            raise ValueError("Unknown startup item")
        flag = "/ENABLE" if enable else "/DISABLE"
        r = subprocess.run([SCHTASKS, "/Change", "/TN", path, flag], capture_output=True, creationflags=NO_WINDOW)
        if r.returncode == 0:
            return True, ""
        return _elevated(SCHTASKS, f'/Change /TN "{path}" {flag}')
    if kind == "service":
        name = "|".join(rest)
        if not re.fullmatch(r"[\w .\-{}$@#]+", name):
            raise ValueError("Unknown startup item")
        ours = _our_services()
        if enable:
            mode = ours.get(name, "auto")
        else:
            mode = "delayed-auto" if _service_delayed(name) else "auto"
        ok, msg = _elevated(SC, f'config "{name}" start= {mode if enable else "demand"}', direct=winapi.is_admin())
        if ok:
            if enable:
                ours.pop(name, None)
            else:
                ours.setdefault(name, mode)
            _save_our_services(ours)
        return ok, msg
    if kind not in ("run", "folder") or len(rest) != 3:
        raise ValueError("Unknown startup item")
    hive_name, sub, name = rest
    if hive_name not in HIVES or sub not in ("Run", "Run32", "StartupFolder") or '"' in name:
        raise ValueError("Unknown startup item")
    data = _approval_bytes(enable)
    key = f"{approved_root}\\{sub}"
    if hive_name == "HKCU" or winapi.is_admin():
        with winreg.CreateKeyEx(HIVES[hive_name], key, 0, winreg.KEY_SET_VALUE | winreg.KEY_WOW64_64KEY) as k:
            winreg.SetValueEx(k, name, 0, winreg.REG_BINARY, data)
        return True, ""
    params = f'add "{hive_name}\\{key}" /v "{name}" /t REG_BINARY /d {data.hex()} /f /reg:64'
    proc = winapi.start_elevated(REG_EXE, params)
    if proc is None:
        return False, ("Administrator permission was not given." if winapi.last_start_error() == 1223
                       else f"Could not start (error {winapi.last_start_error()}).")
    code = None
    for _ in range(240):
        code = proc.poll(500)
        if code is not None:
            break
    if code != 0:
        return False, "Windows refused the change." if code is not None else "Still waiting for the change."
    return True, ""


def _service_delayed(name):
    v = _values(winreg.HKEY_LOCAL_MACHINE, rf"SYSTEM\CurrentControlSet\Services\{name}").get("DelayedAutostart")
    return v == 1


def _elevated(exe, params, direct=False):
    """Run a Windows tool as administrator and wait. Returns (ok, message)."""
    if direct:
        r = subprocess.run(f'"{exe}" {params}', capture_output=True, creationflags=NO_WINDOW)
        return (True, "") if r.returncode == 0 else (False, "Windows refused the change.")
    proc = winapi.start_elevated(exe, params)
    if proc is None:
        return False, ("Administrator permission was not given." if winapi.last_start_error() == 1223
                       else f"Could not start (error {winapi.last_start_error()}).")
    code = None
    for _ in range(240):
        code = proc.poll(500)
        if code is not None:
            break
    if code != 0:
        return False, "Windows refused the change." if code is not None else "Still waiting for the change."
    return True, ""


def toggle(item_id, enable, name=""):
    ok, msg = set_enabled(item_id, enable)
    if ok:
        cleaner.log_action("startup", name=f"{'Turned on' if enable else 'Turned off'}: {name or item_id.split('|')[-1]}",
                           item=item_id, enabled=enable)
    return {"ok": ok, "message": msg}
