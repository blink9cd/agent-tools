# usage_window_primer_menubar samples

Sample inputs for hand-checking `usage_window_primer_menubar` without touching the real
home directory or launchd:

- `layout.json`: a copy of the tray's layout contract (base keys, `app_dir`, `primer_label`,
  and `state_dir`).
- `state.json`: a `usage_window_primer` state file with healthy pings, an open five-hour
  window, and one of each usage read: signed out (Claude), good (Gemini), and timed out with
  earlier limits kept (Antigravity Claude). Every number is invented.
- `config.json`: the matching `usage_window_primer` configuration file. All three targets show
  usage; Antigravity Claude is sent no pings.

## Hand check

From the repository root, print the layout version and inspect the derived paths:

```bash
python usage_window_primer_menubar/menubar.py --mode version
python -c "import pathlib, sys; sys.path.insert(0, 'usage_window_primer_menubar/src'); \
import uwp_libs; uwp_libs.install(); import uwp_layout; \
layout = uwp_layout.load_layout(pathlib.Path('usage_window_primer_menubar/samples/layout.json')); \
print(layout.paths(pathlib.Path.home()).settings_file.name)"
```

The first command prints `0.1.0`; the second prints `settings.json` (derived inside the
user's Application Support directory for `usage-window-primer-menubar`).
`usage_window_primer_menubar/tests/test_uwp_samples.py` verifies all three sample files against the contract on every
test run.
