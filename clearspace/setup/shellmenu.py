"""The "Analyze with Clearspace" entry in Explorer's right-click menu, for folders, drives and the
inside of a folder. Per user (HKCU), so no administrator rights. On Windows 11 it is under
"Show more options" (or Shift+right-click), where Windows puts every classic menu entry.
"""
import os
import winreg

KEY = "ClearspaceAnalyze"
LABEL = "Analyze with Clearspace"
PLACES = (r"Software\Classes\Directory\shell", r"Software\Classes\Directory\Background\shell",
          r"Software\Classes\Drive\shell")


def _command(exe):
    return f'"{exe}" --analyze "%V"'


def _read(place):
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, f"{place}\\{KEY}\\command") as k:
            return winreg.QueryValueEx(k, None)[0]
    except OSError:
        return None


def is_registered(exe):
    return all(_read(p) == _command(exe) for p in PLACES)


def register(exe):
    """Add the entry for this exe (replaces an entry for another copy). Returns True if it changed."""
    if is_registered(exe):
        return False
    for place in PLACES:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, f"{place}\\{KEY}") as k:
            winreg.SetValueEx(k, None, 0, winreg.REG_SZ, LABEL)
            winreg.SetValueEx(k, "Icon", 0, winreg.REG_SZ, f'"{exe}",0')
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, f"{place}\\{KEY}\\command") as k:
            winreg.SetValueEx(k, None, 0, winreg.REG_SZ, _command(exe))
    return True


def unregister(exe):
    """Remove the entry if it starts this exe. Returns True if something was removed."""
    removed = False
    for place in PLACES:
        if _read(place) != _command(exe):
            continue
        for sub in (f"{place}\\{KEY}\\command", f"{place}\\{KEY}"):
            try:
                winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
                removed = True
            except OSError:
                pass
    return removed


def clean_path(arg):
    """The folder Explorer passed. "%V" of a drive arrives as C:" (the quote after a backslash)."""
    p = (arg or "").strip().strip('"').strip()
    if len(p) == 2 and p[1] == ":":
        p += "\\"
    return os.path.normpath(p) if p else ""
