# agent-tools

Small, local tools for working with Claude and Antigravity subscriptions. Each tool lives in its own folder
with its own guide; the folders beside them that hold no tool are the shared libraries the
tools and their tests use, shipped with their own tests.

| Tool | What it does |
| --- | --- |
| [`usage_window_primer`](usage_window_primer/usage_window_primer.md) | Keeps 5-hour usage windows running for Claude and Antigravity while the machine is unattended |
| [`usage_window_primer_menubar`](usage_window_primer_menubar/menubar.md) | Optional macOS menu-bar tray for `usage_window_primer` |
| [`remote_session_reviver`](remote_session_reviver/remote_session_reviver.md) | Brings Claude desktop Code sessions back within reach of your phone after the app relaunches |

Not affiliated with or endorsed by Anthropic or Google.

Clone the repository, then run every command below from inside it:

```bash
git clone <repository-url> agent-tools
cd agent-tools || exit
```

## Install

Needs Python 3.12 or newer. Install into a virtual
environment, because Homebrew and Debian Python refuse a
system-wide `pip install`:

```bash
python3 -m venv .venv
# shellcheck source=/dev/null # the activate script exists only once the line above has run
source .venv/bin/activate
pip install '.[test]'
```

The commands below assume the venv is active, so `python`
is the venv's interpreter.

On a system whose `python3` is older than 3.12, such as stock macOS, create the venv
with `python3.12 -m venv .venv` instead.

The tools themselves use only the standard library; the `test` extra installs Hypothesis,
which the test suites need. The `remote_session_reviver` scheduled task runs inside the
Claude desktop app with no Python; its optional `remote_session_reviver.py` helper uses
Python 3.12 or newer (standard library only).

## usage_window_primer

Claude and Antigravity subscriptions use fixed 5-hour usage windows that start on the
first message after the previous window ended. If you step away when a window ends, the
next one does not start until you come back. `usage_window_primer` primes each enabled
target (`claude`, `agy_gemini`, `agy_3p`) as soon as its recorded window has ended, so a
fresh window is already running when you return.

### Requirements

- macOS, with the CLI for each enabled target on `PATH` and signed in: `claude` (Claude
  Code CLI) for `claude`, and `agy` (Antigravity CLI) for `agy_gemini` and `agy_3p`.
- Python 3.12 or newer. The stock `python3` on macOS is too old; install 3.12 or newer,
  for example from python.org or Homebrew, and make the venv in *Install* with it.
- Windows: a Task Scheduler backend is included. Its live smoke test (registering, reading
  back, and removing a probe task) passed on Windows 11 Pro with Python 3.14 (2026-12-23);
  no real install and no live tick have run on Windows yet.

### Install

```bash
python usage_window_primer/usage_window_primer.py --mode install
python usage_window_primer/usage_window_primer.py --mode status
```

By default `--mode install` enables `claude`. Pass repeatable `--enable` flags (for
example `--enable claude --enable agy_gemini --enable agy_3p`) to choose targets at
install, or toggle any target later without reloading the scheduler via
`--mode set-target --target <id> --state on|off`. `agy_3p` is Antigravity's quota for models
other than Gemini; the tool names it after the models Antigravity lists, for example
`Antigravity Claude`.

Seeing usage is a separate setting from sending pings:
`--mode set-target --target <id> --show-usage on|off` reads a target's remaining 5-hour and
weekly quota without sending a message or opening a window. The Claude read uses an
undocumented part of `claude -p /usage`, observed on CLI 2.1.326, so a CLI update may stop it;
pings do not depend on it. Install sets both settings to match `--enable`.

Install writes a launchd user agent and loads it, recording the absolute paths of the
interpreter it ran under (the venv's), the script, and the CLI executable(s) (`claude` /
`agy`) for the enabled targets. If any of them moves, or
the venv is deleted, run install again. From then on macOS runs the tool every few
minutes, on wake, and at login, with no terminal or app open. `--mode doctor` runs preflight
checks (table or JSON), `--mode set-config` updates settings atomically without resetting
targets, `--mode apply-schedule` reapplies the OS scheduler from `config.json`,
`--mode set-state-aside` and `--mode reset-config` recover unreadable files safely, and
`--mode uninstall` removes the agent while keeping the recorded state. Every option, the exit
codes, and what each run records are in
[`usage_window_primer/usage_window_primer.md`](usage_window_primer/usage_window_primer.md).

### Optional macOS menu-bar tray

![Usage Window Primer macOS menu-bar tray showing 5-hour and weekly quota status](docs/primer-tray.webp)

