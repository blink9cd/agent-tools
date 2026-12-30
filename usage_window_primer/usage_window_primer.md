# usage_window_primer.py

Keeps Claude and Antigravity subscription usage windows running while this machine is
unattended. A 5-hour window opens on the first message after the previous window ended;
this tool primes each enabled target (`claude`, `agy_gemini`, `agy_3p`) whenever its
recorded window has ended, so the next window is already open when you return.

It also reads how much of each subscription is left, for the targets you choose, whether or
not they are primed: see *Seeing usage*.

## How it runs automatically

`--mode install` writes a launchd user agent into `~/Library/LaunchAgents` and loads
it. From then on macOS runs `--mode tick` by itself, with no terminal, no app, and no login
item:

- on every poll slot (minute `0, 5, 10, …` by default);
- once when the Mac wakes, if slots were missed while asleep, because launchd coalesces
  missed calendar firings into one;
- once at login, after a power-off (`RunAtLoad`).

A tick that finds the Claude window still open and no usage read due exits in milliseconds
without contacting anything. Nothing runs while the Mac is asleep or powered off; the catch-up ping goes out
on wake or login instead.

Install waits for any previous copy of the agent to unload before loading the new one,
then confirms the load by reading it back from launchd. Uninstall removes the plist only
after launchd confirms the agent is gone, so a failed read-back leaves the plist in place
for a retry; the state directory is always kept.

The plist also names the tray app in `AssociatedBundleIdentifiers`. macOS Login Items
honors that key only when the agent's program is code-signed with the same Team ID as the
app it names, so it lists the agent under `Usage Window Primer.app` only when the agent
starts through the team-signed Toolkit Launcher (below); in the direct form the program is
an ad-hoc-signed interpreter with no Team ID, and Login Items lists the agent under
"Unknown Developer". Install reads the bundle ID from the tray's own `layout.json` (the
sibling `usage_window_primer_menubar` project), its single source. Without that file, as
on Windows or in an export without the tray, the plist has no such key; a layout that is
present but unreadable or lacks a `bundle_id` fails the install before the plist is
written (though after `config.json` and, when `--last-run` is given, `state.json` are
recorded).
Login Items picks an agent's parent only when it first records the agent, so an agent
already listed under "Unknown Developer" moves only after its plist is removed
(`--mode uninstall`), the Mac restarts, and install runs again.

Rejected for the tick, and why:

- **A fixed grid of ping times:** 5 does not divide 24, so no grid is stable across days,
  and a catch-up ping opens a window that the next grid ping lands inside, leaving a gap
  before the following one. Reset times drift after an outage instead, by choice.
- **Skipping missed grid slots after an outage:** leaves no window running for up to 5 hours.
- **Inferring the window from local transcripts, or a tool such as `ccusage`:** blind to
  usage from other devices, and a second-hand proxy for a value the ping returns directly.
- **A desktop-app scheduled task:** each run is a full agent session, far heavier than one
  headless call, and it runs only while the app is open.

### The tick agent through Toolkit Launcher

When the optional Toolkit Launcher is present, install chooses the agent's program
(the launcher documentation lives in the upstream repository, outside this export),
through `src/uwp_launcher.py`,
which finds the launcher's client in the same checkout by location only:

| The launcher in this checkout | The agent's `ProgramArguments` |
| --- | --- |
| Absent (no client, as in the published export, or no launcher CLI), or not macOS | The direct form, as before: `[python, <checkout>/.../usage_window_primer.py, --mode, tick, --state-dir, <state>]` |
| Present, and its `locate` answers healthy | The launcher form: `[<launcher>, --python, <venv>/bin/python, --script, <checkout>/.../usage_window_primer.py, --, --mode, tick, --state-dir, <state>]` |
| Present, but not healthy | No plist is written: one `ERROR: Toolkit Launcher is present but not healthy (<why>); <fix>` line, exit 2 |

In the launcher form the interpreter is the virtual environment's `<venv>/bin/python`,
whatever spelling ran install, because the launcher matches its allowlist
(`usage_window_primer.py` is in Toolkit Launcher's) by exact string. The fix the refusal
names is the launcher's own `install`, or, when its allowlist refused the pair, a re-run
with `<venv>/bin/python` from the checkout the launcher was installed from. A script added
to the allowlist after the launcher was last installed is refused the same way: install
the launcher again first, then the primer. Unlike the exit-1 refusals below, this one
comes before the plist is written (though after `config.json` is recorded), so an agent
already loaded keeps running its old plist.

## Usage

Install once, from a shell where each enabled target's CLI (`claude` for `claude`, `agy`
for `agy_gemini` / `agy_3p`) is on `PATH`, from a copy of this project that will stay
where it is. Install records the absolute paths of the Python interpreter that ran it
(Python 3.12 or newer is required), this script, and each enabled target's CLI (`claude`
and/or `agy`). If any of them moves (a checkout or worktree that is later removed, an
interpreter replaced by an upgrade), re-run install. Run from a Homebrew formula, install
records the interpreter and this script through the formula's `opt` link, so upgrading the
formula moves neither. Every command here runs from this
project's root directory, the folder holding `usage_window_primer/`, and `python` means
that interpreter, Python 3.12 or newer.

```bash
python usage_window_primer/usage_window_primer.py --mode install
```

Start no earlier than a given moment, and record a ping you already sent by hand:

