# Hand-verification sample for `remote_session_reviver.py`

Run from the project root directory (the folder holding `remote_session_reviver/`). Create a
fresh scratch directory and preview installing the sample `SKILL.md` without touching
`~/.claude`:

```bash
dir=$(mktemp -d /tmp/remote-session-reviver-sample.XXXXXX)
python remote_session_reviver/remote_session_reviver.py \
  --mode install-skill \
  --source remote_session_reviver/samples/SKILL.md \
  --target-dir "${dir:?}"
```

Add `--apply` to perform the atomic install, then verify with `--mode check-skill`:

```bash
python remote_session_reviver/remote_session_reviver.py \
  --mode install-skill --apply \
  --source remote_session_reviver/samples/SKILL.md \
  --target-dir "${dir:?}"
python remote_session_reviver/remote_session_reviver.py \
  --mode check-skill \
  --source remote_session_reviver/samples/SKILL.md \
  --target-dir "${dir:?}"
```

Remove `"$dir"` when finished.
