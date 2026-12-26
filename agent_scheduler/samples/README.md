# `agent_scheduler` sample: a 10-minute interval plus logon job on both backends

One `JobSpec` (a 10-minute `IntervalSchedule` with `at_login=True`, obvious fake paths
under `/opt/example` and `/var/tmp`, and logon user `EXAMPLE\user`) rendered through both
the Windows Task Scheduler backend and the macOS launchd backend using a stubbed `run` seam,
a fixed calendar date (`2026-01-05`), and a stubbed monotonic clock. Nothing is registered
on the host.

Activate your virtual environment first so `python` is on `PATH`, or substitute `python3.12`
when running outside one.

Run it from the tool's own folder, the one holding `agent_scheduler.py` and this `samples/`
folder, with any Python 3.11 or newer:

```bash
samples="$PWD/samples"
scratch="$(mktemp -d "${TMPDIR:-/tmp}/agent_scheduler.XXXXXX")"

python - "$scratch" <<'PY'
import subprocess, sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
import agent_scheduler as sched

scratch = Path(sys.argv[1])
spec = sched.JobSpec(
    name="local.example.collector",
    program="/opt/example/collector",
    arguments=("--mode", "collect"),
    description="Example collector every 10 minutes and at sign-in",
    schedule=sched.os_schedule_gen.IntervalSchedule(minutes=10),
    at_login=True,
    working_directory="/opt/example",
    log_dir="/var/tmp/example-logs",
)
environ = {
    "PATH": "/usr/local/bin:/usr/bin:/bin",
    "USERDOMAIN": "EXAMPLE",
    "USERNAME": "user",
}

def stub_win(argv, _timeout):
    if argv[1] == "/Query":
        return subprocess.CompletedProcess(
            argv, 0, r'"\LocalAgents\local.example.collector","N/A","Ready"' + "\r\n", ""
        )
    return subprocess.CompletedProcess(argv, 0, "SUCCESS: done.\r\n", "")

def stub_mac(argv, _timeout):
    if argv[1] == "print":
        rc = 113 if stub_mac.booted else 0
        stub_mac.booted = False
        return subprocess.CompletedProcess(argv, rc, "state = not running\n", "")
    return subprocess.CompletedProcess(argv, 0, "", "")

stub_mac.booted = True

win = sched.select_scheduler(
    "win32",
    home=scratch,
    environ=environ,
    run=stub_win,
    clock=lambda: 0.0,
    sleep=lambda _: None,
    today=lambda: date(2026, 1, 5),
)
win.install(spec)
mac = sched.select_scheduler(
    "darwin",
    home=scratch,
    environ=environ,
    run=stub_mac,
    clock=lambda: 0.0,
    sleep=lambda _: None,
)
mac.install(spec)
PY

diff "$samples/local.example.collector.xml" \
  "$scratch/AppData/Local/LocalAgents/local.example.collector.xml" \
  && diff "$samples/local.example.collector.plist" \
  "$scratch/Library/LaunchAgents/local.example.collector.plist" \
  && echo "matches the samples"
```

Expected: `diff` prints nothing and the last line is `matches the samples`.

What to look at:

- [`local.example.collector.xml`](local.example.collector.xml) is UTF-16 with a byte-order
  mark, as `schtasks /XML` expects; view it with `iconv -f UTF-16 -t UTF-8`. It carries a
  10-minute `TimeTrigger` starting `2026-01-05T00:00:00`, a `LogonTrigger` for
  `EXAMPLE\user`, `InteractiveToken`, `PT10M` execution limit, and priority `7`.
- [`local.example.collector.plist`](local.example.collector.plist) is the launchd plist for
  the same `JobSpec`, with `StartInterval` 600, `RunAtLoad` true, `WorkingDirectory`,
  `StandardOutPath`, `StandardErrorPath`, and `PATH` in `EnvironmentVariables`.

`tests/test_as_samples.py` runs the regeneration script from this file into a temporary
directory and compares both outputs byte for byte.

## Cleanup

```bash
scratch="${scratch:?run the block above first}"
rm -rf "$scratch"
unset scratch samples
```
