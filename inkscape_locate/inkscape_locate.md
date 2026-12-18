# `inkscape_locate`: find the Inkscape command

Shared library owning the one lookup that resolves the Inkscape command. It has no CLI.
signed_app's `app_icon` ([`signed_app.md`](../signed_app/signed_app.md)) imports it to
render an app's icon.

## Why it exists

`app_icon` finds Inkscape here, and the `INKSCAPE` variable steers the lookup. It uses
the standard library only. The library is shared with other projects, which is why it
takes a caller's own `override` and knows the Windows install folder: this tree's one
caller passes no override and runs on macOS only.

## The lookup

`discover_inkscape(override)` returns the first of:

1. `override`, the caller's own setting (a command-line option, say), when it is not
   empty;
2. the `INKSCAPE` environment variable, when set and not empty;
3. `inkscape` on `PATH`, as `shutil.which` finds it;
4. the standard macOS app bundle's command,
   `/Applications/Inkscape.app/Contents/MacOS/inkscape`, when it is a file. The Homebrew
   cask and the official disk image both install Inkscape there, and neither puts it on
   `PATH`;
5. `%ProgramFiles%\Inkscape\bin\inkscape.exe`, when `ProgramFiles` is set and that file
   exists;
6. the bare name `inkscape`.

It never raises. An unresolved lookup returns the bare name, so the caller's own probe
(its first run of Inkscape) stays the one place that decides Inkscape cannot run.
Neither fallback is a machine-specific path: one is the target system's standard install
location, and the other derives from `%ProgramFiles%`.

## Importing it

Each importer puts this folder on `sys.path` from its own location, as it does for the
other shared libraries: it is a folder of this name at the project root, beside them. A
unit that imports it across folders names this folder on the `mypy_path` its gate reads.

## Tests

`test_inkscape_locate.py` covers every step of the lookup without touching the host. It
replaces the environment for each test, patches `shutil.which`, and points the macOS
bundle path at a path that exists nowhere, except in the one test that builds it under a
temporary folder. From the repository root:

```bash
python inkscape_locate/test_inkscape_locate.py
```
