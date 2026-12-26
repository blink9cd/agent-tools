"""The Task Scheduler backend: thin adapter over agent_scheduler and schtasks_agent.

Every schtasks command goes through a ScriptedRunner keyed on its first two words, so no
test touches the real Task Scheduler. The interpreter path and the logon user are obvious
fakes.
"""

from __future__ import annotations

import sys
import tempfile
import unittest

# The stdlib parser is safe here: it reads only XML this module's backend itself rendered.
import xml.etree.ElementTree as ET
from datetime import date
from pathlib import Path

_TOOL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_TOOL_ROOT / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import task_agent  # noqa: E402 - import follows the sys.path bootstrap above
from _fakes import RunResult, ScriptedRunner  # noqa: E402 - same bootstrap
from process_run import (  # noqa: E402 - same bootstrap
    NOT_RUNNABLE_EXIT_CODE,
    TIMEOUT_EXIT_CODE,
)
from scheduler import AgentError, InstallRequest  # noqa: E402 - same bootstrap
from task_agent import (  # noqa: E402 - same bootstrap
    JOB_NAME,
    TASK_NAME,
    TaskSchedulerBackend,
    pythonw_beside,
    schtasks_path,
)

_NS = {"t": "http://schemas.microsoft.com/windows/2004/02/mit/task"}
_FAKE_PYTHON = "C:\\fake\\Python314\\python.exe"
_FAKE_PYTHONW = "C:\\fake\\Python314\\pythonw.exe"
_FAKE_USER = "FAKEDOMAIN\\fakeuser"
_ENVIRON = {"USERDOMAIN": "FAKEDOMAIN", "USERNAME": "fakeuser"}
_SCHTASKS = schtasks_path(_ENVIRON)
_TODAY = date(2026, 1, 15)
_OK: RunResult = (0, "", "")
_CANNOT_FIND: RunResult = (
    1,
    "",
    "ERROR: The system cannot find the file specified.\r\n",
)
_LISTED_READY: RunResult = (
    0,
    f'"{TASK_NAME}","N/A","Ready"\r\n',
    "",
)
_LISTED_RUNNING: RunResult = (
    0,
    f'"{TASK_NAME}","N/A","Running"\r\n',
    "",
)
_LISTED_DISABLED: RunResult = (
    0,
    f'"{TASK_NAME}","N/A","Disabled"\r\n',
    "",
)
_UTF16_BOMS = (b"\xff\xfe", b"\xfe\xff")


def _answers(**queues: list[RunResult]) -> dict[tuple[str, str], list[RunResult]]:
    """ScriptedRunner answers for schtasks, keyed by subcommand name without its slash."""
    return {(_SCHTASKS, f"/{name}"): queue for name, queue in queues.items()}


class _FakeClock:
    """Monotonic clock that advances by *step* on every sleep call."""

    def __init__(self, step: float = 10.0) -> None:
        self._now = 0.0
        self._step = step

    def now(self) -> float:
        return self._now

    def sleep(self, _seconds: float) -> None:
        self._now += self._step


def _backend(
    runner: ScriptedRunner,
    *,
    home: Path,
    environ: dict[str, str] | None = None,
    pythonw_exists: bool = True,
    clock: _FakeClock | None = None,
    job_name: str = JOB_NAME,
) -> TaskSchedulerBackend:
    """A backend over *runner* with a fixed date, advancing fake clock, and faked is_file."""
    clk = _FakeClock() if clock is None else clock
    return TaskSchedulerBackend(
        runner,
        _ENVIRON if environ is None else environ,
        home=home,
        job_name=job_name,
        clock=clk.now,
        sleep=clk.sleep,
        today=lambda: _TODAY,
        is_file=lambda _path: pythonw_exists,
    )


def _cached_xml(home: Path, job_name: str = JOB_NAME) -> Path:
    """Where agent_scheduler writes the cached task XML under *home*."""
    return home / "AppData" / "Local" / "LocalAgents" / f"{job_name}.xml"


