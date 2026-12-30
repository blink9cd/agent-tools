"""The launchd agent: its plist, and loading / unloading confirmed by read-back.

Every launchctl and id call goes to a ScriptedRunner, so no test touches the real
agent list.
"""

from __future__ import annotations

import json
import os
import plistlib
import sys
import tempfile
import unittest
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from _fakes import RunResult, ScriptedRunner  # noqa: E402 - import follows the sys.path bootstrap above
from launch_agent import (  # noqa: E402 - same bootstrap
    CONFIRM_ATTEMPTS,
    CONFIRM_INTERVAL_SECONDS,
    ID_COMMAND,
    LAUNCHCTL,
    LAUNCHD_LABEL,
    LIVE_TRAY_LAYOUT,
    TRAY_LAYOUT_MAX_BYTES,
    AgentError,
    agent_loaded,
    build_plist,
    calendar_minutes,
    install_agent,
    plist_path,
    read_tray_bundle_ids,
    uninstall_agent,
    user_domain,
)

_OK: RunResult = (0, "", "")
_NOT_FOUND: RunResult = (113, "", "Could not find service")
# process_run's report of a launchctl that did not answer in time: a failed read, which
# is neither "loaded" nor "not loaded".
_TIMED_OUT: RunResult = (124, "", "timed out after 30s")
_TARGET = f"gui/501/{LAUNCHD_LABEL}"


def _answers(**overrides: list[RunResult]) -> dict[tuple[str, str], list[RunResult]]:
    answers: dict[tuple[str, str], list[RunResult]] = {
        (ID_COMMAND, "-u"): [(0, "501\n", "")],
        (LAUNCHCTL, "bootout"): [_OK],
        (LAUNCHCTL, "enable"): [_OK],
        (LAUNCHCTL, "bootstrap"): [_OK],
        (LAUNCHCTL, "print"): [_OK],
    }
    for key, queue in overrides.items():
        answers[(LAUNCHCTL, key)] = queue
    return answers


