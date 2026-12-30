# usage_window_primer tray

The macOS menu-bar tray for `usage_window_primer`: shows how much of each target's quota is
left and when it resets, how often the agent checks, and the pings' health, with actions to open the
status window, open the log, trigger a ping now, run in-app Doctor / Preflight checks, edit
primer settings in-app with validation and atomic writes, and switch the primer agent, each
target's usage and pings, or Start at login.
This folder holds the tray's command (`menubar.py`), its layout contract (`layout.json`),
and its SwiftPM app package. Shared build, install, status, and switch logic lives in the
[menu-bar kit](../menubar_kit/menubar_kit.md).

## Usage

Run with Python 3.12 or newer from the repository root:

```bash
python usage_window_primer_menubar/menubar.py --mode status
python usage_window_primer_menubar/menubar.py --mode version
```

| Option | Meaning |
| --- | --- |
| `--mode` | Required: `version`, `build`, `install`, `uninstall`, `status`, `enable`, `disable`, `switch`, `icon-write`, or `icon-check`. |
| `--format` | For `status`: `table` (text lines) or `json` (one object). Default `table`. |
| `--state` | For `switch`, required: target state, `on` or `off`. |
| `--label` | For `switch`, optional: must equal `local.usage-window-primer` when provided. |
| `--out-dir` | For `build`, required: output directory for the assembled `.app` bundle. |
| `--sign`, `--no-sign` | For `build`: sign and verify the bundle with the configured identity. Signed by default; pass `--no-sign` to skip signing. |
| `--portable-formula` | For `build`: emit portable `homebrew-runtime.json` resolving the given Homebrew formula at runtime. |
| `--secure-timestamp` | For `build`: sign with a Developer ID secure timestamp (`--timestamp`). Default `false`. |
| `--notarize-profile` | For `build`: notarize, staple, verify, and zip the signed bundle using the given Keychain profile (requires signing and `--secure-timestamp`). |
| `--signing-config` | For `build`: the signing setting naming this build's codesign identity, outside every checkout (needs a signed build; default `~/.config/swift_gate/signing.toml`). A named file that is absent is refused. |

An option given with a mode it does not belong to prints one `ERROR:` line and exits 2.

| Mode | Does | Exit |
| --- | --- | --- |
| `version` | Prints `layout.json`'s version. | 0 |
| `build` | Compiles the SwiftPM app package and assembles `Usage Window Primer.app` in `--out-dir` with the hardened runtime, the `usage-window-primer://` URL scheme for native alert notification hand-off, and the app icon (`AppIcon.icns`, copied from `icon/AppIcon.icns` by default, or rendered from the SVGs in `icon/` when absent); signs and verifies unless `--no-sign` is passed. | 0, 1, or 2 |
| `install` | Refuses a linked git worktree, a non-absolute interpreter path, a checkout missing `usage_window_primer/usage_window_primer.py`, a malformed or in-checkout signing config, or a symlink at the settings path before any write (falling back to ad-hoc signing `-` with a warning when the default signing config is absent); then builds, signs, swaps in, writes `settings.json` (mode 0600, atomically), and loads the agent. | 0, 1, or 2 |
| `uninstall` | Unloads the tray's LaunchAgent and removes its plist; keeps the app bundle and settings. | 0, 1, or 2 |
| `status` | Checks the tray's switch, LaunchAgent, signed bundle, legacy copy, and `settings.json` (including that `primer_script` exists). 75 means only that launchctl or codesign ran out of time, an absent agent included when its switch could not be read. | 0, 1, 2, or 75 |
| `enable`, `disable` | Switches the tray's own LaunchAgent on or off (Start at login). | 0 or 2 |
| `switch` | Switches strictly `local.usage-window-primer` on or off in launchd's override table and reads it back. | 0 or 2 |
| `icon-write` | Rewrites the app icon's two committed drawings in `icon/`, atomically, from `src/uwp_icon.py`. | 0 or 1 |
| `icon-check` | Prints a `STALE:` line for each drawing in `icon/` that is missing or differs from what `uwp_icon` draws now, then the count. | 0 current, 1 stale |

`switch`, `enable`, and `disable` are invoked by the Swift app, which displays the first
line of stdout: `usage-window-primer: switched on|off [local.usage-window-primer]` (exit
0) or `usage-window-primer: could not switch on|off: <reason>` (exit 2). `switch` refuses
any label other than `layout.json`'s `primer_label` (`local.usage-window-primer`) before
touching launchd. The app gives a switch the kit's `agentSwitchLimitSeconds`; until it ends
its row reads `switching…` and takes no second flip.

