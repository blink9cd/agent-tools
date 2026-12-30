"""The agent's program through the Toolkit Launcher: the locator, the choice, the install.

Three branches: a launcher present and healthy
installs the launcher form; present but not healthy refuses with exit 2 before any plist
is written; absent (no client in the tree, or not macOS) installs the direct form, as
before. The tray's `AssociatedBundleIdentifiers` key is written in both forms.

The choice is tested against a stand-in client, so every case runs in a tree without the
launcher too; two cases repeat it against this tree's real client, skipped where there is
none. Every `locate` is a scripted fake: no case reaches the real launcher, the real
the launcher's ``locate`` command, launchctl, or the real home.
"""

from __future__ import annotations

import dataclasses
import json
import plistlib
import sys
import tempfile
import unittest
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import cast
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import make_seams  # noqa: E402 - import follows the sys.path bootstrap above
from _fakes import RunResult, ScriptedRunner  # noqa: E402 - same bootstrap
import uwp_launcher  # noqa: E402 - same bootstrap
from launch_agent import (  # noqa: E402 - same bootstrap
    ID_COMMAND,
    LAUNCHCTL,
    LAUNCHD_LABEL,
    LaunchdBackend,
    launcher_program,
    live_launcher_program,
)
from scheduler import (  # noqa: E402 - same bootstrap
    InstallRefused,
    InstallRequest,
    LauncherProgram,
    live_launcher,
    select_backend,
)
from usage_window_primer import EXIT_OK, EXIT_USAGE, main  # noqa: E402 - same bootstrap

#: The client's module name, as the locator imports it.
CLIENT_MODULE = "launcher_client"
#: An obvious fake launcher executable, as a healthy `locate` prints it.
FIXTURE_LAUNCHER = "/opt/fixture-launcher/Toolkit Launcher.app/Contents/MacOS/launcher"
#: A stand-in virtual environment, whose bin/python the launcher form names.
PREFIX = "/opt/fake/venv"
BASE_PREFIX = "/opt/fake/base"
#: The interpreter install is given: a spelling other than the venv's bin/python.
PYTHON = "/opt/fake/venv/bin/python3"
SCRIPT = "/opt/fake/checkout/usage_window_primer.py"
TICK_ARGS = ("--mode", "tick", "--state-dir", "/opt/fake/state")
#: The reason an unhealthy `locate` gives.
UNHEALTHY_WHY = "the launcher is not installed"
#: The tray bundle id the layout names.
TRAY_ID = "local.example.menubar"
#: What a refusal reads as, as the client words it.
REFUSAL = (
    "Toolkit Launcher is present but not healthy (locate exited 1: "
    f"{UNHEALTHY_WHY}); run utilities/stable_launcher/stable_launcher.py install"
)
_OK: RunResult = (0, "", "")
_NOT_FOUND: RunResult = (113, "", "Could not find service")


def _launcher_form(script: str = SCRIPT, args: Sequence[str] = TICK_ARGS) -> list[str]:
    """The launcher form the stand-in client builds."""
    python = f"{PREFIX}/bin/python"
    return [FIXTURE_LAUNCHER, "--python", python, "--script", script, "--", *args]


def _answers() -> dict[tuple[str, str], list[RunResult]]:
    """launchctl's answers for a fresh install that loads."""
    return {
        (ID_COMMAND, "-u"): [(0, "501\n", "")],
        (LAUNCHCTL, "bootout"): [_OK],
        (LAUNCHCTL, "enable"): [_OK],
        (LAUNCHCTL, "bootstrap"): [_OK],
        (LAUNCHCTL, "print"): [_NOT_FOUND, _OK],
    }


class _StandInRefused(Exception):
    """The stand-in client's refusal."""


