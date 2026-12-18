# usage_window_primer tray

The macOS menu-bar tray for `usage_window_primer`: shows per-target 5-hour
usage windows (Claude CLI, Antigravity Gemini 5h, and Antigravity 3P 5h), remaining 5-hour
and weekly quota percentages, schedule, and aggregate health, with actions to open the
status window, open the log, trigger a ping now, and toggle the primer agent, individual
targets, or Start at login.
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

An option given with a mode it does not belong to prints one `ERROR:` line and exits 2.

| Mode | Does | Exit |
| --- | --- | --- |
| `version` | Prints `layout.json`'s version. | 0 |
| `build` | Compiles the SwiftPM app package and assembles `Usage Window Primer.app` in `--out-dir` with the hardened runtime and the app icon (`AppIcon.icns`, copied from `icon/AppIcon.icns` by default, or rendered from the SVGs in `icon/` when absent); signs and verifies unless `--no-sign` is passed. | 0, 1, or 2 |
| `install` | Refuses a linked git worktree, a non-absolute interpreter path, a checkout missing `usage_window_primer/usage_window_primer.py`, a missing signing config, or a symlink at the settings path before any write; then builds, signs, swaps in, writes `settings.json` (mode 0600, atomically), and loads the agent. | 0, 1, or 2 |
| `uninstall` | Unloads the tray's LaunchAgent and removes its plist; keeps the app bundle and settings. | 0, 1, or 2 |
| `status` | Checks the tray's switch, LaunchAgent, signed bundle, legacy copy, and `settings.json` (including that `primer_script` exists). | 0, 1, or 2 |
| `enable`, `disable` | Switches the tray's own LaunchAgent on or off (Start at login). | 0 or 2 |
| `switch` | Switches strictly `local.usage-window-primer` on or off in launchd's override table and reads it back. | 0 or 2 |
| `icon-write` | Rewrites the app icon's two committed drawings in `icon/`, atomically, from `src/uwp_icon.py`. | 0 or 1 |
| `icon-check` | Prints a `STALE:` line for each drawing in `icon/` that is missing or differs from what `uwp_icon` draws now, then the count. | 0 current, 1 stale |

`switch`, `enable`, and `disable` are invoked by the Swift app, which displays the first
line of stdout: `usage-window-primer: switched on|off [local.usage-window-primer]` (exit
0) or `usage-window-primer: could not switch on|off: <reason>` (exit 2). `switch` refuses
any label other than `layout.json`'s `primer_label` (`local.usage-window-primer`) before
touching launchd.

## Prerequisites

Python 3.12 or newer and macOS 14 or later. `build` and `install` need the Swift toolchain;
they copy the pre-rendered `icon/AppIcon.icns` by default, so Inkscape (named by `INKSCAPE`,
else found on `PATH`, else in its app bundle), `sips`, and `iconutil` are only needed when
`icon/AppIcon.icns` is absent or being regenerated from the SVGs. `build --sign` and
`install` also need `codesign` and a signing identity in `~/.config/swift_gate/signing.toml`.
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
| `tests/`, `test_menubar.py` | unit suites on the kit's fake host and aggregator |
| `samples/` | sample `layout.json`, `state.json`, `config.json`, and `README.md` |