class ContractTest(unittest.TestCase):
    """Unified naming under LocalAgents and no duplicated schtasks parsing."""

    def test_task_name_is_unified_under_local_agents(self) -> None:
        self.assertEqual(task_agent.JOB_NAME, "local.usage-window-primer")
        self.assertEqual(
            task_agent.TASK_NAME, r"\LocalAgents\local.usage-window-primer"
        )

    def test_no_duplicated_schtasks_parsing_or_constants(self) -> None:
        for removed in (
            "CANNOT_FIND",
            "STATUS_COLUMN",
            "_cannot_find",
            "_status_column",
            "csv",
            "build_primer_task_xml",
            "logon_user",
            "SYSTEM_ROOT_VARIABLE",
            "USERDOMAIN_VARIABLE",
            "USERNAME_VARIABLE",
        ):
            with self.subTest(symbol=removed):
                self.assertFalse(hasattr(task_agent, removed))


class ValidationTest(unittest.TestCase):
    """pythonw.exe and schtasks.exe helpers delegated to schtasks_agent."""

    def test_pythonw_beside_returns_the_sibling(self) -> None:
        seen: list[Path] = []

        def is_file(path: Path) -> bool:
            seen.append(path)
            return True

        self.assertEqual(pythonw_beside(_FAKE_PYTHON, is_file), _FAKE_PYTHONW)
        self.assertEqual([str(path) for path in seen], [_FAKE_PYTHONW])

    def test_missing_pythonw_raises(self) -> None:
        with self.assertRaisesRegex(AgentError, "pythonw.exe"):
            pythonw_beside(_FAKE_PYTHON, lambda _path: False)

    def test_schtasks_path_under_system_root(self) -> None:
        environ = {"SYSTEMROOT": "D:\\fake\\Windows"}
        self.assertEqual(
            schtasks_path(environ), "D:\\fake\\Windows\\System32\\schtasks.exe"
        )

    def test_schtasks_path_falls_back_when_unset_or_non_local(self) -> None:
        for environ in (
            {},
            {"SYSTEMROOT": ""},
            {"SYSTEMROOT": "."},
            {"SYSTEMROOT": "\\\\attacker\\share\\Windows"},
        ):
            with self.subTest(environ=environ):
                self.assertEqual(
                    schtasks_path(environ), "C:\\Windows\\System32\\schtasks.exe"
                )


