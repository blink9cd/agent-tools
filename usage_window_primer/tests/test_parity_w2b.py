"""Wave 2B GUI/CLI parity regression tests (AGT-P02 through AGT-P11)."""

from __future__ import annotations

import contextlib
import json
import os
import sys
import tempfile
import unittest
from dataclasses import replace
from datetime import timedelta
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import (  # noqa: E402 - import follows the sys.path bootstrap above
    FAKE_CLAUDE,
    FIXED_NOW,
    PRIVATE_DIR_MODE,
    install_config,
    make_seams,
    make_state,
)
from _fakes import RunResult  # noqa: E402 - same bootstrap
from _usage_fakes import SAMPLES, make_usage  # noqa: E402 - same bootstrap
from doctor import (  # noqa: E402 - same bootstrap
    STATUS_FAIL,
    STATUS_OK,
    STATUS_WARN,
    collect_doctor_report,
)
from failure_alert import alert_for_transition  # noqa: E402 - same bootstrap
from launch_agent import ID_COMMAND, LAUNCHCTL  # noqa: E402 - same bootstrap
from state_dir_guard import effective_uid  # noqa: E402 - same bootstrap
from state_store import (  # noqa: E402 - same bootstrap
    CONFIG_FILENAME,
    EMPTY_STATE,
    EMPTY_TARGET_STATE,
    STATE_FILENAME,
    TargetState,
    load_config,
    save_state,
)
from status_html import STATUS_HTML_FILENAME, render_status_html  # noqa: E402 - same bootstrap
from usage_tick import is_claude_read_due  # noqa: E402 - same bootstrap
from usage_window_primer import EXIT_OK, EXIT_USAGE, main  # noqa: E402 - same bootstrap

_OK: RunResult = (0, "state = running\n", "")
_NOT_FOUND: RunResult = (113, "", "Could not find service")
_READ_OK: RunResult = (
    0,
    (SAMPLES / "usage_output_ok.jsonl").read_text(encoding="utf-8"),
    "",
)
_READ = (FAKE_CLAUDE, "/usage")


def _loaded_launchd() -> dict[tuple[str, str], list[RunResult]]:
    return {(ID_COMMAND, "-u"): [(0, "501\n", "")], (LAUNCHCTL, "print"): [_OK]}


class _StaticBackend:
    """Minimal SchedulerBackend stub for pure doctor report tests."""

    def __init__(
        self, state_text: str = "loaded", label: str = "launchd agent"
    ) -> None:
        self.label = label
        self._state_text = state_text

    def describe_state(self) -> str:
        return self._state_text

    def install(self, request: object) -> None:
        raise AssertionError("unexpected install")

    def uninstall(self) -> None:
        raise AssertionError("unexpected uninstall")


