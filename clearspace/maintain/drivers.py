"""Drivers and devices: driver updates, devices with problems, the driver store (old versions,
backup, restore), devices that are no longer connected, and this PC.

Driver updates work like a driver updater app: every device's hardware ID is looked up in the
Microsoft Update Catalog (the library Windows Update installs drivers from), and a driver newer than
the installed one (higher version, not older) is offered. Installing downloads it from Microsoft's
download servers only, checks the file's hash, makes a restore point, backs up the driver in use,
then installs with pnputil. Windows itself refuses drivers that are not signed.
"""
import datetime
import hashlib
import html
import json
import os
import re
import shutil
import struct
import subprocess
import threading
import time
import urllib.parse
import urllib.request
import uuid
import winreg
from concurrent.futures import ThreadPoolExecutor

from clearspace.core import cleaner
from clearspace.core import tasks
from clearspace.core import winapi

DRIVER_STORE = os.path.join(tasks.SYS32, "DriverStore", "FileRepository")
PNPUTIL = os.path.join(tasks.SYS32, "pnputil.exe")

# Device Manager's problem codes, in plain words (learn.microsoft.com: "Device Manager error codes").
PROBLEMS = {
    1: "Windows could not set it up. Update or reinstall its driver.",
    3: "Its driver may be damaged, or Windows is low on memory. Reinstall or update the driver.",
    10: "It could not start. Update its driver, or unplug it and plug it in again.",
    12: "It can't get the resources it needs because another device uses them. "
        "Turn off a device you don't use, or check the BIOS settings.",
    14: "It needs a restart of Windows to work.",
    16: "Windows can't find all the resources it uses. Check the BIOS settings or the maker's guide.",
    18: "Its driver needs to be installed again.",
    19: "Its settings in the registry are damaged. Uninstall it in Device Manager, then scan for hardware changes.",
    21: "Windows is removing it. Restart Windows.",
    22: "It is turned off. Turn it on if you need it.",
    24: "It is not connected, or its driver is missing.",
    28: "No driver is installed for it. Look for one in Updates, or on the maker's website.",
    29: "It is turned off in the BIOS (UEFI) settings.",
    31: "Windows could not load its driver. Update or reinstall the driver.",
    32: "Its driver is turned off. Reinstall the driver.",
    33: "Windows can't tell which resources it needs. This often means the hardware is failing.",
    34: "Windows can't work out its settings. See the maker's guide.",
    35: "The PC's firmware lacks information for it. Update the BIOS (UEFI).",
    36: "It asks for a resource the BIOS gave to something else. Check the BIOS settings.",
    37: "Its driver failed to start. Reinstall the driver.",
    38: "An earlier copy of its driver is still loaded. Restart Windows.",
    39: "Its driver is missing or damaged. Reinstall or update the driver.",
    40: "Its driver's settings in the registry are wrong. Reinstall the driver.",
    41: "Its driver loaded but can't find the hardware. Reconnect it, or uninstall it and scan for hardware changes.",
    42: "Windows found it twice. Restart Windows.",
    43: "It reported a problem and Windows stopped it. Unplug it and plug it in again, or update its driver.",
    44: "A program or service turned it off. Restart Windows.",
    46: "Windows is shutting down. It will work after a restart.",
    47: "It was prepared for safe removal. Unplug it and plug it in again.",
    48: "Windows blocked its driver because of known problems with it. Get a newer driver.",
    49: "The registry is too large for more devices. Remove devices that are no longer connected.",
    50: "Windows could not apply all of its settings. Restart Windows.",
    51: "It is waiting for another device to start.",
    52: "Its driver is not signed, so Windows won't load it. Get a signed driver from the maker.",
    53: "It is reserved for the Windows kernel debugger.",
    54: "It failed and is being reset.",
    56: "Windows is still setting it up. Restart Windows if this stays.",
}
# Devices that are not connected now but still matter: removing these would unpair Bluetooth
# devices, or remove things Windows recreates on its own.
KEEP_CLASSES = {"bluetooth", "audioendpoint", "softwaredevice", "volumesnapshot", "volume", "printqueue",
                "system", "computer", "processor", "firmware", "securitydevices", "softwarecomponent",
                "extension", "biometric", "hdc", "scsiadapter", "keyboard", "mouse"}
KEEP_PREFIXES = ("BTHENUM\\", "BTHLE\\", "BTHLEDEVICE\\", "BTH\\", "SWD\\", "ROOT\\", "ACPI\\", "HTREE\\",
                 "STORAGE\\VOLUME", "SW\\", "UMB\\", "BTHHFENUM\\", "BTHMODEM\\")