class JobNameTest(unittest.TestCase):
    """Invalid job names are refused at construction before any schtasks call."""

    def test_bad_job_name_is_refused_at_construction(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("", "bad name", "../escape", r"\LocalAgents\foo"):
                with self.subTest(name=name):
                    runner = ScriptedRunner({})
                    with self.assertRaises(ValueError):
                        TaskSchedulerBackend(
                            runner, _ENVIRON, home=Path(tmp), job_name=name
                        )
                    self.assertEqual(runner.commands(), [])

    def test_default_and_probe_job_names_are_accepted(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for name in (JOB_NAME, "local.usage-window-primer.probe-1234abcd"):
                with self.subTest(name=name):
                    TaskSchedulerBackend(
                        ScriptedRunner({}), _ENVIRON, home=Path(tmp), job_name=name
                    )


class InstallTest(unittest.TestCase):
    """Install delegates to agent_scheduler, writes XML under LocalAgents, confirms."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "home"
        self.state_dir = Path(self._tmp.name) / "state dir"
        self.request = InstallRequest(_FAKE_PYTHON, "C:/fake/k.py", self.state_dir, 5)

    def test_install_delegates_to_agent_scheduler_and_writes_under_local_agents(
        self,
    ) -> None:
        runner = ScriptedRunner(_answers(Create=[_OK], Query=[_LISTED_READY]))
        _backend(runner, home=self.home).install(self.request)

        xml_file = _cached_xml(self.home)
        self.assertTrue(xml_file.is_file())
        raw = xml_file.read_bytes()
        self.assertTrue(raw.startswith(_UTF16_BOMS))
        self.assertFalse((self.state_dir / "task.xml").exists())

        root = ET.fromstring(raw)

        def text(path: str) -> str | None:
            return root.findtext(path, namespaces=_NS)

        self.assertEqual(text("t:RegistrationInfo/t:URI"), TASK_NAME)
        self.assertEqual(
            text("t:Triggers/t:TimeTrigger/t:Repetition/t:Interval"), "PT5M"
        )
        start_boundary = text("t:Triggers/t:TimeTrigger/t:StartBoundary")
        assert start_boundary is not None
        self.assertTrue(start_boundary.startswith("2026-01-15T"), start_boundary)
        self.assertEqual(text("t:Triggers/t:LogonTrigger/t:UserId"), _FAKE_USER)
        self.assertEqual(
            text("t:Principals/t:Principal/t:LogonType"), "InteractiveToken"
        )
        self.assertEqual(text("t:Actions/t:Exec/t:Command"), _FAKE_PYTHONW)
        arguments = text("t:Actions/t:Exec/t:Arguments")
        assert arguments is not None
        self.assertIn("--mode tick --state-dir", arguments)
        self.assertEqual(
            text("t:Actions/t:Exec/t:WorkingDirectory"), str(self.state_dir)
        )
        self.assertEqual(text("t:Settings/t:ExecutionTimeLimit"), "PT10M")

        commands = runner.commands()
        self.assertEqual([argv[1] for argv in commands], ["/Create", "/Query"])
        self.assertEqual(
            commands[0],
            [_SCHTASKS, "/Create", "/TN", TASK_NAME, "/XML", str(xml_file), "/F"],
        )
        self.assertEqual(
            commands[1], [_SCHTASKS, "/Query", "/TN", TASK_NAME, "/FO", "CSV", "/NH"]
        )

    def test_confirmation_polls_until_listed(self) -> None:
        runner = ScriptedRunner(
            _answers(Create=[_OK], Query=[_CANNOT_FIND, _LISTED_READY])
        )
        _backend(runner, home=self.home).install(self.request)
        self.assertEqual(len(runner.commands()), 3)

    def test_create_failure_raises_agent_error_with_stderr(self) -> None:
        runner = ScriptedRunner(
            _answers(Create=[(1, "", "ERROR: Access is denied.\r\n")])
        )
        with self.assertRaisesRegex(AgentError, r"exited 1.*Access is denied"):
            _backend(runner, home=self.home).install(self.request)

    def test_query_never_listed_raises_agent_error(self) -> None:
        runner = ScriptedRunner(
            _answers(Create=[_OK], Query=[(2, "", "ERROR: busy\r\n")])
        )
        with self.assertRaisesRegex(AgentError, "busy"):
            _backend(runner, home=self.home).install(self.request)

    def test_missing_pythonw_raises_before_any_command(self) -> None:
        runner = ScriptedRunner({})
        with self.assertRaisesRegex(AgentError, "pythonw.exe"):
            _backend(runner, home=self.home, pythonw_exists=False).install(self.request)
        self.assertEqual(runner.calls, [])
        self.assertFalse(_cached_xml(self.home).exists())

    def test_missing_username_raises_before_any_command(self) -> None:
        runner = ScriptedRunner({})
        with self.assertRaisesRegex(AgentError, "USERNAME"):
            _backend(
                runner, home=self.home, environ={"USERDOMAIN": "FAKEDOMAIN"}
            ).install(self.request)
        self.assertEqual(runner.calls, [])
        self.assertFalse(_cached_xml(self.home).exists())

    def test_invalid_poll_minutes_raises_value_error(self) -> None:
        runner = ScriptedRunner({})
        bad = InstallRequest(_FAKE_PYTHON, "C:/fake/k.py", self.state_dir, 7)
        with self.assertRaises(ValueError):
            _backend(runner, home=self.home).install(bad)
        self.assertEqual(runner.calls, [])

    def test_backend_runs_schtasks_from_system_root(self) -> None:
        environ = {**_ENVIRON, "SYSTEMROOT": "D:\\fake\\Windows"}
        runner = ScriptedRunner({(schtasks_path(environ), "/Query"): [_LISTED_READY]})
        backend = TaskSchedulerBackend(runner, environ, home=self.home)
        self.assertEqual(backend.describe_state(), "registered (Ready)")
        self.assertEqual(runner.commands()[0][0], schtasks_path(environ))

    def test_default_home_falls_back_to_path_home(self) -> None:
        runner = ScriptedRunner(_answers(Query=[_LISTED_READY]))
        backend = TaskSchedulerBackend(runner, _ENVIRON)
        self.assertEqual(backend.describe_state(), "registered (Ready)")


class UninstallTest(unittest.TestCase):
    """Uninstall deletes the task, confirms it absent, and removes the cached XML."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "home"
        self.xml_file = _cached_xml(self.home)
        self.xml_file.parent.mkdir(parents=True)
        self.xml_file.write_bytes("<Task/>".encode("utf-16"))

    def test_uninstall_removes_task_and_cached_xml(self) -> None:
        runner = ScriptedRunner(
            _answers(Delete=[_OK], Query=[_LISTED_READY, _CANNOT_FIND])
        )
        _backend(runner, home=self.home).uninstall()
        self.assertEqual(
            runner.commands()[0], [_SCHTASKS, "/Delete", "/TN", TASK_NAME, "/F"]
        )
        self.assertEqual(len(runner.commands()), 3)
        self.assertFalse(self.xml_file.exists())

    def test_already_absent_counts_as_success(self) -> None:
        runner = ScriptedRunner(_answers(Delete=[_CANNOT_FIND], Query=[_CANNOT_FIND]))
        _backend(runner, home=self.home).uninstall()
        self.assertFalse(self.xml_file.exists())

    def test_task_that_stays_listed_raises_agent_error(self) -> None:
        runner = ScriptedRunner(_answers(Delete=[_OK], Query=[_LISTED_READY]))
        with self.assertRaisesRegex(AgentError, "absent"):
            _backend(runner, home=self.home).uninstall()
        self.assertTrue(self.xml_file.exists())


class DescribeStateTest(unittest.TestCase):
    """``registered (<Status>)``, ``not registered`` or ``unknown (...)``; never raises."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "home"

    def _describe(self, answer: RunResult) -> str:
        return _backend(
            ScriptedRunner(_answers(Query=[answer])), home=self.home
        ).describe_state()

    def test_ready_task_reports_registered_ready(self) -> None:
        self.assertEqual(self._describe(_LISTED_READY), "registered (Ready)")

    def test_running_task_reports_registered_running(self) -> None:
        self.assertEqual(self._describe(_LISTED_RUNNING), "registered (Running)")

    def test_disabled_task_reports_registered_disabled(self) -> None:
        self.assertEqual(self._describe(_LISTED_DISABLED), "registered (Disabled)")

    def test_cannot_find_is_not_registered(self) -> None:
        self.assertEqual(self._describe(_CANNOT_FIND), "not registered")

    def test_other_failure_is_unknown(self) -> None:
        state = self._describe((1, "", "ERROR: Access is denied.\r\n"))
        self.assertTrue(state.startswith("unknown ("), state)
        self.assertIn("Access is denied", state)

    def test_unreadable_row_is_unknown(self) -> None:
        for output in ("", '"only","two"\r\n'):
            with self.subTest(output=output):
                self.assertTrue(self._describe((0, output, "")).startswith("unknown ("))

    def test_label(self) -> None:
        self.assertEqual(TaskSchedulerBackend.label, "Task Scheduler task")


class RunnerBridgeTest(unittest.TestCase):
    """Runner exit 124 (timeout) and 127 (unrunnable) bridge to SchedulerError -> AgentError."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.home = Path(self._tmp.name) / "home"
        self.state_dir = Path(self._tmp.name) / "state"
        self.request = InstallRequest(_FAKE_PYTHON, "C:/fake/k.py", self.state_dir, 5)

    def test_runner_timeout_and_oserror_bridge_to_scheduler_error(self) -> None:
        timeout_runner = ScriptedRunner(
            _answers(Create=[(TIMEOUT_EXIT_CODE, "", "timed out after 30s")])
        )
        with self.assertRaisesRegex(AgentError, "timed out"):
            _backend(timeout_runner, home=self.home).install(self.request)

        missing_runner = ScriptedRunner(
            _answers(Create=[(NOT_RUNNABLE_EXIT_CODE, "", "No such file")])
        )
        with self.assertRaisesRegex(AgentError, "No such file"):
            _backend(missing_runner, home=self.home).install(self.request)

        missing_empty_err = ScriptedRunner(
            _answers(Create=[(NOT_RUNNABLE_EXIT_CODE, "", "")])
        )
        with self.assertRaisesRegex(AgentError, "could not start"):
            _backend(missing_empty_err, home=self.home).install(self.request)

    def test_query_timeout_and_oserror_report_unknown(self) -> None:
        for code, err_text, expected in (
            (TIMEOUT_EXIT_CODE, "timed out after 30s", "timed out"),
            (NOT_RUNNABLE_EXIT_CODE, "No such file", "No such file"),
        ):
            with self.subTest(code=code):
                runner = ScriptedRunner(_answers(Query=[(code, "", err_text)]))
                state = _backend(runner, home=self.home).describe_state()
                self.assertTrue(state.startswith("unknown ("), state)
                self.assertIn(expected, state)


if __name__ == "__main__":
    unittest.main()
