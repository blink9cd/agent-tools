# agent_scheduler.py

The shared contract and per-platform backends (macOS launchd and Windows Task Scheduler)
for user-level scheduled and login jobs. An import-only library with no CLI.

## Why it exists

A tool that keeps a job running for its user, such as a tray at login or a collector on a
timer, should not care whether launchd or Windows Task Scheduler runs it. This module holds
the types both backends speak, the two backend implementations under `src/`, and
`select_scheduler`, which picks the backend for a given platform string.

## Public surface

| Name | What it is |
| --- | --- |
| `SchedulerError` | the OS scheduler did not settle in the asked state |
| `SchedulerUnsupported` | a `SchedulerError`: no backend exists for this platform |
| `JobState` | `INSTALLED`, `DISABLED`, `ABSENT` or `UNKNOWN` |
| `JobReading` | one read: `state`, `running` (None when the scheduler cannot say), and `why` (empty unless unknown) |
| `JobSpec` | one job: `name`, `program`, `arguments`, `description`, `schedule`, `at_login`, `keep_running`, `working_directory`, `log_dir`, `environment`, `execution_limit` |
| `Scheduler` | the backend protocol: `label`, `install`, `uninstall`, `read`, `set_enabled`, `start` |
| `RunCmd` | runs one argv under a timeout in seconds; the same shape as `launchd_agent.RunCmd` |
| `TASK_FOLDER` | the one Task Scheduler folder every task is filed under |
| `task_path(name)` | `local.example.tray` becomes `\LocalAgents\local.example.tray` |
| `select_scheduler(platform, *, home, environ, run, clock, sleep, uid=None, today=date.today)` | returns the backend for `"darwin"` or `"win32"`, or raises `SchedulerUnsupported` |
| `Schedule` | re-exported from `os_schedule_gen`: any schedule a `JobSpec` may carry |
| `os_schedule_gen` | re-exported schedule generator module used for schedule types and path helpers |

## What a `JobSpec` refuses

Construction raises `ValueError`, so a refused spec never reaches a backend and no backend
repeats these checks:

- a `name` that `os_schedule_gen`'s `refuse_bad_name` refuses (it must be a file name every
  scheduler can hold, starting with a letter or digit);
- a `program` that is not absolute as either a Windows path or a POSIX path;
- a job that never runs: no `schedule` and not `at_login`;
- `keep_running` with a `schedule`: only a job started at login is kept running, not one
  between timed runs;
- an `execution_limit` that is not a valid ISO 8601 duration (such as `PT4H`, `PT0S`, or
  `P1D`);
- `execution_limit` combined with `keep_running`: `keep_running` jobs already run with no
  time limit.

`environment` is accepted here for launchd; the Windows backend refuses a non-empty one
with `ValueError`, because a Task Scheduler action has no environment block.

## Backends

`select_scheduler` routes strictly by the injected `platform` string, never `sys.platform`,
so both backends are driven and tested from any host:

- **macOS launchd (`"darwin"`, `src/as_launchd.py`, label `"launchd agent"`):**
  - A scheduled `JobSpec` renders through `os_schedule_gen.build_launchd_plist` with
    `PATH` taken from `environ.get("PATH", "")`, `run_at_load=spec.at_login`, and
    `log_paths` derived from `spec.log_dir` when set.
  - A `keep_running` `JobSpec` renders through `launchd_agent.build_keepalive_plist` with
    `keep_alive=RESTART_AFTER_FAILURE` and `process_type=PROCESS_TYPE_INTERACTIVE`.
  - A login-only job without `keep_running` renders through `build_keepalive_plist` with
    `keep_alive=False` and `process_type=PROCESS_TYPE_STANDARD`.
  - Lifecycle verbs delegate to `launchd_agent` (`install_agent`, `uninstall_agent`,
    `disable_agent`, `enable_agent`, `print_service`, `kickstart_argv`) and wrap
    `LaunchdError` as `SchedulerError`.
- **Windows Task Scheduler (`"win32"`, `src/as_schtasks.py`, label `"Task Scheduler task"`):**
  - Renders through `os_schedule_gen.render_task_xml` with `trigger_for_schedule(schedule, today())`
    (where `today` is the injected calendar-date seam, defaulting to `date.today`, while `clock`
    is strictly for monotonic deadline polling) plus `AtLogon(logon_user(environ))`
    when `at_login` is true, and logon type `InteractiveToken`.
  - `keep_running` uses execution limit `PT0S`, priority `5`, and a `RepeatEvery` trigger
    beside the logon trigger: every five minutes, from midnight of `today()`. The task's
    `IgnoreNew` policy makes a repeat do nothing while the program runs, so a program that
    stopped for any reason, a clean exit included, is started again within about five
    minutes. Other jobs use `spec.execution_limit` when set (otherwise `PT10M`), priority
    `7`, and no added repeat.
  - No job asks for `RestartOnFailure`, because it retries a program that could not start,
    not one that ran and then failed or was ended. Measured on Windows 11 on 2026-12-23: a
    program ended from outside (exit `0xffffffff`) was not restarted in almost five minutes,
    one that ran and exited `1` ran once in two and a half minutes, and only one that could
    not be started (`0x80070002`) was tried again.
  - Writes UTF-16 XML under `<home>/AppData/Local/LocalAgents/<name>.xml`, delegates to
    `schtasks_agent`, and wraps `SchtasksError` as `SchedulerError`.
- Any other `platform` raises `SchedulerUnsupported`.

## Backend contract

Every `Scheduler` method that changes state confirms the change by polling the OS's own
answer, and raises `SchedulerError` when the OS does not settle. `uninstall` treats an
already-absent job as success. `read` never raises: an answer it cannot interpret is
`JobState.UNKNOWN` with the reason in `why`.

`state` and `running` are separate answers, so `DISABLED` does not mean the job has stopped.
On Windows, switching a task off leaves a running copy alone, and Task Scheduler lists it as
Running until it ends. `read` therefore asks for a running task's definition too: switched
off gives `DISABLED` with `running` true, and switched on, or a definition that cannot be
read, gives `INSTALLED` with `running` true.

## Samples

`samples/` holds the golden Windows XML (`local.example.collector.xml`) and launchd plist
(`local.example.collector.plist`) for a 10-minute `IntervalSchedule` plus login job, and
`samples/README.md` shows how to regenerate and diff both files by hand.

## Prerequisites

`os_schedule_gen`, `launchd_agent`, and `schtasks_agent` must sit beside this folder (all
live under `utilities/`, or all at an export's root). The module finds them by a bounded
upward search from its own file, so it is location-independent.

## Testing

`test_agent_scheduler.py` aggregates the grouped suites under `tests/` (`test_as_contract.py`,
`test_as_launchd.py`, `test_as_schtasks.py`, and `test_as_samples.py`). Run them directly:

```sh
python agent_scheduler/test_agent_scheduler.py
```

**Verified on** Windows 11 Pro (English), Python 3.14, 2026-12-23: a 10-minute interval plus logon job
installed, read as installed, showed a next run on a 10-minute boundary, `Interactive only`,
a logon trigger and `StartWhenAvailable`, and uninstalled to absent
([the checklist](samples/windows_smoke.md), section 2). Neither trigger was left to fire.
