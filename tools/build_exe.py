"""Build Clearspace.exe (one file, no console), install it, add shortcuts on the Desktop and in Start,
and register it in Settings > Apps > Installed apps (uninstall there, or Clearspace.exe --uninstall).

    python tools/build_exe.py              build, install, create the shortcut
    python tools/build_exe.py --install    install the last build and create the shortcut

Needs: python -m pip install pyinstaller
The program goes to %LOCALAPPDATA%\\Programs\\Clearspace (the per-user install folder Windows apps use),
so the Desktop only holds a shortcut.
"""
import hashlib
import os
import re
import shutil
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
BUILD = os.path.join(ROOT, "build")
ICON = os.path.join(HERE, "clearspace.ico")
BUILT_EXE = os.path.join(BUILD, "dist", "Clearspace.exe")
INSTALL_DIR = os.path.join(os.environ["LOCALAPPDATA"], "Programs", "Clearspace")
sys.path.insert(0, ROOT)
from clearspace.speedup import monitor  # noqa: E402 - needs ROOT on the path
from clearspace.setup import selfinstall  # noqa: E402


def build():
    if not os.path.exists(ICON):
        subprocess.run([sys.executable, os.path.join(HERE, "make_icon.py")], check=True)
    subprocess.run([
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
        "--name", "Clearspace", "--icon", ICON,
        "--add-data", f"{os.path.join(ROOT, 'clearspace', 'web')};web",
        "--add-data", f"{os.path.join(ROOT, 'clearspace', 'rules.json')};.",
        "--distpath", os.path.join(BUILD, "dist"), "--workpath", os.path.join(BUILD, "work"),
        "--specpath", BUILD,
        os.path.join(ROOT, "app.py"),
    ], check=True, cwd=ROOT)


def install():
    os.makedirs(INSTALL_DIR, exist_ok=True)
    target = os.path.join(INSTALL_DIR, "Clearspace.exe")
    had_monitor = monitor.running()
    if had_monitor:
        monitor.stop()  # it runs from the file being replaced; started again below
    for attempt in range(10):  # a monitor that just closed lets go of the file a moment later
        try:
            shutil.copy2(BUILT_EXE, target)
            break
        except PermissionError:
            if attempt == 9:
                sys.exit("Clearspace is running. Close it and run this again.")
            time.sleep(0.5)
    # The shortcut takes its icon from a file named after the icon's content. Windows caches icons
    # by path, so a new name makes the Desktop show a changed icon at once.
    with open(ICON, "rb") as f:
        tag = hashlib.sha1(f.read()).hexdigest()[:8]
    for old in os.listdir(INSTALL_DIR):
        if old.lower().endswith(".ico"):
            os.remove(os.path.join(INSTALL_DIR, old))
    icon = os.path.join(INSTALL_DIR, f"Clearspace-{tag}.ico")
    shutil.copy2(ICON, icon)
    # The Desktop and Start menu can be moved (OneDrive, Group Policy): Windows is asked where they are.
    links = selfinstall.create_shortcuts(target, icon)
    with open(os.path.join(ROOT, "clearspace", "__init__.py"), encoding="utf-8") as f:
        version = re.search(r'^__version__ = "([^"]+)"', f.read(), re.M).group(1)
    selfinstall.register(target, icon, version)
    from clearspace.setup import shellmenu
    shellmenu.register(target)
    print('Right-click menu: "Analyze with Clearspace"')
    print(f"Installed {target} ({os.path.getsize(target) / 1e6:.1f} MB), version {version}")
    for lnk in links:
        print(f"Shortcut {lnk}")
    print("Listed in Settings > Apps > Installed apps")
    if had_monitor and monitor.start([target, "--monitor"]):
        print("Performance monitor started again")


if __name__ == "__main__":
    if "--install" not in sys.argv:
        build()
    install()
