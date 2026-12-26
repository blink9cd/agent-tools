"""`--show-usage` through set-target, set-config, install and doctor, apart from `--state`."""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from _cli_fakes import (  # noqa: E402 - import follows the sys.path bootstrap above
    install_config,
    make_seams,
    make_state,
)
from _usage_fakes import WEEKLY_LIMIT, make_usage  # noqa: E402 - same bootstrap
from state_store import (  # noqa: E402 - same bootstrap
    CONFIG_FILENAME,
    EMPTY_TARGET_STATE,
    TargetConfig,
    load_config,
    save_state,
)
from usage_window_primer import EXIT_OK, EXIT_USAGE, main  # noqa: E402 - same bootstrap


class ShowUsageSettingsTest(unittest.TestCase):
    """Seeing usage and sending pings are two settings, each changed alone."""

    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.home = Path(self._tmp.name).resolve()
        self.state_dir = self.home / "state"
        self.claude = str(self._cli("claude"))
        self.agy = str(self._cli("agy"))

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _cli(self, name: str) -> Path:
        """An executable stand-in file called *name*."""
        path = self.home / name
        path.write_bytes(b"#!/bin/sh\n")
        path.chmod(0o755)
        return path

    def _install(
        self, enabled: tuple[str, ...] = (), show_usage: tuple[str, ...] = ()
    ) -> None:
        """Record a config with those targets on."""
        install_config(
            self.state_dir,
            enabled=enabled,
            show_usage=show_usage,
            claude_path=self.claude,
            agy_path=self.agy,
        )

    def _run(
        self, mode: str, *extra: str, on_path: bool = True
    ) -> tuple[int, str, str]:
        """Run *mode*; return the exit code, stdout and stderr."""
        seams, _runner, out, err = make_seams(
            self.home,
            {},
            claude=self.claude if on_path else None,
            agy=self.agy if on_path else None,
        )
        argv = ["--mode", mode, "--state-dir", str(self.state_dir), *extra]
        return main(argv, seams=seams), out.getvalue(), err.getvalue()

    def _target(self, target_id: str) -> TargetConfig:
        """The recorded config of *target_id*."""
        config = load_config(self.state_dir)
        assert config is not None
        return config.targets[target_id]

    def test_set_target_changes_only_the_setting_it_is_given(self) -> None:
        for flag, value, expected in (
            ("--show-usage", "on", (False, True)),
            ("--state", "on", (True, True)),
            ("--show-usage", "off", (True, False)),
            ("--state", "off", (False, False)),
        ):
            with self.subTest(flag=flag, value=value):
                if expected == (False, True):
                    self._install()
                code, out, err = self._run(
                    "set-target", "--target", "agy_3p", flag, value
                )
                self.assertEqual(code, EXIT_OK, err)
                name = flag.removeprefix("--").replace("-", "_")
                self.assertEqual(out, f"Updated target agy_3p: {name}={value}\n")
                target = self._target("agy_3p")
                self.assertEqual((target.enabled, target.show_usage), expected)
                self.assertEqual(target.binary_path, self.agy)

    def test_set_target_takes_both_settings_at_once(self) -> None:
        self._install(enabled=("claude",))
        code, out, err = self._run(
            "set-target", "--target", "claude", "--state", "off", "--show-usage", "on"
        )
        self.assertEqual(code, EXIT_OK, err)
        self.assertEqual(out, "Updated target claude: state=off show_usage=on\n")
        target = self._target("claude")
        self.assertEqual((target.enabled, target.show_usage), (False, True))

    def test_pings_off_in_a_file_from_before_the_split_keeps_usage_on(self) -> None:
        self._install(enabled=("claude",))
        path = self.state_dir / CONFIG_FILENAME
        raw = json.loads(path.read_text(encoding="utf-8"))
        for target in raw["targets"].values():
            del target["show_usage"]
        path.write_text(json.dumps(raw), encoding="utf-8", newline="\n")
        code, _out, err = self._run(
            "set-target", "--target", "claude", "--state", "off"
        )
        self.assertEqual(code, EXIT_OK, err)
        target = self._target("claude")
        self.assertEqual((target.enabled, target.show_usage), (False, True))

    def test_set_target_needs_at_least_one_setting(self) -> None:
        self._install()
        code, _out, err = self._run("set-target", "--target", "claude")
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("--state on|off or --show-usage on|off", err)

    def test_showing_usage_needs_the_cli_and_hiding_it_does_not(self) -> None:
        install_config(self.state_dir, enabled=())
        args = ("set-target", "--target", "claude", "--show-usage")
        code, _out, err = self._run(*args, "on", on_path=False)
        self.assertEqual(code, EXIT_USAGE)
        self.assertIn("claude", err)
        self.assertFalse(self._target("claude").show_usage)
        code, _out, err = self._run(*args, "off", on_path=False)
        self.assertEqual(code, EXIT_OK, err)

    def test_set_config_takes_show_usage_by_option_and_in_json(self) -> None:
        shown = json.dumps({"targets": {"claude": {"show_usage": True}}})
        for extra in (
            ("--target", "claude", "--show-usage", "on"),
            ("--config-json", shown),
        ):
            with self.subTest(option=extra[0]):
                self._install()
                code, _out, err = self._run("set-config", *extra)
                self.assertEqual(code, EXIT_OK, err)
                target = self._target("claude")
                self.assertEqual((target.enabled, target.show_usage), (False, True))
                self.assertEqual(target.binary_path, self.claude)

    def test_set_config_leaves_show_usage_alone_when_it_is_not_given(self) -> None:
        self._install(show_usage=("claude",))
        # No CLI is on PATH: changing a model must not need one while pings are off.
        for extra in (
            ("--target", "claude", "--model", "opus"),
            ("--config-json", '{"targets": {"claude": {"model": "opus"}}}'),
        ):
            with self.subTest(option=extra[0]):
                code, _out, err = self._run("set-config", *extra, on_path=False)
                self.assertEqual(code, EXIT_OK, err)
                self.assertTrue(self._target("claude").show_usage)

    def test_set_config_resolves_binary_when_show_usage_remains_on(self) -> None:
        # When show_usage stays True while enabled is False (or turned False), both
        # JSON and flag edits must resolve binary_path just like enabled=True does.
        for extra in (
            ("--target", "claude", "--model", "opus"),
            ("--config-json", '{"targets": {"claude": {"model": "opus"}}}'),
            ("--target", "claude", "--state", "off"),
            ("--config-json", '{"targets": {"claude": {"enabled": false}}}'),
        ):
            with self.subTest(extra=extra):
                install_config(
                    self.state_dir,
                    enabled=("claude",)
                    if "off" in extra or "false" in str(extra)
                    else (),
                    show_usage=("claude",),
                    claude_path=None,
                    agy_path=self.agy,
                )
                code, _out, err = self._run("set-config", *extra, on_path=True)
                self.assertEqual(code, EXIT_OK, err)
                target = self._target("claude")
                self.assertTrue(target.show_usage)
                self.assertEqual(target.binary_path, self.claude)
        # Turning show_usage off when enabled is already off needs no CLI on PATH.
        for extra in (
            ("--target", "claude", "--show-usage", "off"),
            ("--config-json", '{"targets": {"claude": {"show_usage": false}}}'),
        ):
            with self.subTest(turning_off=extra):
                install_config(
                    self.state_dir,
                    enabled=(),
                    show_usage=("claude",),
                    claude_path=None,
                    agy_path=self.agy,
                )
                code, _out, err = self._run("set-config", *extra, on_path=False)
                self.assertEqual(code, EXIT_OK, err)
                self.assertFalse(self._target("claude").show_usage)

    def test_set_config_refuses_a_bad_show_usage(self) -> None:
        self._install()
        text = json.dumps({"targets": {"claude": {"show_usage": "on"}}})
        for extra, reason in (
            (("--config-json", text), "show_usage must be a boolean"),
            (("--show-usage", "on"), "--show-usage"),
            (("--config-json", "{}", "--show-usage", "on"), "cannot be combined"),
        ):
            with self.subTest(extra=extra):
                code, _out, err = self._run("set-config", *extra)
                self.assertEqual(code, EXIT_USAGE)
                self.assertIn(reason, err)

    def _doctor(self) -> tuple[dict[str, str], dict[str, str]]:
        """The doctor's checks: the detail and the label of each, by check ID."""
        _code, out, _err = self._run_doctor()
        checks = json.loads(out)["checks"]
        details = {check["id"]: check["detail"] for check in checks}
        return details, {check["id"]: check["label"] for check in checks}

    def _run_doctor(self) -> tuple[int, str, str]:
        """Run doctor with a scheduler that answers nothing loaded."""
        seams, _runner, out, err = make_seams(
            self.home,
            {
                ("/usr/bin/id", "-u"): [(0, "501\n", "")],
                ("/bin/launchctl", "print"): [(113, "", "not found")],
            },
        )
        argv = ["--mode", "doctor", "--state-dir", str(self.state_dir)]
        return (
            main([*argv, "--format", "json"], seams=seams),
            out.getvalue(),
            err.getvalue(),
        )

    def test_doctor_names_pings_and_usage_apart_and_checks_both_clis(self) -> None:
        self._install(enabled=("claude",), show_usage=("claude", "agy_3p"))
        usage = make_usage(WEEKLY_LIMIT, display_name="Antigravity Claude")
        state = make_state(agy_3p=replace(EMPTY_TARGET_STATE, usage=usage))
        save_state(self.state_dir, state)
        details, labels = self._doctor()
        self.assertEqual(
            details["config"], "poll every 5m; pings: claude; usage: claude, agy_3p"
        )
        self.assertEqual(details["cli_agy_3p"], self.agy)
        self.assertEqual(labels["cli_agy_3p"], "Antigravity Claude CLI")
        self.assertNotIn("cli_agy_gemini", details)
        self.assertNotIn("targets", details)

    def test_doctor_warns_when_neither_setting_is_on_anywhere(self) -> None:
        self._install()
        details, _labels = self._doctor()
        self.assertEqual(details["config"], "poll every 5m; pings: none; usage: none")
        self.assertEqual(details["targets"], "no target sends pings or shows usage")


if __name__ == "__main__":
    unittest.main()
