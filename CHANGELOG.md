# Changelog

Notable changes to this project, newest first.

## 0.7.0 - 2026-12-17

### Added

- `usage_window_primer`: starts the tick agent through Toolkit Launcher when present in the
  upstream checkout (keeping the direct form otherwise), and names the tray app bundle
  identifier in the agent plist.
- `usage_window_primer_menubar`: added an app icon with a pre-rendered
  `usage_window_primer_menubar/icon/AppIcon.icns` beside its SVG drawings; `build` and
  `install` reuse it automatically so Inkscape is only needed when regenerating the icon
  from edited SVGs.
- Bundled `menubar_kit`: added support for cancelable command runs via `CommandHandle` and
  `ProcessCommandRunner.start(_:done:)`.
- Bundled `os_schedule_gen`: exposes `--env KEY=VAL`, `--stdout`, automatic creation of
  missing `--output-dir` directories, and hourly, interval, and multi-day schedules.

### Changed

- Bundled `os_schedule_gen`: raised the default run-time ceiling from 3 hours to 4 hours.

### Fixed

- `usage_window_primer`: treats full 5-hour `agy` buckets as unopened.

### Documentation

- Added a `signing.toml` configuration snippet to `README.md`.

## 0.6.0 - 2026-12-13

### Changed

- Renamed the project and package from `claude-tools` to `agent-tools` to reflect
  multi-agent support.

### Added

- Multi-agent 5-hour usage window priming in `usage_window_primer` for `claude`,
  `agy_gemini`, and `agy_3p`: repeatable `--enable` on `--mode install` (defaulting to
  `claude`), `--mode set-target --target <id> --state on|off` to toggle targets without
  reloading the scheduler, schema v2 `config.json` and `state.json` with automatic v1
  migration, shared zero-cost `agy usage --json` pre-checks and post-ping reset
  confirmation, `--weekly-floor` weekly-quota guard (`weekly_guarded`), continue-on-error
  per-target ticks, and the opt-in `USAGE_WINDOW_PRIMER_LIVE_AGY=1` live test suite.
- Multi-agent HTML status rendering (`status.html`) with a summary strip and per-target
  cards showing each target's 5-hour window and weekly quota.
- Multi-agent `usage_window_primer_menubar` Swift menu-bar tray displaying per-target
  5-hour countdowns and weekly remaining quota, per-target enable/disable toggles (via
  `--mode set-target`), and a Ping Now action for all enabled targets.

## 0.5.0 - 2026-12-13

### Added

- `usage_window_primer` renders a self-contained, script-free HTML status page
  (`status.html`) via `--mode render-status`, and refreshes it automatically on `install`
  and `tick`, built on the vendored `status_page_kit` and `atomic_write` libraries.
- `usage_window_primer_menubar` adds an optional native macOS 14+ Swift menu-bar tray
  (`python usage_window_primer_menubar/menubar.py --mode install`) showing the active
  five-hour window, ping health, status window, log, Ping Now, and agent switches, with
  native Swift template and Dock icons (no Inkscape build dependency).
- Vendored `status_page_kit`, `atomic_write`, `launchd_agent`, `signed_app`, `swift_gate`,
  `pyproject_config`, `venv_prune`, `nested_checkout`, `tool_subdirs`, and `menubar_kit`
  with their test suites.

## 0.4.0 - 2026-12-07

### Added

- The remote session reviver touches `$HOME/.claude/scheduled-tasks/remote-session-reviver/heartbeat`
  at the end of each run before writing its report, so an external monitor can check its
  modification time to see that the task ran.
- `bounded_run` adds `memory_limit=` (bytes) to cap a child's process tree in memory on
  macOS and Linux, failing closed when memory cannot be read and raising
  `MemoryLimitExceeded`.
- `bounded_run` adds `stream_bounded`, a streaming context manager under the same timeout,
  tree-kill, and memory-limit bounds, with `TreeObserver` exposing the watched child's PID
  and watchdog verdict.
- `os_schedule_gen`'s `build_launchd_plist` accepts `environment=` to add
  `EnvironmentVariables` entries beside `PATH` and `apps=` (with `associated_entry`) to set
  `AssociatedBundleIdentifiers`.
- `usage_window_primer`'s `build_plist` accepts an optional `environment` mapping for
  `EnvironmentVariables`.

### Changed

- The remote session reviver skips runs of any scheduled task (any session whose working
  directory contains `/.claude/scheduled-tasks/`). When a refusal says a hook rewrote an
  `archive_session` call and quotes the rewritten input, the reviver verifies that the
  quoted input keeps the same `session_id` (in its own run list) and adds only the
  `"session"` label field before resending it once.
- `bounded_run` removes the unused `tree_footprint` helper.

### Fixed

- `usage_window_primer`'s Windows backend validates that `SYSTEMROOT` is a local
  drive-rooted path (falling back to `C:\Windows` for empty, relative, or UNC values) when
  resolving `schtasks.exe`, and `build_primer_task_xml` refuses XML 1.0 control characters
  in the command, script, state directory, and user fields.
- `bounded_run` rejects non-finite or non-positive timeouts before spawning, and hardens
  `stream_bounded` and the memory watchdog against interrupted tree kills, mid-walk memory
  breaches, deadline races, and missing-root grace timing.

### Documentation

- Updated `README.md`, `pyproject.toml`, `remote_session_reviver.md`, and
  `os_schedule_gen.md` for the new options and standalone readers, and templated `mktemp`
  invocations in sample commands.

