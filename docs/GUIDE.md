# Clearspace guide for beginners

This guide explains every part of Clearspace: what it shows, why the space it finds builds up, how to
use it, and what is safe to remove. You don't need to know anything about Windows internals. Read the
first three parts once, then jump to the section you need.

1. [Words you will meet](#1-words-you-will-meet)
2. [A tour of the window](#2-a-tour-of-the-window)
3. [Ratings and safety](#3-ratings-and-safety)
4. [Each section](#4-each-section)
5. [A first cleanup, step by step](#5-a-first-cleanup-step-by-step)
6. [Undoing a change](#6-undoing-a-change)
7. [Questions](#7-questions)

---

## 1. Words you will meet

| Word | What it means |
|---|---|
| **Drive** | A storage device or a part of one, shown with a letter. `C:` is where Windows is installed. |
| **Cache** | Copies a program keeps so it works faster next time (web pages, thumbnails, downloaded packages). Deleting a cache is safe: the program makes it again when needed, a little slower the first time. |
| **Temporary files** | Files programs create while working and forget to remove. |
| **Recycle Bin** | Where deleted files wait before they are really gone. You can restore them from there. Emptying it frees the space for good. |
| **Delete (permanent)** | Removed without going through the Recycle Bin. Clearspace only does this for things that are rebuilt automatically, like caches. |
| **Administrator** | A Windows account with permission to change system files and settings. Some cleanups need it; Windows then asks "Do you want to allow this app to make changes?". |
| **AppData** | A hidden folder in your user folder (`C:\Users\<you>\AppData`) where programs keep their settings, caches and data. |
| **ProgramData** | Like AppData, but shared by all users of the PC (`C:\ProgramData`). |
| **Program Files** | Where most programs are installed. |
| **Registry** | Windows' database of settings. Programs store their settings there too. |
| **Service** | A program that runs in the background, without a window, often from the moment Windows starts. |
| **Scheduled task** | A program Windows runs automatically at a given time or event, for example when you sign in. |
| **Virtual disk (.vhdx)** | A single big file that acts like a whole disk for another system, for example Linux in WSL. |
| **Driver** | The small program that lets Windows talk to a piece of hardware (graphics card, Wi-Fi, sound, touchpad). |
| **Firmware (BIOS)** | The program stored inside the PC or a device itself. Updating it is rare and must not be interrupted. |
| **winget** | Windows' package manager: it knows where to download the official installer of thousands of programs. |
| **Runtime** | Shared parts many programs and games need to run, like Visual C++, DirectX or .NET. |
| **Restore point** | A snapshot of Windows' system files, drivers and settings you can go back to. Your documents are not affected. |

---

## 2. A tour of the window

**Menu bar (top)**
- **File**: *Restart as administrator* (opens Clearspace again with administrator rights), *Exit*.
  Clearspace asks for administrator rights each time it opens (Windows shows a Yes/No question). Choose
  *No* and it still works, as a standard user, without the parts that need administrator.
- **View**: dark or light theme, and the *Performance monitor* (see below).
- **Tools**: *Empty Recycle Bin*, and shortcuts to Windows' own tools (Disk Cleanup, Storage Sense, Installed apps, DISM).
- **Help**: *Check for updates*, *About Clearspace*. Clearspace also checks GitHub for a new version
  when it opens; if there is one, **Update to x.y.z** appears in the status bar. *Update and restart*
  downloads it, checks it, replaces the installed copy and reopens the window. Nothing about your PC is sent.

**Left side**: the sections, in five groups:
- **Analyze**: see where your space goes.
- **Clean**: free space.
- **Maintain**: keep programs, drivers and Windows up to date and working.
- **Speed up**: make Windows start faster.
- **Records**: the history of what Clearspace changed.

**Status bar (bottom)**: what Clearspace is doing, free space on `C:`, the size of the Recycle Bin, and
whether Clearspace runs as *Standard user* or *Administrator*.

**Details panel**: in most sections, clicking a row shows an explanation under the list.

**Several at once**: every list with checkboxes lets you act on many rows together. Tick the box in the
header to mark every row, click one box then **Shift+click** another to mark all rows between them, or
press **Ctrl+A** (again to unmark). The button at the bottom then says what it will do, for example
*Move 3 marked to Recycle Bin*, and **Unmark all** clears the marks. In Disk usage the marks are kept
while you move between folders and tabs.

**Keyboard**
| Key | Does |
|---|---|
| Up / Down arrows | Move in a list |
| Space | Mark or unmark the row |
| Ctrl+A | Mark every row (press again to unmark) |
| Shift+click a checkbox | Mark every row from the last checkbox clicked |
| Enter | Open the item (folder, or location in Explorer) |
| Backspace | Go up one folder (Disk usage) |
| F5 | Refresh the current section |
| Esc | Close a dialog or menu |
| Right-click | Menu with *Show in Explorer*, *Copy path* and more |

---

## 3. Ratings and safety

Clearspace rates what it finds so you know what you can remove without thinking:

| Rating | Meaning | What to do |
|---|---|---|
| **Safe** | Rebuilt automatically by Windows or the program. | Remove freely. |
| **Review** / **Check** | Probably not needed, but it depends on you (an old installer, a package cache you may want offline). | Read the details, then decide. |
| **Personal** | May be your own files or saved games. | Keep it unless you are sure. |
| **Info** | Explained only; changed elsewhere (another section or a Windows setting). | Follow the link to the right section. |

**What Clearspace never does**
- It never touches Windows system files, your Documents, Desktop, Pictures and other personal folders.
- It never removes passwords, bookmarks or browser extensions.
- It never uninstalls anything silently: uninstalling always runs the program's own uninstaller.
- It never deletes something without showing you first and asking to confirm.

**Where removed things go**: anything that is not rebuilt automatically goes to the **Recycle Bin**, so
it can be restored. The **Removal** column tells you which way each item goes.

**Activity log**: every change is written down (see [Activity log](#activity-log)).

---

## 4. Each section

### Drives
*Analyze > Drives*

**Shows**: each drive with its size, used and free space, and a summary of what can be cleaned (junk
rated Safe, junk to review, Recycle Bin).

**Use it**: as the home page. Press **Analyze** on a drive to see what fills it, or **Open Junk files**
to clean. **Empty Recycle Bin** (also in the Tools menu) deletes what is in the Recycle Bin for good,
after a question.

---

### Disk usage
*Analyze > Disk usage*

**Shows**: how much space every folder and file takes, like a map of your drive. The big colored blocks
are the biggest folders.

**From Explorer**: right-click a folder or drive and choose **Analyze with Clearspace** (on Windows 11
it is under *Show more options*) to open this page and scan it.

**Why it matters**: you can't free space well without knowing where it went. Often one forgotten folder
(old videos, a game, a backup) takes more than all junk combined.

**How to use it**
1. Choose a drive or folder in **Location**, press **Scan**. A whole-drive scan is much faster as
   administrator.
2. Double-click a folder to go into it, **Up** (or Backspace) to go back.
3. Tabs:
   - **Folders**: the folder tree with sizes and percentages.
   - **Largest files**: the biggest single files.
   - **File types**: which kinds of files (videos, archives, programs...) take the space.
   - **Changes**: compares two scans and shows which folders grew or shrank. Useful for "my disk was
     full again in a week, what grew?". It needs at least two scans of the same place.
   - **Search**: finds folders and big files of the scan by name, for example `*.iso` or `backup`.
4. Select a file or folder, then **Show in Explorer** or **Move to Recycle Bin**.
5. **Export CSV** saves the whole scan as a spreadsheet file in your Downloads folder.

**Shred**: right-click a file or folder, **Shred (delete for good)**. Its content is overwritten with
random data before it is deleted, so no recovery program can bring it back. It does not go to the Recycle
Bin: there is no undo. On an SSD, the drive itself may keep old copies out of reach of any program.

**Safe?** It only shows. Removing here is your decision; Windows and program folders are protected.

---

### Junk files
*Clean > Junk files*

**Shows**: caches, temporary files and leftovers on your PC, grouped (Windows temporary files, browser
caches, crash dumps, package caches, old installers in Downloads, Recycle Bin...), with size and rating.

**Why it builds up**: programs keep caches and temporary files and rarely clean after themselves.

**How to use it**
1. Clearspace measures everything when it opens. **Analyze again** measures again.
2. Items rated **Safe** are marked for you. Look at the **Review** items and mark the ones you want.
3. Press **Clean**.
4. Some items need administrator rights (Windows' own temp files): use **Restart as administrator**.

**Schedule...**: cleans the Safe items automatically every day or week, even when Clearspace is closed.
Only items rated Safe are cleaned this way.

**Safe?** Safe items: yes. Review items: read each one first (for example, old installers you may still
want to keep).

---

### Browsers
*Clean > Browsers*

**Shows**: for each browser and each profile (Chrome, Edge, Brave, Opera, Vivaldi, Firefox): the size
of its cache, offline site data, history and cookies.

**What each one is**
| Kind | What it is | After removing it |
|---|---|---|
| Cache | Saved copies of pages and images | Sites load a little slower once. Nothing else changes. |
| Offline data | Data sites keep to work offline | Some sites download it again. |
| History | The list of sites you visited | Gone (goes to the Recycle Bin). |
| Cookies | What keeps you signed in to sites | **You are signed out of websites.** |

**How to use it**: close the browser first (Clearspace refuses while it runs), tick the kinds under
**Remove**, mark profiles, press **Clean**.

**Safe?** Cache: yes. Cookies: only if you accept signing in again everywhere. Passwords, bookmarks and
extensions are never touched.

---

### Windows Update files
*Clean > Windows Update files*

**Shows**: the size of `C:\Windows\WinSxS`, where Windows keeps old versions of its components after
updates, and how much of it can be removed.

**Why it builds up**: after each update, Windows keeps the old version so the update can be removed.
Explorer shows this folder much bigger than it really is, because most of it is shared with Windows
itself.

**How to use it**
1. **Analyze** asks DISM (Windows' own servicing tool) to measure it. It can take 5 to 15 minutes; the
   last step is often slow.
2. If DISM recommends a cleanup, press **Clean up**. Keep the PC on; it can take 10 to 30 minutes.
3. Other update files (downloads, Delivery Optimization) are cleaned in Junk files.

**Safe?** Yes, DISM is Microsoft's tool and removes only what Windows no longer needs. Leave the box
*Also make installed updates permanent (/ResetBase)* unticked unless you need the extra space: with it,
updates installed so far can no longer be uninstalled.

---

### Installed programs
*Clean > Installed programs*

**Shows**: every program and Store app with its real size on disk, install date and when you last used
it.

**Why it matters**: programs you no longer use are often the biggest win.

**How to use it**
1. Sort by **Size** or **Last used** to find big programs you forgot.
2. Select one, press **Uninstall**. The program's own uninstaller opens; follow its steps (its window can
   open behind Clearspace, check the taskbar).
3. When it's done, Clearspace lists what the program left behind (its folders and settings) and lets
   you pick what to remove. Folders go to the Recycle Bin; settings are saved to a backup file first.
4. Several at once: tick their boxes, press **Uninstall N marked**. Tick **Uninstall quietly** to skip
   the uninstallers' questions where the program allows it. Leftovers are offered for each one after.

**Windows updates**: choose **Show > Windows updates** to list the updates Windows installed. Remove one
only if it caused a problem (Windows Update may install it again). Big monthly updates often can't be
removed this way; Settings > Windows Update > Update history > Uninstall updates can.

**Last used** comes from Windows' own records. "No record" means Windows never noted a start, not that
you never used it. Running as administrator gives more records.

**Safe?** Uninstalling is your choice. Runtimes and drivers (".NET", "Visual C++", "driver") show a
warning: other programs may need them.

---

### Program leftovers
*Clean > Program leftovers*

**Shows**: folders left by programs you uninstalled in the past, in AppData, ProgramData and Program
Files.

**Why it builds up**: many uninstallers leave their settings, caches and logs behind.

**How to use it**: press **Search**, look at each folder (double-click opens it), mark the ones you
don't need, press **Move to Recycle Bin**. Folders in ProgramData and Program Files need administrator
rights.

**How Clearspace decides**: a folder is listed only if no installed program, running program, service,
task, shortcut or PATH entry uses it, it contains no programs, nothing in it changed for 60 days, and it
is at least 1 MB.

**Safe?** Mostly, but check:
- **Personal** rating means it looks like saved games. Keep it if you may play again.
- A folder with a database may hold your own work (projects, notes). The details panel says so.

---

### Broken shortcuts
*Clean > Broken shortcuts*

**Shows**: shortcuts on the desktop, in the Start menu, on the taskbar and in *Send to* that open a
program or file that no longer exists, and empty folders in the Start menu.

**Why it builds up**: uninstallers often forget their shortcuts, and moving a program breaks them.

**How to use it**: press **Search**, mark the ones you don't need, press **Move to Recycle Bin**.
Shortcuts to network places and to drives that are not plugged in are never listed. Shortcuts for all
users need administrator rights.

**Safe?** Yes: they open nothing, and they go to the Recycle Bin.

---

### Empty folders
*Clean > Empty folders*

**Shows**: folders with no files in them or in any folder below, in the folder you choose.

**How to use it**: choose a folder (your user folder by default), press **Search**, mark folders, press
**Move to Recycle Bin**.

**Safe?** Mostly. Hidden and system folders, Windows and program folders, your main folders, tool folders
starting with a dot, code repositories and folders changed in the last 7 days are never listed. A few
programs expect an empty folder to exist; restore it from the Recycle Bin if one complains.

---

### Registry problems
*Clean > Registry problems*

**Shows**: registry entries that point to a program that is gone: programs still listed in Settings >
Apps although they were removed, names you can type in Win+R, and *Open with* entries.

**How to use it**: press **Search**, mark entries, press **Remove marked**.

**Safe?** Yes. Only entries whose program file is certainly missing are listed, and each one is saved to
a `.reg` backup file first. Clearspace doesn't do "deep registry cleaning": it frees no space, makes no
PC faster and can break programs.

---

### Duplicate files
*Clean > Duplicate files*

**Shows**: groups of files with exactly the same content, even with different names.

**How it works**: files of the same size are compared by their first and last bytes, then by their full
content, so two files are only called duplicates if they are truly identical. Fingerprints are
remembered, so a second search is much faster.

**How to use it**
1. Choose a **Folder** (for example your user folder) and a **Minimum size**, press **Search**.
2. **Select extra copies** marks every copy except one per group (it keeps the one in the best place,
   for example not the one in Downloads).
3. Check the marks, press **Move to Recycle Bin**.

**Safe?** At least one copy of each file is always kept. Program and system folders are skipped.

---

### Old large files
*Clean > Old large files*

**Shows**: big files you haven't opened or changed for a long time.

**How to use it**: choose a folder, a size (**Larger than**) and an age (**Unused for**), press
**Search**. Filter by **Type** (videos, archives, disk images...). Mark and **Move to Recycle Bin**.

**Safe?** Depends on the file: the **Rating** says *Safe* (installers, logs), *Check*, or *Personal*
(photos, videos, documents: make sure you have a copy). *Game file* rows belong to installed games and
can't be marked.

---

### Project build folders
*Clean > Project build folders*

**For**: people who write code. Code projects download libraries and create build output that take a
lot of space (`node_modules`, Python virtual environments, `target`, `build`...).

**How to use it**: choose the folder with your projects, press **Search**. **Show** can limit to
projects not touched for 30 days or more. **Select items rated Safe**, then **Delete**.

**Safe?** Yes for folders rated Safe: the **Rebuild with** column shows the command that recreates them
(for example `npm install`). A folder is listed only if its project file is next to it. These folders
are deleted permanently, because they are too big for the Recycle Bin and can be rebuilt.

---

### Hibernation and page file
*Clean > Hibernation and page file*

**Shows**: two big hidden files at the root of `C:`.

| File | What it is | Options |
|---|---|---|
| `hiberfil.sys` (hibernation) | Saves your open work when the PC hibernates; also used by Fast Startup. Often as big as several GB. | **Off** (frees it all, no Hibernate or Fast Startup), **Reduced** (enough for Fast Startup), **Full** |
| `pagefile.sys` (page file) | Extra memory on disk when RAM is full. | **Automatic** (recommended) or a custom size |

**How to use it**: pick an option, press **Apply**, accept the administrator prompt. Page file changes
apply after a restart.

**Safe?** Turning hibernation off is safe if you don't use Hibernate. Don't make the page file very small
or turn it off: programs can crash when memory runs out. Never delete these files by hand.

---

### WSL and Docker disks
*Clean > WSL and Docker disks*

**For**: people who use Linux in Windows (WSL) or Docker Desktop.

**Why it builds up**: their data is stored in a virtual disk file (`.vhdx`) that grows when you add data
but never shrinks when you delete it.

**How to use it**: quit Docker Desktop, mark the disks, press **Compact**, accept the administrator
prompt. Clearspace shuts WSL down, compacts each disk and shows how much was freed.

**Safe?** Yes, the data inside is kept; only the unused space is given back to Windows.

---

### Software updates
*Maintain > Software updates*

**Shows**: programs with a newer version, found by winget, and the game components and runtimes
(Visual C++, DirectX, XNA, OpenAL, .NET) with whether each is installed.

**Why it matters**: updates fix security holes and bugs. Many games refuse to start without a runtime.

**How to use it**
1. **Check for updates** (done for you when you open it).
2. Mark the programs, press **Install marked**. Each is updated with its own official installer, one
   after another, without questions. Close the programs first.
3. **Show > Game components and runtimes** lists the runtimes; mark the missing ones to install them.
4. Right-click an update, **Ignore**, to stop seeing it.

**Safe?** Yes: the installers come from each program's official download address. Programs installed for
all users ask for administrator permission.

---

### Drivers
*Maintain > Drivers*

**Shows**, in tabs:
- **Updates**: driver updates Windows Update has for your devices (the same ones Settings > Windows
  Update > Optional updates offers). Firmware (BIOS) updates are marked.
- **Problems**: devices Windows reports a problem with, what the problem means, and buttons to turn the
  device on, restart it, or scan for hardware changes.
- **Driver store**: drivers saved on your PC. An *old version* has a newer version of the same driver
  next to it and no device using it, so it can be removed. **Back up drivers** copies them to a folder;
  **Restore a backup** installs them again (for example after reinstalling Windows).
- **Not connected**: devices you plugged in before (USB drives, phones, monitors). Removing one only
  removes its entry; Windows sets it up again when you plug it in.
- **Graphics**: each NVIDIA, AMD or Intel graphics card with its driver version and how old it is.
  **Open NVIDIA app** (or AMD Software, Intel Graphics Software) checks for and installs a newer driver;
  **driver page** opens the maker's download page. On a laptop, the laptop maker's support page may have
  a driver made for your model.
- **This PC**: processor, memory, graphics, disks, network and battery.

**Safe?** Yes. Drivers come only from Windows Update, tested for your PC. Before a firmware update, plug
in the laptop and don't turn it off. Making a restore point first (Repair Windows) gives you a way back.

---

### Repair Windows
*Maintain > Repair Windows*

**Shows**: Windows' own repair tools, your antivirus and firewall status, power plans and restore points.

**When Windows misbehaves**: run **Repair the Windows image (DISM)**, then **Check system files (SFC)**.
**Check the disk for errors** looks at the drive's file system. **Reset the network settings** fixes a
broken connection (restart afterwards). **Restart Windows audio** helps when sound stops.

**Safe?** Yes, they are Microsoft's tools. **Remove plan** only removes power plans programs added
(Windows' own plans are kept). Game Mode is on by default; its button opens Windows' settings.

---

### Browser extensions
*Maintain > Browser extensions*

**Shows**: the extensions of every browser profile, where they came from and whether they are on.

**How to use it**: select one and press **Open in browser** to remove or turn it off on the browser's own
page. An extension marked **Policy** was forced on by a program: **Remove policy** first (it is saved to a
`.reg` file), then remove the extension in the browser.

**Safe?** Yes. Clearspace changes nothing in your browsers itself.

---

### Startup programs
*Speed up > Startup programs*

**Shows**: everything that starts by itself with Windows or when you sign in: programs, scheduled tasks
and services (Microsoft's own are not listed), with publisher, memory used now and, as administrator,
how many seconds each one delayed your last startups (**Startup delay**).

**Why it matters**: the more programs start by themselves, the slower your PC starts and the less memory
is free.

**How to use it**
1. Sort by **Startup delay** or **Memory now** to find the heavy ones.
2. Select one, press **Turn off**. It stays installed and you can still open it yourself; it just stops
   starting by itself. **Turn on** restores it.
   Several at once: tick their boxes, press **Turn off N marked** (or **Turn on N marked** when all are off).
3. Filters: **Show** (on / off) and type (programs, scheduled tasks, services).

**Services**: turning one off sets it to *Manual*: it starts only when a program needs it, instead of
with Windows. If a device or program stops working, turn it on again.

**Safe?** Yes, everything can be turned back on. Keep on: antivirus, drivers for your touchpad, audio or
graphics, and sync tools you rely on (OneDrive, Dropbox).

---

### Performance monitor
*View > Performance monitor*

**Shows**: a small bar on your desktop with how much memory (RAM), processor (CPU), disk and network your
PC is using right now. Above 80 % a number turns amber, above 90 % red.

**How to use it**
- It sits on the desktop, under your windows. Right-click it and tick **Keep on top of windows** to see
  it over games and programs too.
- Drag it where you want it; near a screen edge it sticks to it.
- Click it (or the arrow) to open the details: the programs using the most memory and processor, and
  disk and network speed. Point at a program and press its **x** to end it, after a question. Work not
  saved in it is lost.
- The lightning button on the left is **Free up RAM**.
- Right-click it for **Open Clearspace**, **Start with Windows** and **Close the monitor**.

It keeps running when you close Clearspace, and clicking it never takes the keyboard from your game or
program. Windows' own programs and Clearspace can't be ended from it.

**Free up RAM** asks Windows to take back the memory programs hold but aren't using right now, so the
RAM number drops. A program takes back what it needs the next time you use it, which can make switching
to it a little slower once. The program in front (your game) is left alone, and Windows' file cache is
not touched. A high RAM number is normal: Windows uses free memory to make things faster.

---

### Activity log
*Records > Activity log*

**Shows**: every change Clearspace made: time, action, item, space freed and notes. Use it to remember
what you did, or to find something to restore.

---

## 5. A first cleanup, step by step

1. **Drives**: note your free space.
2. **Junk files**: clean the items rated Safe.
3. **Browsers**: clean caches only (not cookies, unless you want to sign out).
4. **Installed programs**: sort by Last used, uninstall big programs you no longer use, and remove what
   they leave behind.
5. **Disk usage**: scan `C:` and look for big forgotten folders.
6. **Duplicate files** and **Old large files** on your user folder: review carefully.
7. **Startup programs**: turn off what you don't need at startup.
8. **Recycle Bin**: once you are sure everything still works, empty it to free the space for good.
9. Optional: **Junk files > Schedule...** to keep it clean automatically.

---

## 6. Undoing a change

| What you did | How to undo |
|---|---|
| Moved files or folders to the Recycle Bin | Open the Recycle Bin, right-click, *Restore*. |
| Removed a program's settings (registry) | Double-click the backup `.reg` file in `%LOCALAPPDATA%\Clearspace\backups\registry`. |
| Turned off a startup item | Select it in Startup programs, **Turn on**. |
| Changed hibernation or page file | Choose the previous option and **Apply**. |
| Cleaned caches | Nothing to do: programs rebuild them. |
| Cleaned browser cookies or history | Can't be undone (history goes to the Recycle Bin when possible). |
| Uninstalled a program | Install it again. |
| Shredded a file | Can't be undone. |
| Installed a driver | Device Manager > the device > Properties > Driver > *Roll Back Driver*, or go back to a restore point. |
| Removed an old driver version or a device entry | Restore a driver backup; a device comes back when you plug it in. |
| Reset the network settings | Set fixed IP or DNS settings again if you had any. |
| Removed a Windows update | Install it again from Windows Update. |
| Ended a program from the performance monitor | Start it again. Unsaved work in it can't be brought back. |

---

## 7. Questions

**Why does Clearspace ask for administrator rights?**
Some files belong to Windows or to all users. Windows only lets an administrator change them. Clearspace
works without it; the sections that need it say so.

**Will cleaning make my PC faster?**
Freeing space helps when the drive is almost full. Turning off startup programs is what makes startup
faster.

**I cleaned, but free space didn't change much.**
Files moved to the Recycle Bin still take space. Empty it once you're sure.

**Is it safe to delete something Clearspace doesn't list?**
Be careful with anything in `C:\Windows`, Program Files and AppData. If unsure, uninstall programs the
normal way and let Clearspace find leftovers.

**How do I remove Clearspace?**
Settings > Apps > Installed apps > Clearspace > Uninstall. It asks whether to keep its data (activity
log, scan history, backups).
