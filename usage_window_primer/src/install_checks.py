"""The install-time checks of what later ticks use: prompt, model, CLIs, a last run, floor.

The scheduler runs every tick later, from another working directory and with no one
watching, so a problem either would cause is cheapest to report at install. Each check
raises ValueError with the reason, the error family install already reports as a usage
error. For a CLI, three problems are caught besides one missing from PATH: a file that
cannot be read at all, a Microsoft Store app execution alias, and on Windows a batch
shim. The alias is a 0-byte placeholder under a ``WindowsApps`` folder that only an
interactive shell can resolve, so every scheduled ping through it would fail; a shim runs
through cmd.exe, where the ping's argument quoting does not hold.
"""

from __future__ import annotations

import os
import shutil
import stat
import sys
from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import Path, PureWindowsPath

from state_store import has_unsafe_character

CLAUDE_EXECUTABLE = "claude"
# The fewest whitespace-separated words a prompt may hold: one word can name a subcommand.
_MIN_PROMPT_WORDS = 2
# The file types Windows runs through cmd.exe, compared case-insensitively.
_BATCH_SUFFIXES = frozenset({".cmd", ".bat"})
# The folder Windows keeps app execution aliases in, compared case-insensitively because
# Windows paths are.
_STORE_ALIAS_FOLDER = "windowsapps"
_ALIAS_SIZE = 0


def _refuse_unsafe_text(option: str, text: str) -> None:
    """Raise ValueError when *text* holds what config.json refuses at every tick."""
    if has_unsafe_character(text):
        raise ValueError(
            f"{option} holds a control character or an undecodable byte, which "
            "config.json cannot carry: every tick would refuse the recorded settings"
        )


def validate_prompt(prompt: str) -> None:
    """Raise ValueError when *prompt* cannot be sent as the ping."""
    if not prompt.strip():
        raise ValueError("--prompt must not be empty or only whitespace")
    if prompt.startswith("-"):
        raise ValueError(
            "--prompt must not start with '-': claude would read it as an option"
        )
    _refuse_unsafe_text("--prompt", prompt)
    # No subcommand name is two words, so a prompt of two or more is always sent as
    # text. Whitespace around one word does not count: "doctor " is still one.
    if len(prompt.split()) < _MIN_PROMPT_WORDS:
        raise ValueError(
            "--prompt must hold at least two words: a single word can name a claude "
            "subcommand, which claude would run instead of sending the prompt"
        )


def validate_model(model: str) -> None:
    """Raise ValueError when *model* is empty, option-like, or unsafe for config.json."""
    if not model.strip():
        raise ValueError("--model must not be empty or only whitespace")
    if model.startswith("-"):
        raise ValueError(
            "--model must not start with '-': the CLI would read it as an option"
        )
    _refuse_unsafe_text("--model", model)


def validate_last_run(last_run: datetime | None, now: datetime) -> None:
    """Raise ValueError when *last_run* lies after *now*.

    A ping cannot have happened in the future, and recording one would hold every tick
    back until five hours after a moment that has not yet come.
    """
    if last_run is not None and last_run > now:
        raise ValueError(
            f"--last-run {last_run.isoformat()} is in the future; give the moment a "
            "ping was actually sent"
        )