## 0.3.2 - 2026-11-17

### Fixed

- The remote session reviver carries the previous run's pinged, flagged, on, and recent
  sessions forward by full session ID alone, never by title. Many sessions share a title,
  and a title can change, so a match by title could carry one session's state onto
  another. A report row that does not give one full session ID adds nothing, the summary
  lines under the table, which name titles only, are never read as a set, and the report
  now gives every session its own row with its full ID.

### Changed

- `bounded_run.md` records that the Windows job-object path, its three live tests
  included, now passes on a Windows runner at 100% branch coverage, where it said before
  that the path had not yet run on Windows.
- Tests and comments only, with no behavior change: the property tests load a Hypothesis
  profile renamed `deterministic`, a raw right-to-left override in a `stdio_utf8` test is
  written as its escape, unused `noqa` comments are removed, and comments and docstrings
  gain serial commas.

## 0.3.1 - 2026-11-10

### Changed

- The license is now two files. `LICENSE` holds the GNU AGPL v3 text exactly as the Free
  Software Foundation publishes it, so GitHub and other tools recognize it. `NOTICE` holds
  the copyright line and the "or any later version" grant. The terms are unchanged:
  AGPL-3.0-or-later.

## 0.3.0 - 2026-11-09

### Added

- `bounded_run`'s `run_bounded` takes `inherit_stderr=True`, which gives the child the
  caller's own stderr instead of a pipe, so a long run's progress lines appear as they
  are written rather than when it ends. The result's `stderr` is then `""`.

### Changed

- The remote session reviver leaves alone a session you wrapped up and archived from
  the phone, when the last line of its last reply is exactly
  `Wrapped up: ready to archive.` Archiving from the phone only ends Remote Control, so
  before this every run pinged finished sessions back open. Its report lists them under
  "Wrapped up, left alone", and its guide, `remote_session_reviver.md`, says how to have
  your sessions print that line.
- The reviver's usage guard has two levels. At 98 percent or more of the 5-hour or
  weekly window it pings nobody; from 90 percent it still pings the sessions that
  dropped since the previous run, which is what an app relaunch leaves behind. Before,
  any run at 90 percent skipped every ping, so a relaunch late in the week left every
  session unreachable until the weekly reset.
- A pinged session now replies `remote-session-reviver` instead of `ok`, so a reopened
  transcript shows what woke it.

### Fixed

- Two of `bounded_run`'s tests failed on Windows and now run only where their subject
  does. The check that an unkillable `ps` is abandoned runs on POSIX alone, as its only
  caller does, and the late-tracking live test waits for a grandchild process on POSIX
  alone, since on Windows the child is still suspended at that point.

## 0.2.0 - 2026-11-02

### Added

- `os_schedule_gen` replaces `schedule_artifacts`, the library the usage window primer's
  Windows backend uses to build its Task Scheduler task. It still renders one weekly or
  daily schedule as Task Scheduler XML, a systemd service and timer, a launchd plist, and a
  crontab line, and it now has a command line that writes those files into a directory
  without installing any of them, and its `--help` prints no default beside `--force`.
  Its `samples/` folder holds a run to check by hand.
- `help_formatter` gains `RawNoneHidingFormatter` and `UnsetHidingFormatter`, which leave
  out the `(default: ...)` note for an option whose default only means it was not given.
- `stdio_utf8` gains `spell_unsafe`, which writes each character a terminal would act on
  as a visible escape.

### Changed

- `os_schedule_gen`'s default task name, systemd unit name, and launchd label are now
  `\Maintenance\WeeklySweep`, `weekly-sweep`, and `local.weekly-sweep`. The old defaults
  named a tool that is not part of this repository. The usage window primer passes its
  own names, so its task is unchanged.
- `usage_window_primer --help` no longer prints `(default: None)` for `--start`,
  `--last-run`, and `--ping-output-file`.
- The usage window primer's Windows backend refuses a task name that is not a Task
  Scheduler path when it is created, before any `schtasks` command runs. Its own task,
  `\UsageWindowPrimer\Tick`, is unchanged.

### Fixed

- `pip install '.[test]'` works. `pyproject.toml` now declares a build backend and an
  empty package list; before, setuptools refused the layout of side-by-side folders.
- `bounded_run` no longer waits without a bound for the process listing it takes on
  POSIX. Under heavy load on macOS, `ps` could stall for minutes and hold up the tree
  kill; an overdue `ps` is now killed and, after one second, abandoned.
- `os_schedule_gen`'s `build_launchd_plist` and `launchd_plist_path` raise `ValueError`
  for a label outside the set a systemd unit name is held to (letters, digits, `.`, `_`,
  and `-`, starting with a letter or digit). In `schedule_artifacts`, a label such as
  `../../etc/x` produced a plist path outside `~/Library/LaunchAgents`.
- `os_schedule_gen`'s `build_task_xml` raises `ValueError` for a `task_name` that is not a
  task path: a leading `\`, then `\`-separated segments, each in that same set. In
  `schedule_artifacts`, a `..` segment, an empty segment, or markup such as `<Evil/>` was
  accepted.

### Documentation

- The README installs into a virtual environment, runs every command from inside the
  clone, and creates the remote session reviver's task folder before the desktop app's
  folder picker needs it.
- The guides, comments, and test descriptions are reworded for a reader who has only this
  repository.

## 0.1.0 - 2026-10-23

- Initial release.
