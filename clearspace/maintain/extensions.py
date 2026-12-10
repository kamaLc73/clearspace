"""Browser extensions: which are installed in each profile, and which a policy forces on.

Extensions are removed in the browser itself (Clearspace opens its extensions page), because
editing a browser's files while it runs can damage the profile. Extensions forced by a policy
in the registry can't be removed there; Clearspace can remove that policy entry, after saving
the key to a .reg file.
"""
import json
import os
import re
import subprocess
import winreg

from clearspace.clean import browsers
from clearspace.core import cleaner
from clearspace.clean import leftovers
from clearspace.core import winapi

APP_PATHS = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths"
EXE = {"chrome": "chrome.exe", "edge": "msedge.exe", "brave": "brave.exe", "vivaldi": "vivaldi.exe",
       "opera": "opera.exe", "operagx": "opera.exe", "firefox": "firefox.exe"}
PAGE = {"chrome": "chrome://extensions", "edge": "edge://extensions", "brave": "brave://extensions",
        "vivaldi": "vivaldi://extensions", "opera": "opera://extensions", "operagx": "opera://extensions",
        "firefox": "about:addons"}
POLICIES = [  # browser, policy key below HKLM/HKCU, how the values are read
    ("Chrome", r"SOFTWARE\Policies\Google\Chrome\ExtensionInstallForcelist"),
    ("Edge", r"SOFTWARE\Policies\Microsoft\Edge\ExtensionInstallForcelist"),
    ("Brave", r"SOFTWARE\Policies\BraveSoftware\Brave\ExtensionInstallForcelist"),
    ("Firefox", r"SOFTWARE\Policies\Mozilla\Firefox\Extensions\Install"),
]
COMPONENT = {5, 10}  # Chromium's own built-in parts
LOCATION = {1: "Web store", 2: "Installed by a program", 3: "Installed by a program", 4: "Loaded unpacked",
            6: "Installed by a program", 7: "Policy", 8: "Command line", 9: "Policy"}
ID = re.compile(r"^[a-p]{32}$")


def _exe(browser_id):
    name = EXE.get(browser_id)
    for hive in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(hive, f"{APP_PATHS}\\{name}") as k:
                p = str(winreg.QueryValue(k, None) or "").strip('"')
                if p and os.path.isfile(p):
                    return p
        except OSError:
            pass
    return ""


def _messages(ext_dir, locale):
    for loc in (locale, "en", "en_US"):
        if not loc:
            continue
        try:
            with open(os.path.join(ext_dir, "_locales", loc, "messages.json"), encoding="utf-8-sig") as f:
                return {k.lower(): v.get("message", "") for k, v in json.load(f).items()}
        except (OSError, ValueError, AttributeError):
            continue
    return {}


def _text(value, msgs):
    m = re.fullmatch(r"__MSG_(\w+)__", value or "")
    return msgs.get(m.group(1).lower(), "") if m else (value or "")


def _manifest(profile_dir, setting, eid):
    rel = setting.get("path") or ""
    folder = rel if os.path.isabs(rel) else os.path.join(profile_dir, "Extensions", rel) if rel else ""
    if not folder or not os.path.isdir(folder):
        versions = os.path.join(profile_dir, "Extensions", eid)
        subs = sorted(os.listdir(versions)) if os.path.isdir(versions) else []
        folder = os.path.join(versions, subs[-1]) if subs else ""
    manifest = setting.get("manifest") or {}
    if folder:
        try:
            with open(os.path.join(folder, "manifest.json"), encoding="utf-8-sig") as f:
                manifest = json.load(f)
        except (OSError, ValueError):
            pass
    msgs = _messages(folder, manifest.get("default_locale")) if folder else {}
    return {"name": _text(manifest.get("name"), msgs) or eid, "version": str(manifest.get("version") or ""),
            "about": _text(manifest.get("description"), msgs)[:300], "theme": "theme" in manifest,
            "folder": folder, "icon": _icon(folder, manifest)}


def _icon(folder, manifest):
    """The extension's own picture (manifest "icons"), the size closest to 32 px, or ''."""
    icons = manifest.get("icons") if isinstance(manifest.get("icons"), dict) else {}
    sizes = sorted((int(k), v) for k, v in icons.items() if str(k).isdigit() and isinstance(v, str))
    if not folder or not sizes:
        return ""
    best = min(sizes, key=lambda kv: (kv[0] < 32, abs(kv[0] - 32)))[1]
    path = os.path.normpath(os.path.join(folder, best.lstrip("/\\")))
    return path if path.startswith(os.path.normpath(folder)) and path.lower().endswith(".png") else ""


def _chromium(bid, browser, user_data, forced):
    out = []
    for d, pname in browsers._chromium_profiles(user_data):
        profile_dir = os.path.join(user_data, d)
        settings = {}
        for fname in ("Preferences", "Secure Preferences"):
            try:
                with open(os.path.join(profile_dir, fname), encoding="utf-8") as f:
                    data = json.load(f)
            except (OSError, ValueError):
                continue
            for eid, s in (data.get("extensions", {}).get("settings", {}) or {}).items():
                if isinstance(s, dict):
                    settings.setdefault(eid, {}).update(s)
        for eid, s in settings.items():
            loc = s.get("location")
            if loc in COMPONENT or s.get("was_installed_by_default") or not ID.match(eid):
                continue
            m = _manifest(profile_dir, s, eid)
            if not m["folder"] and m["name"] == eid:
                if loc != 4:
                    continue  # settings kept for an extension that is not installed any more
                m["name"] = "Unpacked extension (its folder is gone)"
            if "disable_reasons" in s:
                reasons = s["disable_reasons"]
                enabled = not reasons
            else:
                enabled = s.get("state", 1) == 1
            source = "Policy" if eid in forced.get(browser, set()) else LOCATION.get(loc, "Other")
            out.append({"browser": browser, "bid": bid, "profile": pname, "profile_dir": d, "id": eid, **m,
                        "enabled": enabled, "source": source,
                        "installed": (int(s.get("first_install_time") or s.get("install_time") or 0) / 1e6 - 11644473600)
                        if str(s.get("first_install_time") or s.get("install_time") or "").isdigit() else 0})
    return out