An optional native Swift menu-bar tray (`usage_window_primer_menubar`) shows each target's
remaining 5-hour and weekly quota with its reset time, in one aligned group per target, plus
how often the agent checks and the pings' health. It says so when a CLI is signed out. It can
open the HTML status window and the log, trigger a ping now (for all targets with pings on,
passing `--retry-usage` to retry failed or timed-out Claude usage reads immediately), switch
usage and pings on or off for each target separately, and toggle the primer agent or Start at
login. It also includes an in-app **Doctor / Preflight** window with inline recovery actions
(plus `Repair Settings` when the tray's own `settings.json` is unavailable) and an **Edit
Settings** window with save-time validation, atomic delta saves, CLI path detection and picker,
and scheduler lifecycle controls (**Install / Reinstall**, **Apply Schedule**, and
**Uninstall Scheduler**).
It needs macOS 14 or newer, Python 3.12 or newer, and Xcode or the Xcode Command
Line Tools (`swift` and `codesign`). A code-signing certificate in your keychain (a
self-signed Code Signing certificate from Keychain Access → Certificate Assistant works)
is optional for local builds and installs (falling back to ad-hoc signing `-` with a
warning when absent, and required when `--signing-config`, `--secure-timestamp`, or
`--notarize-profile` is passed), but recommended for a stable identity across updates.
A pre-rendered `AppIcon.icns` ships beside the SVG drawings, so Inkscape is only needed
if you edit the SVGs and regenerate `AppIcon.icns` (see *The app icon* in
[`usage_window_primer_menubar/menubar.md`](usage_window_primer_menubar/menubar.md)).
To use a signing identity, create `~/.config/swift_gate` (for example,
`mkdir -p ~/.config/swift_gate`) and name the certificate in
`~/.config/swift_gate/signing.toml`, outside every checkout. Keep it a
regular file (not a symlink) owned by you and not writable by group or others (for
example, `chmod 600 ~/.config/swift_gate/signing.toml`):

```toml
identity = "<the certificate's name>"
```

Then install and check status from the repository root:

```bash
python usage_window_primer_menubar/menubar.py --mode install
python usage_window_primer_menubar/menubar.py --mode status
```

See [`usage_window_primer_menubar/menubar.md`](usage_window_primer_menubar/menubar.md) for
every mode (`version`, `build`, `install`, `uninstall`, `status`, `enable`, `disable`,
`switch`, `icon-write`, `icon-check`), options, and exit codes.

### The ping and what it costs

For `claude`:

```bash
CLAUDE_CODE_DISABLE_CLAUDE_MDS=1 claude -p "Reply with the single word: ok" --model haiku --setting-sources "" --tools "" --strict-mcp-config --no-session-persistence --max-turns 1 --output-format stream-json --verbose
```

It loads no instruction files, hooks, plugins, or tools, and writes no transcript. Measured
on 2026-10-19: 3,697 input tokens per ping. A successful ping goes out at most once per window, about five a day if the machine is awake all day; a failed one is
retried on the next tick. A ping counts against your
usage like any other message.

For `agy_gemini` and `agy_3p`, one shared zero-cost `agy usage --json` query checks both
buckets before any prompt is sent. If a bucket's 5-hour window is already open, no prompt
runs; if its weekly remaining fraction is at or below `--weekly-floor`, the tick records
`weekly_guarded` and skips priming. Otherwise it sends one short `agy --print` prompt with
the target's configured model and follows up with `agy usage --json` to confirm the
authoritative reset time.

### Where the window end comes from

For `claude`, each ping's stream output includes a `rate_limit_event` carrying the window's
reset time, and the tool times the next ping from it. That event is observed in the CLI's
output, not a documented interface: a CLI update could change or remove it. For
`agy_gemini` and `agy_3p`, the reset time comes from `agy usage --json`. When a server
reset time is missing, the tool falls back to the ping time plus five hours.

### Known limits

- Nothing runs while the machine is asleep or off; the catch-up ping goes out on wake or
  login.
- A ping can run slowly under launchd; it is bounded at 120 seconds and retried.
- After 12 pings in a row that did not get through, whether they failed or timed out, it
  hands the alert off to `Usage Window Primer.app` on macOS (silent when notification
  permission is not granted, with no `osascript` fallback) and shows a Windows PowerShell
  5.1 toast through `desktop_notify` on Windows. The `desktop_notify` toast smoke check
  passed on Windows 11 Pro (2026-12-23); the primer's 12-try alert notification has not yet
  been confirmed live under launchd.

### Use at your own risk

This tool automates messages from your own account. Check that doing so fits your plan's
terms before you install it. It is provided as-is, with no warranty.

### Alternatives

| | usage_window_primer | CCLimitPing | goodmorning-claude, claude-session-refresh | Claude Code routines |
| --- | --- | --- | --- | --- |
| Runs on | your Mac (launchd) or Windows (Task Scheduler; probe-tested) | your machine | GitHub Actions | Anthropic's cloud |
| Runs with the machine off | no | no | yes | yes |
| Handles your OAuth token itself | no: `claude` does | yes: reads it from the Keychain | yes: stored as a GitHub secret | no: first-party |
| Where the window end comes from | the ping's `rate_limit_event` (observed, undocumented) | the `api/oauth/usage` endpoint (undocumented) | not surveyed | not surveyed |
| Catches up after an outage | yes | yes | not surveyed | not surveyed |
| Schedule and cost | at each window end, one minimal ping | not surveyed | not surveyed | hourly at most; each run is a full session, under a daily run cap |
| Install | clone, Python 3.12 or newer | `curl \| sh` or a prebuilt binary | a GitHub Actions workflow | built in |

Choose this tool if you want nothing to read or store your OAuth token and everything to
stay on your machine; choose a cloud option if the machine is often off.

## remote_session_reviver

If your Claude Code sessions stop answering on your phone while you are away, the desktop app
has probably relaunched, to install an update or after a restart: every session comes back
stopped with Remote Control off. remote_session_reviver is a desktop scheduled task that, once an
hour, sends each of those sessions a one-line message from the Mac, which starts it again and
brings its Remote Control back.

### Requirements

- The Claude desktop app on macOS, with Remote Control.
- The Mac awake and the app open: scheduled tasks run only then.

### Install

1. Preview and install the task folder and `SKILL.md` atomically with
   `remote_session_reviver.py` (requires Python 3.12 or newer; `--mode install-skill` runs a
   dry-run preview until `--apply` is passed):

   ```bash
   python remote_session_reviver/remote_session_reviver.py --mode install-skill
   python remote_session_reviver/remote_session_reviver.py --mode install-skill --apply
   ```

2. In the app's **Code** tab, open **Scheduled**, create a task named `remote-session-reviver`, and
   give it these settings:
   - Schedule: hourly (`7 * * * *`).
   - Permission mode: Auto (Manual mode asks before archiving, and nobody is there to
     answer).
   - Model: Haiku.
   - Folder: the task's own folder, `~/.claude/scheduled-tasks/remote-session-reviver`, the one
     step 1 made.

3. Confirm at any time that the installed `SKILL.md` matches this folder's copy:

   ```bash
   python remote_session_reviver/remote_session_reviver.py --mode check-skill
   ```

The full steps, including CLI options and sync details, are in
[`remote_session_reviver/remote_session_reviver.md`](remote_session_reviver/remote_session_reviver.md).

### What a run does and costs

Each run lists your sessions, pings the ones with Remote Control off that have been idle for an
hour or more, flags any that a ping already failed to bring back, archives its own earlier runs,
touches a `heartbeat` file in the task's folder for external monitoring, and ends with a short
report. Each run is a small Haiku session, mostly cached input (about
410,000 tokens), run 24 times a day. It uses your plan's usage like any other session, so check
it fits before installing.

### What it cannot do

- Turn Remote Control on for a session that never had it. The app restores Remote Control on a
  restart only for a session it remembers as connected; the report lists the others under
  "Needs its Remote Control switch", and switching one on once is enough.
- Reach a session that is still running; a session used within the last hour is left alone.
- Run while the Mac is asleep or the app is closed.

### Relies on undocumented behavior

This task relies on desktop-app tools that are not publicly documented, and their behavior may
change in any app update.

### Use at your own risk

This task sends messages from your own account into your own sessions. It is provided as-is,
with no warranty.

## Running the tests

With the venv from *Install* active, which holds the Hypothesis version the `test` extra
pins, each suite runs from its own folder's test file:

```bash
python usage_window_primer/test_usage_window_primer.py
python usage_window_primer_menubar/test_menubar.py
python remote_session_reviver/test_remote_session_reviver.py
python agent_scheduler/test_agent_scheduler.py
python atomic_write/test_atomic_write.py
python bounded_run/test_bounded_run.py
python desktop_notify/test_desktop_notify.py
python help_formatter/test_help_formatter.py
python inkscape_locate/test_inkscape_locate.py
python launchd_agent/test_launchd_agent.py
python live_pid_guard/test_live_pid_guard.py
python menubar_kit/test_menubar_kit.py
python nested_checkout/test_nested_checkout.py
python os_schedule_gen/test_os_schedule_gen.py
python pyproject_config/test_pyproject_config.py
python schtasks_agent/test_schtasks_agent.py
python signed_app/test_signed_app.py
python status_page_kit/test_status_page_kit.py
python status_report/test_status_report.py
python stdio_utf8/test_stdio_utf8.py
python swift_gate/test_swift_gate.py
python tool_subdirs/test_tool_subdirs.py
python venv_prune/test_venv_prune.py
```

On macOS with the Swift toolchain installed, gate the Swift packages too:

```bash
python swift_gate/swift_gate.py --path usage_window_primer_menubar/app
python swift_gate/swift_gate.py --path menubar_kit/swift
```

The live tests stay opt-in; [`usage_window_primer/usage_window_primer.md`](usage_window_primer/usage_window_primer.md) explains
them.

## License

AGPL-3.0-or-later.