```bash
python usage_window_primer/usage_window_primer.py --mode install --start 2026-09-14T06:00 --last-run 2026-09-13T17:20
```

`--last-run` must not lie in the future (exit 2): a ping cannot have happened yet, and
its window would hold every tick back until five hours after that moment.

Install runs under the tick lock: if another tick is running, it does nothing and exits 3.
Otherwise it records `config.json` (and `state.json`, when `--last-run` is given) before it
loads the agent, because `RunAtLoad` fires a tick the moment the agent loads and that tick
reads those files. So a refused install (exit 1) leaves behind the new `config.json`, the
new plist when the failure occurs during load or read-back (which launchd loads at the
next login; a malformed tray `layout.json` fails before writing the plist), and, without
`--last-run`, the existing `state.json`. Re-running `--mode install` is the remedy; `--mode uninstall`
removes the plist.

Check it, toggle a target without reloading the scheduler, render the HTML status page,
and stop it:

```bash
python usage_window_primer/usage_window_primer.py --mode status
python usage_window_primer/usage_window_primer.py --mode doctor
python usage_window_primer/usage_window_primer.py --mode set-target --target agy_gemini --state on
python usage_window_primer/usage_window_primer.py --mode set-target --target claude --state off --show-usage on
python usage_window_primer/usage_window_primer.py --mode set-config --poll-minutes 10
python usage_window_primer/usage_window_primer.py --mode apply-schedule
python usage_window_primer/usage_window_primer.py --mode render-status
python usage_window_primer/usage_window_primer.py --mode uninstall
```

`--mode doctor` runs preflight checks on the Python runtime, state directory permissions,
`config.json`, `state.json`, scheduler registration, and the recorded CLI binary of every
target that is pinged or whose usage is shown. Its configuration line lists the two groups
apart (`pings: …; usage: …`), and it warns when both are empty. Pass `--format table` (default) for aligned text or `--format json` for structured
output consumed by the menu-bar app. It exits `0` when all checks pass, `1` when any check
warns or fails, and `2` on invalid arguments.

`--mode set-config` acquires `tick.lock` (exiting `3` while a tick is running), validates and atomically updates `config.json` (and regenerates
`status.html`) without reloading the scheduler. Pass individual named options
(`--poll-minutes`, `--start` with `clear` to remove it, `--prompt`, or `--target` with
`--state`, `--show-usage`, `--model`, `--prompt`, or `--weekly-floor`), or pass `--config-json` with a single
JSON object for multi-field edits from the in-app Settings editor, where a target's fields
are `enabled` (send pings), `show_usage`, `model`, `prompt`, `weekly_floor`, and `binary_path`
(a string override, or `null` to clear it and auto-detect on `PATH`). Changing `--poll-minutes`
updates `config.json` immediately; run `--mode apply-schedule` (or re-run `--mode install`)
to apply the new interval to the OS scheduler.

`--mode apply-schedule` acquires `tick.lock` (exiting `3` while a tick is running) and
re-applies the OS scheduler job using `config.json`'s `poll_minutes` without resetting
per-target settings, then regenerates `status.html`.

`--mode set-target` acquires `tick.lock` (exiting `3` while a tick is running) and atomically updates `config.json` for `--target` (`claude`,
`agy_gemini`, or `agy_3p`) with `--state on|off` (send pings), `--show-usage on|off`, or
both (and optional `--model` / `--weekly-floor`), and regenerates `status.html` without
invoking `launchctl` or `schtasks`. Each option changes only its own setting. Turning
either `on` validates that the target's CLI (`claude` or `agy`) is on `PATH` and usable,
and records its path.

`--mode render-status` writes a read-only, script-free HTML summary to
`<state-dir>/status.html` (mode `0600`, replaced atomically) showing every target's
5-hour window, the usage left, recent ping log, and active configuration, then prints the
written path. Pass `--agent-enabled on|off` to override whether the scheduler agent is
shown as on or off. `--mode install`, `--mode apply-schedule`, `--mode set-target`,
`--mode set-config`, and `--mode tick` (when state changes) also regenerate `status.html`. It
exits `0` on success (including when `config.json` is absent), `1` when `status.html` cannot
be written, and `2` when `config.json` or `state.json` is unreadable or corrupt.

`--mode status` prints the global settings (`state dir`, `start`, `poll interval`, and
scheduler state) followed by one section per target, headed by its name (*Seeing usage*
says where the name comes from). A target with neither setting on prints `status disabled`.
A pinged target prints `last attempt`, `last success`, `window ends`, `next ping due`,
`consecutive failures`, and `health` (`ok`, `failing (<n> pings in a row)`,
`slow (no answer since <when>)`,
`paused (signed out since <when>)`, or `guarded (weekly floor reached)`, which can carry the
`slow` text after it), with
`5h remaining` / `weekly remaining` as the last ping saw them when its usage is not shown. A
target whose usage is shown prints its usage rows, after `pings off` when it is not pinged.
It exits 1 if and only if any **pinged** target has a failure streak (`>= 12`) or signed-out
pause, and 0 otherwise, whatever the agent's state, any usage read's result, or the prior
history of a target no longer pinged.

## Seeing usage