## The menu

STATUS opens with Checks, how often the agent looks (`Every 5m`; a check pings only when a
window has ended), then has one group per target whose usage is shown, in the
order Claude, Gemini, and Antigravity's other models. Every row uses the same three columns:

```text
CLAUDE
5-hour         not reported
Weekly         40% left       resets Sun 3:00 PM
Weekly Sample  100% left      resets Dec 27 3:00 PM
```

A group's name comes from the target's last usage read in `state.json`, so Antigravity's
non-Gemini quota is named after the models it lists (`Antigravity Claude`); until a read names
it, it is `Antigravity other models`. What a group says:

| The group shows | When |
| --- | --- |
| `not reported` beside `5-hour` | the read worked but holds no 5-hour limit; the window may still be open |
| `Usage`: `Signed out` | the target's CLI is signed out; its old numbers are hidden |
| `Last read` with an age | the last read failed, or was too slow to answer; the numbers above it are from that earlier read |
| `Usage`: `Couldn't read` | the last read failed and there is no earlier one |
| `Usage`: `Slow to answer` | the last read was too slow to answer and there is no earlier one |
| `Usage`: `Waiting for first reading` | the target has not been read yet |
| `Usage`: `No limits reported` | the read worked but holds no limit this build knows |
| `Pings` | pings are on for the target and signed out, failing, slow for an hour, or paused at the weekly floor |

**Slow is not broken.** A command stopped at its time limit says the machine was busy, so a
slow answer changes nothing at first. A slow read leaves `Last read` in the ordinary color
until that read is an hour old, and `Slow to answer` until the first slow read is. Slow pings
add no row, dot, or count until they have been slow for an hour (`Pings`: `Slow to answer`) or
12 in a row have not got through (`Pings`: `Failing (12)`). Every other failure, a sign-out
included, shows at once and goes on showing through later timeouts, and so does a weekly pause,
which turns orange (`Weekly paused, slow to answer`) after the same hour. A time more than 5
minutes ahead of the clock, as after the clock was moved back, counts as overdue. The times come
from `state.json`, so quitting the tray does not restart the hour.

Sleep does not count toward the hour, though the ages shown stay the true ones. When the Mac
woke or started more than 30 minutes past the time a check was due, the hour runs from one
check interval before that moment, until the first check records its own start (`Sleep is not
slowness` in `usage_window_primer.md`). An agent that has stopped checking while the Mac is
awake leaves no such gap: a slow answer it left behind turns orange after its hour as before,
and a good one goes on showing, as it always has.

A reset already past shows no time. A target with pings on and usage hidden has a group only
while its pings need that last row. With the primer agent off, or a file that cannot be read,
there are no groups.

Settings has two independent sets of switches. SHOW USAGE reads and shows a target's usage and
never sends a ping; SEND PINGS keeps its 5-hour window primed. A config written before
`show_usage` existed shows usage for the targets it pings.

Switches and the Edit Settings window write `config.json` one at a time, and each write carries
only what it changes: a switch its own setting, the window the fields edited since it loaded or
last saved. So two quick changes are both kept, and saving the window never undoes a switch
flipped while it was open, though the window shows that switch's old position until it is
reopened or reverted. Saving with nothing edited runs no command and says nothing changed.

At the top, each target whose pings need a look has a row of its own, with its state. The
menu-bar dot is the worst row's and the count beside it is how many there are. Both come only
from targets with pings on, so a usage read that fails never lights the dot; a `state.json` or
`config.json` that cannot be read still does. With usage shown and no pings on, the state is
`Usage only`.

### Auxiliary windows

The menu's action group opens two auxiliary windows beside the popover:

- **Doctor / Preflight (`Doctor / Preflight…`):** runs
  `usage_window_primer.py`'s `--mode doctor` check in JSON format and lists each check
  (`python`, `state_dir`, `config`, `state`, `scheduler`, `targets` when no target is enabled
  or showing usage, each used target's CLI, and active target health) with a traffic-light
  indicator, detail text, and remediation hint. Failing or
  warning checks show an inline button mapped by `action_id`: `Reset Settings`,
  `Move Aside`, `Turn On Primer Agent`, `Open Settings…`, `Apply Schedule`,
  `Repair Tray Settings`, `Show State Folder`, or `Ping Now`. The footer provides
  `Open Log` and `Run Again`. If the tray's own `settings.json` cannot load, the window
  shows a single `Tray settings` failure with `Repair Tray Settings` (the menu, Settings
  disclosure, and Edit Settings window also show a `Repair Settings` banner).
- **Edit Settings (`Edit Settings…`):** opens the **Primer Settings** window to edit
  `poll_minutes`, earliest `start` (with a date/time picker popover and `Clear`), and each
  target's `Show usage`, `Send pings`, CLI path (`Detect` or `Choose…`), `Model`, `Prompt`,
  and `Weekly floor (%)`. Edits are validated on save by
  `app/Sources/PrimerCore/ConfigEditorModel.swift` and saved as atomic deltas via
  `--mode set-config`. When `poll_minutes` changes, it automatically runs
  `--mode apply-schedule` if the primer agent is on, or shows `Apply Schedule` if off. The
  **Setup & Scheduler** section adds an optional `Last run` timestamp, `Install / Reinstall`
  (with confirmation, passing `--enable`, `--poll-minutes`, and optional `--start` and
  `--last-run`), `Apply Schedule`, and `Uninstall Scheduler` (with confirmation, keeping
  state files). If `config.json` is missing or unreadable, a recovery box offers
  `Reset Settings` and `Retry`.

## Clearing a problem

`Acknowledge` on a row moves it into the folded `Acknowledged` group and out of the count and
the dot; `Undo` there brings it back, and `Acknowledge all` appears when there are two or more.
The target's `Pings` row in STATUS stays, without its warning color. Acknowledgments are kept
in the tray's own preferences, so they outlive a restart.

An acknowledged target stays quiet while the same trouble lasts, however many tries fail and
however old it gets. It returns when:

- it fails for another reason, such as a sign-out after failed pings;
- it gets worse, as when 12 failures in a row turn it from orange to red;
- it recovered and then failed again. The primer records when each run of failures began
  (`failing_since` in `state.json`), so this holds even if the tray never saw the recovery. A
  file from an older primer has no such time, and the last ping that got through stands in.

A target that is off, a primer that is off, a file that cannot be read, and a slow answer whose
hour is being counted anew after sleep say nothing either way, so they change no acknowledgment.

A file that cannot be read has a row of its own, with a button that clears it. When the button
cannot, the line under the row says why, until the file is read again, is bad in another way,
or another button is pressed.

- **`state.json`: `Move Aside`** runs the primer's `--mode set-state-aside`: the file is kept
  beside itself under a dated name, nothing is deleted, and the next check starts clean. The row
  has no `Acknowledge`, since the button loses nothing you set.
- **`config.json`: `Reset Settings`** first asks, naming what is lost: which targets ping and
  show usage, the start time, the interval, and the models, prompts, and weekly floors. Then it
  runs the primer's `--mode reset-config`, which keeps the bad file under a dated name and writes
  the defaults with every target off, so a reset never starts a ping. It waits its turn among
  the switches' and the settings window's own writes, and the primer does it under its tick
  lock. The row can also be acknowledged, and returns once the file was read and broke again. A
  primer that is on with no `config.json` at all has the same row, `config file missing`, and the
  same button. The tray refuses every config the primer does (`ConfigRules.swift`): both suites
  read the primer's `../usage_window_primer/tests/config_cases.json`.

Ping Now runs one tick (passing `--mode tick --report-skip --retry-usage`, so a manual ping
also retries a failed or timed-out Claude usage read immediately) and allows it 20 minutes,
longer than the slowest tick can take, so the
tray never stops one halfway. The primer still stops a single ping at 120 seconds and records it
as slow. Pressed while another tick is running, Ping Now does nothing, and the line under it
says `A check is already running. Try again when it finishes.` That line goes once the other
tick has ended: the tray looks at the primer's `tick.lock` when `state.json` changes, when the
menu opens, and once a minute. A Ping Now that failed keeps its line until the next press.

## Prerequisites

Python 3.12 or newer and macOS 14 or later. `build` and `install` need the Swift toolchain;
they copy the pre-rendered `icon/AppIcon.icns` by default, so Inkscape (named by `INKSCAPE`,
else found on `PATH`, else in its app bundle), `sips`, and `iconutil` are only needed when
`icon/AppIcon.icns` is absent or being regenerated from the SVGs. `build --sign` and
`install` also need `codesign`; a signing identity in `~/.config/swift_gate/signing.toml`
is recommended for a stable identity (and required with explicit `--signing-config`,
`--secure-timestamp`, or `--notarize-profile`), falling back to ad-hoc signing (`-`) with
a warning when absent.
`icon-write` and `icon-check` need none of these.

## The app icon

The tray's app icon is the primer mark read as a gauge on a "dawn" tile (an indigo to warm
orange gradient): a full gray circle as the track, the menu-bar glyph's own 300-degree white
arc over it, and the amber spark at the center. The arc starts at 12 o'clock and runs
clockwise, so the glyph's 60-degree gap at the upper left reads as the unfilled part of
the gauge. Its geometry restates `app/Sources/PrimerCore/PrimerMark.swift`, and a test
pins the two against each other.