def stand_in_client(*, refuse: bool = False, absent: bool = False) -> SimpleNamespace:
    """A client with the real one's three names, recording each `launcher_program` call."""
    calls: list[tuple[str, list[str], dict[str, object]]] = []

    def program(
        script: str, script_args: Sequence[str], **kwargs: object
    ) -> list[str] | None:
        calls.append((script, list(script_args), kwargs))
        if refuse:
            raise _StandInRefused(REFUSAL)
        return None if absent else _launcher_form(script, script_args)

    def venv_python(executable: str, prefix: str, base_prefix: str) -> str:
        return executable if prefix == base_prefix else f"{prefix}/bin/python"

    return SimpleNamespace(
        launcher_program=program,
        venv_python=venv_python,
        LauncherRefused=_StandInRefused,
        calls=calls,
    )


def choose(client: object | None, *, platform: str = "darwin") -> list[str] | None:
    """`launcher_program` for the tick, with the stand-in environment."""
    return launcher_program(
        PYTHON,
        SCRIPT,
        TICK_ARGS,
        client=cast(ModuleType, client),  # a stand-in with the client's three names
        locate=FakeLocate(),
        platform=platform,
        prefix=PREFIX,
        base_prefix=BASE_PREFIX,
    )


class FakeLocate:
    """A scripted `locate`: healthy prints the launcher, unhealthy names a reason."""

    def __init__(self, *, healthy: bool = True) -> None:
        self.healthy = healthy
        self.calls: list[list[str]] = []

    def __call__(self, argv: Sequence[str], _timeout: float) -> tuple[int, str, str]:
        """Answer one `locate` call."""
        self.calls.append(list(argv))
        if self.healthy:
            return 0, FIXTURE_LAUNCHER + "\n", ""
        return 1, "", f"ERROR: {UNHEALTHY_WHY}\n"


class ChoiceTest(unittest.TestCase):
    """`launcher_program`: its three answers, over a stand-in client."""

    def test_a_healthy_launcher_gives_the_launcher_form(self) -> None:
        client = stand_in_client()
        self.assertEqual(choose(client), _launcher_form())
        script, args, kwargs = client.calls[0]
        self.assertEqual((script, args), (SCRIPT, list(TICK_ARGS)))
        self.assertEqual(kwargs["python"], f"{PREFIX}/bin/python")
        self.assertEqual(kwargs["platform"], "darwin")
        self.assertIsInstance(kwargs["run"], FakeLocate)

    def test_no_locate_named_leaves_the_client_its_own(self) -> None:
        client = stand_in_client()
        launcher_program(
            PYTHON,
            SCRIPT,
            TICK_ARGS,
            client=cast(ModuleType, client),  # a stand-in with the client's three names
            platform="darwin",
            prefix=PREFIX,
            base_prefix=BASE_PREFIX,
        )
        self.assertNotIn("run", client.calls[0][2])

    def test_a_client_that_finds_no_launcher_gives_none(self) -> None:
        self.assertIsNone(choose(stand_in_client(absent=True)))

    def test_no_client_gives_none(self) -> None:
        self.assertIsNone(choose(None))

    def test_off_macos_the_client_is_never_asked(self) -> None:
        client = stand_in_client()
        self.assertIsNone(choose(client, platform="linux"))
        self.assertEqual(client.calls, [])

    def test_a_refusal_is_install_refused_in_the_client_s_words(self) -> None:
        with self.assertRaises(InstallRefused) as caught:
            choose(stand_in_client(refuse=True))
        self.assertEqual(str(caught.exception), REFUSAL)


