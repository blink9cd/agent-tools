# desktop_notify.py

Show one desktop notification on macOS or Windows, with the title and body never spliced
into script text. An importable library with a small CLI for printing each platform's argv
or showing one notification by hand.

## Why it exists

Several tools, the usage window primer among them, each carried their own macOS notifier:
the same three-line `osascript` script with the text passed as argv items, and none could
notify on Windows. This module is that notifier written once, with a Windows backend
beside it, so each caller hands it a title, a body, a runner, and an environment, and
reads back one `NotifyResult`.

## Public surface

| Name | What it is |
| --- | --- |
| `NotifyResult` | `SHOWN`, `FAILED`, `UNSUPPORTED` or `SKIPPED` |
| `RunCmd` | the runner seam: `(argv, timeout_s, env) -> exit code` |
| `NOTIFY_TIMEOUT_S` | the default bound on one notifier process |
| `TITLE_LIMIT`, `BODY_LIMIT`, `ELLIPSIS` | how many characters each text keeps, and what marks a cut |
| `safe_text(text, limit)` | hidden characters escaped, then cut to `limit` ending in the ellipsis; `ValueError` below 1 |
| `allowlisted_darwin_env(environ)` | minimal allowlisted macOS child environment |
| `system_root(environ)` | the caller's `SYSTEMROOT` (read in any case) when it is an absolute local drive path, else `C:\Windows` |
| `powershell_path(environ)` | `System32\WindowsPowerShell\v1.0\powershell.exe` under `system_root(environ)` |
| `TOAST_SCRIPT` | the constant PowerShell toast script |
| `DEFAULT_APP_ID` | the fallback AppUserModelID a toast is shown under when `app_id` is omitted |
| `MAX_APP_ID_LENGTH` | maximum allowed length of an AppUserModelID (128 characters) |
| `validate_app_id(app_id)` | returns `app_id` when valid; raises `ValueError` on empty, overlong, leading/trailing whitespace, or hidden characters |
| `notify_argv(title, body, platform=, environ=, app_id=)` | the argv and environment for `platform`, or None when unsupported |
| `notify(title, body, platform=, run=, environ=, timeout_s=, app_id=)` | build, run once, and answer; never raises for a failed run |
| `alert_url(scheme)` | validate `scheme` and return `<scheme>://alert` (re-exported from `app_handoff.py`) |
| `app_notifications_allowed(state)` | True iff `<state>/app-notifications.json` is a regular JSON object with `"allowed": true` |
| `handoff(state, scheme, title, message, run=, environ=, timeout_s=)` | macOS `.app` handoff: check permission, write `alert-notice.json`, run `/usr/bin/open -g <scheme>://alert`, never fall back to `osascript` |
| `notify_app(title, body, state=, scheme=, platform=, run=, environ=, app_id=)` | `handoff` on darwin, `notify` on win32, `UNSUPPORTED` elsewhere |
| `real_run(argv, timeout, env)` | the real host seam: `bounded_run.run_bounded` with `hide_window=True` |
| `main(argv, run=, environ=)` | the CLI |

## How each platform shows it

Both texts pass through `safe_text` first. It escapes control and format characters, lone
surrogates, and line or paragraph separators: a NUL or a lone surrogate would stop the
process from starting at all, and the rest can hide or reflow text.

**darwin** runs `/usr/bin/osascript` with an `on run argv` script, then `--`, then the
title and body as argv items. The text is never script source, so a quote, a backslash or
a leading dash cannot change what runs; without `--`, osascript would read a title starting
with `-` as one of its own options.

**win32** runs Windows PowerShell 5.1 from `%SYSTEMROOT%` as
`powershell.exe -NoProfile -NonInteractive -EncodedCommand <TOAST_SCRIPT>`, the script
base64-encoded from UTF-16LE. Windows PowerShell 5.1 is used because it still projects the
WinRT toast API, which PowerShell 7 does not, and it ships on every supported Windows. The
script is a constant: the title, body and app ID travel only as the `DESKTOP_NOTIFY_TITLE`,
`DESKTOP_NOTIFY_BODY` and `DESKTOP_NOTIFY_APP_ID` environment variables, added to an
allowlisted copy of the caller's environment (`_WIN32_ENV_ALLOWLIST`). The script builds a
`ToastText02` template and puts each text in
with `CreateTextNode`, so the XML DOM escapes any markup (a `<b>` shows literally), then
shows it through `ToastNotificationManager.CreateToastNotifier`. Any error inside the
script exits 1.