Each target has two independent settings in `config.json`: `enabled` sends its pings, and
`show_usage` reads and shows how much of its subscription is left. Any combination works. A
usage read calls no model, spends nothing, and opens no window. A `config.json` written
before the settings were separate has no `show_usage`, which reads as the same value as
`enabled`; the next save writes it out. `--mode install` turns both on for each `--enable`
target and both off for the rest, so turn usage back on with `set-target` after a reinstall
for a target you do not prime.

A tick reads usage as follows, whatever `--start` says, since that only holds pings back:

- **Antigravity:** the tick's one shared `agy usage --json` read, made when either target is
  pinged or shown, fills every shown one.
- **Claude:** `claude -p /usage`, with the ping's isolating flags and cleaned environment, an
  empty stdin, and a 120-second timeout. It takes 4 to 8 seconds, so it runs once the last
  attempt, good or failed, is 15 minutes old (less a minute for scheduler jitter). While
  signed out it runs every tick, so signing back in shows on the next one. It comes last, after
  the tick's pings are recorded, so a tick stopped during it loses no ping.

**The Claude read is an observed interface, not a documented one.** It was measured on CLI
2.1.326, whose stream-json output carries `usage_report.rate_limits.limits` on its
`assistant` line. A CLI update may change or drop it. Every field is therefore untrusted: an
unknown or malformed limit is skipped, and a read that finds none is recorded as failed. When
signed out the command still exits 0, only without limits, so a read that finds none then runs
`claude auth status`: `loggedIn: false` is recorded as signed out, a timeout as timed out, and
anything else as failed. A read that itself times out asks nothing more.

A read touches only the target's `usage` object in `state.json`: `status` (`ok`,
`signed_out`, `failed`, or `timed_out`), `checked_at`, `read_at`, `display_name`, `slow_since`
(the first of the current run of reads that timed out, else null), and up to eight `limits`
(`five_hour`, `weekly`, then `weekly_scoped` ones such as `Weekly Fable`), each with the
fraction `remaining` and its `resets_at`. An unsuccessful read changes only `status`,
`checked_at`, and `slow_since`, and one that times out leaves a `failed` or `signed_out` status
in place, since it did not learn whether that is over. A status this version does not know, as a
later one might write, reads as `failed`. A read never changes a ping field, causes a ping, shows a notification, writes to
the log, or changes an exit code.

| Last read | `--mode status` and `status.html` show |
| --- | --- |
| `ok` | One row per limit: `65% left (resets <when>)`, without the reset when it is unknown or past |
| `ok`, no 5-hour limit | The same, with `5-hour` as `not reported`: some plans have none, and it says nothing about whether a window is open |
| `signed_out` | `signed out`, and none of the old numbers |
| `failed` | The old rows and `last read <when> (the newest read failed)`, or `couldn't read usage` when there are none |
| `timed_out` | The old rows and `last read <when>`, or `slow to answer` when there are none; once that is an hour old, `(slow to answer)` or `since <when>` is added |
| none yet | `waiting for first reading` |

Targets are named `Claude`, `Gemini`, and, for `agy_3p`, after the models Antigravity lists
for that quota: `Antigravity Claude` when it lists only Claude models, `Antigravity Claude +
GPT` once a GPT one joins them. Until a usage read has found the list, or when it is
unreadable, the name is `Antigravity other models`. Status, `status.html`, doctor, and
notifications use the name; options, the log, and the JSON files keep the target ID.

## The state directory

Every tick runs the `claude` or `agy` executable that `config.json` names, from the state directory, so an
account that can write there can choose what runs as you. Off Windows, install and
every tick therefore refuse, with exit 2 and the reason, a state directory that is
not owned by the user running them or that its group or anyone else can write. Install
creates a missing one owner-only (`0700`). It never changes the mode of one that already
exists: a directory only its owner can write passes as it is, at `0755` as readily as at
`0700`. Fix a refused one with `chmod go-w` on it, or point `--state-dir` at a directory
of your own. Windows skips the check: its permissions are ACLs, which this check does not
read. The host that runs the tool decides which applies, since the check reads that
host's own filesystem.

A `--state-dir` holding a control character or an undecodable byte is refused in every
mode (exit 2), before anything is written: no path operation, plist, or task file could
carry it.

## After installing, confirm it works

A minute after install, run `--mode status`. Expect `scheduler (launchd agent)` to read
`loaded` and `health` to read `ok`. If that first tick pinged, expect `last attempt … (ok)`,
`last success` at the same moment, and `window ends … (server)`. If you installed with a
future `--start`, or with a `--last-run` whose window is still open, the first tick waits
instead: expect `last attempt never (none)` and `last success never`, or `last success`
at the `--last-run` time with `window ends … (manual)`, until the next ping is due.

If the last attempt reads `(failed)`, `last success` shows when a ping last got through.
Read `usage_window_primer.log` in the state directory, then `launchd.err.log` beside it. A tick
that never ran at all, for example because the recorded interpreter moved, writes to
neither, and appears only in the macOS system log.
A `claude` installed through npm is a Node script, so it also needs `node` reachable from
launchd's minimal `PATH`.

## When it keeps failing

A failed ping is retried on the next tick, and a short run of failures sends no notification.
When no ping has got through for a target in 12 tries in a row (an hour of ticks at the default 5-minute
poll while the machine is awake), the tick shows a desktop notification titled
`<Target> usage window primer is failing` (where `<Target>` is the target's name, such as
`Claude`; see *Seeing usage*), with the count and the latest try's detail. It shows once per streak, not
once per tick. The first ping to get through after that shows a second one,
`<Target> usage window primer recovered`, naming how many tries it ended. When an open window
ends the streak instead (below), the notification says that, and claims no ping.

