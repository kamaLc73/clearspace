"""Scheduled cleaning: a Windows Task Scheduler task that runs Clearspace with --clean-safe.

The task runs as the signed-in user without administrator rights, so it cleans the Junk files
items rated Safe that don't need administrator. If the PC was off at the planned time, it runs at
the next chance. Each run writes one "Scheduled clean" entry to the activity log.
"""
import datetime
import os
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

from clearspace.core import cleaner
from clearspace.core import winapi

TASK = r"\Clearspace\Clean junk"
NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
NO_WINDOW = 0x08000000


def command():
    """(program, arguments) the task starts."""
    if cleaner.FROZEN:
        return sys.executable, "--clean-safe"
    pythonw = os.path.join(os.path.dirname(sys.executable), "pythonw.exe")  # no console window
    exe = pythonw if os.path.isfile(pythonw) else sys.executable
    return exe, f'"{os.path.join(cleaner.ROOT, "app.py")}" --clean-safe'


def _schtasks(*args):
    return subprocess.run(["schtasks", *args], capture_output=True, creationflags=NO_WINDOW)


def _decode(b):
    for enc in ("utf-16", "utf-8", "mbcs"):
        try:
            text = b.decode(enc)
            if "<Task" in text:
                return text
        except UnicodeDecodeError:
            continue
    return ""


def last_run():
    for e in cleaner.read_log(500):
        if e.get("action") == "scheduled_clean":
            return e
    return None


def status(task=TASK):
    out = {"enabled": False, "frequency": "weekly", "day": "Sunday", "time": "12:00",
           "other_copy": False, "last": last_run()}
    r = _schtasks("/Query", "/TN", task, "/XML")
    text = _decode(r.stdout) if r.returncode == 0 else ""
    if not text:
        return out
    try:
        root = ET.fromstring(text.lstrip("﻿"))
    except ET.ParseError:
        return out
    out["enabled"] = (root.findtext("t:Settings/t:Enabled", "true", NS) or "true").lower() == "true"
    start = root.findtext(".//t:CalendarTrigger/t:StartBoundary", "", NS)
    if "T" in start:
        out["time"] = start.split("T")[1][:5]
    week = root.find(".//t:ScheduleByWeek/t:DaysOfWeek", NS)
    if week is not None and len(week):
        out["frequency"] = "weekly"
        out["day"] = week[0].tag.split("}")[1]
    elif root.find(".//t:ScheduleByDay", NS) is not None:
        out["frequency"] = "daily"
    exe = root.findtext(".//t:Exec/t:Command", "", NS).strip('"')
    out["exe"] = exe
    out["other_copy"] = os.path.normcase(exe) != os.path.normcase(command()[0])
    return out


def task_xml(frequency, day, at):
    exe, args = command()
    start = f"{datetime.date.today().isoformat()}T{at}:00"
    if frequency == "daily":
        sched = "<ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay>"
    else:
        sched = f"<ScheduleByWeek><DaysOfWeek><{day} /></DaysOfWeek><WeeksInterval>1</WeeksInterval></ScheduleByWeek>"
    user = escape(f"{os.environ.get('USERDOMAIN', '')}\\{os.environ.get('USERNAME', '')}".lstrip("\\"))
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Clearspace: removes junk files rated Safe (temporary files, caches).</Description></RegistrationInfo>
  <Triggers><CalendarTrigger><StartBoundary>{start}</StartBoundary>{sched}</CalendarTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>{user}</UserId><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT1H</ExecutionTimeLimit>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author"><Exec><Command>{escape(exe)}</Command><Arguments>{escape(args)}</Arguments></Exec></Actions>
</Task>
"""


def set_schedule(frequency, day="Sunday", at="12:00", task=TASK):
    if frequency == "off":
        r = _schtasks("/Delete", "/TN", task, "/F")
        return {"ok": r.returncode == 0 or not status()["enabled"]}
    if frequency not in ("daily", "weekly") or day not in DAYS:
        raise ValueError("Unknown schedule")
    h, _, m = at.partition(":")
    if not (h.isdigit() and m.isdigit() and int(h) < 24 and int(m) < 60):
        raise ValueError("Bad time")
    at = f"{int(h):02d}:{int(m):02d}"
    fd, path = tempfile.mkstemp(suffix=".xml")
    try:
        with os.fdopen(fd, "w", encoding="utf-16") as f:
            f.write(task_xml(frequency, day, at))
        r = _schtasks("/Create", "/TN", task, "/XML", path, "/F")
    finally:
        os.remove(path)
    if r.returncode != 0:
        raise RuntimeError("Task Scheduler refused: " + (r.stderr or r.stdout).decode("mbcs", "replace").strip())
    return {"ok": True}


def safe_rules(admin):
    return [r for r in cleaner.load_rules()
            if r.get("level") == "safe" and r.get("type") is None and (admin or not r.get("admin"))]


def run_clean():
    """What the task runs: clean every Safe item, then write one log entry."""
    freed = removed = failed = 0
    names = []
    for rule in safe_rules(winapi.is_admin()):
        res = cleaner.clean_rule(rule)
        freed, removed, failed = freed + res["freed"], removed + res["removed"], failed + res["failed"]
        if res["removed"]:
            names.append(rule["name"])
    cleaner.log_action("scheduled_clean", name=", ".join(names) or "Nothing to remove",
                       freed=freed, removed=removed, failed=failed)
    return freed, removed, failed
