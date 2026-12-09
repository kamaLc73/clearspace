# Clearspace

A disk analyzer and safe cleaner for Windows. It shows what takes space and removes only what is safe, with a rating and an explanation for each item. Everything stays on your PC: no account, no upload, no ads.

![Junk files: caches and temporary files, each with a size and a safety rating](docs/screenshots/junk.png)

## Download

Get **Clearspace.exe** from the [latest release](https://github.com/kamaLc73/clearspace/releases/latest) and double-click it. Needs Windows 10 or 11.

If Windows warns about an unknown publisher, choose **More info → Run anyway**. Clearspace asks for administrator rights when it opens; choose **No** to use it as a standard user.

New to cleaning a PC? Read the [beginner guide](docs/GUIDE.md).

## What it does

- **Analyze**: folder sizes with a treemap, largest files, file types, changes between scans
- **Clean**: junk files, browsers, Windows Update files, leftovers of uninstalled programs, duplicates, old large files, project build folders, broken shortcuts, empty folders, registry problems
- **Uninstall** programs (several at once) and remove what they leave behind
- **Maintain**: software and driver updates, Windows repair tools, browser extensions
- **Speed up**: turn startup programs off, and a small performance monitor on the desktop

Files go to the Recycle Bin when possible, registry keys are backed up first, and every change is logged.

| Drives | Hibernation and page file |
| --- | --- |
| ![Drives with used and free space](docs/screenshots/drives.png) | ![Hibernation file and page file settings](docs/screenshots/sysfiles.png) |

## Run from source

Python 3.12 or later, standard library only.

```
python app.py --window
python -m unittest
```

```
app.py           starts Clearspace
clearspace/      the program: core, analyze, clean, maintain, speedup, setup, server.py, web/
tests/           checks that change nothing on the PC
tools/           build the .exe, draw the icon
docs/            beginner guide, screenshots
```

## Build the .exe

```
python -m pip install pyinstaller
python tools\build_exe.py
```

This builds one file and installs it with Desktop and Start menu shortcuts. Uninstall from Settings > Apps.

## License

[MIT](LICENSE)
