# Clearspace

A disk analyzer and safe cleaner for Windows. It shows what takes space and removes only what is safe to remove, with a rating and an explanation for each item. Everything runs on your PC: no account, no upload, no ads.

![Junk files: caches and temporary files, each with a size and a safety rating](docs/screenshots/junk.png)

New to cleaning a PC? Read the [beginner guide](GUIDE.md): what each section does and what is safe to remove.

## Download

Get **Clearspace.exe** from the [latest release](https://github.com/kamaLc73/clearspace/releases/latest) and double-click it. Nothing to install. It needs Windows 10 or 11 and Microsoft Edge (already part of Windows), which draws its window.

Windows may say the app is from an unknown publisher: choose **More info → Run anyway**. Clearspace asks for administrator rights each time it opens, because some parts of Windows can only be cleaned or repaired as administrator. Choose **No** to use it as a standard user; **File → Restart as administrator** asks again later. The performance monitor, the scheduled cleaning and the uninstaller never ask.

## What it does

- Show what fills each drive: folder sizes with a treemap, largest files, file types, and what changed since the last scan
- Clean caches and temporary files of Windows, browsers, apps and developer tools, rated Safe or Review
- Clean up Windows Update files (WinSxS) with DISM
- Uninstall programs, then find what they left behind; find folders left by programs removed long ago
- Find duplicate files, old large files and project build folders (`node_modules`, virtual environments...)
- Shrink the hibernation file and the page file, and compact WSL and Docker disks
- Turn startup programs, tasks and services off and on again
- Update programs and install game runtimes (Visual C++, DirectX, .NET...) through winget
- Driver updates from Windows Update, devices with problems, old driver versions, driver backup and restore, devices no longer connected
- Run Windows' repair tools (DISM, SFC, chkdsk, drive optimization, network reset), check antivirus and firewall, manage power plans and restore points
- Uninstall several programs at once, quietly where they allow it; remove Windows updates; review browser extensions and the policies that force them on
- Find broken shortcuts, empty folders and registry entries of programs that are gone; shred files for good
- A small always-on-top bar with memory, processor, disk and network use, and the programs using the most
- Keep a log of every change. Files go to the Recycle Bin when they can, registry keys are saved to a .reg file first

## Screenshots

| Drives | Hibernation and page file |
| --- | --- |
| ![Drives with used and free space, and what cleaning would free](docs/screenshots/drives.png) | ![Hibernation file and page file sizes and settings](docs/screenshots/sysfiles.png) |

## Run from source

You need Python 3.12 or later. Clearspace uses the standard library only.

```
python app.py --window
```

`python app.py` (or `run.bat`) opens it in a browser tab at http://127.0.0.1:8765 instead. Closing the window stops Clearspace; starting it a second time brings up the running one. The server listens on 127.0.0.1 only and every request needs a token made for that run.

Clearspace keeps its data (activity log, scan history, registry backups) in `%LOCALAPPDATA%\Clearspace`; from source it uses the folder next to `app.py`.

## Build the .exe

```
python -m pip install pyinstaller
python tools\build_exe.py
```

This builds one file with no console window, installs it in `%LOCALAPPDATA%\Programs\Clearspace`, creates Desktop and Start menu shortcuts and lists it in Settings > Apps > Installed apps. `--install` skips the build.

Uninstall from Settings > Apps, or run `Clearspace.exe --uninstall` (`--quiet` for no questions). It removes only this copy's files, shortcuts, Installed apps entry and scheduled cleaning, and deletes Clearspace's data only if you choose to. Close Clearspace before reinstalling. `tools\make_icon.py` draws the icon (no image library needed).

## How it works

### Interface
Menu bar (File, View, Tools, Help), a navigation list, a toolbar for each view, tables and a status bar. Click a row to select it, use its checkbox (or Space) to mark it; Shift+click marks a range, Ctrl+A or the header checkbox marks all, and the action buttons then work on every marked row; double-click or Enter to open, right-click for more actions. F5 refreshes, Delete moves the selected item in Disk usage to the Recycle Bin, Backspace goes up a folder. Dark theme by default; View > Light theme switches.

### Views
- **Drives**: capacity, used and free space per drive, plus what Junk files would free.
- **Disk usage**: scan a drive or folder. Folder table with % of folder and a treemap, Largest files, File types, and Changes: every finished scan is saved (folders of 10 MB or more, last 20 scans per location) and two scans can be compared. Changes lists the folders where at least 50 MB was added or removed, not every parent folder above them. Search finds folders, and the largest files of each folder, by name or pattern (`*.iso`). **Export CSV** saves every folder of the scan to Downloads. Move to Recycle Bin from the action bar, the context menu or the Delete key; the context menu can also shred (overwrite once with random data, then delete).
- **Junk files**: caches and temporary files grouped by rule. Items rated Safe are marked by default. **Schedule…** creates a Task Scheduler task (\Clearspace\Clean junk) that runs `Clearspace.exe --clean-safe` daily or weekly and cleans the Safe items that don't need administrator. Each item shows whether it is deleted or sent to the Recycle Bin; the details pane shows what it contains.
- **Windows Update files**: the real size of the component store (WinSxS), measured by DISM, and a cleanup that removes component versions replaced by newer updates (`dism /StartComponentCleanup`, optionally `/ResetBase`, which makes installed updates permanent). Also shows the update download and Delivery Optimization caches. One administrator prompt per run; DISM output is read in English on any Windows language.
- **Browsers**: cache, offline site data, history and cookies for each profile of Chrome, Edge, Brave, Vivaldi, Opera and Firefox. A running browser is not cleaned. Cache is deleted; history and cookies go to the Recycle Bin. Passwords, bookmarks, extensions and settings are never touched.
- **Installed programs**: desktop programs and Store apps with size on disk, install date and last use. Size is measured from the install folder (or the installer's estimate when there is none); folders shared by several programs are not counted twice. Last used comes from Windows' record of programs started from Start, the taskbar or shortcuts, plus Prefetch when running as administrator; "No record" means Windows has no record. Uninstall runs the program's own uninstaller (MSI packages through msiexec /x) and waits until it is gone. Then it lists what the program left behind: its install folder, folders named after it in AppData, ProgramData and the Start menu, and its registry keys under Software. You pick which to remove; folders go to the Recycle Bin and registry keys are saved to a .reg file first (double-click it to restore). Mark several programs to uninstall them one after another; **quietly** uses the program's own silent uninstall (QuietUninstallString, or msiexec /qb) where it has one. **Show > Windows updates** lists installed updates (Win32_QuickFixEngineering) and removes one with `wusa /uninstall`.
- **Broken shortcuts**: shortcuts on the desktop, in the Start menu, on the taskbar and in Send to whose target is gone from a connected fixed drive, and empty Start menu folders. Each is checked again before it goes to the Recycle Bin.
- **Empty folders**: folders with no files below them, in a folder you choose. Hidden, system and Windows folders, your main folders, dot-folders, code repositories and folders changed in the last 7 days are never listed.
- **Registry problems**: Apps & features entries whose uninstaller, install folder and icon are all gone, App Paths (Win+R names) and Open with entries pointing to a missing program. Only certain cases; each key is checked again and saved to a .reg file before removal.
- **Software updates**: `winget upgrade` for every program winget knows, installed one at a time with each program's own installer (silent); updates can be ignored. Game components: Visual C++ 2005 to 2022, DirectX June 2010, XNA 4.0, OpenAL, .NET Desktop Runtime and .NET Framework 3.5 (a Windows feature, turned on with DISM).
- **Drivers**: driver updates from Windows Update only (the same search Windows uses, `IsInstalled=0 and Type='Driver'`), with firmware updates flagged. Devices with a problem code and what it means, turn on or restart a device, scan for hardware changes. The driver store (`DriverDatabase`) with old versions (a newer version of the same driver is next to it and no device uses it) removed with `pnputil /delete-driver`, never forced. Backup (`pnputil /export-driver`) and restore. Devices that are not connected (USB drives, phones, old monitors) can be removed; Bluetooth and Windows' own entries are kept. A summary of this PC's hardware.
- **Repair Windows**: DISM /RestoreHealth, SFC, chkdsk /scan, drive optimization (TRIM or defragment), DNS flush, network reset, Windows audio restart, with their output while they run. Antivirus and firewall status from Security Center and Defender, quick scan and signature update. Power plans (use one, remove one a program added), Game Mode status, restore points.
- **Browser extensions**: extensions of every Chromium profile and Firefox, with where they came from. Remove opens the browser's own extensions page. Extensions forced by a policy (`ExtensionInstallForcelist`) can have the policy removed, after a .reg backup.
- **Program leftovers**: folders in AppData, ProgramData and Program Files left by programs uninstalled earlier. A folder is listed only if no installed or running program, service, task, Run entry, shortcut or PATH entry uses it, it holds no programs (.exe, .dll, .sys), nothing in it changed for 60 days, and it is at least 1 MB. Folders with saved games are marked Personal. Folders go to the Recycle Bin.
- **Duplicate files**: files with identical content (same size, then the first and last 64 KB, then a full BLAKE2b hash). Hard links don't count as copies. At least one copy per group is always kept; the others go to the Recycle Bin. Fingerprints are remembered between searches (`dupes_cache.db`), so files that haven't changed since (same path, size and modified time) aren't read again; entries unseen for 90 days are dropped.
- **Old large files**: files over 50 MB to 1 GB not opened or changed for 3 months to 2 years. "Last used" is the later of the modified and accessed dates. Each file has a rating and a recommendation; game files can't be removed here. Removed files go to the Recycle Bin.
- **Project build folders**: `node_modules`, virtual environments, `.next`, `target`, `build`, `bin`/`obj`, `__pycache__` and caches, listed only when the project file is next to them, with the command to rebuild each one. Deleted permanently (too large for the Recycle Bin).
- **Hibernation and page file**: size and settings of hiberfil.sys and pagefile.sys. Hibernation can be turned off or set to a reduced file (Fast Startup only); the page file can be Windows-managed or a fixed size on the system drive (applies after a restart). One administrator prompt per change.
- **WSL and Docker disks**: compacts WSL and Docker Desktop virtual disks (.vhdx), which grow but never shrink by themselves. WSL is shut down, then each disk is compacted with diskpart (attach read-only, compact, detach) after one administrator prompt. The data inside is kept. Docker disks moved to another folder in Docker Desktop's settings (disk image location) are found too.
- **Startup programs**: what starts with Windows or when you sign in (Run keys, Startup folders, Store app startup tasks, scheduled tasks with a sign-in or boot trigger, and automatic services; Microsoft's own tasks and services are not listed), with publisher, memory used now and, as administrator, the startup delay Windows measured. Turn items off or on the way Task Manager does: the entry is kept and Windows is told to skip it. Entries for all users need one administrator prompt. A scheduled task is disabled; a service is never disabled but set to Manual (it starts when a program asks for it), and turning it on restores its earlier start type.
- **Activity log**: every change Clearspace made.
- **Performance monitor** (View menu): a small bar on the desktop, under other windows (or on top of them, from its menu), that keeps running when Clearspace is closed: memory, processor, disk and network use from the counters Task Manager uses (`% Processor Utility`, `% Idle Time`, network interfaces without VPN and virtual adapters). It never takes the focus from the program in front, and its size never changes while the numbers do. Clicking it shows the five programs using the most memory and processor, grouped by program file; one can be ended after a question (Windows' own programs and Clearspace can't). **Free up RAM** empties the working sets of the programs it may open (`EmptyWorkingSet`), except the one in front, and says how much memory became available; the standby list (file cache) is not purged. Start with Windows is a value in the Run key, removed by the uninstaller. It runs as `Clearspace.exe --monitor`, one at a time.

### Files
| File | Role |
|---|---|
| `app.py` | Local server, bound to 127.0.0.1 only. The API needs a per-run token. |
| `scanner.py` | Scan engine: tree sizes, largest files, file types. Uses the fast file-table scan for whole drives, otherwise a multi-threaded folder walk. |
| `mft.py` | Raw NTFS Master File Table reader (admin) |
| `cleaner.py` | Rules engine, protected paths, deletion, action log |
| `dupes.py` | Duplicate finder, fingerprint cache, keep-one safety check |
| `projects.py` | Project junk finder, delete validation, long-path deletion |
| `stale.py` | Large stale file finder, advice per type, removal checks |
| `browsers.py` | Browser profiles, their data per kind, running-browser check, cleaning |
| `sysfiles.py` | Hibernation and page file status and changes |
| `schedule.py` | Scheduled cleaning task and the `--clean-safe` run |
| `history.py` | Saves finished scans and compares two of them |
| `winupdate.py` | Component store analysis and cleanup through DISM, update caches |
| `startup.py` | Startup entries, their on/off state, running processes, boot diagnostics |
| `apps.py` | Installed programs (Uninstall registry keys, Store packages), sizes, last use, uninstall |
| `leftovers.py` | Leftovers after an uninstall and of programs removed earlier, in-use checks, registry backup and removal |
| `vdisks.py` | Finds WSL/Docker disks (WSL registry, Docker Desktop folders and its custom disk location), runs compaction |
| `tasks.py` | Background jobs, commands and PowerShell scripts run with or without administrator, their output |
| `software.py` | winget updates and installs, game components and runtimes |
| `drivers.py` | Windows Update drivers, device problems, driver store, backup and restore, devices not connected, hardware summary |
| `repair.py` | Windows repair tools, security status, power plans, restore points |
| `shortcuts.py` | Broken shortcuts and empty folders |
| `regscan.py` | Registry entries pointing to missing programs |
| `extensions.py` | Browser extensions and extension policies |
| `extras.py` | Installed Windows updates and their removal, file shredder |
| `monitor.py` | Performance monitor bar (tkinter, performance counters), started with `--monitor` |
| `rules.json` | Cleanup rules. Add your own here. |
| `winapi.py` | Recycle Bin, drives, admin check, Explorer, UAC (including a prompt we can wait on), file-in-use and size-on-disk helpers (ctypes) |
| `web/` | UI (plain HTML/CSS/JS): dark theme by default, light theme in the View menu |
| `selfinstall.py` | Installed apps entry, shortcuts, self-uninstall |
| `tools/` | `build_exe.py` (PyInstaller build), `make_icon.py` (app icon) |

### Safety
- Windows, Program Files, drive roots, system files and main user folders can't be removed from Explore.
- Rules never empty a drive root or a main user folder.
- Duplicates: AppData, Program Files, node_modules, .venv, .git, game libraries and other app folders are skipped. The server refuses to remove the last copy, or any file that changed since the search.
- Stale files: the server refuses game files, files that changed since the search, and files not in the last search.
- WSL & Docker: only disks registered with WSL or in Docker Desktop's folders can be compacted (no other .vhdx). It refuses while Docker Desktop is running and skips disks still in use.
- Installed programs: Windows parts (Edge, WebView2) can't be uninstalled here.
- Leftovers: a folder or registry key is offered only when its name matches the program exactly, it is not a Windows, system or shared folder, and no other installed program (by folder, name or publisher) or anything in use (running programs, services, tasks, shortcuts, PATH) points inside it. Junctions are never followed or moved. Each item is checked again just before removal. Registry backups are in `%LOCALAPPDATA%\Clearspace\backups\registry`.
- Browsers: a browser whose lock file is held (it is running) is refused. The page file can't be turned off or set below 1024 MB, or above the free space.
- Files in use are skipped. Temp files must be at least 24 h old, Windows Update files at least 72 h old.
- Drivers come only from Windows Update. Only old driver versions not used by any device can be removed, without `/force`. Windows' own power plans and the active plan can't be removed.
- The shredder refuses Windows, program and main user folders, never follows links or junctions, and keeps files that have other hard links.
- Registry problems, shortcuts and empty folders are checked again just before removal; registry keys are saved to a .reg file first.

### Not included on purpose
Some features of other PC cleaners are left out because they don't help or can cause harm:
- **Purging the standby list / clearing the file cache**: Windows uses free memory as cache; throwing it away makes programs slower. (Free up RAM in the performance monitor only trims working sets.)
- **Internet booster / "turbo" or game boost**: changing TCP settings or stopping services gives no measurable gain and breaks things. Game Mode is linked instead.
- **Install monitor**: recording every installation needs a resident service; the leftover search finds what an uninstaller missed.
- **Drivers from a third-party database**: drivers come only from Windows Update, tested for this PC. Use the maker's site (or its own update app) for anything newer.
- **Real-time protection, browser protection, deep registry cleaning**: Windows Security already protects the PC, and broad registry cleaning breaks programs for no gain.
- **Undelete (file recovery)**: not included.

### Roadmap
1. ~~Fast scan~~ (done: `mft.py` reads the NTFS Master File Table directly when you scan a whole NTFS drive as administrator, and counts hard links once). It parses in 8 worker processes, uses `$MFT:$BITMAP` to skip unused records, and adds up ordinary files inside the workers. A full scan of C: (2.2 M files, 10 GB file table) takes about 20 s, down from 62 s at first.
2. ~~Duplicate finder~~ (done), with a fingerprint cache. Not yet: similar-image matching.
3. ~~Project junk finder~~ (done).
4. ~~Large stale files~~ (done). Skips app installs, SDKs, conda environments and program files (DLLs etc.).
5. ~~WSL and Docker disk compaction~~ (done), including Docker's custom disk location.
6. ~~Package as an .exe~~ (done: one-file PyInstaller build, opens in an Edge app window).
7. ~~Large app uninstaller~~ (done), with leftover folders and registry keys, and a Program leftovers view.
8. ~~Hibernation and page file, browser cleanup, scheduled cleaning~~ (done).
9. ~~Startup programs~~ (done), including scheduled tasks and services.
10. ~~Windows Update cleanup~~ (done).
11. ~~Scan history~~ (done).
12. ~~Software and driver updates, Windows repair tools, batch uninstall, browser extensions, broken shortcuts, empty folders, registry problems, shredder, disk usage search and CSV export~~ (done).
13. Next: similar photos.

## License

[MIT](LICENSE)