The child's environment also always holds a usable `SYSTEMROOT`. Windows PowerShell started
without one dies at startup ("Loading managed Windows PowerShell failed with error
8009001d"), and a caller that hands over an allowlisted child environment may leave it out.
A local caller value is kept under its own name; a missing, relative or UNC one is replaced
by `SYSTEMROOT=C:\Windows`, the same root `powershell_path` falls back to.

**Every other platform** answers `UNSUPPORTED`, and the runner is never called.

A nonzero exit, a `subprocess.TimeoutExpired` or an `OSError` from the runner is `FAILED`,
never raised: a machine that cannot show a notification must not break the run that wanted
to.

## macOS app handoff (`app_handoff.py`)

Background agents that ship a companion macOS `.app` bundle should call `notify_app`
(re-exported from `desktop_notify`) rather than `notify`.

On **darwin**, `notify_app` delegates to `handoff`, which reads
`<state>/app-notifications.json` via `atomic_write.read_bytes_nofollow` (bounded to 1024
bytes). When notifications are denied, ungranted, or the file is missing or malformed,
`handoff` returns `NotifyResult.SKIPPED` without writing a notice or launching any
process — it never falls back to `/usr/bin/osascript`. When `"allowed": true`, it
sanitizes the title and message with `safe_text`, writes `<state>/alert-notice.json`
atomically at mode `0o600` (`{"id": <uuid4-hex>, "title": ..., "message": ...}`), and
launches `/usr/bin/open -g <scheme>://alert` under `allowlisted_darwin_env(environ)`.

On **win32**, `notify_app` delegates to `notify` with `app_id` forwarded. On every other
platform it returns `NotifyResult.UNSUPPORTED`. Both `scheme` (via `alert_url`) and any
non-`None` `app_id` are validated on every platform so typos fail everywhere.

## Toast attribution

An unpackaged script has no AppUserModelID of its own, and Windows drops a toast under an
unregistered ID without an error. By default (`app_id=None`), every toast borrows the ID
Windows registers for Windows PowerShell itself (`DEFAULT_APP_ID`), so it reads
"Windows PowerShell" in the banner and in the notification center. Callers that register a
Start-menu shortcut with their own AppUserModelID can pass `app_id` (or `--app-id` on the
CLI) to display their own app name instead. Non-`win32` platforms still validate a
non-`None` `app_id` via `validate_app_id` so caller typos fail on macOS and Linux tests,
while ignoring it in the generated command.

## CLI

The `--help` output, from a macOS host (the `--platform` default is the running host's
`sys.platform`):

```text
usage: desktop_notify.py [-h] --title TITLE --body BODY [--platform PLATFORM]
                         [--app-id APP_ID] [--print-argv]

Show one desktop notification, or print the argv that would show it.

options:
  -h, --help           show this help message and exit
  --title TITLE        the notification's title
  --body BODY          the notification's body
  --platform PLATFORM  the platform to build for, as sys.platform names it
                       (default: darwin)
  --app-id APP_ID      Windows AppUserModelID for toast attribution; uses
                       DEFAULT_APP_ID when omitted (default: None)
  --print-argv         print the argv and the variables it adds as JSON,
                       running nothing (default: False)

Prerequisites: macOS with /usr/bin/osascript, or Windows with Windows
PowerShell 5.1. Other platforms exit 1 as unsupported. Exit codes: 0 shown or
printed, 1 failed or unsupported, 2 usage error.
```

`--print-argv` prints the argv and the environment variables it adds as JSON and runs
nothing. Without it the tool shows the notification and prints `shown`, `failed` or
`unsupported`. Exit codes: 0 shown or printed, 1 failed or unsupported, 2 a usage error.
`--help` lists each option's default.

## Importing it

A sibling tool puts this folder on `sys.path` from its own location, the way the other
sibling libraries are imported, then calls
`notify(title, body, platform=sys.platform, run=real_run, environ=os.environ)`. A test
passes a fake `run` instead.

## Verification

`samples/` holds one title and body and the argv each platform builds from it, with the
command that regenerates and diffs them. What no fake can prove, a toast actually appearing
with markup shown literally from an interactive shell and from a scheduled task, is a live
smoke step on Windows.

**Verified on** Windows 11 Pro (English), Python 3.14, 2026-12-23: a toast titled `<b>&"` appeared with that
title shown literally, once sent directly and once from an `InteractiveToken` scheduled task
under `pythonw.exe`; the owner confirmed both by eye. Both used the default sender; a
caller's own `app_id` is not verified yet.