`src/uwp_icon.py` draws it as SVG text: `icon/app-icon.svg` above 32 pixels, and the flat
`icon/app-icon-small.svg` (no hairline, no glow, a bigger mark) at 32 and below. Both are
committed beside the pre-rendered `icon/AppIcon.icns`; change the art in `uwp_icon`, run
`--mode icon-write`, and commit both SVG files, never editing them by hand. A suite test
fails while either is stale. `build` and `install` copy the pre-rendered `icon/AppIcon.icns`
into the bundle's resources through signed_app's `app_icon` by default, and the Info.plist's
`CFBundleIconFile` names it. Because `--mode icon-write` writes only the two SVGs and
`build` reuses an existing `icon/AppIcon.icns`, regenerate `icon/AppIcon.icns` after editing
the SVGs by calling `app_icon.build_icns(..., use_prebuilt=False)` (or by deleting
`icon/AppIcon.icns`, running `--mode build`, and copying the built bundle's `AppIcon.icns`
from its `Resources` folder back into `icon/AppIcon.icns`), then commit the updated `.icns` file.

That bundle icon is the app's only icon: the Swift app draws only its menu-bar template
glyph and never sets a runtime Dock icon over it, so
Finder, Login Items, and the Dock all show the same art.

## Native notifications

`Usage Window Primer.app` registers the `usage-window-primer://` URL scheme and owns macOS
notification delivery via `UNUserNotificationCenter` (listed under **Usage Window Primer** in
System Settings > Notifications). On startup, activation, and menu open, it atomically syncs
its authorization state to `app-notifications.json` in `state_dir`. When the background
primer agent hands off an alert, it writes `alert-notice.json` beside `state.json` and opens
`usage-window-primer://alert`; clicking a posted banner opens the status window.

## Layout and settings

`layout.json` holds the kit's ten base keys plus `app_dir` (`Applications`) and two
declared extras:

- `primer_label` (`local.usage-window-primer`): validated as a single path-part name.
- `state_dir` (`.usage_window_primer`): validated as a home-relative path.

`install` writes the layout's `settings_file` (format 1, mode 0600, atomically) inside
the user's Application Support folder for `usage-window-primer-menubar`:

| Key | Value |
| --- | --- |
| `format` | `1` |
| `python` | the interpreter that ran `install`, as launched |
| `menubar` | `menubar.py`, resolved |
| `primer_script` | sibling `usage_window_primer/usage_window_primer.py` |
| `state_dir` | `<home>/.usage_window_primer` |
| `status_html` | `<state_dir>/status.html` |
| `log_file` | `<state_dir>/usage_window_primer.log` |
| `primer_label` | `local.usage-window-primer` |

## Files

| Path | Holds |
| --- | --- |
| `menubar.py` | CLI entry point |
| `layout.json` | tray names, version, and home-relative paths |
| `icon/` | the app icon's two committed SVG drawings (written by `--mode icon-write`) and the pre-rendered `AppIcon.icns` |
| `src/` | `uwp_libs`, `uwp_layout`, `uwp_icon`, `uwp_bundle`, `uwp_install`, `uwp_switch`, `uwp_status`, `uwp_cli` |
| `app/` | SwiftPM package (`app/Package.swift`, `app/Sources/PrimerCore`, `app/Sources/PrimerLive`, `app/Sources/usage-window-primer-menubar`, `app/Tests/PrimerCoreTests`, `app/Tests/PrimerLiveSmokeTests`) |
| `tests/`, `test_menubar.py` | unit suites on the kit's fake host and aggregator |
| `samples/` | sample `layout.json`, `state.json`, `config.json`, and `README.md` |
