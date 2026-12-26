# schtasks_agent.py

Install, uninstall, switch, run and end a Windows Task Scheduler task, each step confirmed
by `schtasks /Query`'s own answer rather than by a `schtasks` exit code. The Task Scheduler
counterpart of `launchd_agent`. An import-only library: no CLI and no output.

## Why it exists

Every workspace job that runs under Task Scheduler repeats one sequence: write the task XML,
register it with `schtasks /Create`, and wait until `schtasks /Query` says it is there. The
usage_window_primer carried the first proven copy of that sequence; this module is the same
behavior written once, for the platform-neutral scheduler and the tray installer to share.

It decides nothing about what a task runs. The caller hands it a task name, the XML's path
and the XML text, and builds that text however it likes (`os_schedule_gen` renders it).

## Public surface

| Name | What it is |
| --- | --- |
| `Schtasks` | the seam: `run(argv, timeout)`, the absolute `schtasks_exe`, `clock` and `sleep` |
| `RunCmd` | `run`'s type, the same shape as `launchd_agent.RunCmd` |
| `TaskState` | `READY`, `RUNNING`, `DISABLED`, `ABSENT` or `UNKNOWN` |
| `TaskReading` | one `/Query`: its `state`, and `why` it is unknown (`""` for any other) |
| `SchtasksError` | Task Scheduler did not settle in the wanted state, or schtasks could not run |
| `DEFAULT_DEADLINE_S` · `POLL_S` · `SCHTASKS_TIMEOUT_S` | one wait's bound, the pause between reads, and the bound on one schtasks call |
| `REGISTERED` · `ENABLED` · `NOT_RUNNING` | the state sets install, enable and end wait for |
| `schtasks_path(environ)` | `%SYSTEMROOT%\System32\schtasks.exe`; a non-local `SYSTEMROOT` falls back to `C:\Windows` |
| `logon_user(environ)` | `USERDOMAIN\USERNAME`; `SchtasksError` naming whichever is unset |
| `pythonw_beside(python, is_file)` | `pythonw.exe` beside an interpreter; `SchtasksError` when absent |
| `read_query(returncode, out, err)` | one `/Query` answer read as a `TaskReading`; never raises |
| `read_task(ctl, task_name)` | one bounded `/Query`, read as a `TaskReading`; never raises for a bad answer |
| `definition_is_off(ctl, task_name)` | one bounded `/Query /XML`: True when the task's own switch is off, even while it runs; False when it is on or cannot be read |
| `ListedTask` | one task from `list_tasks`: its `name` in the folder, `state` and `last_result` (unsigned 32-bit) |
| `list_tasks(ctl, folder)` | every task directly in one root folder, sorted by name; `()` when the folder does not exist |
| `wait_for(ctl, task_name, wanted, deadline_s)` | poll until one of the `wanted` states; returns it |
| `install_task(ctl, task_name=, xml=, xml_path=)` | write UTF-16 XML, `/Create`, confirm registered |
| `uninstall_task(ctl, task_name=)` | `/Delete`, confirm absent; already absent is success |
| `set_task_enabled(ctl, task_name=, enabled=)` | `/Change /ENABLE` or `/DISABLE`, confirm the Status, or the definition of a task still running |
| `run_task(ctl, task_name=)` | `/Run`, confirm Running |
| `end_task(ctl, task_name=)` | `/End`, confirm Ready or Disabled |
| `real_schtasks(environ)` | the real host seam: `run_bounded(..., hide_window=True)` and real time; `SchtasksError` off Windows |

Every verb, `read_task` and `definition_is_off` raise `ValueError` for a task name that is not a `\Folder\Task`
path, before anything runs: `/TN` reads the name as a folder tree, so a `..` or an empty
segment would act on another task. The rule is `os_schedule_gen`'s, the one its
`build_task_xml` applies.

## Reading a task

`/Query /TN <task> /FO CSV /NH` has three kinds of answer:

- **Exit 0** is read off the first CSV row's Status column. `Ready`, `Running` and
  `Disabled` (any case) are the three known values; anything else reads `UNKNOWN` with the
  raw value quoted in `why`, so a new status is shown, never guessed at. A row with no
  Status column, or one `csv` cannot parse, reads `UNKNOWN` too.
- **A non-zero exit whose stderr reports the English absence wording** (`ERROR: The system
  cannot find the file specified.` or `...path specified.`, case-insensitively) reads
  `ABSENT`. schtasks has no exit code of its own for an absent task, so its words decide.
- **Any other non-zero exit**, a timeout, or a schtasks that cannot run reads `UNKNOWN`,
  with the exit code and schtasks' own words in `why`.

### Only English wording is matched

The `cannot find` test matches the English `schtasks` wording and no other. On a Windows
whose display language is not English, an absent task is worded otherwise and so reads
`UNKNOWN`. That is deliberate (owner ruling): the target machine is English, and on any
other an `uninstall_task` waiting for absent fails loudly at its deadline, with the
localized message in the error, rather than reporting a false clean answer. Extending
the match to another language means adding its wording, with a test, not loosening the
match.

## Listing a folder

`list_tasks(ctl, "LocalAgents")` returns every task directly in that root folder, hidden
ones included and subfolders left out. It does not use `schtasks`: `/Query` is documented
for one named task, not for a folder, its words are localized, and it prints a task once
per trigger. The `Schedule.Service` COM object documents numeric states and result codes
and gives each task once, so Windows PowerShell runs a fixed script over that object. That
`powershell.exe` is found from `schtasks_exe`, under the same `System32` folder, never on
`PATH`.

- **A folder that does not exist lists nothing**, `()`: no task has been registered there
  yet, which is an ordinary answer. The script looks for the folder among the root's
  subfolders, so it never has to tell "no such folder" from another failure by its words.
- **The folder is one plain name** (letters, digits, `.`, `_` and `-`, starting with a
  letter or digit), without the leading `\` a task path has. Anything else raises
  `ValueError` before anything runs, because the name goes into the script's text.
- **The state** is `READY`, `RUNNING`, `DISABLED` or `UNKNOWN`, never `ABSENT`. A queued
  task reads `READY`: it is registered and not yet running.
- **`last_result`** is the task's last exit or status code as an unsigned 32-bit number, so
  a failure compares equal to its usual form, such as `0x80070002`.
- **A name comes back as it is registered**, non-ASCII characters included. The script
  writes its answer as UTF-8 bytes to the raw output stream, because PowerShell's own
  console writer would use the console's code page, which the UTF-8 reader would misread.
- **Every other failure raises `SchtasksError`**: a non-zero exit, a timeout, a PowerShell
  that cannot run, or an answer that is not whole. The script ends its output with `end`,
  so a listing cut short is an error rather than a short list, which would report a missing
  task as never installed.

## The sequence, and why each wait exists

Every verb is act, then confirm. The verb's exit code is kept only to explain a read-back
that fails, and the read-back is the confirmation. A reading that is not one of the wanted
states, `UNKNOWN` included, keeps polling every `POLL_S` until the deadline: unlike
`launchctl print`, a failed `/Query` is not known to be final. The error at the deadline
names the task, the states wanted, the number of attempts and the last reading, and, when
the verb itself exited non-zero, appends `schtasks <verb> exited N: <its words>`.

`install_task`:

1. Refuses a bad task name, before anything is written.
2. Writes the XML atomically (`atomic_write.replace_bytes`) as UTF-16 with a byte-order
   mark, which `schtasks /XML` expects with the declaration's UTF-16 encoding, creating
   its folder if absent. The file stays afterwards: it is the record of what was
   registered and what a retry needs.
3. Runs `/Create /TN <task> /XML <path> /F`. Here, and only here, the exit is checked: when
   `/Create` replaces a registered task, the old registration answers the read-back just as
   the new one would, so a failed or timed-out `/Create` raises at once rather than being
   confirmed by the copy it failed to replace.
4. Waits for `REGISTERED` (Ready, Running or Disabled). The XML's own `Settings/Enabled`
   decides whether a task starts switched on, so a task registered disabled is installed.

`uninstall_task` runs `/Delete /F` and waits for absent. A task that is already absent makes
`/Delete` fail and then reads absent, which is success.

`set_task_enabled` runs `/Change /ENABLE` (waiting for Ready or Running) or `/Change
/DISABLE` (waiting for Disabled). Switching off does not end a running task, and Task
Scheduler lists such a task as Running until it ends, so waiting for Disabled alone would
fail at the deadline on every long-lived task, such as a tray. While the task reads
Running, each poll therefore also runs `/Query /TN <task> /XML` and accepts a definition
whose `Settings` hold `<Enabled>false</Enabled>`. A trigger's own `Enabled` does not count.
An `/XML` query that fails, times out or cannot run means "not confirmed yet" and polls
again. `read_task` still reads such a task as `RUNNING`, so a caller that needs a running
task's switch asks `definition_is_off`; call `end_task` to stop it.

`run_task` runs `/Run` and waits for Running. It is meant for a long-lived task such as a
tray: a task that finishes before the first read-back reads Ready, and this raises at the
deadline.

`end_task` runs `/End` and waits for Ready or Disabled.

## Using it

```python
import os
from pathlib import Path