def _firefox(forced):
    out = []
    for name, roaming, _ in browsers._firefox_profiles():
        try:
            with open(os.path.join(roaming, "extensions.json"), encoding="utf-8") as f:
                addons = json.load(f).get("addons", [])
        except (OSError, ValueError):
            continue
        for a in addons:
            if a.get("type") not in ("extension", "theme") or a.get("location") not in ("app-profile", "app-system-share",
                                                                                        "app-system-user"):
                continue
            loc = a.get("defaultLocale") or {}
            out.append({"browser": "Firefox", "bid": "firefox", "profile": name, "profile_dir": roaming,
                        "id": a.get("id", ""), "name": loc.get("name") or a.get("id", ""),
                        "version": a.get("version", ""), "about": (loc.get("description") or "")[:300],
                        "theme": a.get("type") == "theme", "folder": "", "enabled": bool(a.get("active")),
                        "source": "Policy" if a.get("id") in forced.get("Firefox", set()) else
                        "Add-ons site" if a.get("location") == "app-profile" else "Installed by a program",
                        "installed": (a.get("installDate") or 0) / 1000})
    return out


def policies():
    """Extensions forced on by policy: [{browser, key, value, data, id}]."""
    out = []
    for browser, path in POLICIES:
        for hive, tag in ((winreg.HKEY_LOCAL_MACHINE, "HKLM"), (winreg.HKEY_CURRENT_USER, "HKCU")):
            try:
                with winreg.OpenKey(hive, path, 0, winreg.KEY_READ | (winreg.KEY_WOW64_64KEY if tag == "HKLM" else 0)) as k:
                    i = 0
                    while True:
                        try:
                            name, data, _ = winreg.EnumValue(k, i)
                        except OSError:
                            break
                        i += 1
                        data = str(data)
                        eid = data.split(";")[0].strip()
                        out.append({"browser": browser, "key": f"{tag}\\{path}", "value": name, "data": data,
                                    "id": eid, "admin": tag == "HKLM"})
            except OSError:
                continue
    return out


def scan():
    pol = policies()
    forced = {}
    for p in pol:
        forced.setdefault(p["browser"], set()).add(p["id"])
    items = []
    for bid, browser, user_data in browsers.CHROMIUM:
        if os.path.isdir(user_data):
            items += _chromium(bid, browser, user_data, forced)
    items += _firefox(forced)
    names = {i["id"]: i["name"] for i in items}
    for p in pol:
        p["name"] = names.get(p["id"], "")
    return {"items": items, "policies": pol, "admin": winapi.is_admin(),
            "browsers": {bid: bool(_exe(bid)) for bid in EXE}}


def open_page(bid, profile_dir="", ext_id=""):
    exe = _exe(bid)
    if not exe:
        raise ValueError(f"Could not find the browser. Open {PAGE.get(bid, 'its extensions page')} in it yourself.")
    page = PAGE[bid]
    if ext_id and bid != "firefox" and ID.match(ext_id):
        page += f"/?id={ext_id}"
    args = []
    if bid != "firefox" and profile_dir and re.fullmatch(r"[\w .-]+", profile_dir):
        args.append(f'--profile-directory="{profile_dir}"')
    args.append(page)
    if not winapi.run_normal(exe, " ".join(args)):
        raise RuntimeError("The browser did not start.")


def remove_policy(key, value):
    """Remove one forced-extension policy value. The key is saved to a .reg file first."""
    current = {(p["key"], p["value"]): p for p in policies()}
    p = current.get((key, value))
    if not p:
        raise ValueError("That policy entry is gone. Refresh the list.")
    backup = leftovers._backup_name(key)
    export = [leftovers.REG, "export", key, backup, "/y"]
    delete = [leftovers.REG, "delete", key, "/v", value, "/f"]
    if p["admin"] and not winapi.is_admin():
        line = subprocess.list2cmdline(export) + " && " + subprocess.list2cmdline(delete)
        ok, msg = leftovers._run_elevated("cmd.exe", f'/c "{line}"')
    else:
        e = subprocess.run(export, capture_output=True, creationflags=leftovers.NO_WINDOW)
        if e.returncode != 0:
            raise RuntimeError("Could not save a backup, so the policy was kept.")
        subprocess.run(delete, capture_output=True, creationflags=leftovers.NO_WINDOW)
        ok, msg = True, ""
    gone = (key, value) not in {(x["key"], x["value"]) for x in policies()}
    if gone:
        cleaner.log_action("registry_removed", path=f"{key}\\{value}", name=f"Extension policy: {p['data']}", backup=backup)
        return {"ok": True, "backup": backup}
    raise RuntimeError(msg or "Windows kept the policy entry.")
