# Clearspace

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A disk analyzer and safe cleaner for Windows. Each item gets a safety rating and an explanation. Everything stays on your PC.

![Junk files: caches and temporary files, each with a size and a safety rating](docs/screenshots/junk.png)

## Download

Get **Clearspace.exe** from the [latest release](https://github.com/kamaLc73/clearspace/releases/latest) and double-click it (Windows 10 or 11). If Windows warns about an unknown publisher, choose **More info → Run anyway**.

New to cleaning a PC? Read the [beginner guide](docs/GUIDE.md).

## Features

- Disk usage: folder sizes, largest files, file types
- Clean junk, browsers, duplicates and program leftovers
- Uninstall programs, manage startup programs
- Software updates, and a driver updater: every device is checked against the Microsoft Update Catalog; newer drivers install after a restore point and a backup of the old one
- Windows repair tools
- "Analyze with Clearspace" when you right-click a folder or drive in Explorer
- Updates itself: Help › Check for updates
- Text size: View › Normal, Large or Larger
- Performance monitor on the desktop: RAM, CPU, disk, CPU and GPU temperature, network, the programs using the most, fan speeds and Max fan on HP OMEN / Victus, and a Free up RAM button. It keeps running after you close the app.

<img src="docs/screenshots/monitor.png" alt="Performance monitor bar with its details open" width="485">

## Run from source

```
python app.py --window
```

Python 3.12 or later, no packages needed. Build the .exe with `python tools\build_exe.py` (needs PyInstaller).

## License

[MIT](LICENSE)