import schtasks_agent

ctl = schtasks_agent.real_schtasks(os.environ)
schtasks_agent.install_task(
    ctl,
    task_name="\\LocalAgents\\local.example.tray",
    xml="<task XML rendered by os_schedule_gen>",
    xml_path=Path("<state-folder>") / "task.xml",
)
schtasks_agent.end_task(ctl, task_name="\\LocalAgents\\local.example.tray")
```

## How it finds its own libraries

It imports the libraries `_LIBRARIES` names (`atomic_write`, `bounded_run`,
`os_schedule_gen`) by the same bounded upward search `launchd_agent` uses: each is looked
for in this module's own folder and its parent, as `<ancestor>/<name>`, and the nearest
folder holding `<name>.py` is appended to `sys.path`. Two ancestors cover both layouts the
module ships in (a folder under `utilities/`, or flattened at an export root) without ever
reading above an export root. The task-name rule comes from `os_schedule_gen`'s private
`src/`, which importing `os_schedule_gen` puts on `sys.path`.

## Tests

The suites in `tests/` (`test_schtasks_text.py`, `test_schtasks_list.py`,
`test_schtasks_host.py`, `test_schtasks_lifecycle.py`, `test_schtasks_switch.py`, run
through the `test_schtasks_agent.py` aggregator) script Task Scheduler with a fake whose
`run` answers each expected argv from a queue and fails the test on any other, so each test
pins the order of the calls and that nothing else ran. The listing makes one call, so its
suite uses a simpler fake that gives one answer and records the argv and the timeout, and
compares the whole generated script with an expected copy. Where a PowerShell is on `PATH`,
it also runs that script against a stand-in for the COM object, and skips those tests
elsewhere. A fake clock advances only when the library sleeps, and the XML goes to a
temporary folder, so the suite runs on any host and never touches the real Task Scheduler.
`read_query`, `reads_switched_off` and `read_listing` are `fuzz_gate` targets, each with a
Hypothesis property test.

The suites seed from the usage_window_primer's own task backend tests. What no fake can
prove (Task Scheduler accepting the XML, the real wording of each answer) is a live smoke
on Windows: install, read, list its folder, disable, enable, run, end and uninstall a
throwaway task.

**Verified on** Windows 11 Pro (English), Python 3.14, 2026-12-23: every one of those steps, each confirmed
by `schtasks /Query`. The listing gave a non-ASCII task name intact with nothing on stderr,
and `()` for a missing folder. A task that never ran reads `0x41303`; one ended by hand and
one stopped at its time limit both read `0x41306`.

That order switches the task off only while it is idle. The recipe should also switch it off
while it runs, and confirm that `set_task_enabled` returns, that `/Query` still lists the
task as Running, and that `definition_is_off` is True. The same day, switching off a running
tray through `tray_kit` showed all three: the switch succeeded, `/Query` said Running, and the
definition said `<Enabled>false</Enabled>`.
