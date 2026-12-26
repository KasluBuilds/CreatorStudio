"""One entry in the Task Scheduler of Windows that starts `collect` every day. There is only one: it always has the same name, so
turning it on again replaces it. Nothing here collects; what a run brought is told by the store.

The entry belongs to the user who is logged in, needs no password and no administrator, starts later when the computer was off at
the time, waits for a network, and never starts a second run beside one that is still going."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Callable, Sequence
from xml.etree import ElementTree as ET
from xml.sax.saxutils import escape

from .registry import RegistryError
from .store import Store, iso, moment

NAME = "CreatorStudio topic collection"
TIMES = ("12:00", "20:00")                  # two chances a day: one missed or failed run is made good on the same day
OLD_AFTER_H = 36
LOG = "last_scheduled_run.txt"              # what the last started run printed; it lies in the store
HERE = Path(__file__).resolve().parents[1]
NEVER_RUN = 267011                          # a result of the Task Scheduler that is no exit code
FINISHED = (0, 1, 3)                        # exit codes of a `collect` that came to its end
_NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
_QUERY = """$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8
$t = Get-ScheduledTask -TaskPath '\\' | Where-Object TaskName -eq '{name}'
if (-not $t) {{ 'null'; exit 0 }}
$i = $t | Get-ScheduledTaskInfo
$when = {{ param($d) if ($d) {{ $d.ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ssZ', [Globalization.CultureInfo]::InvariantCulture) }} }}
@{{ xml = ($t | Export-ScheduledTask); state = "$($t.State)"; last = (& $when $i.LastRunTime); next = (& $when $i.NextRunTime); result = [long]$i.LastTaskResult }} | ConvertTo-Json"""


def _windows(command: Sequence[str]) -> subprocess.CompletedProcess:
    if os.name != "nt":
        raise RegistryError("the daily collection uses the Task Scheduler of Windows; elsewhere start `collect` with cron")
    try:
        return subprocess.run(command, capture_output=True, encoding="utf-8", errors="replace", timeout=60, creationflags=0x08000000)       # no window
    except subprocess.TimeoutExpired as exc:
        raise RegistryError("Windows did not answer within 60 seconds") from exc


def read(run: Callable = _windows) -> dict | None:
    """What Windows knows of the entry; None when there is none."""
    r = run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _QUERY.format(name=NAME)])
    try:
        if r.returncode:
            raise ValueError
        found = json.loads(r.stdout)
        if found is None:
            return None
        task = ET.fromstring(re.sub(r"^\s*<\?xml.*?\?>", "", found["xml"]))
        found.update({k: task.findtext(f"t:Actions/t:Exec/t:{tag}", "", _NS) for k, tag in (("program", "Command"), ("arguments", "Arguments"), ("folder", "WorkingDirectory"))})
        found["since"] = min((x.text or "" for x in task.iterfind("t:Triggers/*/t:StartBoundary", _NS)), default="")[:10]
        m = re.search(r'--store (?:"([^"]+)"|(\S+))', found["arguments"])
        found["store"] = m and (m[1] or m[2])
        return found
    except (ValueError, KeyError, TypeError, AttributeError, ET.ParseError) as exc:
        raise RegistryError(f"the Task Scheduler could not be asked: {(r.stderr or '').strip()[:200] or type(exc).__name__}") from exc


def task_xml(store: Path, times: Sequence[str], today: dt.date, program: Path, folder: Path = HERE) -> str:
    arguments = subprocess.list2cmdline(["-B", "-m", "topic_sources", "collect", "--store", str(store), "--log", str(store / LOG)])
    triggers = "".join(f"<CalendarTrigger><StartBoundary>{today}T{t}:00</StartBoundary><Enabled>true</Enabled><ScheduleByDay><DaysInterval>1</DaysInterval></ScheduleByDay></CalendarTrigger>"
                       for t in times)
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="{_NS['t']}">
<RegistrationInfo><Description>Collects public topic lists for CreatorStudio. Turn off: python -B -m topic_sources schedule off</Description></RegistrationInfo>
<Triggers>{triggers}</Triggers>
<Principals><Principal id="Author"><LogonType>InteractiveToken</LogonType><RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
<Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy><DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
<StartWhenAvailable>true</StartWhenAvailable><RunOnlyIfNetworkAvailable>true</RunOnlyIfNetworkAvailable><ExecutionTimeLimit>PT30M</ExecutionTimeLimit><Enabled>true</Enabled></Settings>
<Actions Context="Author"><Exec><Command>{escape(str(program))}</Command><Arguments>{escape(arguments)}</Arguments><WorkingDirectory>{escape(str(folder))}</WorkingDirectory></Exec></Actions>
</Task>"""


def _is_ours(found: dict) -> bool:
    return "-m topic_sources collect" in found["arguments"]


def turn_on(store: Path, times: Sequence[str] = TIMES, *, run: Callable = _windows, today: dt.date | None = None, folder: Path = HERE) -> dict:
    """Makes the entry or replaces it, and returns it as Windows tells it afterwards."""
    if not times or len(set(times)) != len(times) or not all(re.fullmatch(r"(?:[01]\d|2[0-3]):[0-5]\d", t) for t in times):
        raise RegistryError("times are written HH:MM, each once")
    if not (folder.parent / ".git").is_dir():                       # a worktree has a file there; it may be deleted with its branch
        raise RegistryError("turn the daily collection on from the main folder of the project, not from a worktree")
    program = Path(sys.executable).with_name("pythonw.exe")          # no black window every day
    if not program.is_file():
        raise RegistryError(f"{program.name} is missing beside the Python that runs this")
    before = read(run)
    if before and not _is_ours(before):
        raise RegistryError(f"another program has a scheduled task named {NAME!r}; it is not replaced")
    store = Path(store).resolve()
    if any("%" in str(x) for x in (store, folder, program)):
        raise RegistryError("a path with % cannot be used: Windows would replace it")
    store.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        file = Path(tmp) / "task.xml"
        file.write_text(task_xml(store, times, today or dt.date.today(), program, folder), encoding="utf-16")
        r = run(["schtasks", "/Create", "/TN", NAME, "/XML", str(file), "/F"])
    after = read(run)
    if r.returncode or not after or after["store"] != str(store):
        raise RegistryError(f"Windows did not take the scheduled task over: {(r.stderr or r.stdout or '').strip()[:300]}")
    return after


def turn_off(run: Callable = _windows) -> bool:
    """Removes the entry; the store stays. False when there was none."""
    found = read(run)
    if not found:
        return False
    if not _is_ours(found):
        raise RegistryError(f"the scheduled task named {NAME!r} belongs to another program; it is not removed")
    r = run(["schtasks", "/Delete", "/TN", NAME, "/F"])
    if r.returncode or read(run):
        raise RegistryError(f"Windows did not remove the scheduled task: {(r.stderr or r.stdout or '').strip()[:300]}")
    return True


def last_runs(store: Store) -> dict:
    """The last run that was finished, the last one in which a source delivered something, and `failed`: the sources whose newest
    answer was a failure. A source is not asked again before its pause is over, so its answer can be from an earlier run."""
    from .health import WORKED
    done = [r for r in store.runs() if r["finished_at"]]
    good = [r for r in done if any(x["asked"] and x["items"] and x["state"] in WORKED for x in r["sources"].values())]
    since = moment(done[-1]["finished_at"]) - dt.timedelta(hours=OLD_AFTER_H) if done else None
    named = {i for r in done if moment(r["finished_at"]) >= since for i in r["sources"]}                # a source that was turned off is in no new run
    newest = {i: answers[-1]["state"] for i in named if (answers := store.results(i))}
    failed = sorted(i for i, state in newest.items() if state not in WORKED)
    return {"last_finished": done[-1] if done else None, "last_success": good[-1]["finished_at"] if good else None, "failed": failed, "none_answered": bool(failed) and len(failed) == len(newest)}


def _log_is_whole(store: Path, started: str) -> bool:
    """Whether the log came to its end after this start. Exit code 1 alone does not tell a failed source from code that could not be loaded.
    The end counts, not the beginning: Windows also moves its last start when it refuses a second one beside a running one."""
    try:
        text = (store / LOG).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return False
    m = re.match(r"finished (\S+Z), exit code", text.rstrip().rpartition("\n")[2])
    return bool(m) and moment(m[1]) >= moment(started)


def status(run: Callable = _windows, now: dt.datetime | None = None) -> dict:
    """`problems` is empty only when the entry is there, can start, and its last start left a finished run with items in the store."""
    now, found = now or dt.datetime.now(dt.timezone.utc), read(run)
    if not found or not _is_ours(found):
        return {"active": False, "problems": ["no daily collection is set up: python -B -m topic_sources schedule on --store DIR"]}
    problems = []
    if found["state"] == "Disabled":
        problems.append("the scheduled task is switched off in Windows")
    for what in ("program", "folder"):
        if not Path(found[what]).exists():
            problems.append(f"the {what} of the scheduled task is gone: {found[what]}; turn the collection on again")
    started = found["last"] if found["result"] != NEVER_RUN and found["last"] and moment(found["last"]).year > 2000 else None
    if not found["store"] or not Path(found["store"]).is_dir():
        problems.append(f"the store is gone: {found['store']}")
    store = Store(found["store"] or "")
    seen, busy = last_runs(store), found["state"] == "Running"
    done, good = seen["last_finished"], seen["last_success"]
    if started and not busy and (found["result"] not in FINISHED or not done or moment(done["finished_at"]) < moment(started) or not _log_is_whole(Path(found["store"] or ""), started)):
        problems.append(f"the start of {started} did not finish its run (result {found['result']}); see {LOG} in the store")
    if seen["none_answered"]:
        problems.append("no source answered when it was last asked")
    if good and now - moment(good) > dt.timedelta(hours=OLD_AFTER_H):
        problems.append(f"no source has delivered anything for more than {OLD_AFTER_H} hours")
    elif not good and started and not busy:
        problems.append("no source has delivered anything yet")
    if not started and found["since"] and now.date() - dt.date.fromisoformat(found["since"]) > dt.timedelta(days=2):
        problems.append(f"Windows has never started it, although it is set up since {found['since']}")
    return {"active": found["state"] != "Disabled", "next_start": found["next"], "last_start": started, "running": busy, "store": found["store"],
            "last_finished": done and done["finished_at"], "last_success": good, "failed_sources": seen["failed"], "unreadable_lines": store.broken_lines, "problems": problems, "checked_at": iso(now)}
