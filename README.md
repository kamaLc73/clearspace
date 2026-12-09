# Clearspace

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

A disk analyzer and safe cleaner for Windows. Each item gets a safety rating and an explanation. Everything stays on your PC.

![Junk files: caches and temporary files, each with a size and a safety rating](docs/screenshots/junk.png)

## Download

Get **Clearspace.exe** from the [latest release](https://github.com/kamaLc73/clearspace/releases/latest) and double-click it (Windows 10 or 11). If Windows warns about an unknown publisher, choose **More info → Run anyway**.

New to cleaning a PC? Read the [beginner guide](docs/GUIDE.md).

## Features

- Disk usage: folder sizes, largest files, file types
- Clean junk, browsers, Windows Update files, duplicates and program leftovers
- Uninstall programs, manage startup programs
- Software and driver updates, Windows repair tools
- Performance monitor on the desktop

## Run from source

```
python app.py --window
```

Python 3.12 or later, no packages needed. Build the .exe with `python tools\build_exe.py` (needs PyInstaller).

## License

[MIT](LICENSE)