class DoctorParityTest(unittest.TestCase):
    """AGT-P02 & AGT-P08: structured action_id, no CLI/Claude prose, target health checks."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name).resolve()
        self.state_dir = self.home / "state"
        self.claude = self.home / "bin" / "claude"
        self.claude.parent.mkdir()
        self.claude.write_bytes(b"#!/bin/sh\n")
        self.claude.chmod(0o755)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_doctor_emits_action_ids_and_no_cli_or_claude_prose(self) -> None:
        self.state_dir.mkdir(mode=PRIVATE_DIR_MODE)
        (self.state_dir / CONFIG_FILENAME).write_text(
            "{bad", encoding="utf-8", newline="\n"
        )
        (self.state_dir / STATE_FILENAME).write_text(
            "{bad", encoding="utf-8", newline="\n"
        )
        report = collect_doctor_report(
            self.state_dir,
            _StaticBackend("not loaded"),  # type: ignore[arg-type]
            platform="darwin",
            posix=True,
            euid=effective_uid,
            version_info=(3, 11),
        )
        by_id = {c.id: c for c in report.checks}
        self.assertEqual(by_id["config"].action_id, "reset_config")
        self.assertEqual(by_id["state"].action_id, "move_state_aside")
        self.assertEqual(by_id["scheduler"].action_id, "apply_schedule")
        self.assertIsNone(by_id["python"].action_id)
        for check in report.checks:
            text = (check.fix or "").casefold()
            for banned in (
                "claude can",
                "have claude",
                "--state-dir",
                "inspect or remove",
            ):
                self.assertNotIn(banned, text, f"{check.id}: {check.fix}")
        serialized = json.loads(json.dumps(report.to_dict()))
        self.assertEqual(
            {c["id"]: c["action_id"] for c in serialized["checks"]}["state"],
            "move_state_aside",
        )

    def test_doctor_reports_signed_out_failure_streak_and_overdue_slow(self) -> None:
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        cases = (
            (
                "signed_out",
                TargetState(None, None, None, FIXED_NOW, "signed_out", 0, FIXED_NOW),
                STATUS_WARN,
            ),
            (
                "streak",
                TargetState(None, None, None, FIXED_NOW, "failed", 12, None),
                STATUS_FAIL,
            ),
            (
                "slow_overdue",
                TargetState(
                    None,
                    None,
                    None,
                    FIXED_NOW,
                    "timed_out",
                    3,
                    None,
                    slow_since=FIXED_NOW - timedelta(hours=2),
                ),
                STATUS_WARN,
            ),
        )
        is_posix = os.name == "posix"
        for label, tstate, expected in cases:
            with self.subTest(case=label):
                save_state(self.state_dir, make_state(claude=tstate))
                report = collect_doctor_report(
                    self.state_dir,
                    _StaticBackend("running"),  # type: ignore[arg-type]
                    platform="darwin" if is_posix else "win32",
                    posix=is_posix,
                    euid=effective_uid,
                    now=FIXED_NOW,
                )
                by_id = {c.id: c for c in report.checks}
                self.assertEqual(by_id["target_claude"].status, expected)
                self.assertEqual(by_id["target_claude"].action_id, "ping_now")
                self.assertFalse(report.healthy)

        save_state(
            self.state_dir,
            make_state(
                agy_gemini=TargetState(None, None, None, FIXED_NOW, "failed", 20, None)
            ),
        )
        healthy_report = collect_doctor_report(
            self.state_dir,
            _StaticBackend("running"),  # type: ignore[arg-type]
            platform="darwin" if is_posix else "win32",
            posix=is_posix,
            euid=effective_uid,
            now=FIXED_NOW,
        )
        self.assertEqual(healthy_report.overall, STATUS_OK)
        self.assertTrue(healthy_report.healthy)


class StatusHtmlAndBinaryPathTest(unittest.TestCase):
    """AGT-P03, AGT-P06, AGT-P07, AGT-P11 status HTML and binary_path parity."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name).resolve()
        self.state_dir = self.home / "state"
        self.claude = self.home / "bin" / "claude"
        self.claude.parent.mkdir()
        self.claude.write_bytes(b"#!/bin/sh\n")
        self.claude.chmod(0o755)
        self.alt_claude = self.home / "bin" / "claude-alt"
        self.alt_claude.write_bytes(b"#!/bin/sh\n")
        self.alt_claude.chmod(0o755)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_missing_config_html_offers_gui_guidance_not_cli(self) -> None:
        html = render_status_html(
            None, EMPTY_STATE, [], now=FIXED_NOW, state_dir_label="state"
        )
        self.assertNotIn("Run --mode install", html)
        self.assertIn("Reset Settings", html)

    def test_render_status_honors_agent_enabled_flag_and_rejects_other_modes(
        self,
    ) -> None:
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        seams, _r, _o, err = make_seams(self.home, _loaded_launchd())
        code = main(
            [
                "--mode",
                "render-status",
                "--state-dir",
                str(self.state_dir),
                "--agent-enabled",
                "off",
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_OK, err.getvalue())
        html = (self.state_dir / STATUS_HTML_FILENAME).read_text(encoding="utf-8")
        self.assertIn("Primer agent is switched off", html)

        seams_off, _ro, _oo, err_off = make_seams(
            self.home,
            {
                (ID_COMMAND, "-u"): [(0, "501\n", "")],
                (LAUNCHCTL, "print"): [_NOT_FOUND],
            },
        )
        code_off = main(
            ["--mode", "render-status", "--state-dir", str(self.state_dir)],
            seams=seams_off,
        )
        self.assertEqual(code_off, EXIT_OK, err_off.getvalue())
        html_off = (self.state_dir / STATUS_HTML_FILENAME).read_text(encoding="utf-8")
        self.assertIn("Primer agent is switched off", html_off)

        seams_bad, _rb, _ob, err_bad = make_seams(self.home, {})
        self.assertEqual(
            main(
                [
                    "--mode",
                    "status",
                    "--state-dir",
                    str(self.state_dir),
                    "--agent-enabled",
                    "off",
                ],
                seams=seams_bad,
            ),
            EXIT_USAGE,
        )
        self.assertIn("--agent-enabled", err_bad.getvalue())

    def test_set_config_accepts_and_validates_explicit_binary_path(self) -> None:
        install_config(
            self.state_dir, enabled=("claude",), claude_path=str(self.claude)
        )
        payload = json.dumps(
            {"targets": {"claude": {"binary_path": str(self.alt_claude)}}}
        )
        seams, _r, _o, err = make_seams(self.home, {}, claude=str(self.claude))
        code = main(
            [
                "--mode",
                "set-config",
                "--state-dir",
                str(self.state_dir),
                "--config-json",
                payload,
            ],
            seams=seams,
        )
        self.assertEqual(code, EXIT_OK, err.getvalue())
        cfg = load_config(self.state_dir)
        assert cfg is not None
        self.assertEqual(cfg.targets["claude"].binary_path, str(self.alt_claude))

        shim = self.home / "bin" / "claude.cmd"
        shim.write_bytes(b"@echo off\r\n")
        rel_bad = {"targets": {"claude": {"binary_path": "bin/claude-alt"}}}
        bad_payloads = [
            ({"targets": {"claude": {"binary_path": 123}}}, "darwin"),
            ({"targets": {"claude": {"binary_path": ""}}}, "darwin"),
            ({"targets": {"claude": {"binary_path": "-bad"}}}, "darwin"),
            (rel_bad, "darwin"),
            (
                {"targets": {"claude": {"binary_path": str(self.home / "missing")}}},
                "darwin",
            ),
            (
                {"targets": {"claude": {"binary_path": str(self.home / "bin")}}},
                "darwin",
            ),
            ({"targets": {"claude": {"binary_path": str(shim)}}}, "win32"),
        ]
        with contextlib.chdir(self.home):
            for bad, platform in bad_payloads:
                with self.subTest(bad=bad):
                    seams_bad, _rb, _ob, err_bad = make_seams(
                        self.home, {}, claude=str(self.claude), platform=platform
                    )
                    bad_code = main(
                        [
                            "--mode",
                            "set-config",
                            "--state-dir",
                            str(self.state_dir),
                            "--config-json",
                            json.dumps(bad),
                        ],
                        seams=seams_bad,
                    )
                    self.assertEqual(bad_code, EXIT_USAGE, err_bad.getvalue())
                    if bad is rel_bad:
                        self.assertIn("absolute", err_bad.getvalue())

        # Non-executable POSIX file is refused (mocked so branch runs on Windows too).
        seams_nx, _rnx, _onx, err_nx = make_seams(
            self.home, {}, claude=str(self.claude), platform="darwin"
        )
        with mock.patch("config_editor.os.access", return_value=False):
            nx_code = main(
                [
                    "--mode",
                    "set-config",
                    "--state-dir",
                    str(self.state_dir),
                    "--config-json",
                    payload,
                ],
                seams=seams_nx,
            )
        self.assertEqual(nx_code, EXIT_USAGE, err_nx.getvalue())

        clear_payload = json.dumps(
            {"targets": {"claude": {"enabled": False, "binary_path": None}}}
        )
        seams_clear, _rc, _oc, err_clear = make_seams(
            self.home, {}, claude=str(self.claude)
        )
        self.assertEqual(
            main(
                [
                    "--mode",
                    "set-config",
                    "--state-dir",
                    str(self.state_dir),
                    "--config-json",
                    clear_payload,
                ],
                seams=seams_clear,
            ),
            EXIT_OK,
            err_clear.getvalue(),
        )
        cleared = load_config(self.state_dir)
        assert cleared is not None
        self.assertIsNone(cleared.targets["claude"].binary_path)

    def test_status_html_shows_quota_rows_for_non_agy_target_when_present(self) -> None:
        install_config(self.state_dir, enabled=("claude",), show_usage=())
        cfg = load_config(self.state_dir)
        assert cfg is not None
        state = make_state(
            claude=TargetState(
                None,
                None,
                None,
                FIXED_NOW,
                "ok",
                0,
                None,
                five_hour_remaining=0.42,
                weekly_remaining=0.73,
            )
        )
        html = render_status_html(
            cfg, state, [], now=FIXED_NOW, state_dir_label="state"
        )
        self.assertIn("42%", html)
        self.assertIn("73%", html)


class RetryUsageAndAlertTest(unittest.TestCase):
    """AGT-P10: --retry-usage bypasses throttle after failed/timed_out; neutral sign-in hint."""

    def test_retry_usage_bypasses_throttle_only_for_errors(self) -> None:
        recent = FIXED_NOW - timedelta(minutes=2)
        self.assertFalse(
            is_claude_read_due(
                make_usage(status="ok", checked_at=recent),
                FIXED_NOW,
                force_on_error=True,
            )
        )
        self.assertTrue(
            is_claude_read_due(
                make_usage(status="failed", checked_at=recent),
                FIXED_NOW,
                force_on_error=True,
            )
        )
        self.assertTrue(
            is_claude_read_due(
                make_usage(status="timed_out", checked_at=recent),
                FIXED_NOW,
                force_on_error=True,
            )
        )

        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp).resolve()
            state_dir = home / "state"
            install_config(state_dir, enabled=(), show_usage=("claude",))
            save_state(
                state_dir,
                make_state(
                    claude=replace(
                        EMPTY_TARGET_STATE,
                        usage=make_usage(status="failed", checked_at=recent),
                    )
                ),
            )
            seams, runner, _o, err = make_seams(home, {_READ: [_READ_OK]})
            code = main(
                [
                    "--mode",
                    "tick",
                    "--retry-usage",
                    "--state-dir",
                    str(state_dir),
                ],
                seams=seams,
            )
            self.assertEqual(code, EXIT_OK, err.getvalue())
            self.assertEqual(len(runner.commands()), 1)

            seams_bad, _rb, _ob, err_bad = make_seams(home, {})
            self.assertEqual(
                main(
                    [
                        "--mode",
                        "status",
                        "--retry-usage",
                        "--state-dir",
                        str(state_dir),
                    ],
                    seams=seams_bad,
                ),
                EXIT_USAGE,
            )
            self.assertIn("--retry-usage", err_bad.getvalue())

    def test_claude_signed_out_alert_omits_cli_command_literal(self) -> None:
        alert = alert_for_transition(
            EMPTY_TARGET_STATE,
            TargetState(None, None, None, FIXED_NOW, "signed_out", 0, FIXED_NOW),
            "expired",
            target_id="claude",
        )
        assert alert is not None
        self.assertNotIn("Sign in with 'claude'", alert.message)
        self.assertIn("Sign in to resume.", alert.message)


if __name__ == "__main__":
    unittest.main()