def validate_weekly_floor(value: float) -> float:
    """Validate a weekly-guard floor fraction in ``[0.0, 1.0)``; reject NaN/inf/bool."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"--weekly-floor must be a number, got {value!r}")
    # Compared before converting: float() raises on an integer too large for it, and NaN
    # fails every comparison.
    if not 0.0 <= value < 1.0:
        raise ValueError(
            f"--weekly-floor must be a finite number in [0.0, 1.0), got {value!r}"
        )
    return float(value)


def store_alias_problem(
    path: str, size: int, *, executable: str = CLAUDE_EXECUTABLE
) -> str | None:
    """Why *path* is an unlaunchable 0-byte Store alias, or None.

    *size* is the file's size in bytes. `PureWindowsPath` splits on both separators, so
    a forward-slash spelling matches too; only a containing folder counts, never the file
    name itself.
    """
    folders = PureWindowsPath(path).parts[:-1]
    if size != _ALIAS_SIZE or not any(
        part.casefold() == _STORE_ALIAS_FOLDER for part in folders
    ):
        return None
    return (
        f"{path} is a 0-byte Microsoft Store app alias, which a scheduled task cannot "
        f"launch; choose the real {executable} executable in Primer Settings "
        "(Choose…) or put its folder first on PATH and choose Install"
    )


def batch_shim_problem(
    path: str, platform: str, *, executable: str = CLAUDE_EXECUTABLE
) -> str | None:
    """Why *path* is a batch shim no ping can be run through safely on win32, or None.

    Windows starts a ``.cmd`` or ``.bat`` file through cmd.exe, which parses the command
    line by its own rules: the `subprocess.list2cmdline` quoting that protects the prompt
    and the other arguments for a real executable does not protect them there.
    """
    suffix = PureWindowsPath(path).suffix.casefold()
    if platform != "win32" or suffix not in _BATCH_SUFFIXES:
        return None
    return (
        f"{path} is a batch shim, which runs through cmd.exe and leaves the ping's "
        f"arguments unprotected; choose {executable}.exe in Primer Settings "
        "(Choose…) or put its folder first on PATH and choose Install"
    )


def _cli_binary_problem_with_cause(
    path: str,
    *,
    executable: str,
    platform: str,
    check_execute: bool = True,
) -> tuple[str, OSError | None] | None:
    """Return ``(reason, cause)`` when *path* is not a usable CLI executable, else None."""
    if not Path(path).is_absolute():
        return f"{path} must be an absolute path", None
    try:
        info = Path(path).stat()
    except OSError as exc:
        return f"cannot be read: {exc}", exc
    if not stat.S_ISREG(info.st_mode):
        return f"{path} is not a regular file", None
    problem = store_alias_problem(
        path, info.st_size, executable=executable
    ) or batch_shim_problem(path, platform, executable=executable)
    if problem is not None:
        return problem, None
    if check_execute and platform != "win32" and not os.access(path, os.X_OK):
        return f"{path} is not executable", None
    return None


def cli_binary_problem(
    path: str,
    *,
    executable: str,
    platform: str,
    check_execute: bool = True,
) -> str | None:
    """Return why *path* is not a usable CLI executable, or None when valid."""
    found = _cli_binary_problem_with_cause(
        path, executable=executable, platform=platform, check_execute=check_execute
    )
    return found[0] if found is not None else None


def locate_cli(
    name: str,
    env: Mapping[str, str] | None = None,
    *,
    which: Callable[[str], str | None] | None = None,
    platform: str = sys.platform,
) -> Path:
    """The absolute path of CLI *name*; ValueError saying why there is none."""
    if which is not None:
        found = which(name)
    else:
        search_path = env.get("PATH", "") if env is not None else None
        found = shutil.which(name, path=search_path)
    if found is None:
        raise ValueError(
            f"{name} is not on PATH; choose it in Primer Settings (Choose…) or "
            "choose Install with its folder on PATH"
        )
    # Absolute, because a relative PATH entry makes `which` answer relative and the
    # scheduler runs the tick from another working directory. Not resolve(): the launcher
    # is typically a symlink into a versioned directory that auto-update replaces, so a
    # resolved target would stop existing after the next update.
    path = os.path.abspath(found)
    issue = _cli_binary_problem_with_cause(
        path, executable=name, platform=platform, check_execute=False
    )
    if issue is not None:
        problem, cause = issue
        raise ValueError(f"the {name} CLI: {problem}") from cause
    return Path(path)


def locate_claude(
    which: Callable[[str], str | None] | None = None,
    *,
    platform: str = sys.platform,
    env: Mapping[str, str] | None = None,
) -> str:
    """The absolute path of the claude CLI; ValueError saying why not."""
    return str(locate_cli(CLAUDE_EXECUTABLE, env=env, which=which, platform=platform))
