# `desktop_notify` sample: one title and body, and the argv each platform builds

The pair is a title of `Example tool` and a body of
`Build <b>&"done"</b>: 3 checks passed`. The body holds markup and quotes on purpose: on
darwin it travels as one argv item after `--`, and on win32 it appears only in the
`DESKTOP_NOTIFY_BODY` variable, never in the argv or the encoded script.

- `darwin.json`: the `osascript` argv, and no added variables.
- `win32.json`: the `powershell.exe` argv with the encoded constant toast script, the
  three variables the script reads, and the fallback `SYSTEMROOT` PowerShell needs to start.

`--print-argv` runs nothing, so these commands work on any host. `SYSTEMROOT` is unset so
the win32 sample shows the fallback `C:\Windows` root, in the argv and the added variables,
on every machine. Activate your
virtual environment first so `python` is on `PATH`, then run from the tool's own folder,
the one holding `desktop_notify.py` and this `samples/` folder:

```bash
title='Example tool'
body='Build <b>&"done"</b>: 3 checks passed'
for platform in darwin win32; do
  env -u SYSTEMROOT python desktop_notify.py --title "$title" --body "$body" \
    --platform "$platform" --print-argv | diff "samples/$platform.json" - \
    && echo "$platform matches the sample"
done
```

Expected: `darwin matches the sample` and `win32 matches the sample`. To decode the
script the win32 argv carries:

```bash
python -c 'import base64, json, sys; argv = json.load(sys.stdin)["argv"]; print(base64.b64decode(argv[-1]).decode("utf-16-le"))' < samples/win32.json
```

To override the Windows AppUserModelID (for a tool with its own registered Start-menu
shortcut), pass `--app-id`:

```bash
env -u SYSTEMROOT python desktop_notify.py --title 'Example tool' --body 'Ready' \
  --platform win32 --app-id 'local.example.app' --print-argv
```

To show the notification for real, drop `--print-argv` (and `--platform`, which defaults
to the running host): the tool prints `shown`, `failed` or `unsupported`.
