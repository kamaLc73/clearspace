"""Registry problems: entries that point to a program file that is gone.

Only references that can be checked for certain are listed: an entry is a problem when the
program file it names is missing from a fixed drive that is connected now. Each key is saved
to a .reg file before it is removed (double-click the file to put it back).

  Apps list      Programs still listed in Settings > Apps whose uninstaller and folder are gone.
  App paths      Names you can type in Run (Win+R) that open a program that is gone.
  Open with      Programs in the "Open with" list that are gone.
"""
import os
import re
import winreg

from clearspace.clean import leftovers
from clearspace.core import winapi
from clearspace.clean.shortcuts import _drive_ok

WINDIR = os.path.normcase(os.environ.get("WINDIR", r"C:\Windows"))
PLACES = [  # (label, hive, hive tag, view, key holding one subkey per entry)
    ("Apps list", winreg.HKEY_LOCAL_MACHINE, "HKLM", winreg.KEY_WOW64_64KEY,
     r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"),
    ("Apps list", winreg.HKEY_LOCAL_MACHINE, "HKLM", 0, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\Uninstall"),
    ("Apps list", winreg.HKEY_CURRENT_USER, "HKCU", 0, r"Software\Microsoft\Windows\CurrentVersion\Uninstall"),
    ("App paths", winreg.HKEY_LOCAL_MACHINE, "HKLM", winreg.KEY_WOW64_64KEY,
     r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"),
    ("App paths", winreg.HKEY_LOCAL_MACHINE, "HKLM", 0, r"SOFTWARE\WOW6432Node\Microsoft\Windows\CurrentVersion\App Paths"),
    ("App paths", winreg.HKEY_CURRENT_USER, "HKCU", 0, r"Software\Microsoft\Windows\CurrentVersion\App Paths"),
    ("Open with", winreg.HKEY_CURRENT_USER, "HKCU", 0, r"Software\Classes\Applications"),
]


def _values(k):
    out, i = {}, 0
    while True:
        try:
            name, value, _ = winreg.EnumValue(k, i)
        except OSError:
            return out
        out[name] = value
        i += 1


def _file(command, whole=False):
    """The file a command line runs (whole=True: the value is just a path, as in App Paths), if it is
    an absolute path outside Windows. Unquoted paths with spaces end at the first '.exe'."""
    if not isinstance(command, str) or not command.strip():
        return ""
    cmd = os.path.expandvars(command.strip())
    if whole:
        exe = cmd.strip('"')
    elif cmd.startswith('"'):
        exe = cmd[1:].split('"', 1)[0]
    elif ".exe" in cmd.lower():
        exe = cmd[:cmd.lower().index(".exe") + 4]
    else:
        exe = cmd.split(" ", 1)[0]
    m = re.match(r"^(.*\.(?:exe|ico|dll)),\s*-?\d+$", exe, re.I)  # DisplayIcon: "C:\path\app.exe,0"
    if m:
        exe = m.group(1)
    if not os.path.isabs(exe) or os.path.normcase(exe).startswith(WINDIR):
        return ""
    return exe


def _gone(path):
    """True only if the file is certainly gone: absolute, on a connected fixed drive, and missing."""
    return bool(path) and _drive_ok(path) and not os.path.exists(path)


def _check(label, vals, k):
    """Returns (name, missing file) for a broken entry, or None."""
    if label == "Apps list":
        name = str(vals.get("DisplayName") or "").strip()
        uninstall = vals.get("UninstallString")
        if not name or not uninstall or vals.get("SystemComponent") == 1:
            return None
        exe = _file(uninstall)
        if not _gone(exe):
            return None  # Windows Installer and rundll32 entries, or the uninstaller is still there
        loc = os.path.expandvars(str(vals.get("InstallLocation") or "").strip().strip('"'))
        if loc and (not _drive_ok(loc) or os.path.exists(loc)):
            return None
        icon = _file(vals.get("DisplayIcon"))
        if icon and not _gone(icon):
            return None
        return name, exe
    if label == "App paths":
        exe = _file(vals.get(""), whole=True)
        return (None if not _gone(exe) else ("", exe))
    if label == "Open with":
        try:
            with winreg.OpenKey(k, r"shell\open\command") as c:
                exe = _file(winreg.QueryValueEx(c, "")[0])
        except OSError:
            return None
        return (None if not _gone(exe) else ("", exe))
    return None


def scan():
    admin = winapi.is_admin()
    items = []
    for label, hive, tag, view, path in PLACES:
        try:
            root = winreg.OpenKey(hive, path, 0, winreg.KEY_READ | view)
        except OSError:
            continue
        with root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                try:
                    sub = winreg.EnumKey(root, i)
                    with winreg.OpenKey(root, sub, 0, winreg.KEY_READ | view) as k:
                        found = _check(label, _values(k), k)
                except OSError:
                    continue
                if found:
                    name, missing = found
                    items.append({"key": f"{tag}\\{path}\\{sub}", "kind": label, "name": name or sub,
                                  "missing": missing, "admin": tag == "HKLM", "off": tag == "HKLM" and not admin})
    return {"items": items, "admin": admin}


def remove(keys):
    """Only keys that the scan lists right now are removed (each is checked again first)."""
    current = {i["key"]: i for i in scan()["items"]}
    picked = [k for k in dict.fromkeys(keys) if k in current]
    results = [{"path": k, "ok": False, "reason": "It is fine now, or it is gone"} for k in keys if k not in current]
    if picked:
        results += leftovers.remove_registry(picked)
    return results