class BackendTest(unittest.TestCase):
    """`LaunchdBackend.install` writes whichever form the launcher seam answers."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name)
        self.plist = self.home / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"
        self.layout = self.home / "layout.json"
        self.layout.write_text(
            json.dumps({"bundle_id": TRAY_ID}), encoding="utf-8", newline="\n"
        )
        self.asked: list[tuple[str, str, list[str]]] = []

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _install(
        self, answer: list[str] | None | Exception
    ) -> tuple[dict[str, object], ScriptedRunner]:
        def launcher(python: str, script: str, args: Sequence[str]) -> list[str] | None:
            self.asked.append((python, script, list(args)))
            if isinstance(answer, Exception):
                raise answer
            return answer

        runner = ScriptedRunner(_answers())
        backend = LaunchdBackend(
            runner,
            self.home,
            tray_layout=self.layout,
            launcher=launcher,
            sleep=lambda _s: None,
        )
        backend.install(InstallRequest(PYTHON, SCRIPT, Path("/opt/fake/state"), 5))
        job: dict[str, object] = plistlib.loads(self.plist.read_bytes())
        return job, runner

    def test_the_launcher_form_keeps_the_tray_key(self) -> None:
        job, _runner = self._install(_launcher_form())
        self.assertEqual(job["ProgramArguments"], _launcher_form())
        self.assertEqual(job["AssociatedBundleIdentifiers"], [TRAY_ID])
        expected_args = ["--mode", "tick", "--state-dir", str(Path("/opt/fake/state"))]
        self.assertEqual(self.asked, [(PYTHON, SCRIPT, expected_args)])

    def test_no_launcher_found_writes_the_direct_form_and_the_key(self) -> None:
        job, _runner = self._install(None)
        expected = [
            str(Path(PYTHON)),
            str(Path(SCRIPT)),
            "--mode",
            "tick",
            "--state-dir",
            str(Path("/opt/fake/state")),
        ]
        self.assertEqual(job["ProgramArguments"], expected)
        self.assertEqual(job["AssociatedBundleIdentifiers"], [TRAY_ID])

    def test_a_refusal_writes_nothing_and_runs_nothing(self) -> None:
        runner = ScriptedRunner(_answers())
        backend = LaunchdBackend(
            runner,
            self.home,
            launcher=mock.Mock(side_effect=InstallRefused(REFUSAL)),
        )
        request = InstallRequest(PYTHON, SCRIPT, Path("/opt/fake/state"), 5)
        with self.assertRaises(InstallRefused):
            backend.install(request)
        self.assertFalse(self.plist.exists())
        self.assertEqual(runner.calls, [])

    def test_select_backend_hands_launchd_the_launcher(self) -> None:
        seam = mock.Mock(return_value=None)
        backend = select_backend(
            "darwin", run=ScriptedRunner({}), home=self.home, environ={}, launcher=seam
        )
        assert isinstance(backend, LaunchdBackend)
        self.assertIs(backend.launcher, seam)

    def test_the_live_launcher_is_launch_agent_s(self) -> None:
        self.assertIs(live_launcher(), live_launcher_program)


@contextmanager
def fresh_client_import() -> Iterator[None]:
    """The body runs with no client imported; `sys.modules` and `sys.path` restored."""
    with mock.patch.dict(sys.modules), mock.patch.object(sys, "path", list(sys.path)):
        sys.modules.pop(CLIENT_MODULE, None)
        yield


def location_in(root: Path) -> Path:
    """Where `uwp_launcher` sits in a checkout matching `uwp_launcher._LAYOUT` at `root`."""
    return root.joinpath(*uwp_launcher._LAYOUT)


@contextmanager
def planted(*, git: bool = True, client: bool = True) -> Iterator[Path]:
    """A temporary checkout holding a one-line stand-in client, the locator pointed in."""
    with tempfile.TemporaryDirectory() as box, fresh_client_import():
        root = Path(box).resolve()
        if git:
            (root / ".git").mkdir()
        if client:
            folder = root / "utilities" / "stable_launcher" / "src"
            folder.mkdir(parents=True)
            (folder / f"{CLIENT_MODULE}.py").write_text(
                "PLANTED = True\n", encoding="utf-8", newline="\n"
            )
        with mock.patch.object(uwp_launcher, "_LOCATION", location_in(root)):
            yield root


class LocatorTest(unittest.TestCase):
    """`uwp_launcher`: the client from this module's checkout root only."""

    def test_a_planted_client_is_loaded(self) -> None:
        with planted():
            client = uwp_launcher.load_client()
            self.assertIsNotNone(client)
            assert client is not None
            self.assertTrue(client.PLANTED)

    def test_a_second_load_keeps_one_path_entry(self) -> None:
        with planted() as root:
            uwp_launcher.load_client()
            uwp_launcher.load_client()
            folder = str(root / "utilities" / "stable_launcher" / "src")
            self.assertEqual(sys.path.count(folder), 1)

    def test_a_root_without_git_is_not_taken(self) -> None:
        with planted(git=False):
            self.assertIsNone(uwp_launcher.load_client())

    def test_a_checkout_without_the_client_gives_none(self) -> None:
        with planted(client=False):
            self.assertIsNone(uwp_launcher.load_client())

    def test_another_layout_gives_no_root(self) -> None:
        exported = Path("/opt/fake/export/usage_window_primer/src/uwp_launcher.py")
        self.assertIsNone(uwp_launcher.launcher_root(exported))
        self.assertIsNone(uwp_launcher.launcher_root(Path("uwp_launcher.py")))

    def test_the_live_seam_without_a_client_is_the_direct_form(self) -> None:
        with mock.patch.object(uwp_launcher, "load_client", return_value=None):
            self.assertIsNone(live_launcher_program(PYTHON, SCRIPT, TICK_ARGS))


