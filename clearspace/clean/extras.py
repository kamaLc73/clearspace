"""Installed Windows updates (list and uninstall) and the file shredder."""
import os
import re
import secrets
import stat
import time

from clearspace.core import cleaner
from clearspace.core import tasks
from clearspace.core import winapi

WUSA = os.path.join(tasks.SYS32, "wusa.exe")

PS_UPDATES = r"""
$qfe = @(Get-CimInstance Win32_QuickFixEngineering | ForEach-Object {
  $d = ''; try { if ($_.InstalledOn) { $d = ([datetime]$_.InstalledOn).ToString('yyyy-MM-dd') } } catch {}
  @{ kb = [string]$_.HotFixID; kind = [string]$_.Description; date = $d } })
$titles = @{}
try {
  $h = (New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher()
  $n = $h.GetTotalHistoryCount()
  if ($n -gt 0) { foreach ($e in $h.QueryHistory(0, [Math]::Min($n, 1000))) {
    if ($e.Title -match '(KB\d+)' -and -not $titles.ContainsKey($Matches[1])) { $titles[$Matches[1]] = [string]$e.Title } } }
} catch {}
Save @{ qfe = $qfe; titles = $titles }
"""
WUSA_RESULT = {
    0: (True, "Removed."),
    3010: (True, "Removed. Restart Windows to finish."),
    1223: (False, "Cancelled."),
    0x800704C7: (False, "Cancelled."),
    0x240007: (False, "It is not installed."),
}
SETTINGS_HINT = ("Windows could not remove it this way. Cumulative updates can be removed only in "
                 "Settings > Windows Update > Update history > Uninstall updates.")


def installed_updates():
    data = tasks.query(PS_UPDATES, timeout=120) or {}
    titles = data.get("titles") or {}
    out = []
    for q in data.get("qfe") or []:
        kb = q["kb"].upper()
        if not re.fullmatch(r"KB\d{5,8}", kb):
            continue
        out.append({"kb": kb, "title": titles.get(kb) or f"{q['kind'] or 'Update'} {kb}", "kind": q["kind"],
                    "date": q["date"]})
    return sorted(out, key=lambda u: u["date"], reverse=True)


class UpdateRemover:
    def __init__(self):
        self.job = tasks.Job("Removing an update")

    def start(self, kb):
        kb = str(kb).upper()
        if kb not in {u["kb"] for u in installed_updates()}:
            raise ValueError("That update is not installed any more. Refresh the list.")
        self.job.start("uninstall", self._run, kb)

    def _run(self, job, kb):
        job.stage = f"Removing {kb}: Windows asks you to confirm"
        # wusa shows its own confirmation, so its window must be visible.
        proc = winapi.start_elevated(WUSA, f"/uninstall /kb:{kb[2:]} /norestart", show=True)
        if proc is None:
            err = winapi.last_start_error()
            return {"ok": False, "kb": kb, "message": "Administrator permission was not given." if err == 1223
                    else f"Could not start it (error {err})."}
        code = None
        while code is None:
            code = proc.poll(1000)
        ok, message = WUSA_RESULT.get(code & 0xFFFFFFFF, (False, f"{SETTINGS_HINT} (code {code & 0xFFFFFFFF:#x})"))
        cleaner.log_action("update_removed", name=kb, ok=ok)
        return {"ok": ok, "kb": kb, "message": message}


# ================================================================== shredder

CHUNK = 1024 * 1024


def _shred_file(path):
    """Overwrite a file once with random bytes, rename it to a random name, then delete it."""
    st = os.stat(path, follow_symlinks=False)
    if st.st_file_attributes & 0x400:
        raise OSError("It is a link, so it was kept.")
    if st.st_nlink > 1:  # the same data has another name (a hard link): overwriting would change that file too
        raise OSError("The same file has another name (a hard link), so it was kept.")
    if st.st_file_attributes & 0x1:
        os.chmod(path, stat.S_IWRITE)
    size = st.st_size
    with open(path, "r+b", buffering=0) as f:
        left = size
        while left > 0:
            n = min(CHUNK, left)
            f.write(secrets.token_bytes(n))
            left -= n
        f.flush()
        os.fsync(f.fileno())
    tmp = os.path.join(os.path.dirname(path), secrets.token_hex(8))
    os.rename(path, tmp)
    os.remove(tmp)
    return size


class Shredder:
    def __init__(self):
        self.job = tasks.Job("The shredder")
        self._cancel = False

    def start(self, paths):
        checked = []
        for p in dict.fromkeys(paths):
            p = os.path.abspath(p)
            reason = cleaner.is_protected(p)
            if reason:
                raise ValueError(f"{p}: {reason}")
            if not os.path.lexists(p):
                raise ValueError(f"Not found: {p}")
            checked.append(p)
        if not checked:
            raise ValueError("Choose files or folders first.")
        self._cancel = False
        self.job.start("shred", self._run, checked)

    def cancel(self):
        self._cancel = True

    def _run(self, job, paths):
        files, dirs = [], []
        for p in paths:
            a = os.stat(p, follow_symlinks=False).st_file_attributes
            if a & 0x400 or not os.path.isdir(p):
                files.append(p)
                continue
            for root, sub, names in os.walk(p, topdown=True):
                sub[:] = [d for d in sub if not os.stat(os.path.join(root, d), follow_symlinks=False).st_file_attributes & 0x400]
                files += [os.path.join(root, n) for n in names]
                dirs.append(root)
        done = freed = 0
        failed = []
        for n, f in enumerate(files):
            if self._cancel:
                failed.append({"path": f, "reason": "Stopped"})
                continue
            job.stage, job.percent = f"Shredding {os.path.basename(f)} ({n + 1} of {len(files)})", 100 * n / max(len(files), 1)
            try:
                freed += _shred_file(f)
                done += 1
            except OSError as e:
                failed.append({"path": f, "reason": e.strerror or str(e)})
        for d in sorted(dirs, key=len, reverse=True):  # deepest first; only empty folders go
            try:
                os.rmdir(d)
            except OSError:
                pass
        for p in paths:
            cleaner.log_action("shred", path=p, freed=freed, failed=len(failed))
        return {"ok": not failed, "done": done, "freed": freed, "failed": failed[:200], "failed_count": len(failed)}
