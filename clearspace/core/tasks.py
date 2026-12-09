"""Background jobs and Windows commands for the maintenance views (software, drivers, repair).

An elevated process can't hand its output back to us, so commands write to a file in
DATA_DIR\\work, which is read while they run (for progress) and when they end.
"""
import base64
import json
import os
import re
import subprocess
import threading
import time
import uuid

from clearspace.core import cleaner
from clearspace.core import winapi

NO_WINDOW = 0x08000000
WINDIR = os.environ.get("WINDIR", r"C:\Windows")
SYS32 = os.path.join(WINDIR, "System32")
CMD = os.path.join(SYS32, "cmd.exe")
POWERSHELL = os.path.join(SYS32, "WindowsPowerShell", "v1.0", "powershell.exe")
WORK = os.path.join(cleaner.DATA_DIR, "work")


class Job:
    """One long operation at a time per feature, polled by the UI through status()."""

    def __init__(self, what):
        self.what = what
        self.state, self.action, self.stage, self.percent, self.result = "idle", "", "", 0.0, None
        self.output = ""  # the last lines a command printed, shown while it runs
        self.started = 0.0
        self.lock = threading.Lock()

    def status(self):
        return {"state": self.state, "action": self.action, "stage": self.stage, "percent": self.percent,
                "result": self.result, "output": self.output,
                "elapsed": int(time.time() - self.started) if self.started else 0}

    def start(self, action, fn, *args):
        with self.lock:
            if self.state == "running":
                raise RuntimeError(f"{self.what} is already running. Wait for it to finish.")
            self.state, self.action, self.stage, self.percent, self.result = "running", action, "Starting", 0.0, None
            self.output = ""
            self.started = time.time()
        threading.Thread(target=self._run, args=(fn, args), daemon=True).start()

    def _run(self, fn, args):
        try:
            self.result = fn(self, *args)
        except PermissionError as e:
            self.result = {"ok": False, "message": str(e)}
        except Exception as e:  # never leave the job stuck in "running"
            self.result = {"ok": False, "message": f"Unexpected error: {e}"}
        finally:
            self.stage, self.state = "", "done"


def read_output(path):
    """Text a command wrote to a file: UTF-16 (sfc, some PowerShell), UTF-8 or the console code page.
    Progress lines rewritten with a carriage return are kept as their last state."""
    try:
        with open(path, "rb") as f:
            raw = f.read()
    except OSError:
        return ""
    if raw[:2] in (b"\xff\xfe", b"\xfe\xff"):
        text = raw.decode("utf-16", "replace")
    elif len(raw) > 4 and raw[1:40:2].count(0) > 15:  # UTF-16 without a byte order mark
        text = raw.decode("utf-16-le", "replace")
    else:
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError:
            text = raw.decode("oem", "replace")
    lines = []
    for line in text.replace("\r\n", "\n").split("\n"):
        lines.append(line.rstrip("\r").split("\r")[-1].rstrip())
    return "\n".join(lines).replace("\x00", "").strip()


def percent(text):
    found = re.findall(r"(\d{1,3}(?:\.\d+)?)\s?%", text)
    try:
        return min(100.0, float(found[-1])) if found else 0.0
    except ValueError:
        return 0.0


def tail(text, lines=12):
    rows = [r for r in text.split("\n") if r.strip()]
    return "\n".join(rows[-lines:])


def work_file(name):
    """A fresh file in the work folder. A random part keeps two jobs from sharing one file."""
    os.makedirs(WORK, exist_ok=True)
    stem, ext = os.path.splitext(name)
    path = os.path.join(WORK, f"{stem}-{uuid.uuid4().hex[:8]}{ext}")
    try:
        os.remove(path)
    except OSError:
        pass
    return path


class _Local:
    """A process started without UAC, with the same poll() as winapi.ElevatedProcess."""

    def __init__(self, popen):
        self.p = popen

    def poll(self, wait_ms=0):
        try:
            return self.p.wait(wait_ms / 1000)
        except subprocess.TimeoutExpired:
            return None


def start(exe, params, admin):
    """Start exe hidden; with admin=True through one UAC prompt (none if Clearspace is already admin).
    Raises PermissionError when the prompt is refused."""
    if not admin or winapi.is_admin():
        return _Local(subprocess.Popen(f'"{exe}" {params}', creationflags=NO_WINDOW))
    proc = winapi.start_elevated(exe, params)
    if proc is None:
        err = winapi.last_start_error()
        raise PermissionError("Administrator permission was not given." if err == 1223
                              else f"Could not start it (error {err}).")
    return proc


def run(line, admin=False, out=None, on_poll=None):
    """Run a cmd.exe command line, output to the file `out`. Returns (exit code, output text).

    on_poll(text) is called about once a second with the output so far."""
    out = out or work_file("command.txt")
    proc = start(CMD, f'/c "({line}) > "{out}" 2>&1"', admin)
    while True:
        code = proc.poll(800)
        if code is not None:
            break
        if on_poll:
            on_poll(read_output(out))
    text = read_output(out)
    _remove(out)
    return code, text


def ps_script(script, admin=False, timeout=None, on_poll=None):
    """Run a PowerShell script (encoded on the command line, so nothing on disk can be swapped
    before an elevated run). The script reports with Save <object> (JSON in $out); an error
    becomes {"error": message}. Returns (exit code, the JSON text)."""
    out = work_file("script.txt")
    full = (f"$ErrorActionPreference = 'Stop'\n$out = '{out}'\n"
            "function Save($obj) { [IO.File]::WriteAllText($out, (ConvertTo-Json -InputObject $obj -Depth 6 "
            "-Compress), [Text.UTF8Encoding]::new($false)) }\n"
            f"try {{\n{script}\n}} catch {{ Save @{{ error = $_.Exception.Message }}; exit 1 }}")
    enc = base64.b64encode(full.encode("utf-16-le")).decode()
    proc = start(POWERSHELL, f"-NoProfile -NonInteractive -ExecutionPolicy Bypass -EncodedCommand {enc}", admin)
    began = time.time()
    while True:
        code = proc.poll(800)
        if code is not None:
            break
        if on_poll:
            on_poll(read_output(out))
        if timeout and time.time() - began > timeout and isinstance(proc, _Local):
            proc.p.kill()
            _remove(out)
            return -1, "It took too long and was stopped."
    text = read_output(out)
    _remove(out)
    return code, text


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


def query(script, timeout=120):
    """Run a read-only PowerShell script without UAC; it reports with Save <object>.
    Returns the parsed JSON (None if it saved nothing). Raises RuntimeError on an error."""
    code, text = ps_script(script, timeout=timeout)
    data = json.loads(text) if text else None
    if isinstance(data, dict) and set(data) == {"error"}:
        raise RuntimeError(data["error"])
    if code == -1:
        raise RuntimeError(text or "PowerShell did not answer in time.")
    return data