def _real_client() -> ModuleType | None:
    """This tree's own client, found by the locator from its real location."""
    with fresh_client_import():
        return uwp_launcher.load_client()


_REAL = _real_client()


@unittest.skipIf(_REAL is None, "this tree holds no launcher client")
class RealClientTest(unittest.TestCase):
    """The same choice against this tree's real client, its `locate` scripted."""

    def _choose(self, locate: FakeLocate) -> list[str] | None:
        return launcher_program(
            PYTHON,
            SCRIPT,
            TICK_ARGS,
            client=_REAL,
            locate=locate,
            platform="darwin",
            prefix=PREFIX,
            base_prefix=BASE_PREFIX,
        )

    def test_healthy_gives_the_launcher_form(self) -> None:
        locate = FakeLocate()
        self.assertEqual(self._choose(locate), _launcher_form())
        self.assertIn(SCRIPT, locate.calls[0])

    def test_unhealthy_is_refused_in_the_client_s_words(self) -> None:
        with self.assertRaises(InstallRefused) as caught:
            self._choose(FakeLocate(healthy=False))
        self.assertEqual(str(caught.exception), REFUSAL)


class CliTest(unittest.TestCase):
    """`--mode install` end to end: the launcher form, and a refusal's exit 2."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name).resolve()
        self.state_dir = self.home / "state"
        self.plist = self.home / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"
        claude = self.home / "bin" / "claude"
        claude.parent.mkdir()
        claude.write_bytes(b"#!/bin/sh\n")
        self.claude = str(claude)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _install(self, seam: LauncherProgram) -> tuple[int, ScriptedRunner, str]:
        seams, runner, _out, err = make_seams(self.home, _answers(), claude=self.claude)
        seams = dataclasses.replace(seams, launcher=lambda: seam)
        argv = ["--mode", "install", "--state-dir", str(self.state_dir)]
        return main(argv, seams=seams), runner, err.getvalue()

    def test_a_healthy_launcher_installs_the_launcher_form(self) -> None:
        def seam(python: str, script: str, args: Sequence[str]) -> list[str]:
            return [
                FIXTURE_LAUNCHER,
                "--python",
                python,
                "--script",
                script,
                "--",
                *args,
            ]

        code, _runner, _err = self._install(seam)
        self.assertEqual(code, EXIT_OK)
        job = plistlib.loads(self.plist.read_bytes())
        self.assertEqual(job["ProgramArguments"][:2], [FIXTURE_LAUNCHER, "--python"])

    def test_a_refusal_exits_2_with_the_client_s_words_and_no_plist(self) -> None:
        code, runner, err = self._install(
            mock.Mock(side_effect=InstallRefused(REFUSAL))
        )
        self.assertEqual(code, EXIT_USAGE)
        self.assertEqual(err, f"ERROR: {REFUSAL}\n")
        self.assertFalse(self.plist.exists())
        self.assertEqual(runner.calls, [])

    def test_the_default_fakes_name_no_launcher(self) -> None:
        seams, _runner, _out, _err = make_seams(self.home, {})
        self.assertIsNone(seams.launcher())


if __name__ == "__main__":
    unittest.main()