# Graphics drivers: Windows Update often has an older one than the maker. NVIDIA, AMD and Intel have
# no public service that says which driver is newest, so Clearspace shows the installed driver and
# its age, and opens the maker's own app (which checks and installs) or the maker's driver page.
_PF = os.environ.get("ProgramFiles", r"C:\Program Files")
GPU_VENDORS = {
    "10DE": {"name": "NVIDIA", "page": "https://www.nvidia.com/en-us/drivers/", "apps": [
        ("NVIDIA app", os.path.join(_PF, "NVIDIA Corporation", "NVIDIA app", "CEF", "NVIDIA app.exe")),
        ("GeForce Experience", os.path.join(_PF, "NVIDIA Corporation", "NVIDIA GeForce Experience",
                                            "NVIDIA GeForce Experience.exe"))]},
    "1002": {"name": "AMD", "page": "https://www.amd.com/en/support/download/drivers.html", "apps": [
        ("AMD Software", os.path.join(_PF, "AMD", "CNext", "CNext", "RadeonSoftware.exe"))]},
    "8086": {"name": "Intel", "page": "https://www.intel.com/content/www/us/en/support/detect.html", "apps": [
        ("Intel Graphics Software", os.path.join(_PF, "Intel", "Intel Graphics Software", "IntelGraphicsSoftware.exe"))]},
}
PS_GPUS = r"""
Save @(Get-CimInstance Win32_VideoController | ForEach-Object { @{ name = [string]$_.Name; driver = [string]$_.DriverVersion;
  date = $(if ($_.DriverDate) { $_.DriverDate.ToString('yyyy-MM-dd') } else { '' }); pnp = [string]$_.PNPDeviceID } })
"""


def nvidia_version(driver):
    """Windows shows NVIDIA drivers as 32.0.15.6094; NVIDIA calls that one 560.94."""
    digits = "".join(driver.split(".")[-2:])
    return f"{digits[-5:-2]}.{digits[-2:]}" if len(digits) >= 5 and digits.isdigit() else driver


def graphics():
    items = []
    for g in tasks.query(PS_GPUS, timeout=60) or []:
        m = re.search(r"VEN_([0-9A-F]{4})", g.get("pnp", ""), re.I)
        vid = m.group(1).upper() if m else ""
        v = GPU_VENDORS.get(vid)
        if not v:
            continue  # Microsoft Basic Display, remote desktop and virtual adapters
        app = next((n for n, path in v["apps"] if os.path.isfile(path)), "")
        age = None
        if g.get("date"):
            age = (datetime.date.today() - datetime.date.fromisoformat(g["date"])).days
        items.append({"name": g["name"], "vendor": v["name"], "vid": vid, "driver": g["driver"],
                      "version": nvidia_version(g["driver"]) if vid == "10DE" else g["driver"],
                      "date": g.get("date", ""), "age_days": age, "app": app})
    return {"items": items}


def open_vendor(vid, kind):
    """Open the maker's app, or its driver page. Only the fixed places above."""
    import webbrowser
    v = GPU_VENDORS[vid]
    if kind == "app":
        for _, path in v["apps"]:
            if os.path.isfile(path):
                os.startfile(path)
                return
        raise ValueError(f"No {v['name']} app is installed.")
    webbrowser.open(v["page"])


INSTANCE_ID = re.compile(r"^[A-Za-z0-9_\\&.\-{}#: ]{3,400}$")


def _class_names():
    names = {}
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Class") as k:
            for i in range(winreg.QueryInfoKey(k)[0]):
                guid = winreg.EnumKey(k, i)
                try:
                    with winreg.OpenKey(k, guid) as g:
                        names[guid.lower()] = str(winreg.QueryValueEx(g, "Class")[0])
                except OSError:
                    pass
    except OSError:
        pass
    return names


def _infs_in_use():
    """Driver packages (oemNN.inf) set on any device, connected now or not."""
    used = set()
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Class") as k:
        for i in range(winreg.QueryInfoKey(k)[0]):
            try:
                with winreg.OpenKey(k, winreg.EnumKey(k, i)) as g:
                    for j in range(winreg.QueryInfoKey(g)[0]):
                        try:
                            with winreg.OpenKey(g, winreg.EnumKey(g, j)) as inst:
                                used.add(str(winreg.QueryValueEx(inst, "InfPath")[0]).lower())
                        except OSError:
                            pass
            except OSError:
                pass
    return used


def _folder_size(path):
    total = 0
    for root, _, files in os.walk(path):
        for f in files:
            try:
                total += os.path.getsize(os.path.join(root, f))
            except OSError:
                pass
    return total


def _vkey(p):
    return tuple(int(x) for x in p["version"].split(".")), p["date"]