class PlistTest(unittest.TestCase):
    """The plist, built for several poll intervals."""

    @unittest.skipUnless(
        os.name == "posix", "Homebrew opt symlink test requires POSIX symlinks"
    )
    def test_a_homebrew_install_stores_the_paths_an_upgrade_keeps(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            prefix = Path(tmp).resolve()
            keg = prefix / "Cellar" / "agent-tools" / "1.0.0"
            keg.mkdir(parents=True)
            opt = prefix / "opt" / "agent-tools"
            opt.parent.mkdir()
            opt.symlink_to(keg, target_is_directory=True)
            plist = plistlib.loads(
                build_plist(
                    str(keg / "libexec" / "venv" / "bin" / "python"),
                    str(keg / "libexec" / "tool.py"),
                    prefix / "state",
                    15,
                )
            )
        self.assertEqual(
            plist["ProgramArguments"][:2],
            [
                str(opt / "libexec" / "venv" / "bin" / "python"),
                str(opt / "libexec" / "tool.py"),
            ],
        )

    def test_plist_path_is_the_user_launch_agents_dir(self) -> None:
        home = Path("/opt/fake/home")
        expected = home / "Library" / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"
        self.assertEqual(plist_path(home), expected)

    def test_calendar_minutes_for_divisors_of_sixty(self) -> None:
        rows = {
            5: list(range(0, 60, 5)),
            15: [0, 15, 30, 45],
            60: [0],
            1: list(range(60)),
        }
        for poll, expected in rows.items():
            with self.subTest(poll_minutes=poll):
                self.assertEqual(calendar_minutes(poll), expected)

    def test_calendar_minutes_rejects_non_divisors(self) -> None:
        for poll in (0, -5, 7, 61):
            with self.subTest(poll_minutes=poll), self.assertRaises(ValueError):
                calendar_minutes(poll)

    def test_plist_runs_a_tick_on_every_slot_and_at_load(self) -> None:
        state_dir = Path("/opt/fake/state")
        job = plistlib.loads(
            build_plist(
                "/opt/fake/python3", "/opt/fake/usage_window_primer.py", state_dir, 15
            )
        )
        self.assertEqual(
            job,
            {
                "Label": LAUNCHD_LABEL,
                "ProgramArguments": [
                    str(Path("/opt/fake/python3")),
                    str(Path("/opt/fake/usage_window_primer.py")),
                    "--mode",
                    "tick",
                    "--state-dir",
                    str(state_dir),
                ],
                "StartCalendarInterval": [
                    {"Minute": 0},
                    {"Minute": 15},
                    {"Minute": 30},
                    {"Minute": 45},
                ],
                "RunAtLoad": True,
                "StandardOutPath": str(state_dir / "launchd.out.log"),
                "StandardErrorPath": str(state_dir / "launchd.err.log"),
            },
        )

    def test_plist_never_uses_start_interval(self) -> None:
        # StartInterval misses firings while asleep (man launchd.plist); the catch-up
        # ping on wake depends on calendar firings, which coalesce instead.
        job = plistlib.loads(build_plist("p", "s", Path("/opt/fake/state"), 5))
        self.assertNotIn("StartInterval", job)

    def test_plist_carries_the_environment_it_is_given(self) -> None:
        environment = {"TMPDIR": "/opt/fake/scratch/tmp"}
        job = plistlib.loads(
            build_plist("p", "s", Path("/opt/fake/state"), 5, environment)
        )
        self.assertEqual(job["EnvironmentVariables"], environment)

    def test_an_empty_environment_writes_no_environment_key(self) -> None:
        # Unrouted, the plist stays exactly what it was before routing existed, so the
        # agent inherits launchd's own environment unchanged.
        unrouted: tuple[dict[str, str] | None, ...] = (None, {})
        for environment in unrouted:
            with self.subTest(environment=environment):
                job = plistlib.loads(
                    build_plist("p", "s", Path("/opt/fake/state"), 5, environment)
                )
                self.assertNotIn("EnvironmentVariables", job)

    def test_plist_names_the_apps_it_is_given(self) -> None:
        # Login Items lists the agent under the app named here, not the signer's name.
        apps = ("local.example.menubar",)
        job = plistlib.loads(
            build_plist("p", "s", Path("/opt/fake/state"), 5, apps=apps)
        )
        self.assertEqual(job["AssociatedBundleIdentifiers"], ["local.example.menubar"])

    def test_no_apps_writes_no_bundle_key(self) -> None:
        # Unmapped, the plist stays byte for byte what it was before the key existed.
        before = build_plist("p", "s", Path("/opt/fake/state"), 5)
        after = build_plist("p", "s", Path("/opt/fake/state"), 5, apps=())
        self.assertEqual(before, after)
        self.assertNotIn("AssociatedBundleIdentifiers", plistlib.loads(before))


class TrayLayoutTest(unittest.TestCase):
    """The tray's layout.json, the one source of the bundle id the plist names."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.layout = Path(self._tmp.name) / "layout.json"

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _read(self, text: str) -> tuple[str, ...]:
        self.layout.write_text(text, encoding="utf-8", newline="\n")
        return read_tray_bundle_ids(self.layout)

    def test_none_reads_nothing(self) -> None:
        self.assertEqual(read_tray_bundle_ids(None), ())

    def test_an_absent_layout_names_no_app(self) -> None:
        # The tray not shipped (Windows, a partial export) is normal, not an error.
        self.assertEqual(read_tray_bundle_ids(self.layout), ())

    def test_a_layout_names_its_bundle_id(self) -> None:
        text = '{"bundle_id": "local.example.menubar", "primer_label": "x"}'
        self.assertEqual(self._read(text), ("local.example.menubar",))

    def test_a_malformed_layout_raises(self) -> None:
        cases = {
            "not json": "{",
            "not an object": "[]",
            "no bundle id": "{}",
            "empty bundle id": '{"bundle_id": ""}',
            "non-string bundle id": '{"bundle_id": 7}',
        }
        for name, text in cases.items():
            with self.subTest(case=name), self.assertRaises(AgentError) as caught:
                self._read(text)
            self.assertIn(str(self.layout), str(caught.exception))

    def test_undecodable_bytes_raise(self) -> None:
        self.layout.write_bytes(b"\xff\xfe{")
        with self.assertRaises(AgentError):
            read_tray_bundle_ids(self.layout)

    def test_an_oversized_layout_raises(self) -> None:
        self.layout.write_bytes(b" " * (TRAY_LAYOUT_MAX_BYTES + 1))
        with self.assertRaises(AgentError) as caught:
            read_tray_bundle_ids(self.layout)
        self.assertIn("larger than", str(caught.exception))

    def test_an_unreadable_layout_raises(self) -> None:
        # A folder where the file should be: present, yet no read can succeed.
        self.layout.mkdir()
        with self.assertRaises(AgentError):
            read_tray_bundle_ids(self.layout)

    def test_the_live_layout_is_the_trays_sibling_project(self) -> None:
        self.assertEqual(
            LIVE_TRAY_LAYOUT.parts[-2:], ("usage_window_primer_menubar", "layout.json")
        )
        self.assertEqual(LIVE_TRAY_LAYOUT.parents[1], _TOOL_ROOT.parent)

    @unittest.skipUnless(LIVE_TRAY_LAYOUT.is_file(), "the tray is not shipped here")
    def test_the_live_layout_names_this_agent_as_its_primer(self) -> None:
        # The coupling runs both ways: the tray names this label, this plist names it.
        layout = json.loads(LIVE_TRAY_LAYOUT.read_text(encoding="utf-8"))
        self.assertEqual(layout["primer_label"], LAUNCHD_LABEL)
        self.assertEqual(read_tray_bundle_ids(LIVE_TRAY_LAYOUT), (layout["bundle_id"],))


class UserDomainTest(unittest.TestCase):
    """The GUI domain comes from `id -u`."""

    def test_user_domain_reads_id(self) -> None:
        self.assertEqual(user_domain(ScriptedRunner(_answers())), "gui/501")

    def test_user_domain_rejects_a_failed_or_odd_id(self) -> None:
        # A timeout keeps the child's partial stdout, so a timed-out id can carry a
        # plausible uid: only the exit code may decide that none was read.
        timed_out_with_output: RunResult = (124, "501\n", "timed out after 30s")
        for result in (
            (1, "", "id: failed"),
            (0, "not-a-number\n", ""),
            timed_out_with_output,
        ):
            with self.subTest(result=result):
                runner = ScriptedRunner({(ID_COMMAND, "-u"): [result]})
                with self.assertRaises(AgentError):
                    user_domain(runner)


class HostBinaryTest(unittest.TestCase):
    """launchctl and id are run by absolute path, never looked up on PATH."""

    def test_the_binaries_are_the_system_ones(self) -> None:
        # Regression: both ran by bare name, so a PATH entry ahead of the system folders
        # chose which launchctl loaded the agent and which id named its domain.
        self.assertEqual((LAUNCHCTL, ID_COMMAND), ("/bin/launchctl", "/usr/bin/id"))

    def test_every_command_an_install_runs_names_one_of_them(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            runner = ScriptedRunner(_answers(print=[_NOT_FOUND, _OK]))
            plist = Path(tmp) / "a.plist"
            install_agent(plist, b"<plist/>", runner, sleep=lambda _seconds: None)
        self.assertEqual(
            {argv[0] for argv in runner.commands()}, {LAUNCHCTL, ID_COMMAND}
        )


class AgentLoadedTest(unittest.TestCase):
    """`launchctl print` answers loaded (0) or not loaded (113); anything else is no answer."""

    def test_agent_loaded_maps_found_and_not_found(self) -> None:
        for result, expected in ((_OK, True), (_NOT_FOUND, False)):
            with self.subTest(result=result):
                runner = ScriptedRunner(_answers(print=[result]))
                self.assertEqual(agent_loaded(runner, "gui/501"), expected)
                self.assertEqual(runner.commands(), [[LAUNCHCTL, "print", _TARGET]])

    def test_agent_loaded_raises_on_any_other_exit(self) -> None:
        runner = ScriptedRunner(_answers(print=[_TIMED_OUT]))
        with self.assertRaises(AgentError) as caught:
            agent_loaded(runner, "gui/501")
        self.assertIn("124", str(caught.exception))
        self.assertIn("timed out", str(caught.exception))


class InstallUninstallTest(unittest.TestCase):
    """Act, then confirm by polling `launchctl print`."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.plist_file = (
            Path(self._tmp.name) / "LaunchAgents" / f"{LAUNCHD_LABEL}.plist"
        )
        self.sleeps: list[float] = []

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_install_writes_the_plist_then_reloads_and_confirms(self) -> None:
        # A first install: bootout fails (nothing loaded), the read-back confirms nothing
        # is loaded, and only then does bootstrap run and the second read-back find it.
        runner = ScriptedRunner(
            _answers(bootout=[(5, "", "not loaded")], print=[_NOT_FOUND, _OK])
        )
        install_agent(self.plist_file, b"<plist/>", runner, sleep=self.sleeps.append)
        self.assertEqual(self.plist_file.read_bytes(), b"<plist/>")
        self.assertEqual(
            runner.commands(),
            [
                [ID_COMMAND, "-u"],
                [LAUNCHCTL, "bootout", _TARGET],
                [LAUNCHCTL, "print", _TARGET],
                [LAUNCHCTL, "enable", _TARGET],
                [LAUNCHCTL, "bootstrap", "gui/501", str(self.plist_file)],
                [LAUNCHCTL, "print", _TARGET],
            ],
        )
        self.assertEqual(self.sleeps, [])

    def test_install_waits_for_the_old_instance_to_unload_before_bootstrap(
        self,
    ) -> None:
        # A reinstall whose old instance is still tearing down on the first read.
        runner = ScriptedRunner(_answers(print=[_OK, _NOT_FOUND, _OK]))
        install_agent(self.plist_file, b"<plist/>", runner, sleep=self.sleeps.append)
        self.assertEqual(
            runner.commands(),
            [
                [ID_COMMAND, "-u"],
                [LAUNCHCTL, "bootout", _TARGET],
                [LAUNCHCTL, "print", _TARGET],
                [LAUNCHCTL, "print", _TARGET],
                [LAUNCHCTL, "enable", _TARGET],
                [LAUNCHCTL, "bootstrap", "gui/501", str(self.plist_file)],
                [LAUNCHCTL, "print", _TARGET],
            ],
        )
        self.assertEqual(self.sleeps, [CONFIRM_INTERVAL_SECONDS])

    def test_install_raises_when_bootout_never_unloads(self) -> None:
        runner = ScriptedRunner(
            _answers(bootout=[(36, "", "Operation now in progress")], print=[_OK])
        )
        with self.assertRaises(AgentError) as caught:
            install_agent(
                self.plist_file, b"<plist/>", runner, sleep=self.sleeps.append
            )
        self.assertIn("Operation now in progress", str(caught.exception))
        self.assertNotIn("bootstrap", [argv[1] for argv in runner.commands()])

    def test_install_raises_when_bootstrap_fails(self) -> None:
        runner = ScriptedRunner(
            _answers(bootstrap=[(5, "", "Bootstrap failed: 5")], print=[_NOT_FOUND])
        )
        with self.assertRaises(AgentError) as caught:
            install_agent(
                self.plist_file, b"<plist/>", runner, sleep=self.sleeps.append
            )
        self.assertIn("Bootstrap failed", str(caught.exception))
        # No read-back after a failed bootstrap: enable + bootstrap are the last two.
        self.assertEqual(
            runner.commands()[-2:],
            [
                [LAUNCHCTL, "enable", _TARGET],
                [LAUNCHCTL, "bootstrap", "gui/501", str(self.plist_file)],
            ],
        )

    def test_install_polls_until_the_agent_is_loaded(self) -> None:
        # The first _NOT_FOUND is the pre-bootstrap read; two more follow bootstrap.
        runner = ScriptedRunner(
            _answers(print=[_NOT_FOUND, _NOT_FOUND, _NOT_FOUND, _OK])
        )
        install_agent(self.plist_file, b"<plist/>", runner, sleep=self.sleeps.append)
        self.assertEqual(self.sleeps, [CONFIRM_INTERVAL_SECONDS] * 2)

    def test_install_raises_when_the_agent_never_loads(self) -> None:
        runner = ScriptedRunner(_answers(print=[_NOT_FOUND]))
        with self.assertRaises(AgentError) as caught:
            install_agent(
                self.plist_file, b"<plist/>", runner, sleep=self.sleeps.append
            )
        self.assertIn("loaded", str(caught.exception))
        # The pre-bootstrap read settles at once; every sleep belongs to the final wait.
        self.assertEqual(len(self.sleeps), CONFIRM_ATTEMPTS)

    def test_uninstall_raises_and_keeps_the_plist_when_the_read_back_fails(
        self,
    ) -> None:
        self.plist_file.parent.mkdir(parents=True)
        self.plist_file.write_bytes(b"<plist/>")
        runner = ScriptedRunner(_answers(print=[_TIMED_OUT]))
        with self.assertRaises(AgentError) as caught:
            uninstall_agent(self.plist_file, runner, sleep=self.sleeps.append)
        self.assertTrue(self.plist_file.exists())
        self.assertIn("timed out", str(caught.exception))
        # A failed read is retried as "not settled yet", never taken as an answer.
        self.assertEqual(len(self.sleeps), CONFIRM_ATTEMPTS)

    def test_uninstall_retries_an_unreadable_read_back(self) -> None:
        self.plist_file.parent.mkdir(parents=True)
        self.plist_file.write_bytes(b"<plist/>")
        runner = ScriptedRunner(_answers(print=[_TIMED_OUT, _NOT_FOUND]))
        uninstall_agent(self.plist_file, runner, sleep=self.sleeps.append)
        self.assertFalse(self.plist_file.exists())
        self.assertEqual(self.sleeps, [CONFIRM_INTERVAL_SECONDS])

    def test_uninstall_unloads_confirms_and_removes_the_plist(self) -> None:
        self.plist_file.parent.mkdir(parents=True)
        self.plist_file.write_bytes(b"<plist/>")
        runner = ScriptedRunner(_answers(print=[_NOT_FOUND]))
        uninstall_agent(self.plist_file, runner, sleep=self.sleeps.append)
        self.assertFalse(self.plist_file.exists())
        self.assertEqual(runner.commands()[1], [LAUNCHCTL, "bootout", _TARGET])

    def test_uninstall_raises_and_keeps_the_plist_while_still_loaded(self) -> None:
        self.plist_file.parent.mkdir(parents=True)
        self.plist_file.write_bytes(b"<plist/>")
        runner = ScriptedRunner(_answers(print=[_OK]))
        with self.assertRaises(AgentError):
            uninstall_agent(self.plist_file, runner, sleep=self.sleeps.append)
        self.assertTrue(self.plist_file.exists())

    def test_uninstall_tolerates_an_already_missing_plist(self) -> None:
        runner = ScriptedRunner(_answers(print=[_NOT_FOUND]))
        uninstall_agent(self.plist_file, runner, sleep=self.sleeps.append)
        self.assertFalse(self.plist_file.exists())


if __name__ == "__main__":
    unittest.main()