Notifications are sent through `desktop_notify.notify_app`: on macOS by handing off to
`Usage Window Primer.app` via `alert-notice.json` and `usage-window-primer://alert` when
`app-notifications.json` in the state directory allows it (System Settings > Notifications
lists them under **Usage Window Primer**: allow them there, and choose their style; when
disallowed or absent, alerts stay silent with no AppleScript fallback), and on Windows via
Windows PowerShell 5.1 toast notifications (listed under **Windows PowerShell**). If the
notifier cannot run or reports an error, the tick writes a
`WARNING: could not show the alert notification: …` line to `launchd.err.log` (or
`task.err.log` on Windows) in the state directory; its exit code, `state.json`, and its
`usage_window_primer.log` line are the same as if the notification had shown.

While a streak lasts, `--mode status` prints `health failing (<n> pings in a row)` and
exits 1, whether or not anyone saw the notification. `usage_window_primer.log` says why each ping
failed. Fix the cause, and the next ping that gets through ends the streak. So does a tick that
finds the window already open, since no ping is due until it ends, and a read that finds the
weekly quota at its floor, which sends no notification.

## When it is only slow

A command stopped at its time limit says the machine was busy, not that anything broke. So a
ping or read that times out keeps the last answer. After a good one, or none, it is recorded as
`timed_out`, apart from `failed`, and stays quiet: `health` reads `ok`, `status.html` stays in
its ordinary colors, and the tick exits 0. It asks for a look in two cases:

- **An hour without an answer.** The target's `slow_since` in `state.json` holds the first
  timeout of the current run, and any other result clears it. Once it is an hour old, `health`
  reads `slow (no answer since <when>)`, `status.html` marks the target `Slow`, and a tick
  whose ping times out exits 1. `status.html` marks a target paused at the weekly floor
  `Guarded, slow` instead. A `slow_since` more than 5 minutes ahead of the clock, as after
  the clock was moved back, counts as an hour old.
- **12 pings in a row** that did not get through, slow or failed. Timeouts count toward the
  streak in *When it keeps failing*, with its notification and its exit code.

After any other answer (`failed`, `signed_out`, `limited`, or `weekly_guarded`), a timeout
leaves `last_outcome` as it was, so one slow tick cannot hide a run of failures or a pause. It
still sets `slow_since` and counts toward the 12. After `failed` the tick therefore exits 1.
`limited` and `weekly_guarded` are quiet for the hour, as a good answer is, and a signed-out
target stays paused. A check that finds a pause over ends it, with its count and its
`slow_since`: a read that finds the weekly quota back above the floor, a good read of a
signed-out Antigravity, or `claude auth status` reporting `loggedIn: true`. So a ping that is
slow after it is `timed_out`, the first of a new run. If the reads during a weekly pause had
been slow for 12 in a row, which sent the failing notification, that tick sends the recovered
one, saying that the quota can be read again.

**Sleep is not slowness.** A check that starts late, more than 30 minutes past its interval,
follows a gap in checking, as after a night asleep. The hour is then counted from one interval
before that check, kept as `slow_counted_from`, while every time shown stays the true one. The
30 minutes are longer than the slowest tick can take, so a busy machine never looks asleep; a
shorter sleep is counted as ordinary time. The interval is the poll interval, and 15 minutes at
least for a Claude usage read.

Between waking and that first check, `--mode status`, `--mode render-status`, and a skipped
tick count from one interval before the machine last woke or started, which macOS records. That
is a gap only when it woke that long after the last check. So a schedule that stopped while the
machine was awake still reads as slow after the hour if its last check was slow, and one that
never runs again after waking does so within an hour of the wake. One that stopped after a good
answer shows no slowness; the `scheduler` row and `last attempt` are what tell. On Windows the
wake time is not known, so a slow answer from before a sleep reads as overdue until the first
tick.

A timeout is known by the exit code 124 that this tool's own runner returns when it stops a
command, never by the words in a message. A sign-out or a usage limit the CLI reported before
it was stopped still counts as that. Usage reads and sign-in checks have the ping's own
120-second limit.

Beside the count, `failing_since` holds when the current run of `failed` pings began. A timeout
during the run keeps it, and any other answer clears it, so two runs never share one. The
menu-bar tray tells a new run from one already acknowledged by it.

## When state.json cannot be read

Every mode that needs `state.json` refuses, with exit 2, one that is damaged, and leaves it as it
is, so ticks go on refusing until it is moved. `--mode set-state-aside` moves it, and the
menu-bar tray's `Move Aside` runs the same mode:

```bash
python usage_window_primer/usage_window_primer.py --mode set-state-aside
```

It renames the file to `state.unreadable-<UTC time>.json` in the same directory, with a number
added if that name is taken, and deletes nothing. The next tick starts from an empty state. A
`state.json` that reads well, or none at all, is left alone, with exit 0. It takes the tick lock
first, so while a tick is running it moves nothing and exits 3.

## When config.json cannot be read, or is missing

Every mode that needs `config.json` refuses, with exit 2, one that is damaged or not there, so
nothing is pinged. `--mode reset-config` clears that, and the menu-bar tray's `Reset Settings`
runs it after asking:

```bash
python usage_window_primer/usage_window_primer.py --mode reset-config
```

It writes the defaults: every target's pings and usage off, no start time, and the default
models, prompt, and weekly floor. So a reset can never start sending: turn on what you want
again. The scheduled job is left as it is, at the interval it was installed with. A damaged file
is kept in the same directory as `config.unreadable-<UTC time>.json`, and nothing is deleted. It
gets that name by a hard link and the defaults then replace it in one step, so a reset that is
stopped, or that cannot write, leaves it in place. Where a link cannot be made, it is renamed
instead, and put back when the defaults cannot be written. A `config.json` that reads well is
left alone, with exit 0. The mode takes the tick lock first, as `--mode set-state-aside` does, so
while a tick is running it changes nothing and exits 3.

`tests/config_cases.json` lists configs that must read and configs that must be refused. The
tray's suite reads the same table, so the two agree on which file is good.

## One tick at a time

A tick can take longer than the poll interval: when every command answers just inside its
limit, about 19 minutes. The scheduler never starts a second copy of a running job, but the
tray's Ping Now runs a tick of its own. Two at once would each load `state.json`, send the same
ping, and write the whole file back, and the later write would erase what the other had
recorded. So a tick holds `tick.lock` in the state directory while it runs, and a second one
prints `Another tick is still running`, and contacts nothing. It exits with the verdict the
recorded state implies, 1 after a failed ping or sign-in check and 0 after a good one, so a
scheduler that shows only the last exit code goes on showing a failure. With `--report-skip`, which the tray's Ping
Now passes, it exits 3 instead, so the tray can say that nothing was done. The operating system
drops the lock when its holder ends, however it ends, so the file is never stale and needs no
cleaning.

## When the Claude CLI is signed out

An expired OAuth login is not transient: retrying `claude -p` every poll only repeats the
same error and fills `usage_window_primer.log`. When a ping fails with an observed
authentication error (`Failed to authenticate: OAuth session expired`, `OAuth session
expired`, `authentication required`, or `not logged in`), the tick records the outcome
`signed_out` and the timestamp `signed_out_since`, resets `consecutive_failures` to `0`,
writes one `signed_out` log line, and shows one notification (`<Target> usage window
primer paused`).

While `last_outcome` is `signed_out`, each tick due to ping runs `claude auth status`
(local, sends no message, spends no quota) instead of `claude -p`:

- **`loggedIn: false`:** stays paused, updates `last_attempt_at` and `status.html`,
  writes nothing to `usage_window_primer.log`, and exits `0`.
- **`loggedIn: true`:** ends the pause, clearing `signed_out_since`, `slow_since`, and the
  tries counted during it, and immediately runs a normal ping. One recovery notification
  (`<Target> usage window primer resumed`) is shown when that ping succeeds, reports
  `limited`, or is only slow, which the notification then says. A ping that reports a
  sign-out after all keeps the pause as it was. No reinstall is needed.
- **Timeout:** stays paused, sets `slow_since`, counts one try, logs one `signed_out` line
  saying so, and exits `0`.
- **Probe error or unreadable output:** stays paused, counts one try without a `slow_since`,
  updates `last_attempt_at` and `status.html`, logs one sanitized `signed_out` line with the probe error, and exits `1`.

While paused, `--mode status` prints `health paused (signed out since <when>)` and exits
`1`, and `status.html` highlights both the Overview and Ping Log tabs.

## On Windows

On Windows, `--mode install` registers a Task Scheduler task instead of a launchd agent.
Every command above works the same way; this section covers what differs. The live smoke
test below passed on Windows 11 Pro with Python 3.14 (2026-12-23), so Task Scheduler accepts,
reports and removes the task; no real install, and so no real tick, has run there yet.

**Prerequisites.** Python 3.12 or newer from python.org, which ships `pythonw.exe` beside
`python.exe`. The Microsoft Store's Python is not supported. Each enabled target's CLI
must be on `PATH` as `claude.exe` and/or `agy.exe`, and signed in. Install refuses with
exit 1 when there is no `pythonw.exe` beside the interpreter that ran it, or when
`USERDOMAIN` or `USERNAME` is unset, so it cannot name the logon trigger's user (in both
cases after `config.json` is written). It refuses with exit 2 when `claude` or `agy`
resolves to a 0-byte Microsoft Store app alias under a `WindowsApps` folder, which a
scheduled task cannot launch, or to a `.cmd` or `.bat` shim (such as `claude.cmd`,
`claude.bat`, `agy.cmd`, or `agy.bat`). A shim runs through `cmd.exe`, which parses the
command line by its own rules, so the quoting that protects the prompt and the other
arguments for a real executable does not protect them there. A tick refuses a shim too
(exit 2, without pinging), so a `config.json` recorded before install refused them stops
running one; re-run install once the real `claude.exe` / `agy.exe` is first on `PATH`.

**Install** from PowerShell 5.1, in this project's root directory, as on macOS. No
elevation is needed:

```powershell
python usage_window_primer\usage_window_primer.py --mode install
```

**What it registers.** One task, `\LocalAgents\local.usage-window-primer`, delegated
through `agent_scheduler` and `schtasks_agent`, whose action runs
`pythonw.exe usage_window_primer.py --mode tick` against the state directory. Because the
interpreter is `pythonw.exe`, a tick opens no console window, and every child it starts
runs with `CREATE_NO_WINDOW`, so none of them does either. Install, status, and uninstall
run `schtasks` with the same flag, as `%SYSTEMROOT%\System32\schtasks.exe`, never by a
`PATH` lookup (`C:\Windows` stands in when `SYSTEMROOT` is unset). The task has two
triggers:

- a time trigger repeating every `--poll-minutes` indefinitely;
- a logon trigger for the user who installed it, the twin of launchd's `RunAtLoad`.

It runs as `InteractiveToken` at least privilege, so it runs only while that user is
signed in. Its settings include `IgnoreNew`, so a tick still running when the next one is
due makes the new one skip, and `StartWhenAvailable`, so a slot missed while the machine
slept runs once it wakes. Install confirms the registration by reading the task back with
`schtasks /Query`.

**The files.** The state directory defaults to `%LOCALAPPDATA%\usage_window_primer\`. It
holds `config.json`, `state.json`, and `usage_window_primer.log` as on macOS, plus
`task.out.log` and `task.err.log`, where a tick's own output lands because `pythonw.exe`
gives it no console streams. The UTF-16 task definition install handed to
`schtasks /Create` is cached by `agent_scheduler` at
`%LOCALAPPDATA%\LocalAgents\local.usage-window-primer.xml`.

As on macOS, install writes `config.json` before it registers the task, so a refused
install leaves the new `config.json` behind; re-running install is the remedy.

**Status and uninstall.** `--mode status` prints a `scheduler (Task Scheduler task)` row
reading `registered (<status>)`, where the status is Task Scheduler's own (`Ready`,
`Running`, `Disabled`, …), `not registered`, or `unknown (<error>)`. Its exit code
follows the same rule as on macOS. `--mode uninstall` deletes the task, confirms it is
gone, and removes the cached XML under `%LOCALAPPDATA%\LocalAgents\`; it keeps the state
directory.

**Failure-streak alerts.** Sent as Windows toast notifications through `desktop_notify`
(Windows PowerShell 5.1, shown under **Windows PowerShell**). If the notifier cannot run
or reports an error, the tick writes a
`WARNING: could not show the alert notification: …` line to `task.err.log` instead. The
streak itself still counts, and `--mode status` still prints
`health failing (<n> pings in a row)` and exits 1 while it lasts.

**What leaves no trace.** Anything a tick prints before its log streams open, an
argparse error included, is lost under `pythonw.exe`. The scheduled command line is
generated by install, so an argument error there means the install itself is stale:
re-run install. A tick that never started at all shows only in Task Scheduler's
**Last Run Result** for the task.

**The live smoke test.** It registers a random probe task
`\LocalAgents\local.usage-window-primer.probe-<hex>`, never the real one, reads it back,
removes it, and reads it back as gone. Its time trigger starts a day ahead, so the probe
never runs a tick. Run it from PowerShell 5.1:

```powershell
$env:USAGE_WINDOW_PRIMER_LIVE_TASK = "1"
python usage_window_primer\tests\test_task_scheduler_live.py -v
Remove-Item Env:USAGE_WINDOW_PRIMER_LIVE_TASK
```

## Options

| Option | Default | Modes | Meaning |
| --- | --- | --- | --- |
| `--mode` | required | all | `install`, `uninstall`, `tick`, `status`, `render-status`, `set-target`, `doctor`, `set-config`, `apply-schedule`, `set-state-aside`, or `reset-config` |
| `--state-dir` | `$HOME/.usage_window_primer`; on Windows `%LOCALAPPDATA%\usage_window_primer` when `LOCALAPPDATA` is set | all | Holds `config.json`, `state.json`, `usage_window_primer.log`, and `status.html` |
| `--enable` | `claude` | install | Target to ping and show usage for (`claude`, `agy_gemini`, `agy_3p`); repeatable |
| `--target` | all (tick); required once (set-target); optional once (set-config) | tick, set-target, set-config | Target ID (`claude`, `agy_gemini`, `agy_3p`); repeatable for `tick`, once for `set-target` or `set-config` |
| `--state` | none | set-target, set-config | Send the target's pings: `on` or `off` (`set-target` needs this or `--show-usage`) |
| `--show-usage` | none | set-target, set-config | Read and show the target's usage, pinged or not: `on` or `off` |
| `--start` | none | install, set-config | No ping before this ISO 8601 moment; without an offset it is local time (`clear` removes it in `set-config`) |
| `--last-run` | none | install | A moment a ping is known to have happened, not in the future; the window end becomes it plus 5 hours, source `manual`, until a real ping reports the true end |
| `--model` | per-target default | install, set-target, set-config | Model override (`haiku` for `claude`, `gemini-4-hydrogen-low` for `agy_gemini`, `claude-sonnet-5-5-low` for `agy_3p`); on `--mode install`, applies to all `--enable` targets (use `--mode set-target` or `--mode set-config` for per-target overrides); must not hold a control character |
| `--prompt` | `Reply with the single word: ok` | install, set-config | Text the ping sends; must not be blank, start with `-`, hold a control character (a tab included), or be fewer than two words, since one word could name a CLI subcommand |
| `--weekly-floor` | `0.0` (install); preserved (set-target, set-config) | install, set-target, set-config | Skip priming when weekly quota remaining is at or below this fraction in `[0.0, 1.0)` |
| `--poll-minutes` | 5 | install, set-config | Minutes between ticks; must divide 60 |
| `--ping-output-file` | none | tick | Classify a recorded ping output instead of running `claude` (see `samples/`); refused (exit 2) without an explicit `--state-dir`, so it never writes the installed record |
| `--report-skip` | off | tick | Exit 3 when another tick is running, instead of with the recorded verdict (see *One tick at a time*) |
| `--format` | `table` | doctor | Output format for `--mode doctor`: `table` or `json` |
| `--config-json` | none | set-config | JSON object of settings (`poll_minutes`, `start`, `targets`) to validate and apply atomically |
| `--agent-enabled` | none | render-status | Override whether the scheduler agent is shown as `on` or `off` |
| `--retry-usage` | off | tick | Bypass the 15-minute Claude usage read throttle after a `failed` or `timed_out` read |

Re-running `--mode install` with different options replaces the recorded settings and
reloads the agent.

## The ping

```bash
CLAUDE_CODE_DISABLE_CLAUDE_MDS=1 claude -p "$PROMPT" --model "$MODEL" --setting-sources "" --tools "" --strict-mcp-config --no-session-persistence --max-turns 1 --output-format stream-json --verbose
```

It runs from the state directory with a 120-second timeout and an empty stdin, so a run
started from a pipe never waits on it. The environment variable and the empty
`--setting-sources` keep instruction files, hooks, and plugins out of the call;
`--tools ""` means it cannot run anything; `--strict-mcp-config`, given no
`--mcp-config`, starts no MCP server, so the user's own servers are not launched for
every ping; `--no-session-persistence` keeps it from writing a transcript. Measured
cost: 3,697 input tokens on 2026-10-19. When the flags were first chosen, on 2026-09-13, a
lean ping cost 6,710 against 31,613 for a default call. `--bare` is not used: it refuses
subscription authentication.

The ping inherits the tick's environment minus the variables `PING_ENV_DROPPED` in
`src/ping_runner.py` names: the authentication ones, which make the CLI use a key or
token instead of the subscription, and the endpoint-steering ones, which send the call
to another endpoint or provider. With any of them set, a ping would bill API credit, or
open no subscription window, while still logging `ok`.

The window end is read from the ping's own `rate_limit_event`, so a window opened from
another device is still timed correctly.

For `agy_gemini` and `agy_3p`, the tick first runs one shared zero-cost `agy usage --json`
query to read both buckets' 5-hour and weekly quota. If a bucket's 5-hour `reset_time` is
already in the future and its `remaining_fraction` is not `1.0` (an unused bucket may
report a floating `now + 5h` placeholder at `1.0`; if `remaining_fraction` is absent or
malformed, a valid future `reset_time` is still trusted to avoid redundant priming), no
prompt is sent; if its weekly
remaining fraction is at or below `--weekly-floor`, the tick records `weekly_guarded` and
skips priming. Otherwise it sends one short headless prompt:

```bash
agy --print "$PROMPT" --model "$MODEL" --disable-slash-commands --output-format json --print-timeout 150s
```

The CLI's own limit is past the 120 seconds the tick allows, so a slow ping is stopped by the
tick and recorded as slow. A shorter one would end first, with an error that reads as a failure.

After `agy --print` succeeds, the tick runs a follow-up `agy usage --json` query to confirm
the authoritative `reset_time` (falling back to `estimated` only if the follow-up read
fails or has not updated yet).

## What a tick records

Every ping attempt records its time and its outcome, whatever the outcome; `status`
prints them as `last attempt`. What else it records depends on the outcome:

| Outcome | Recorded |
| --- | --- |
| `ok` | The ping time as the last success, and the reported window end (source `server`), or ping time plus 5 hours when none was reported or the reported one was refused (source `estimated`) |
| `limited` | The ping time as the last success, and the reported reset (source `server`), so the tick waits instead of retrying; a refused reset is estimated the same way |
| `failed` | The failure count, but not the last success or the window end; the next tick retries. A ping fails when offline, on an error exit, or with an error result or no result |
| `timed_out` | The failure count, as `failed` does, and `slow_since`, the first timeout of the run; an earlier failure or pause stays the recorded outcome (see *When it is only slow*) |
| `signed_out` | `signed_out_since`, resetting `consecutive_failures` to `0`, while keeping the last success and window end unchanged; later ticks probe `claude auth status` (or `agy usage --json`) instead of pinging until signed in again |
| `weekly_guarded` | The observed 5h and weekly quota, without pinging, resetting `consecutive_failures` to `0`, when `weekly_remaining <= weekly_floor` |

Skipping `agy --print` when a bucket's 5-hour window is already open (as described under
*The ping* above) also resets `consecutive_failures` to `0`, and so does a Claude tick that
finds its window still open. Either clears `slow_since`. Targets run continue-on-error
so one failing target never blocks others in the same tick.

A reported window end is believed only when it falls after the ping and at most 5 hours
and 15 minutes later: the window cannot end before the ping that found it running, nor
more than a window's length after it, and the 15 minutes allow for this machine's clock
running behind the server's. Any other end is refused, because one in the past would have
every tick ping again and one far ahead would stop the pings until then. The log line's
detail then names the refused end and the bound it fell outside, and says it was
`estimated instead`.

Every ping attempt appends one line to `usage_window_primer.log`, in the form
`<utc> <target_id> <kind> window_ends_at=<utc or none> <detail>`, and the log keeps its
newest 1,000 lines. Its detail has every non-printable character, a terminal escape among them,
turned into a space, so reading the log in a terminal never runs a sequence the CLI's
text carried. Idle ticks write nothing, and usage reads write no log line. launchd's own captures of the tool's output are
`launchd.out.log` and `launchd.err.log` beside it. A run with no console at all, which has
no output streams to capture, appends its output to `task.out.log` and `task.err.log`
there instead.

A failed ping's detail is built from the evidence the ping left:

- **A timeout** reads `exit 124: timed out after 120s`, then `; stderr: <text>` when the
  CLI had written any, then the last stream event it wrote, for example
  `exit 124: timed out after 120s; last event: system/init`. The event (`system/init`,
  `no output`, `no complete event`, ...) shows how far the CLI got before the 120-second
  bound.
- **Any other failing exit whose output held a failed result event** gives the result's
  reason: the CLI's own error text, when the result carries any. Only when stderr is
  not blank does `; stderr: <text>` follow it, so the log's length cap cuts stderr before
  it cuts the error: `exit 1: CLI error: <message>; stderr: <text>`. The headline case,
  an expired login, exits 1 with empty stderr and an error result, and logs
  `exit 1: CLI error: <message>`.
- **Any other failing exit** (no result event, or a result that reported success)
  gives the CLI's stderr alone. A success result's reason never leads the stderr that
  explains the failure. When stderr is empty, the stream's own reason stands in, such as
  `no result event in the ping output`.
- **A clean exit** that still failed gives the stream's own reason: the result's, quoting
  the CLI's error text when it carries any, or `no result event in the ping output`.

## Exit codes

- `0`: success, including a tick that had nothing to do, a `limited` ping, a tick
  cleanly paused on a signed-out CLI (`loggedIn: false`), one whose ping was only slow (see
  *When it is only slow*), one skipped over a recorded good answer, and `--mode status` when
  neither failing nor paused, whatever the agent's state.
- `1`: a ping failed, or has been slow for an hour or 12 times in a row, or a tick was skipped
  while the recorded state says so, an `auth status` probe errored while paused, a tick could
  not persist `state.json`, `usage_window_primer.log`, or `status.html`, `--mode status` found
  a failure streak or signed-out pause (see *When it keeps failing* and *When the Claude
  CLI is signed out*), `--mode doctor` reported a warning or failure, `--mode render-status`,
  `--mode install`, `--mode apply-schedule`, `--mode set-target`, or `--mode set-config` could
  not write `status.html`, for `--mode install`, `--mode apply-schedule`, or `--mode uninstall`,
  the scheduler did not confirm the job, or `--mode set-state-aside` or `--mode reset-config`
  could not move or write the file (on Windows, also an install with no `pythonw.exe` beside the
  interpreter).
- `2`: bad arguments (including an unreadable `--ping-output-file` or one given
  without `--state-dir`, a `--state-dir` holding a control character, a
  `--poll-minutes` that does not divide 60, a `--start` or `--last-run` that is not a
  valid ISO 8601 moment, a `--last-run` in the future, a blank `--prompt`, one starting
  with `-`, one of fewer than two words, or one holding a control character, a blank,
  leading-`-`, or control-character `--model`, or a `claude` or `agy`, needed by `install`
  or by turning a target's pings or usage on, that is not on `PATH`, cannot be read, is a
  0-byte Microsoft Store app alias, or on Windows is a `.cmd` or `.bat` shim), a state directory another user owns or can write (see *The state directory*)
  or that install cannot create, no install yet, a tick on Windows whose `config.json`
  records a `.cmd` or `.bat` shim, or an unreadable `config.json` / `state.json`, a
  control character in one of its text fields included (the run that reports it leaves
  the file untouched), or, for `--mode install` or `--mode apply-schedule`, a Toolkit
  Launcher present but not
  healthy (see *The tick agent through Toolkit Launcher*).
- `3`: a tick given `--report-skip`, `--mode install`, `--mode set-target`, `--mode set-config`, `--mode apply-schedule`, `--mode set-state-aside`, or `--mode reset-config` did nothing because another
  tick is running (see *One tick at a time*).

## Running the tests

```bash
python usage_window_primer/test_usage_window_primer.py
```

No test contacts the network or `claude`, and the only one that reaches launchd is the
launchctl contract test, which prints a label no install ever creates. The tool runs
`launchctl`, `id`, and `open` by their absolute paths (`/bin/launchctl`, `/usr/bin/id`,
`/usr/bin/open`), so a stand-in first on PATH cannot answer them.
`USAGE_WINDOW_PRIMER_OFFLINE=1` skips the launchctl contract test, for a run that must not
reach the real binary. Every other test runs them only through a scripted stand-in. The live
tests are opt-in: the ping, because it spends usage, the notification, because someone must
watch the screen to confirm it appeared, and, on Windows only, the Task Scheduler round trip,
because it writes to the real scheduler (its PowerShell commands are under *On Windows*):

```bash
USAGE_WINDOW_PRIMER_LIVE_PING=1 python usage_window_primer/tests/test_live_ping.py -v
USAGE_WINDOW_PRIMER_LIVE_AGY=1 python usage_window_primer/tests/test_live_agy.py -v
USAGE_WINDOW_PRIMER_LIVE_NOTIFY=1 python usage_window_primer/tests/test_live_notify.py -v
```