def driver_store():
    """Third-party driver packages, from the driver database Windows keeps in the registry.

    A package is marked old only if a newer version of the same driver (same file name, maker,
    device class and extension) is in the store too, and no device uses it."""
    classes = _class_names()
    used = _infs_in_use()
    pkgs = []
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\DriverDatabase\DriverPackages") as root:
        for i in range(winreg.QueryInfoKey(root)[0]):
            folder = winreg.EnumKey(root, i)
            try:
                with winreg.OpenKey(root, folder) as k:
                    oem = str(winreg.QueryValueEx(k, "")[0]).lower()
                    if not re.fullmatch(r"oem\d+\.inf", oem):
                        continue
                    blob = bytes(winreg.QueryValueEx(k, "Version")[0])

                    def value(name, default=""):
                        try:
                            return winreg.QueryValueEx(k, name)[0]
                        except OSError:
                            return default
                    provider, original, signer = str(value("Provider")), str(value("InfName")), str(value("SignerName"))
                    ext = value("ExtensionId", b"")
            except OSError:
                continue
            if len(blob) < 40:
                continue
            guid = "{" + str(uuid.UUID(bytes_le=blob[8:24])) + "}"
            filetime = struct.unpack("<Q", blob[24:32])[0]
            date = (datetime.datetime(1601, 1, 1) + datetime.timedelta(microseconds=filetime // 10)).strftime("%Y-%m-%d")
            ver = struct.unpack("<Q", blob[32:40])[0]
            pkgs.append({"inf": oem, "original": original, "provider": provider, "class": classes.get(guid, guid),
                         "guid": guid, "date": date, "version": ".".join(str((ver >> s) & 0xFFFF) for s in (48, 32, 16, 0)),
                         "signer": signer, "folder": folder, "ext": bytes(ext).hex() if isinstance(ext, bytes) else str(ext),
                         "in_use": oem in used, "size": _folder_size(os.path.join(DRIVER_STORE, folder)),
                         "old": False, "newer": ""})
    groups = {}
    for p in pkgs:
        groups.setdefault((p["original"].lower(), p["provider"].lower(), p["guid"], p["ext"]), []).append(p)
    for group in groups.values():
        if len(group) < 2:
            continue
        newest = max(group, key=_vkey)
        for p in group:
            if p is not newest and _vkey(p) < _vkey(newest) and not p["in_use"]:
                p["old"], p["newer"] = True, f"{newest['version']} ({newest['date']}, {newest['inf']})"
    for p in pkgs:
        del p["ext"]
    return sorted(pkgs, key=lambda p: (p["provider"].lower(), p["original"].lower(), _vkey(p)))


PS_PROBLEMS = r"""
$list = @(Get-CimInstance Win32_PnPEntity -Filter 'ConfigManagerErrorCode <> 0 AND ConfigManagerErrorCode <> 45' |
  ForEach-Object { @{ name = [string]$_.Name; cls = [string]$_.PNPClass; id = [string]$_.DeviceID;
                      code = [int]$_.ConfigManagerErrorCode; maker = [string]$_.Manufacturer } })
Save $list
"""

PS_GHOSTS = r"""
$keepClasses = $env:CS_KEEP_CLASSES -split ','
$keepPrefixes = $env:CS_KEEP_PREFIXES -split ','
$all = @(Get-PnpDevice | Where-Object { -not $_.Present })
$list = @($all | Where-Object {
  $id = $_.InstanceId
  -not ($keepClasses -contains ([string]$_.Class).ToLower()) -and -not ($keepPrefixes | Where-Object { $id.StartsWith($_, 'OrdinalIgnoreCase') }) -and
  $id -notmatch '00805F9B34FB'  # Bluetooth devices (their IDs carry the Bluetooth base UUID)
})
$seen = @{}
if ($list.Count) {
  $list | Get-PnpDeviceProperty -KeyName DEVPKEY_Device_LastArrivalDate -ErrorAction SilentlyContinue |
    ForEach-Object { if ($_.Data) { $seen[$_.InstanceId] = $_.Data.ToString('yyyy-MM-dd') } }
}
Save @{ total = $all.Count; items = @($list | ForEach-Object {
  @{ name = [string]$_.FriendlyName; cls = [string]$_.Class; id = [string]$_.InstanceId; seen = [string]$seen[$_.InstanceId] } }) }
"""

PS_SYSINFO = r"""
$cs = Get-CimInstance Win32_ComputerSystem; $os = Get-CimInstance Win32_OperatingSystem
$bios = Get-CimInstance Win32_BIOS; $board = Get-CimInstance Win32_BaseBoard
$cv = Get-ItemProperty 'HKLM:\SOFTWARE\Microsoft\Windows NT\CurrentVersion'
Save @{
  maker = [string]$cs.Manufacturer; model = [string]$cs.Model; ram = [int64]$cs.TotalPhysicalMemory
  os = [string]$os.Caption; release = [string]$cv.DisplayVersion; build = "$($os.BuildNumber).$($cv.UBR)"
  installed = $os.InstallDate.ToString('yyyy-MM-dd'); boot = $os.LastBootUpTime.ToString('yyyy-MM-dd HH:mm')
  bios = "$($bios.Manufacturer) $($bios.SMBIOSBIOSVersion)"; bios_date = $(if ($bios.ReleaseDate) { $bios.ReleaseDate.ToString('yyyy-MM-dd') } else { '' })
  board = "$($board.Manufacturer) $($board.Product)"
  cpus = @(Get-CimInstance Win32_Processor | ForEach-Object { @{ name = ([string]$_.Name).Trim(); cores = [int]$_.NumberOfCores;
    threads = [int]$_.NumberOfLogicalProcessors; mhz = [int]$_.MaxClockSpeed } })
  gpus = @(Get-CimInstance Win32_VideoController | ForEach-Object { @{ name = [string]$_.Name; driver = [string]$_.DriverVersion;
    date = $(if ($_.DriverDate) { $_.DriverDate.ToString('yyyy-MM-dd') } else { '' }); mode = [string]$_.VideoModeDescription } })
  memory = @(Get-CimInstance Win32_PhysicalMemory | ForEach-Object { @{ size = [int64]$_.Capacity; speed = [int]$_.ConfiguredClockSpeed;
    maker = ([string]$_.Manufacturer).Trim(); slot = [string]$_.DeviceLocator } })
  battery = @(Get-CimInstance Win32_Battery | ForEach-Object { @{ name = [string]$_.Name; charge = [int]$_.EstimatedChargeRemaining } })
}
"""

# Disks and network adapters each take seconds (their PowerShell modules load slowly): asked at the
# same time as the rest.
PS_DISKS = r"""
$disks = @(); try { $disks = @(Get-PhysicalDisk | ForEach-Object { @{ name = [string]$_.FriendlyName;
  media = [string]$_.MediaType; bus = [string]$_.BusType; size = [int64]$_.Size; health = [string]$_.HealthStatus } }) } catch {}
Save @{ disks = $disks }
"""
PS_NETS = r"""
$nets = @(); try { $nets = @(Get-NetAdapter -Physical | ForEach-Object { @{ name = [string]$_.InterfaceDescription;
  status = [string]$_.Status; speed = [string]$_.LinkSpeed } }) } catch {}
Save @{ nets = $nets }
"""

CATALOG = "https://www.catalog.update.microsoft.com/"
DOWNLOAD_HOSTS = (".windowsupdate.com", ".microsoft.com")  # the catalog's download servers; nothing else
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Clearspace"}
DRIVER_WORK = os.path.join(cleaner.DATA_DIR, "work", "drivers")
DRIVER_BACKUP = os.path.join(cleaner.DATA_DIR, "backups", "drivers")
EXPAND = os.path.join(tasks.SYS32, "expand.exe")
CATALOG_CACHE = os.path.join(DRIVER_WORK, "catalog.json")  # each hardware ID's results, kept 12 hours
CACHE_HOURS = 12


class CatalogBusy(OSError):
    """The catalog asks to wait: it allows only so many searches in a few minutes."""

# Devices whose drivers come from a maker (buses Windows enumerates hardware on). Software devices,
# volumes and the like have Windows' own drivers only.
PS_DEVICES = r"""
Save @(Get-CimInstance Win32_PnPSignedDriver | Where-Object { $_.DeviceID -match '^(PCI|HDAUDIO|INTELAUDIO|USB|ACPI)\\' -and $_.HardWareID } | ForEach-Object {
  @{ device = [string]$_.DeviceID; name = [string]$_.DeviceName; cls = [string]$_.DeviceClass; hwid = [string]$_.HardWareID
     version = [string]$_.DriverVersion; inf = [string]$_.InfName; provider = [string]$_.DriverProviderName
     date = $(if ($_.DriverDate) { ([datetime]$_.DriverDate).ToString('yyyy-MM-dd') } else { '' }) } })
"""
PS_VERSIONS = r"""
$ids = $env:CS_IDS -split '\|'
Save @(Get-CimInstance Win32_PnPSignedDriver | Where-Object { $ids -contains $_.DeviceID } | ForEach-Object {
  @{ device = [string]$_.DeviceID; version = [string]$_.DriverVersion } })
"""
# One elevated run: a restore point, then for each driver a backup of the one in use and the install.
PS_DRIVER_INSTALL = r"""
$ErrorActionPreference = 'Continue'
$items = $env:CS_ITEMS | ConvertFrom-Json
function Stage($t) { [IO.File]::WriteAllText($out, "STAGE:$t") }
Stage 'Making a restore point'
$rp = ''
try { Checkpoint-Computer -Description 'Clearspace: before driver updates' -RestorePointType MODIFY_SETTINGS -ErrorAction Stop } catch { $rp = $_.Exception.Message }
$res = @(foreach ($i in $items) {
  Stage "Installing $($i.name)"
  $saved = ''
  if ($i.inf -match '^oem\d+\.inf$') {
    $dest = Join-Path $env:CS_BACKUP $i.inf
    New-Item -ItemType Directory -Force -Path $dest | Out-Null
    & $env:CS_PNPUTIL /export-driver $i.inf $dest 2>&1 | Out-Null
    if ($LASTEXITCODE -eq 0) { $saved = $dest }
  }
  $o = & $env:CS_PNPUTIL /add-driver (Join-Path $i.dir '*.inf') /subdirs /install 2>&1 | Out-String
  @{ id = $i.id; code = $LASTEXITCODE; text = $o.Trim(); backup = $saved } })
Save @{ results = $res; restore_point = $rp }
"""


# Standard IDs that every PC's parts share (a battery, a lid, a USB hub): a driver found for one of these
# belongs to another maker's PC (a Surface battery driver for any laptop's battery), so they are skipped.
GENERIC_ID = re.compile(r"^(ACPI\\(PNP|ACPI|MSFT|VEN_PNP|VEN_ACPI|VEN_MSFT)|USB\\(ROOT_HUB|CLASS_|COMPOSITE))", re.I)


def _version(text):
    """'31.0.101.5592' -> (31, 0, 101, 5592); None if it isn't a version."""
    m = re.search(r"\d+(?:\.\d+){1,3}", text or "")
    return tuple(int(x) for x in m.group(0).split(".")) if m else None


def _fetch(url, data=None, timeout=30):
    req = urllib.request.Request(url, data=data, headers=dict(UA, **({"Content-Type": "application/x-www-form-urlencoded"}
                                                                       if data else {})))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", "replace")


def catalog_search(query, max_pages=10):
    """The catalog's driver rows for a hardware ID: id, title, products, classification, date, version, size.
    The catalog shows 25 rows a page, not newest first: every page is read (up to max_pages)."""
    url = CATALOG + "Search.aspx?q=" + urllib.parse.quote(query)
    page = _search_page(url)
    rows = _rows(page)
    m = re.search(r"\(page 1 of (\d+)\)", page)
    for n in range(1, min(int(m.group(1)) if m else 1, max_pages)):
        rows += _rows(_search_page(f"{url}&p={n}"))
    return rows


def _search_page(url):
    page = _fetch(url)
    if "Too many search requests" in page:
        raise CatalogBusy("The Microsoft Update Catalog is busy")
    return page


def _cache_read():
    try:
        with open(CATALOG_CACHE, encoding="utf-8") as f:
            data = json.load(f)
        limit = time.time() - CACHE_HOURS * 3600
        return {k: v for k, v in data.items() if isinstance(v, dict) and v.get("t", 0) > limit}
    except (OSError, ValueError):
        return {}


def _cache_write(cache):
    try:
        os.makedirs(DRIVER_WORK, exist_ok=True)
        with open(CATALOG_CACHE, "w", encoding="utf-8") as f:
            json.dump(cache, f)
    except OSError:
        pass


def _rows(page):
    rows = []
    for m in re.finditer(r'<tr id="([0-9a-f\-]{36})_R\d+"(.*?)</tr>', page, re.S):
        cells = [" ".join(html.unescape(re.sub(r"<[^>]+>", " ", c)).split())
                 for c in re.findall(r"<td[^>]*>(.*?)</td>", m.group(2), re.S)]
        if len(cells) < 7:
            continue
        title, products, cls, date, version, size = cells[1:7]
        try:
            day = datetime.datetime.strptime(date, "%m/%d/%Y").date().isoformat()
        except ValueError:
            continue
        sm = re.search(r"(\d+)\s*$", size)
        rows.append({"id": m.group(1), "title": title, "products": products, "classification": cls, "date": day,
                     "version": version if _version(version) else (re.findall(r"\d+(?:\.\d+){2,3}", title) or [""])[-1],
                     "size": int(sm.group(1)) if sm else 0})
    return rows


def _fits_this_pc(row):
    """A driver for Windows 10 or 11 on x64 PCs (not ARM64, not a server-only package)."""
    prod = row["products"].lower()
    if "driver" not in row["classification"].lower() or "arm64" in prod:
        return False
    return any(w in prod for w in ("windows 11", "windows 10", "windows - client", "vibranium", "germanium"))


def _queries(hwid):
    """The device's hardware ID, then the same without its revision (drivers often list that one)."""
    out = [hwid]
    short = re.sub(r"&REV_[0-9A-Fa-f]+$", "", hwid)
    if short != hwid:
        out.append(short)
    return out


def _newest(device, found):
    """The best catalog driver newer than the device's: a higher version and not an older date."""
    have, have_date = _version(device["version"]), device["date"]
    best = None
    for r in found:
        v = _version(r["version"])
        if not v or not have or len(v) != len(have) or v <= have or (have_date and r["date"] < have_date):
            continue
        if best is None or (v, r["date"]) > (_version(best["version"]), best["date"]):
            best = r
    return best


def download_url(update_id):
    """The catalog's download link for an update, only if it is on Microsoft's download servers."""
    body = urllib.parse.urlencode({"updateIDs": json.dumps(
        [{"size": 0, "languages": "", "uidInfo": update_id, "updateID": update_id}])}).encode()
    page = _fetch(CATALOG + "DownloadDialog.aspx", data=body)
    for url in re.findall(r"\.url\s*=\s*'([^']+)'", page):
        host = (urllib.parse.urlparse(url).hostname or "").lower()
        if urllib.parse.urlparse(url).scheme in ("http", "https") and host.endswith(DOWNLOAD_HOSTS) \
                and url.lower().endswith(".cab"):
            return url
    return None


def _env_script(script, env):
    """Put values into a script as PowerShell single-quoted strings (an elevated process does not
    get our environment)."""
    head = "".join(f"$env:{k} = '{str(v).replace(chr(39), chr(39) * 2)}'\n" for k, v in env.items())
    return head + script


def _pnputil(args_ps, admin=True):
    """Run pnputil with arguments given as PowerShell expressions; returns (ok, output)."""
    code, text = tasks.ps_script(f"$ErrorActionPreference = 'Continue'\n$o = & '{PNPUTIL}' {args_ps} 2>&1 | Out-String\n"
                                 "Save @{ code = $LASTEXITCODE; text = $o }", admin=admin)
    try:
        data = json.loads(text)
    except ValueError:
        return False, text or f"pnputil stopped with code {code}."
    if "error" in data:
        return False, data["error"]
    return data["code"] in (0, 3010), (data.get("text") or "").strip()


def _has_inf(folder):
    """True if the folder, or a folder directly in it, holds .inf files (as pnputil's backup does)."""
    try:
        for e in os.scandir(folder):
            if e.is_file() and e.name.lower().endswith(".inf"):
                return True
            if e.is_dir() and any(f.lower().endswith(".inf") for f in os.listdir(e.path)):
                return True
    except OSError:
        pass
    return False


def _ps_quote(s):
    return "'" + str(s).replace("'", "''") + "'"


class Drivers:
    def __init__(self):
        self.updates_job = tasks.Job("A driver update task")
        self.store_job = tasks.Job("A driver store task")
        self.devices_job = tasks.Job("A device task")
        self.updates = None
        self.checked = self.missed = 0
        self.ghosts = None

    # ------------------------------------------------------------ reading
    def problems(self):
        items = tasks.query(PS_PROBLEMS) or []
        for d in items:
            d["explain"] = PROBLEMS.get(d["code"], "Device Manager shows more about this problem.")
        return {"items": items, "admin": winapi.is_admin()}

    def store(self):
        return {"items": driver_store(), "admin": winapi.is_admin()}

    def sysinfo(self):
        from concurrent.futures import ThreadPoolExecutor
        with ThreadPoolExecutor(3) as pool:
            main, disks, nets = (pool.submit(tasks.query, ps, 90) for ps in (PS_SYSINFO, PS_DISKS, PS_NETS))
            info = main.result() or {}
            info["disks"] = (disks.result() or {}).get("disks", [])
            info["nets"] = (nets.result() or {}).get("nets", [])
        return info

    def status(self):
        return {"updates": self.updates, "checked": self.checked, "missed": self.missed, "ghosts": self.ghosts, "admin": winapi.is_admin(),
                "jobs": {"updates": self.updates_job.status(), "store": self.store_job.status(),
                         "devices": self.devices_job.status()}}

    # ------------------------------------------------------------ driver updates
    def search(self):
        self.updates_job.start("search", self._search)

    def _search(self, job):
        job.stage, job.percent = "Reading the drivers of your devices", 0
        try:
            devices = tasks.query(PS_DEVICES, timeout=120) or []
        except RuntimeError as e:
            return {"ok": False, "message": f"Could not read the devices: {e}"}
        devices = devices if isinstance(devices, list) else [devices]
        by_hwid = {}
        for d in devices:
            if not GENERIC_ID.match(d["hwid"]):
                by_hwid.setdefault(d["hwid"].upper(), []).append(d)
        cache = _cache_read()
        found, errors, done, lock = {}, [], [0], threading.Lock()

        def look(hwid):
            rows = None
            if hwid in cache:
                rows = cache[hwid]["rows"]
            else:
                for attempt in range(4):
                    try:
                        rows = []
                        for q in _queries(hwid):
                            rows = [r for r in catalog_search(q) if _fits_this_pc(r)]
                            if rows:
                                break
                        break
                    except CatalogBusy:  # it lets searches through again after a short wait
                        rows = None
                        if attempt < 3:
                            time.sleep(20 * (attempt + 1))
                    except OSError as e:  # no internet, or the catalog is down
                        rows = None
                        errors.append(str(e))
                        break
            with lock:
                done[0] += 1
                if rows is not None:
                    cache[hwid] = {"t": cache.get(hwid, {}).get("t") or time.time(), "rows": rows}
                job.percent = 100 * done[0] / max(len(by_hwid), 1)
                job.stage = f"Looking up drivers in the Microsoft Update Catalog ({done[0]} of {len(by_hwid)} devices)"
            return hwid, rows

        with ThreadPoolExecutor(3) as pool:  # few at a time: the catalog limits searches
            for hwid, rows in pool.map(look, by_hwid):
                found[hwid] = rows
        _cache_write(cache)
        missed = [h for h, rows in found.items() if rows is None]
        if by_hwid and len(missed) == len(by_hwid):
            why = f"Check the internet connection and try again. ({errors[0]})" if errors else \
                "It allows only so many searches at a time: try again in a few minutes."
            return {"ok": False, "message": f"The Microsoft Update Catalog did not answer. {why}"}
        updates = []
        for hwid, devs in by_hwid.items():
            for d in devs:
                best = _newest(d, found.get(hwid) or [])
                if best:
                    updates.append({"id": best["id"], "device_id": d["device"], "name": d["name"] or best["title"],
                                    "cls": d["cls"], "provider": d["provider"], "installed": d["version"],
                                    "installed_date": d["date"], "inf": d["inf"], "hwid": d["hwid"],
                                    "title": best["title"], "version": best["version"], "date": best["date"],
                                    "size": best["size"], "products": best["products"]})
        self.updates = updates
        self.checked = sum(len(by_hwid[h]) for h in found if found[h] is not None)
        self.missed = sum(len(by_hwid[h]) for h in missed)
        return {"ok": True}

    def install(self, ids):
        known = {u["device_id"]: u for u in self.updates or []}
        chosen = [known[i] for i in dict.fromkeys(ids) if i in known]
        if not chosen:
            raise ValueError("Scan again and choose drivers from the list.")
        self.updates_job.start("install", self._install, chosen)

    def _download(self, job, u, n, total):
        """Download and unpack one driver; returns its folder, or raises ValueError with a reason."""
        job.stage = f"Downloading {u['name']} ({n} of {total})"
        try:
            url = download_url(u["id"])
        except OSError as e:
            raise ValueError(f"The catalog did not answer: {e}")
        if not url:
            raise ValueError("Microsoft no longer offers this driver for download.")
        folder = os.path.join(DRIVER_WORK, u["id"])
        shutil.rmtree(folder, ignore_errors=True)
        os.makedirs(folder, exist_ok=True)
        cab = os.path.join(folder, "driver.cab")
        sha1 = hashlib.sha1()
        req = urllib.request.Request(url, headers=UA)
        with urllib.request.urlopen(req, timeout=60) as r, open(cab, "wb") as f:
            size, got = int(r.headers.get("Content-Length") or u["size"] or 0), 0
            while True:
                chunk = r.read(1 << 20)
                if not chunk:
                    break
                f.write(chunk)
                sha1.update(chunk)
                got += len(chunk)
                if size:
                    job.stage = f"Downloading {u['name']} ({n} of {total}): {100 * got // size}%"
        name_hash = re.search(r"_([0-9a-f]{40})\.cab$", url.lower())
        if name_hash and sha1.hexdigest() != name_hash.group(1):
            raise ValueError("The download was damaged (its hash does not match). Try again.")
        job.stage = f"Unpacking {u['name']}"
        out = os.path.join(folder, "files")
        os.makedirs(out, exist_ok=True)
        r = subprocess.run([EXPAND, "-F:*", cab, out], capture_output=True, creationflags=0x08000000)
        if r.returncode != 0 or not _has_inf(out) and not any(f.lower().endswith(".inf")
                                                              for _, _, fs in os.walk(out) for f in fs):
            raise ValueError("The download holds no driver.")
        return out

    def _install(self, job, chosen):
        results, ready = [], []
        for n, u in enumerate(chosen, 1):
            job.percent = 100 * (n - 1) / len(chosen)
            try:
                ready.append(dict(u, dir=self._download(job, u, n, len(chosen))))
            except (ValueError, OSError) as e:
                results.append({"name": u["name"], "ok": False, "message": str(e)})
                cleaner.log_action("driver_update", name=u["name"], ok=False, reason=str(e)[:300])
        reboot, rp_error = False, ""
        if ready:
            job.stage, job.percent = "Waiting for administrator permission", 90
            backup = os.path.join(DRIVER_BACKUP, datetime.datetime.now().strftime("%Y-%m-%d %H-%M-%S"))
            items = [{"id": u["device_id"], "name": u["name"], "inf": u["inf"], "dir": u["dir"]} for u in ready]

            def poll(text):
                if text.startswith("STAGE:"):
                    job.stage = text[6:]
            code, text = tasks.ps_script(_env_script(PS_DRIVER_INSTALL, {
                "CS_ITEMS": json.dumps(items), "CS_BACKUP": backup, "CS_PNPUTIL": PNPUTIL}), admin=True, on_poll=poll)
            try:
                data = json.loads(text)
            except ValueError:
                data = {"error": text or f"The installer stopped with code {code}."}
            if "error" in data:
                for u in ready:
                    results.append({"name": u["name"], "ok": False, "message": data["error"]})
            else:
                rp_error = data.get("restore_point") or ""
                runs = data.get("results") or []
                runs = {r["id"]: r for r in (runs if isinstance(runs, list) else [runs])}
                try:  # what each device uses now: the only sure sign the new driver took over
                    now = tasks.query(_env_script(PS_VERSIONS, {"CS_IDS": "|".join(u["device_id"] for u in ready)})) or []
                    now = {d["device"]: d["version"] for d in (now if isinstance(now, list) else [now])}
                except RuntimeError:
                    now = {}
                for u in ready:
                    r = runs.get(u["device_id"], {})
                    code = r.get("code")
                    reboot = reboot or code == 3010
                    if _version(now.get(u["device_id"], "")) == _version(u["version"]):
                        ok, msg = True, f"Updated to {u['version']}."
                    elif code == 3010:
                        ok, msg = True, f"Installed. Restart Windows to start using {u['version']}."
                    elif code == 0:
                        ok, msg = False, "Windows kept the current driver (it ranks it as a better match for this device)."
                    else:
                        ok, msg = False, (r.get("text", "").splitlines() or [f"pnputil stopped with code {code}."])[-1]
                    if r.get("backup"):
                        msg += f" The old driver is saved in {r['backup']}."
                    results.append({"name": u["name"], "ok": ok, "message": msg})
                    cleaner.log_action("driver_update", name=f"{u['name']} {u['installed']} to {u['version']}", ok=ok,
                                       **({} if ok else {"reason": msg[:300]}))
        for u in ready:
            shutil.rmtree(os.path.dirname(u["dir"]), ignore_errors=True)
        installed = {u["name"] for u in ready} & {r["name"] for r in results if r["ok"]}
        self.updates = [u for u in self.updates or [] if u["name"] not in installed]
        return {"ok": all(r["ok"] for r in results), "results": results, "reboot": reboot,
                "restore_point": rp_error}

    # ------------------------------------------------------------ driver store
    def remove_old(self, infs):
        current = {p["inf"]: p for p in driver_store()}
        chosen = [current[i] for i in infs if i in current and current[i]["old"]]
        if not chosen:
            raise ValueError("None of these is an old driver version any more. Refresh the list.")
        self.store_job.start("remove", self._remove_old, chosen)

    def _remove_old(self, job, chosen):
        job.stage = "Waiting for administrator permission"
        # One elevated run for all: pnputil refuses (without /force) any package a device uses.
        names = ",".join(_ps_quote(p["inf"]) for p in chosen)
        code, text = tasks.ps_script(
            f"$ErrorActionPreference = 'Continue'\n$res = @(foreach ($inf in @({names})) {{ $o = & '{PNPUTIL}' /delete-driver $inf 2>&1 | Out-String\n"
            "  @{ inf = $inf; code = $LASTEXITCODE; text = $o.Trim() } })\nSave $res", admin=True,
            on_poll=lambda t: setattr(job, "stage", "Removing old driver versions"))
        try:
            data = json.loads(text)
        except ValueError:
            return {"ok": False, "message": text or f"pnputil stopped with code {code}."}
        if isinstance(data, dict) and "error" in data:
            return {"ok": False, "message": data["error"]}
        data = data if isinstance(data, list) else [data]
        results = []
        for r in data:
            p = next(x for x in chosen if x["inf"] == r["inf"])
            ok = r["code"] == 0
            results.append({"name": f"{p['original']} {p['version']} ({p['inf']})", "ok": ok,
                            "message": "Removed." if ok else (r["text"].splitlines() or ["Windows kept it."])[-1]})
            if ok:
                cleaner.log_action("driver_removed", name=f"{p['provider']} {p['original']} {p['version']}",
                                   path=p["inf"], freed=p["size"])
        return {"ok": all(r["ok"] for r in results), "results": results}

    def backup(self, folder):
        folder = os.path.abspath(os.path.expandvars(folder or ""))
        if not folder or os.path.normcase(folder).startswith(os.path.normcase(tasks.WINDIR)):
            raise ValueError("Choose a folder outside Windows, for example in Documents or on a USB drive.")
        os.makedirs(folder, exist_ok=True)
        self.store_job.start("backup", self._backup, folder)

    def _backup(self, job, folder):
        job.stage = "Waiting for administrator permission"
        ok, text = _pnputil(f"/export-driver * {_ps_quote(folder)}")
        cleaner.log_action("driver_backup", path=folder, ok=ok)
        count = len([d for d in os.listdir(folder) if os.path.isdir(os.path.join(folder, d))]) if ok else 0
        return {"ok": ok, "folder": folder,
                "message": f"Saved {count} driver packages to {folder}." if ok else tasks.tail(text, 4)}

    def restore(self, folder):
        folder = os.path.abspath(os.path.expandvars(folder or ""))
        if not os.path.isdir(folder) or not _has_inf(folder):
            raise ValueError("That folder holds no driver backup (no .inf files).")
        self.store_job.start("restore", self._restore, folder)

    def _restore(self, job, folder):
        job.stage = "Waiting for administrator permission"
        ok, text = _pnputil(f"/add-driver {_ps_quote(os.path.join(folder, '*.inf'))} /subdirs /install")
        cleaner.log_action("driver_restore", path=folder, ok=ok)
        return {"ok": ok, "message": tasks.tail(text, 4) or ("Done." if ok else "pnputil failed.")}

    # ------------------------------------------------------------ devices
    def scan_ghosts(self):
        self.devices_job.start("ghosts", self._scan_ghosts)

    def _scan_ghosts(self, job):
        job.stage = "Listing devices that are not connected"
        script = _env_script(PS_GHOSTS, {"CS_KEEP_CLASSES": ",".join(KEEP_CLASSES),
                                         "CS_KEEP_PREFIXES": ",".join(KEEP_PREFIXES)})
        try:
            self.ghosts = tasks.query(script, timeout=300)
        except RuntimeError as e:
            return {"ok": False, "message": str(e)}
        return {"ok": True}

    def remove_ghosts(self, ids):
        known = {d["id"]: d for d in (self.ghosts or {}).get("items", [])}
        chosen = [known[i] for i in ids if i in known and INSTANCE_ID.match(i)]
        if not chosen:
            raise ValueError("List the devices again and choose from the list.")
        self.devices_job.start("remove", self._remove_ghosts, chosen)

    def _remove_ghosts(self, job, chosen):
        job.stage = "Waiting for administrator permission"
        ids = ",".join(_ps_quote(d["id"]) for d in chosen)
        # Remove only if the device is still not connected.
        code, text = tasks.ps_script(
            f"$ErrorActionPreference = 'Continue'\n$res = @(foreach ($id in @({ids})) {{ $d = Get-PnpDevice -InstanceId $id -ErrorAction SilentlyContinue\n"
            "  if (-not $d) { @{ id = $id; code = 0; text = 'Already gone.' } }\n"
            "  elseif ($d.Present) { @{ id = $id; code = -1; text = 'It is connected now, so it was kept.' } }\n"
            f"  else {{ $o = & '{PNPUTIL}' /remove-device $id 2>&1 | Out-String\n"
            "    @{ id = $id; code = $LASTEXITCODE; text = $o.Trim() } } })\nSave $res", admin=True)
        try:
            data = json.loads(text)
        except ValueError:
            return {"ok": False, "message": text or f"Stopped with code {code}."}
        if isinstance(data, dict) and "error" in data:
            return {"ok": False, "message": data["error"]}
        data = data if isinstance(data, list) else [data]
        results = []
        for r in data:
            d = next(x for x in chosen if x["id"] == r["id"])
            ok = r["code"] == 0
            results.append({"name": d["name"] or d["id"], "ok": ok,
                            "message": "Removed." if ok else (r["text"].splitlines() or ["Windows kept it."])[-1]})
            if ok:
                cleaner.log_action("device_removed", name=d["name"] or d["id"], path=d["id"])
        self._scan_ghosts(job)
        return {"ok": all(r["ok"] for r in results), "results": results}

    def device_action(self, action, device_id=""):
        """Quick fixes. Each needs administrator rights."""
        if action in ("enable", "restart"):
            known = {d["id"] for d in self.problems()["items"]}
            if device_id not in known or not INSTANCE_ID.match(device_id):
                raise ValueError("That device has no problem any more. Refresh the list.")
        if action not in ("enable", "restart", "scan"):
            raise ValueError("Unknown action")
        self.devices_job.start(action, self._device_action, action, device_id)

    def _device_action(self, job, action, device_id):
        job.stage = "Waiting for administrator permission"
        args = {"enable": f"/enable-device {_ps_quote(device_id)}",
                "restart": f"/restart-device {_ps_quote(device_id)}", "scan": "/scan-devices"}[action]
        ok, message = _pnputil(args)
        message = tasks.tail(message, 3) if not ok else {"enable": "Turned on.", "restart": "Restarted.",
                                                          "scan": "Scanned for hardware changes."}[action]
        cleaner.log_action("device_fix", name={"enable": "Turned on a device",
                                               "restart": "Restarted a device", "scan": "Scanned for hardware changes"}[action],
                           path=device_id, ok=ok)
        return {"ok": ok, "message": message}
